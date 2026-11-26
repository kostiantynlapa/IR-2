#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 2. Підписник, що рахує доставлені повідомлення, унікальні
та дублікати.

Унікальність визначається полем seq у payload, дублікат додатково
перевіряється прапорцем dup у заголовку MQTT PUBLISH (msg.dup).

Працює заданий час і зберігає журнал у JSON, щоб підсумки рахував скрипт,
а не око.

Запуск у контейнері:
  python qos_subscriber.py --qos 1 --seconds 30 --out /out/sub_q1.json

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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--qos", type=int, required=True, choices=(0, 1, 2))
    ap.add_argument("--host", default="broker")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--topic", default=TOPIC)
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    got: list[dict] = []

    def on_connect(client, userdata, flags, reason_code, properties=None):
        client.subscribe(args.topic, qos=args.qos)

    def on_message(client, userdata, msg):
        try:
            seq = json.loads(msg.payload.decode("utf-8")).get("seq")
        except (ValueError, UnicodeDecodeError):
            seq = None
        got.append({"t": time.time(), "seq": seq, "qos": msg.qos,
                    "dup": bool(msg.dup), "retain": bool(msg.retain),
                    "bytes": len(msg.payload)})

    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                      client_id=f"meter001-sub-q{args.qos}",
                      clean_session=True)
    cli.on_connect = on_connect
    cli.on_message = on_message
    cli.connect(args.host, args.port, keepalive=30)
    cli.loop_start()
    time.sleep(args.seconds)
    cli.loop_stop()
    try:
        cli.disconnect()
    except OSError:
        pass

    seqs = [g["seq"] for g in got if g["seq"] is not None]
    uniq = sorted(set(seqs))
    summary = {
        "qos_subscribe": args.qos,
        "received": len(got),
        "unique": len(uniq),
        "duplicates": len(seqs) - len(uniq),
        "dup_flag_set": sum(1 for g in got if g["dup"]),
        "qos_delivered": sorted({g["qos"] for g in got}),
        "missing_seq": [],          # заповнює run_loss_test.py, бо знає count
        "unique_seq": uniq,
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "messages": got}, fh,
                  ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in summary.items()
                      if k not in ("unique_seq", "missing_seq")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
