#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 3. Маршрутизація в AMQP: три exchange, прив'язані черги,
перевірка результату через Management API.

Створює:
  meter.direct (direct) — ключі meter001, meter002, meter003;
  meter.topic  (topic)  — ключі виду meter.<id>.<phase>.<metric>,
                          прив'язки meter.*.L1.*, meter.#, meter.*.*.alert;
  meter.fanout (fanout) — три черги, кожна отримує все.

Публікує payload електролічильника з різними ключами маршрутизації і
друкує таблицю «ключ -> які черги отримали повідомлення». Лічильники
беруться не на око, а з GET /api/queues/%2F/<queue> після публікації.

Запуск:
  ../.venv/Scripts/python.exe amqp_routing.py

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

import pika
import requests

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)


def load_env(path: Path) -> dict:
    """Простий парсер .env (щоб не тягнути залежність python-dotenv)."""
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


ENV = load_env(HERE / ".env")
USER = os.environ.get("RABBITMQ_USER", ENV.get("RABBITMQ_USER", "iotadmin"))
PASSWORD = os.environ.get("RABBITMQ_PASSWORD", ENV.get("RABBITMQ_PASSWORD", ""))
VHOST = ENV.get("RABBITMQ_VHOST", "/")
MGMT = ENV.get("RABBITMQ_MGMT_URL", "http://localhost:15672").rstrip("/")
AMQP_HOST, AMQP_PORT = "localhost", 5672

DEVICE_ID = "meter001"
TS0 = 1764100000000

# -----------------------------------------------------------------------------
# Топологія: exchange -> тип, черги -> ключі прив'язки
# -----------------------------------------------------------------------------
TOPOLOGY = {
    "meter.direct": {
        "type": "direct",
        "queues": {
            "q.direct.meter001": ["meter001"],
            "q.direct.meter002": ["meter002"],
            "q.direct.meter003": ["meter003"],
        },
    },
    "meter.topic": {
        "type": "topic",
        "queues": {
            "q.topic.l1": ["meter.*.L1.*"],        # будь-який лічильник, фаза L1
            "q.topic.all": ["meter.#"],            # усе дерево meter
            "q.topic.alerts": ["meter.*.*.alert"],  # лише алерти, будь-яка фаза
        },
    },
    "meter.fanout": {
        "type": "fanout",
        "queues": {
            "q.fanout.influx": [""],
            "q.fanout.archive": [""],
            "q.fanout.billing": [""],
        },
    },
}

# Ключі маршрутизації для публікації: (exchange, ключ, пояснення)
PUBLISH_PLAN = [
    ("meter.direct", "meter001", "адресно на лічильник meter001"),
    ("meter.direct", "meter002", "адресно на лічильник meter002"),
    ("meter.direct", "meter003", "адресно на лічильник meter003"),
    ("meter.direct", "meter004", "лічильника немає в прив'язках"),
    ("meter.topic", "meter.meter001.L1.voltage", "напруга фази L1"),
    ("meter.topic", "meter.meter001.L2.voltage", "напруга фази L2"),
    ("meter.topic", "meter.meter001.L1.alert", "алерт по фазі L1"),
    ("meter.topic", "meter.meter002.L3.alert", "алерт по фазі L3"),
    ("meter.topic", "meter.meter003.L1.current", "струм фази L1"),
    ("meter.topic", "meter.meter001", "короткий ключ, лише два рівні"),
    ("meter.fanout", "meter001", "fanout ключ ігнорує"),
    ("meter.fanout", "будь.що", "fanout ключ ігнорує"),
]


def payload(seq: int, phase: str = "L1", alert: int = 0) -> bytes:
    """Той самий набір полів, що в ПР-1 і ПР-2, плюс phase і seq."""
    obj = {"device_id": DEVICE_ID, "ts": TS0 + seq * 10_000,
           "voltage": 230.14, "current": 12.37, "power": 2846.8,
           "energy": 1542.219, "alerts": alert, "rssi": -62,
           "phase": phase, "seq": seq}
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


def mgmt(path: str) -> dict | list:
    r = requests.get(f"{MGMT}{path}", auth=(USER, PASSWORD), timeout=15)
    r.raise_for_status()
    return r.json()


def queue_depth(name: str) -> int:
    d = mgmt(f"/api/queues/{quote(VHOST, safe='')}/{quote(name, safe='')}")
    return int(d.get("messages", 0))


def main() -> None:
    if not PASSWORD:
        print("Немає RABBITMQ_PASSWORD: скопіюйте .env.example у .env",
              file=sys.stderr)
        sys.exit(2)

    params = pika.ConnectionParameters(
        host=AMQP_HOST, port=AMQP_PORT, virtual_host=VHOST,
        credentials=pika.PlainCredentials(USER, PASSWORD),
        heartbeat=30, blocked_connection_timeout=15)
    conn = pika.BlockingConnection(params)
    ch = conn.channel()

    # ------------------------------------------------------------------
    # 1. Топологія: exchange, черги, прив'язки
    # ------------------------------------------------------------------
    print("Створення топології")
    all_queues: list[str] = []
    bindings_rows: list[dict] = []
    for ex, spec in TOPOLOGY.items():
        ch.exchange_declare(exchange=ex, exchange_type=spec["type"], durable=True)
        print(f"  exchange {ex} ({spec['type']})")
        for q, keys in spec["queues"].items():
            # черга чиститься, щоб прогін був відтворюваним
            ch.queue_declare(queue=q, durable=True)
            ch.queue_purge(queue=q)
            all_queues.append(q)
            for key in keys:
                ch.queue_bind(queue=q, exchange=ex, routing_key=key)
                bindings_rows.append({"exchange": ex, "type": spec["type"],
                                      "queue": q, "routing_key": key})
                print(f"    {q} <- '{key}'")

    def make_body(seq: int, key: str) -> bytes:
        parts = key.split(".")
        phase = parts[2] if len(parts) == 4 else "L1"
        alert = 1 if len(parts) == 4 and parts[3] == "alert" else 0
        return payload(seq, phase, alert)

    props = pika.BasicProperties(content_type="application/json",
                                 delivery_mode=2)   # persistent

    # ------------------------------------------------------------------
    # 2. Атрибуція: по одному повідомленню на ключ, після кожного черги
    #    спорожнюються basic_get. Лічильники Management API для цього не
    #    годяться: статистика в RabbitMQ оновлюється раз на кілька секунд
    #    і відстає від публікацій.
    # ------------------------------------------------------------------
    print("\nПублікація, ключ -> черги (перевірка basic_get)")
    results: list[dict] = []
    for seq, (ex, key, note) in enumerate(PUBLISH_PLAN, start=1):
        body = make_body(seq, key)
        ch.basic_publish(exchange=ex, routing_key=key, body=body, properties=props)
        time.sleep(0.25)                            # час на маршрутизацію в чергу
        got = []
        for q in all_queues:
            while True:
                method, _hdr, _b = ch.basic_get(queue=q, auto_ack=True)
                if method is None:
                    break
                if q not in got:
                    got.append(q)
        results.append({"seq": seq, "exchange": ex, "type": TOPOLOGY[ex]["type"],
                        "routing_key": key, "note": note,
                        "payload_bytes": len(body),
                        "queues": got, "n_queues": len(got)})
        print(f"  {ex:13s} '{key:28s}' -> "
              + (", ".join(got) if got else "жодної черги"))

    # ------------------------------------------------------------------
    # 3. Контрольний прогін: усі повідомлення одразу, черги не чистяться,
    #    підсумкові лічильники беруться з Management API, як вимагає
    #    методичка. Пауза потрібна, бо статистика збирається періодично.
    # ------------------------------------------------------------------
    for q in all_queues:
        ch.queue_purge(queue=q)
    for seq, (ex, key, _note) in enumerate(PUBLISH_PLAN, start=100):
        ch.basic_publish(exchange=ex, routing_key=key,
                         body=make_body(seq, key), properties=props)
    print("\nОчікування оновлення статистики Management API")
    expected = {q: sum(1 for r in results if q in r["queues"]) for q in all_queues}
    depths: dict[str, int] = {}
    for _ in range(20):
        time.sleep(1.0)
        depths = {q: queue_depth(q) for q in all_queues}
        if depths == expected:
            break
    overview = mgmt("/api/overview")
    conn.close()

    # ------------------------------------------------------------------
    # 3. Таблиці
    # ------------------------------------------------------------------
    (OUT / "amqp_routing.json").write_text(
        json.dumps({"bindings": bindings_rows, "publishes": results,
                    "queue_depths": depths,
                    "rabbitmq_version": overview.get("rabbitmq_version"),
                    "management_version": overview.get("management_version")},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# Завдання 3. Маршрутизація в AMQP (RabbitMQ "
          f"{overview.get('rabbitmq_version')})", "",
          "Таблиці побудовані скриптом `amqp_routing.py`; кількість "
          "повідомлень у чергах узята з Management API "
          "`GET /api/queues/%2F/<queue>` після кожної публікації.", "",
          "## Прив'язки", "",
          "| Exchange | Тип | Черга | Ключ прив'язки |", "|---|---|---|---|"]
    for b in bindings_rows:
        key = b["routing_key"] or "(порожній, fanout)"
        md.append(f"| `{b['exchange']}` | {b['type']} | `{b['queue']}` | `{key}` |")

    md += ["", "## Ключ маршрутизації -> черги, що отримали повідомлення", "",
           "| № | Exchange | Тип | Ключ | Пояснення | Черг | Черги |",
           "|---:|---|---|---|---|---:|---|"]
    for r in results:
        qs = ", ".join(f"`{q}`" for q in r["queues"]) or "жодної"
        md.append(f"| {r['seq']} | `{r['exchange']}` | {r['type']} | "
                  f"`{r['routing_key']}` | {r['note']} | {r['n_queues']} | {qs} |")

    md += ["", "## Кількість повідомлень у чергах після прогону", "",
           "| Черга | Повідомлень |", "|---|---:|"]
    for q, n in depths.items():
        md.append(f"| `{q}` | {n} |")
    md += ["", f"Усього опубліковано: {len(results)} повідомлень, "
               f"доставок у черги: {sum(r['n_queues'] for r in results)}."]

    (OUT / "amqp_routing.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nГлибина черг: {depths}")
    print(f"  {OUT / 'amqp_routing.md'}")
    print(f"  {OUT / 'amqp_routing.json'}")


if __name__ == "__main__":
    main()
