#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 1. Побудова корисних навантажень для прогонів HTTP і CoAP.

Розміри (наступність із ПР-2):
  131 Б  — одне вимірювання лічильника, файл lr2/task2/samples/sample.json;
  1319 Б — пакет із 10 вимірювань, файл lr2/task2/samples/sample_batch.json;
  4096 Б — великий пакет (показує сегментацію TCP і Block1 у CoAP);
  8192 Б — розмір варіанта 8 (припущення, пояснене у звіті).

Перші два файли копіюються з ПР-2 без зміни байтів, решта будується
добиванням поля "pad" до точного розміру.

Запуск: ../.venv/Scripts/python.exe make_payloads.py
Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
LR2_SAMPLES = HERE.parent.parent / "lr2" / "task2" / "samples"
OUT = HERE / "payloads"
OUT.mkdir(exist_ok=True)

DEVICE_ID = "meter001"
TS0 = 1764100000000

# Один відлік тієї самої форми, що в ПР-1 і ПР-2.
def sample(i: int) -> dict:
    return {
        "device_id": DEVICE_ID,
        "ts": TS0 + i * 10_000,
        "voltage": round(230.14 + (i % 7) * 0.37, 2),
        "current": round(12.37 + (i % 5) * 0.11, 2),
        "power": round(2846.8 + (i % 11) * 3.4, 1),
        "energy": round(1542.219 + i * 0.008, 3),
        "alerts": 0,
        "rssi": -62 - (i % 4),
    }


def compact(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def build_exact(target: int) -> bytes:
    """Пакет вимірювань, добитий полем pad рівно до target байтів."""
    n = 1
    while len(compact({"device_id": DEVICE_ID, "ts": TS0,
                       "batch": [sample(i) for i in range(n + 1)],
                       "pad": ""})) <= target:
        n += 1
    obj = {"device_id": DEVICE_ID, "ts": TS0,
           "batch": [sample(i) for i in range(n)], "pad": ""}
    deficit = target - len(compact(obj))
    if deficit < 0:
        raise ValueError(f"цільовий розмір {target} Б недосяжний")
    obj["pad"] = "x" * deficit
    data = compact(obj)
    assert len(data) == target, (len(data), target)
    return data


def main() -> None:
    rows = []
    # 131 Б і 1319 Б — байт-у-байт із ПР-2
    for src, dst in (("sample.json", "payload_131.json"),
                     ("sample_batch.json", "payload_1319.json")):
        s = LR2_SAMPLES / src
        if not s.exists():
            print(f"НЕМА {s}", file=sys.stderr)
            continue
        shutil.copyfile(s, OUT / dst)
        rows.append((dst, (OUT / dst).stat().st_size, f"копія lr2/task2/samples/{src}"))

    for target in (4096, 8192):
        dst = OUT / f"payload_{target}.json"
        dst.write_bytes(build_exact(target))
        rows.append((dst.name, dst.stat().st_size, "побудовано build_exact()"))

    print("Корисні навантаження для Завдання 1:")
    for name, size, note in rows:
        print(f"  {name:24s} {size:6d} Б   {note}")


if __name__ == "__main__":
    main()
