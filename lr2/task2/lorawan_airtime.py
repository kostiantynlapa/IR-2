#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-2, Завдання 2 (додаток). Ефірний час (time-on-air) LoRaWAN для payload,
отриманих у serialize_compare.py.

Потрібен, щоб аргумент «для LPWAN-вузлів вибираємо CBOR або Protobuf»
спирався на числа, а не на загальні слова: в LoRaWAN вартість передачі
й споживання енергії прямо пропорційні ефірному часу, а максимальний
розмір кадру жорстко обмежений (51 Б на DR0, 242 Б на DR5 у регіоні EU868).

Формула ефірного часу — стандартна (Semtech AN1200.13 / LoRaWAN RP):
  Tsym = 2^SF / BW
  Tpreamble = (n_preamble + 4.25) * Tsym
  payloadSymbNb = 8 + max(ceil((8*PL - 4*SF + 28 + 16*CRC - 20*IH)
                               / (4*(SF - 2*DE))) * (CR + 4), 0)
  ToA = Tpreamble + payloadSymbNb * Tsym

Запуск:
  python lorawan_airtime.py

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import math
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BW = 125_000          # смуга, Гц (EU868, стандартні канали)
N_PREAMBLE = 8        # символів преамбули
CR = 1                # кодова швидкість 4/5
CRC = 1               # CRC увімкнено (uplink)
IH = 0                # явний заголовок
LORAWAN_OVERHEAD = 13  # MHDR+DevAddr+FCtrl+FCnt+FPort+MIC, байт

# Обмеження розміру прикладного payload у EU868 (RP002)
MAX_APP_PAYLOAD = {12: 51, 11: 51, 10: 51, 9: 115, 8: 222, 7: 222}

# Струм передавача SX1276 на +14 дБм і напруга живлення — для оцінки енергії
I_TX_MA = 44.0
V_SUPPLY = 3.3

# Розміри payload, виміряні скриптом serialize_compare.py
PAYLOADS = [
    ("JSON (компактний)", 131),
    ("CBOR (рядкові ключі)", 112),
    ("CBOR (числові ключі, float32)", 50),
    ("Protobuf (proto3)", 39),
]


def time_on_air(app_bytes: int, sf: int) -> float:
    """Ефірний час кадру LoRaWAN, секунд."""
    pl = app_bytes + LORAWAN_OVERHEAD
    t_sym = (2 ** sf) / BW
    t_preamble = (N_PREAMBLE + 4.25) * t_sym
    de = 1 if (sf >= 11 and BW == 125_000) else 0
    num = 8 * pl - 4 * sf + 28 + 16 * CRC - 20 * IH
    den = 4 * (sf - 2 * de)
    n_sym = 8 + max(math.ceil(num / den) * (CR + 4), 0)
    return t_preamble + n_sym * t_sym


def main() -> None:
    print("=" * 96)
    print(" Ефірний час LoRaWAN (EU868, BW 125 кГц, CR 4/5) для payload "
          "із Завдання 2")
    print(f" Службові поля LoRaWAN: +{LORAWAN_OVERHEAD} Б до прикладного payload")
    print("=" * 96)

    for sf in (12, 9, 7):
        limit = MAX_APP_PAYLOAD[sf]
        print(f"\n--- SF{sf} (DR{ {12: 0, 9: 3, 7: 5}[sf] }), "
              f"ліміт прикладного payload {limit} Б ---")
        rows = []
        for name, size in PAYLOADS:
            fits = size <= limit
            toa = time_on_air(size, sf)
            energy_mj = I_TX_MA / 1000.0 * V_SUPPLY * toa * 1000.0  # мДж
            rows.append({
                "Формат": name,
                "payload, Б": size,
                "кадр, Б": size + LORAWAN_OVERHEAD,
                "вміщається": "так" if fits else "НІ",
                "ефірний час, мс": f"{toa * 1000:.1f}",
                "енергія TX, мДж": f"{energy_mj:.2f}",
            })
        base = float(rows[0]["ефірний час, мс"])
        for r in rows:
            r["% від JSON"] = f"{100 * float(r['ефірний час, мс']) / base:.1f}"

        cols = list(rows[0].keys())
        w = {c: max(len(c), *(len(str(r[c])) for r in rows)) for c in cols}
        print(" | ".join(c.ljust(w[c]) for c in cols))
        print("-+-".join("-" * w[c] for c in cols))
        for r in rows:
            print(" | ".join(str(r[c]).ljust(w[c]) for c in cols))

        # Обмеження робочого циклу 1 % у смузі 868 МГц
        print(f"  Ліміт робочого циклу 1 % у EU868: максимум повідомлень на добу")
        for r in rows:
            toa_s = float(r["ефірний час, мс"]) / 1000.0
            max_per_day = 0.01 * 86400.0 / toa_s
            print(f"    {r['Формат']:<32} {max_per_day:>8.0f} повідомл./добу")


if __name__ == "__main__":
    main()
