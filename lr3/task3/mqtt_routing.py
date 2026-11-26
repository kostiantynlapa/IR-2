#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 3. Та сама маршрутизація, що в AMQP, але засобами MQTT:
шаблони теми з символами + та #.

Відповідність моделей, яку відтворює скрипт:
  exchange direct  -> точна підписка на тему без шаблонів;
  exchange topic   -> шаблони: meter.*.L1.* стає meter/+/L1/+,
                      meter.# стає meter/#, meter.*.*.alert стає
                      meter/+/+/alert;
  exchange fanout  -> кілька клієнтів, підписаних на #.

Ключі маршрутизації AMQP перекладаються в теми MQTT заміною точки на
похилу риску, тому таблиці двох скриптів порівнюються рядок у рядок.

Кожна «черга» це окремий клієнт з однією підпискою: так виключено
подвійний облік, який виник би в одного клієнта з кількома підписками.

Додатково перевіряються дві речі, яких у AMQP немає:
  retained-повідомлення (новий підписник одразу отримує останнє значення);
  Last Will and Testament (брокер сам публікує повідомлення про втрату
  зв'язку з лічильником).

Брокер це Mosquitto із Завдання 2, порт 1883 опублікований на хост.

Запуск:
  ../.venv/Scripts/python.exe mqtt_routing.py

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import paho.mqtt.client as mqtt

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)

HOST, PORT = "localhost", 1883
PROD_TOPIC = "iot/electricity/meter001"      # топік системи з ПР-1 і ПР-2
DEVICE_ID = "meter001"
TS0 = 1764100000000

# «Черга» MQTT -> шаблон підписки; групи відповідають типам exchange у AMQP
SUBS = [
    ("direct", "s.direct.meter001", "meter001"),
    ("direct", "s.direct.meter002", "meter002"),
    ("direct", "s.direct.meter003", "meter003"),
    ("topic", "s.topic.l1", "meter/+/L1/+"),
    ("topic", "s.topic.all", "meter/#"),
    ("topic", "s.topic.alerts", "meter/+/+/alert"),
    ("fanout", "s.fanout.influx", "#"),
    ("fanout", "s.fanout.archive", "#"),
    ("fanout", "s.fanout.billing", "#"),
]

# Ті самі ключі, що в amqp_routing.py, з точками, заміненими на похилу риску
PUBLISH_PLAN = [
    ("direct", "meter001", "адресно на лічильник meter001"),
    ("direct", "meter002", "адресно на лічильник meter002"),
    ("direct", "meter003", "адресно на лічильник meter003"),
    ("direct", "meter004", "лічильника немає в підписках"),
    ("topic", "meter/meter001/L1/voltage", "напруга фази L1"),
    ("topic", "meter/meter001/L2/voltage", "напруга фази L2"),
    ("topic", "meter/meter001/L1/alert", "алерт по фазі L1"),
    ("topic", "meter/meter002/L3/alert", "алерт по фазі L3"),
    ("topic", "meter/meter003/L1/current", "струм фази L1"),
    ("topic", "meter/meter001", "короткий топік, лише два рівні"),
    ("fanout", "meter001", "fanout: усі підписники на #"),
    ("fanout", "будь/що", "fanout: усі підписники на #"),
]


def payload(seq: int, phase: str = "L1", alert: int = 0) -> bytes:
    obj = {"device_id": DEVICE_ID, "ts": TS0 + seq * 10_000,
           "voltage": 230.14, "current": 12.37, "power": 2846.8,
           "energy": 1542.219, "alerts": alert, "rssi": -62,
           "phase": phase, "seq": seq}
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


class Sub:
    """Один підписник = один аналог черги AMQP."""

    def __init__(self, name: str, pattern: str):
        self.name, self.pattern = name, pattern
        self.seen: list[dict] = []
        self.cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                               client_id=f"lr3-{name}", clean_session=True)
        self.cli.on_connect = self._on_connect
        self.cli.on_message = self._on_message

    def _on_connect(self, client, userdata, flags, rc, properties=None):
        client.subscribe(self.pattern, qos=1)

    def _on_message(self, client, userdata, msg):
        try:
            seq = json.loads(msg.payload.decode("utf-8")).get("seq")
        except (ValueError, UnicodeDecodeError):
            seq = None
        self.seen.append({"topic": msg.topic, "seq": seq,
                          "retain": bool(msg.retain), "bytes": len(msg.payload)})

    def start(self) -> None:
        self.cli.connect(HOST, PORT, keepalive=30)
        self.cli.loop_start()

    def stop(self) -> None:
        self.cli.loop_stop()
        try:
            self.cli.disconnect()
        except OSError:
            pass

    def has(self, seq: int) -> bool:
        return any(m["seq"] == seq for m in self.seen)


def check_retained(pub: mqtt.Client) -> dict:
    """Retained-повідомлення: новий підписник одразу бачить останнє значення."""
    topic = f"{PROD_TOPIC}/retained"
    body = payload(900)
    pub.publish(topic, body, qos=1, retain=True).wait_for_publish(timeout=10)
    time.sleep(0.5)
    late = Sub("s.retained.late", topic)
    late.start()
    time.sleep(1.5)
    late.stop()
    got = [m for m in late.seen if m["retain"]]
    # прибираємо retained, щоб прогін не впливав на наступні
    pub.publish(topic, b"", qos=1, retain=True).wait_for_publish(timeout=10)
    return {"topic": topic, "published_bytes": len(body),
            "late_subscriber_received": len(late.seen),
            "with_retain_flag": len(got),
            "works": bool(got)}


def check_lwt() -> dict:
    """Last Will and Testament: брокер сам сповіщає про втрату лічильника."""
    topic = f"{PROD_TOPIC}/status"
    will = json.dumps({"device_id": DEVICE_ID, "status": "offline"},
                      separators=(",", ":")).encode()
    watcher = Sub("s.lwt.watcher", topic)
    watcher.start()
    time.sleep(1.0)

    dying = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                        client_id="meter001-lwt", clean_session=True)
    dying.will_set(topic, will, qos=1, retain=False)
    dying.connect(HOST, PORT, keepalive=5)
    dying.loop_start()
    time.sleep(1.0)
    # аварійний розрив: сокет закривається без пакета DISCONNECT
    dying._sock.close()
    dying.loop_stop()
    time.sleep(12.0)            # брокер чекає 1.5 * keepalive, далі публікує will
    watcher.stop()
    got = [m for m in watcher.seen if m["topic"] == topic]
    return {"topic": topic, "will_bytes": len(will),
            "received": len(got), "works": bool(got)}


def main() -> None:
    subs = [Sub(name, pat) for _grp, name, pat in SUBS]
    by_name = {s.name: s for s in subs}
    for s in subs:
        s.start()
    time.sleep(1.5)

    pub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                      client_id="meter001-pub-task3", clean_session=True)
    pub.connect(HOST, PORT, keepalive=30)
    pub.loop_start()

    print(f"Брокер {HOST}:{PORT}, підписників {len(subs)}\n")
    print("Підписки")
    for grp, name, pat in SUBS:
        print(f"  {grp:7s} {name:20s} <- '{pat}'")

    print("\nПублікація, топік -> підписники, що отримали повідомлення")
    results: list[dict] = []
    for seq, (grp, topic, note) in enumerate(PUBLISH_PLAN, start=1):
        parts = topic.split("/")
        phase = parts[2] if len(parts) == 4 else "L1"
        alert = 1 if len(parts) == 4 and parts[3] == "alert" else 0
        body = payload(seq, phase, alert)
        pub.publish(topic, body, qos=1).wait_for_publish(timeout=10)
        time.sleep(0.5)
        got = [s.name for s in subs if s.has(seq)]
        results.append({"seq": seq, "group": grp, "topic": topic, "note": note,
                        "payload_bytes": len(body),
                        "subs": got, "n_subs": len(got)})
        print(f"  {grp:7s} '{topic:28s}' -> "
              + (", ".join(got) if got else "жодного підписника"))

    # окремий прогін для наскрізного топіка системи з ПР-1 і ПР-2
    prod_sub = Sub("s.prod.electricity", "iot/electricity/+")
    prod_sub.start()
    time.sleep(1.0)
    body = payload(800)
    pub.publish(PROD_TOPIC, body, qos=1).wait_for_publish(timeout=10)
    time.sleep(1.0)
    prod_sub.stop()
    prod = {"topic": PROD_TOPIC, "pattern": "iot/electricity/+",
            "received": len(prod_sub.seen), "payload_bytes": len(body)}
    print(f"\nНаскрізний топік системи: '{PROD_TOPIC}' -> "
          f"'iot/electricity/+' отримав {prod['received']} повідомлення")

    print("\nМожливості MQTT, яких немає в AMQP")
    retained = check_retained(pub)
    print(f"  retained: пізній підписник отримав "
          f"{retained['late_subscriber_received']} повідомлення, "
          f"з прапорцем retain {retained['with_retain_flag']}")
    lwt = check_lwt()
    print(f"  LWT: спостерігач отримав {lwt['received']} повідомлення "
          f"після аварійного розриву")

    totals = {s.name: len(s.seen) for s in subs}
    for s in subs:
        s.stop()
    pub.loop_stop()
    pub.disconnect()

    (OUT / "mqtt_routing.json").write_text(
        json.dumps({"subscriptions": [{"group": g, "name": n, "pattern": p}
                                      for g, n, p in SUBS],
                    "publishes": results, "totals": totals,
                    "prod_topic": prod, "retained": retained, "lwt": lwt},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# Завдання 3. Та сама маршрутизація засобами MQTT", "",
          "Таблиці побудовані скриптом `mqtt_routing.py` на брокері "
          "Mosquitto із Завдання 2. Кожна «черга» це окремий клієнт з однією "
          "підпискою, тому подвійного обліку немає.", "",
          "## Підписки проти прив'язок AMQP", "",
          "| Аналог exchange | Підписник | Шаблон теми MQTT | Ключ прив'язки AMQP |",
          "|---|---|---|---|"]
    amqp_keys = {"s.direct.meter001": "meter001", "s.direct.meter002": "meter002",
                 "s.direct.meter003": "meter003", "s.topic.l1": "meter.*.L1.*",
                 "s.topic.all": "meter.#", "s.topic.alerts": "meter.*.*.alert",
                 "s.fanout.influx": "(порожній, fanout)",
                 "s.fanout.archive": "(порожній, fanout)",
                 "s.fanout.billing": "(порожній, fanout)"}
    for grp, name, pat in SUBS:
        md.append(f"| {grp} | `{name}` | `{pat}` | `{amqp_keys[name]}` |")

    md += ["", "## Топік -> підписники, що отримали повідомлення", "",
           "| № | Група | Топік MQTT | Пояснення | Підписників | Підписники |",
           "|---:|---|---|---|---:|---|"]
    for r in results:
        ss = ", ".join(f"`{x}`" for x in r["subs"]) or "жодного"
        md.append(f"| {r['seq']} | {r['group']} | `{r['topic']}` | {r['note']} "
                  f"| {r['n_subs']} | {ss} |")

    md += ["", "## Усього отримано кожним підписником", "",
           "| Підписник | Повідомлень |", "|---|---:|"]
    for n, v in totals.items():
        md.append(f"| `{by_name[n].name}` | {v} |")

    md += ["", "## Можливості MQTT, яких немає в моделі AMQP", "",
           "| Можливість | Перевірка | Результат |", "|---|---|---|",
           f"| retained-повідомлення | підписка на `{retained['topic']}` "
           f"після публікації | отримано {retained['with_retain_flag']} "
           f"повідомлення з прапорцем retain |",
           f"| Last Will and Testament | аварійне закриття сокета клієнта "
           f"`meter001-lwt` | брокер опублікував will у `{lwt['topic']}`, "
           f"отримано {lwt['received']} |",
           f"| наскрізний топік системи | публікація в `{prod['topic']}`, "
           f"підписка `{prod['pattern']}` | отримано {prod['received']} |"]

    (OUT / "mqtt_routing.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n  {OUT / 'mqtt_routing.md'}")
    print(f"  {OUT / 'mqtt_routing.json'}")


if __name__ == "__main__":
    main()
