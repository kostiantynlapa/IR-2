#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 2. Публікація телеметрії лічильника із заданим рівнем QoS.

Payload це JSON із ПР-2, доповнений полем seq (номер повідомлення в серії):
підписник за ним відрізняє унікальні повідомлення від дублікатів.

Для кожного повідомлення фіксується:
  t_publish  — момент виклику publish();
  t_ack      — момент, коли paho повідомив про завершення обміну
               (QoS 1: отримано PUBACK, QoS 2: отримано PUBCOMP,
                QoS 0: щойно байти пішли в сокет);
  ack_ms     — різниця, тобто час до підтвердження.

Запуск у контейнері:
  python qos_publisher.py --qos 1 --count 20 --host broker --out /out/pub_q1.json

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import paho.mqtt.client as mqtt

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

TOPIC = "iot/electricity/meter001"
DEVICE_ID = "meter001"
TS0 = 1764100000000


def payload(seq: int) -> bytes:
    """Той самий набір полів, що в ПР-1 і ПР-2, плюс seq для обліку дублікатів."""
    obj = {
        "device_id": DEVICE_ID,
        "ts": TS0 + seq * 10_000,
        "voltage": round(230.14 + (seq % 7) * 0.37, 2),
        "current": round(12.37 + (seq % 5) * 0.11, 2),
        "power": round(2846.8 + (seq % 11) * 3.4, 1),
        "energy": round(1542.219 + seq * 0.008, 3),
        "alerts": 0,
        "rssi": -62 - (seq % 4),
        "seq": seq,
    }
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--qos", type=int, required=True, choices=(0, 1, 2))
    ap.add_argument("--count", type=int, default=20)
    ap.add_argument("--host", default="broker")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--topic", default=TOPIC)
    ap.add_argument("--interval", type=float, default=0.3,
                    help="пауза між публікаціями, с")
    ap.add_argument("--keepalive", type=int, default=5)
    ap.add_argument("--wait", type=float, default=20.0,
                    help="скільки чекати на підтвердження після останньої публікації, с")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    acks: dict[int, float] = {}          # mid -> момент підтвердження
    records: list[dict] = []
    events: list[dict] = []

    def on_connect(client, userdata, flags, reason_code, properties=None):
        events.append({"t": time.time(), "event": "connect",
                       "rc": str(reason_code),
                       "session_present": bool(getattr(flags, "session_present", False))})

    def on_disconnect(client, userdata, flags, reason_code, properties=None):
        events.append({"t": time.time(), "event": "disconnect",
                       "rc": str(reason_code)})

    def on_publish(client, userdata, mid, reason_code=None, properties=None):
        acks[mid] = time.perf_counter()

    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                      client_id=f"meter001-pub-q{args.qos}",
                      clean_session=False)          # сесія зберігається при розриві
    cli.on_connect = on_connect
    cli.on_disconnect = on_disconnect
    cli.on_publish = on_publish
    # автоматичне перепідключення: потрібне для прогону з обривом каналу
    cli.reconnect_delay_set(min_delay=1, max_delay=4)

    t_start = time.time()
    cli.connect(args.host, args.port, keepalive=args.keepalive)
    cli.loop_start()

    for seq in range(1, args.count + 1):
        data = payload(seq)
        t0 = time.perf_counter()
        info = cli.publish(args.topic, data, qos=args.qos)
        records.append({"seq": seq, "mid": info.mid, "qos": args.qos,
                        "payload_bytes": len(data),
                        "t_publish_perf": t0, "t_publish_wall": time.time(),
                        "rc": int(info.rc)})
        time.sleep(args.interval)

    # чекаємо на підтвердження всіх повідомлень (для QoS 1 і 2 це PUBACK/PUBCOMP)
    deadline = time.perf_counter() + args.wait
    while time.perf_counter() < deadline:
        if all(r["mid"] in acks for r in records):
            break
        time.sleep(0.1)

    cli.loop_stop()
    try:
        cli.disconnect()
    except OSError:
        pass

    for r in records:
        t_ack = acks.get(r["mid"])
        r["ack_ms"] = round((t_ack - r["t_publish_perf"]) * 1000, 3) if t_ack else None
        r.pop("t_publish_perf")

    acked = [r for r in records if r["ack_ms"] is not None]
    lat = sorted(r["ack_ms"] for r in acked)
    summary = {
        "qos": args.qos, "count": args.count,
        "payload_bytes": records[0]["payload_bytes"] if records else 0,
        "acked": len(acked), "not_acked": len(records) - len(acked),
        "ack_ms_avg": round(sum(lat) / len(lat), 3) if lat else None,
        "ack_ms_min": lat[0] if lat else None,
        "ack_ms_max": lat[-1] if lat else None,
        "ack_ms_p50": lat[len(lat) // 2] if lat else None,
        "wall_s": round(time.time() - t_start, 3),
        "reconnects": sum(1 for e in events if e["event"] == "connect") - 1,
        "disconnects": sum(1 for e in events if e["event"] == "disconnect"),
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "messages": records, "events": events},
                  fh, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
