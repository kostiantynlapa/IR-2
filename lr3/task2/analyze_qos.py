#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 2. Розбір захоплень MQTT і побудова таблиць.

Пакети MQTT розбирає tshark усередині контейнера lr3-pub: він знає типи
керуючих пакетів (PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP), прапорець DUP
і вміє позначати повторні передачі TCP. Власний розбір pcap тут не підходить,
бо потрібна дисекція прикладного рівня.

Вивід:
  out/results_qos.csv  — рядок на кожен прогін, усі показники;
  out/results_qos.md   — таблиці для звіту;
  out/mqtt_flow_<tag>.txt — перелік пакетів MQTT одного прогону
                            (щоб у звіті показати обмін за рівнями QoS).

Запуск:
  ../.venv/Scripts/python.exe analyze_qos.py

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
PUB = "lr3-pub"
MSGS_PER_DAY = 8640          # 1 повідомлення / 10 с, режим із ПР-1 і ПР-2

MSGTYPE = {1: "CONNECT", 2: "CONNACK", 3: "PUBLISH", 4: "PUBACK", 5: "PUBREC",
           6: "PUBREL", 7: "PUBCOMP", 8: "SUBSCRIBE", 9: "SUBACK",
           10: "UNSUBSCRIBE", 11: "UNSUBACK", 12: "PINGREQ", 13: "PINGRESP",
           14: "DISCONNECT"}

FIELDS = ("-e frame.number -e frame.time_relative -e frame.len -e ip.src "
          "-e tcp.len -e tcp.analysis.retransmission -e mqtt.msgtype "
          "-e mqtt.qos -e mqtt.dupflag -e mqtt.msgid -e mqtt.len")


def tshark(pcap_in_container: str, extra: str = "") -> str:
    # У одному кадрі TCP може бути кілька пакетів MQTT, тому occurrence=a.
    # aggregator мусить відрізнятися від separator, інакше стовпці поїдуть.
    cmd = (f"tshark -r {pcap_in_container} -d tcp.port==1883,mqtt "
           f"-T fields -E separator=, -E occurrence=a -E aggregator='|' "
           f"{FIELDS} {extra}")
    cp = subprocess.run(["docker", "exec", PUB, "sh", "-c", cmd],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace")
    if cp.returncode:
        raise RuntimeError(f"tshark: {cp.stderr.strip()[:300]}")
    return cp.stdout


def parse(tag: str) -> dict:
    """Показники одного захоплення за даними tshark."""
    raw = tshark(f"/out/mqtt_{tag}.pcap")
    rows = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        c = line.split(",")
        c += [""] * (11 - len(c)) if len(c) < 11 else []
        rows.append({
            "no": c[0], "t": float(c[1] or 0), "frame_len": int(c[2] or 0),
            "src": c[3], "tcp_len": int(c[4] or 0),
            "retrans": c[5] == "1",
            # у кадрі може бути кілька пакетів MQTT, тоді поля йдуть через |
            "msgtypes": [int(x) for x in c[6].split("|") if x.isdigit()],
            "dupflags": [x for x in c[8].split("|") if x != ""],
            "msgids": [x for x in c[9].split("|") if x != ""],
            "mqtt_lens": [int(x) for x in c[10].split("|") if x.isdigit()],
        })

    types = Counter()
    for r in rows:
        for t in r["msgtypes"]:
            types[MSGTYPE.get(t, str(t))] += 1

    # tshark друкує mqtt.dupflag як True/False; прапорець є лише в PUBLISH,
    # тому перелік dupflags відповідає саме пакетам PUBLISH у кадрі
    publish_dup = sum(1 for r in rows for d in r["dupflags"]
                      if d in ("True", "1"))

    client = rows[0]["src"] if rows else ""
    up = [r for r in rows if r["src"] == client]
    down = [r for r in rows if r["src"] and r["src"] != client]

    # кадри власне циклу публікації: PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP.
    # Службові CONNECT/SUBSCRIBE/PINGREQ/DISCONNECT сюди не входять, інакше
    # ціна одного повідомлення вийшла б завищеною.
    cycle = [r for r in rows if any(t in (3, 4, 5, 6, 7) for t in r["msgtypes"])]

    return {
        "cycle_frames": len(cycle),
        "cycle_bytes": sum(r["frame_len"] for r in cycle),
        "frames": len(rows),
        "wire_bytes": sum(r["frame_len"] for r in rows),
        "tcp_payload_bytes": sum(r["tcp_len"] for r in rows),
        "mqtt_bytes": sum(sum(r["mqtt_lens"]) for r in rows),
        "tcp_retrans": sum(1 for r in rows if r["retrans"]),
        "frames_up": len(up), "frames_down": len(down),
        "wire_up": sum(r["frame_len"] for r in up),
        "wire_down": sum(r["frame_len"] for r in down),
        "n_publish": types.get("PUBLISH", 0),
        "n_puback": types.get("PUBACK", 0),
        "n_pubrec": types.get("PUBREC", 0),
        "n_pubrel": types.get("PUBREL", 0),
        "n_pubcomp": types.get("PUBCOMP", 0),
        "n_connect": types.get("CONNECT", 0),
        "n_pingreq": types.get("PINGREQ", 0),
        "publish_dup": publish_dup,
        "mqtt_types": ", ".join(f"{k}:{v}" for k, v in sorted(types.items())),
    }


def flow_text(tag: str, limit: int = 60) -> str:
    """Читабельний перелік обміну: кадр, час, напрямок, тип пакета MQTT."""
    raw = tshark(f"/out/mqtt_{tag}.pcap")
    lines = [f"{'кадр':>5} {'час, с':>9} {'напрямок':<10} {'кадр, Б':>8} "
             f"{'MQTT, Б':>8}  пакети MQTT"]
    lines.append("-" * 78)
    client = None
    n = 0
    for line in raw.splitlines():
        c = line.split(",")
        c += [""] * (11 - len(c))
        if client is None:
            client = c[3]
        if not c[6]:
            continue                      # кадр без пакетів MQTT (чистий ACK)
        n += 1
        if n > limit:
            lines.append("...")
            break
        types = [int(x) for x in c[6].split("|") if x.isdigit()]
        dups = [x for x in c[8].split("|")] + [""] * 8
        ids = [x for x in c[9].split("|")] + [""] * 8
        parts = []
        for i, t in enumerate(types):
            s = MSGTYPE.get(t, str(t))
            if ids[i]:
                s += f" id={ids[i]}"
            if t == 3 and dups[i] == "1":
                s += " DUP"
            parts.append(s)
        direction = "пристрій" if c[3] == client else "брокер"
        lines.append(f"{c[0]:>5} {float(c[1] or 0):>9.3f} {direction:<10} "
                     f"{int(c[2] or 0):>8} {sum(int(x) for x in c[10].split('|') if x.isdigit()):>8}"
                     f"  {'; '.join(parts)}")
    return "\n".join(lines)


SCEN_LABEL = {"loss0": "без втрат", "loss10": "втрати 10 %",
              "loss30": "втрати 30 %", "break6": "обрив каналу 6 с",
              "break20": "обрив каналу 20 с",
              "ackloss": "втрата підтверджень 20 с"}


def main() -> None:
    log = OUT / "runs_qos.json"
    runs = json.loads(log.read_text(encoding="utf-8"))
    order = {"loss0": 0, "loss10": 1, "loss30": 2, "break6": 3,
             "break20": 4, "ackloss": 5}
    runs.sort(key=lambda r: (order.get(r["scenario"], 9), r["qos"]))

    rows = []
    for r in runs:
        tag = f"{r['scenario']}_q{r['qos']}"
        net = parse(tag)
        row = {**{k: v for k, v in r.items()
                  if k not in ("missing_seq", "pub_stdout", "pub_stderr",
                               "sub_stderr", "tc_during_break")},
               **net}
        row["missing_seq"] = " ".join(str(x) for x in r.get("missing_seq") or [])
        delivered = r.get("unique") or 0
        if delivered:
            row["wire_per_delivered"] = round(net["wire_bytes"] / delivered, 1)
            row["frames_per_delivered"] = round(net["frames"] / delivered, 2)
            row["cycle_bytes_per_msg"] = round(net["cycle_bytes"] / delivered, 1)
            row["cycle_frames_per_msg"] = round(net["cycle_frames"] / delivered, 2)
        rows.append(row)

    fields: list[str] = []
    for r in rows:
        for k in r:
            if k not in fields:
                fields.append(k)
    with (OUT / "results_qos.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    md = ["# Завдання 2. Виміряні показники рівнів QoS", "",
          "Числа отримані з журналів `out/pub_*.json`, `out/sub_*.json` і "
          "дисекції `out/mqtt_*.pcap` через tshark, скрипт `analyze_qos.py`. "
          "По 20 повідомлень на кожен рівень QoS у кожному сценарії.", ""]

    md += ["## Ціна надійності в каналі без втрат", "",
           "Рахуються лише кадри циклу публікації (PUBLISH, PUBACK, PUBREC, "
           "PUBREL, PUBCOMP); CONNECT, SUBSCRIBE, PINGREQ і DISCONNECT "
           "у ціну одного повідомлення не входять.", "",
           "| QoS | PUBLISH | PUBACK | PUBREC | PUBREL | PUBCOMP | "
           "кадрів циклу | байтів циклу | кадрів на повідомлення | "
           "байтів на повідомлення | середній час до підтвердження, мс |",
           "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        if r["scenario"] != "loss0":
            continue
        md.append(f"| {r['qos']} | {r['n_publish']} | {r['n_puback']} "
                  f"| {r['n_pubrec']} | {r['n_pubrel']} | {r['n_pubcomp']} | "
                  f"{r['cycle_frames']} | {r['cycle_bytes']} | "
                  f"{r.get('cycle_frames_per_msg', '')} | "
                  f"{r.get('cycle_bytes_per_msg', '')} | {r['ack_ms_avg']} |")

    # Обсяг трафіку парку лічильників при 8640 повідомленнях на добу (1 / 10 с)
    md += ["", "## Обсяг трафіку при 8640 повідомленнях на добу", "",
           "Перенесення виміряної ціни одного повідомлення на режим роботи "
           "лічильника з ПР-1 і ПР-2.", "",
           "| QoS | байтів на повідомлення | на добу, 1 лічильник | "
           "на місяць, 1 лічильник | на місяць, 1000 лічильників |",
           "|---:|---:|---:|---:|---:|"]
    for r in rows:
        if r["scenario"] != "loss0":
            continue
        b = r.get("cycle_bytes_per_msg") or 0
        day = b * MSGS_PER_DAY
        month = day * 30
        md.append(f"| {r['qos']} | {b} | {day / 2**20:.2f} МБ | "
                  f"{month / 2**20:.2f} МБ | {month * 1000 / 2**30:.2f} ГБ |")

    md += ["", "## Поведінка за різних умов каналу", "",
           "Стовпець «PUBLISH із DUP» узятий із захоплення на боці пристрою: "
           "це повторні передачі самого лічильника. Підписнику брокер віддає "
           "копію вже з очищеним прапорцем, тому дублікат там розпізнається "
           "за полем `seq` у payload.", "",
           "| Умови каналу | QoS | надіслано | доставлено підписнику | "
           "унікальних | дублікатів | втрачено | PUBLISH із DUP | "
           "кадрів у мережі | байтів | повторних передач TCP | "
           "перепідключень | сер. підтвердження, мс | макс., мс |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        md.append(f"| {SCEN_LABEL.get(r['scenario'], r['scenario'])} | {r['qos']} "
                  f"| {r['sent']} | {r['received']} | {r['unique']} | "
                  f"{r['duplicates']} | {r['missing']} | {r['publish_dup']} | "
                  f"{r['frames']} | {r['wire_bytes']} | {r['tcp_retrans']} | "
                  f"{r['reconnects']} | {r['ack_ms_avg']} | {r['ack_ms_max']} |")

    md += ["", "## Втрачені номери повідомлень", "",
           "| Умови каналу | QoS | втрачено | номери seq |", "|---|---:|---:|---|"]
    for r in rows:
        if r["missing"]:
            md.append(f"| {SCEN_LABEL.get(r['scenario'], r['scenario'])} | "
                      f"{r['qos']} | {r['missing']} | {r['missing_seq']} |")
    if not any(r["missing"] for r in rows):
        md.append("| усі сценарії | 0,1,2 | 0 | немає |")

    md += ["", "## Склад пакетів MQTT у кожному захопленні", "",
           "| Прогін | типи пакетів MQTT | PUBLISH з DUP |", "|---|---|---:|"]
    for r in rows:
        md.append(f"| `mqtt_{r['scenario']}_q{r['qos']}.pcap` | "
                  f"{r['mqtt_types']} | {r['publish_dup']} |")

    (OUT / "results_qos.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    for r in runs:
        tag = f"{r['scenario']}_q{r['qos']}"
        if r["scenario"] in ("loss0", "ackloss"):
            (OUT / f"mqtt_flow_{tag}.txt").write_text(flow_text(tag) + "\n",
                                                      encoding="utf-8")

    print(f"Прогонів розібрано: {len(rows)}")
    print(f"  {OUT / 'results_qos.md'}")
    print(f"  {OUT / 'results_qos.csv'}")


if __name__ == "__main__":
    main()
