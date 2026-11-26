#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-2, теоретичний розділ. Оцінка робочого циклу (duty cycle) та споживання
вузла обліку на ESP32, якби він живився від батареї 2000 мА·год.

Порівнюються два періоди передачі телеметрії: 10 с (прийнятий у роботі)
і 60 с, а також режим із пакетуванням (batch) із Завдання 2.

Запуск:
  python duty_cycle.py

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# =============================================================================
# Вихідні дані (типові паспортні значення ESP32-WROOM-32 + ZMPT101B/ACS712)
# =============================================================================
I_SLEEP_MA = 0.150    # deep sleep ESP32 + дільник датчиків, мА
I_MEASURE_MA = 55.0   # активний CPU + ADC, радіо вимкнене, мА
I_TX_MA = 160.0       # Wi-Fi TX/RX під час з'єднання і публікації MQTT, мА

T_MEASURE_S = 1.0     # вікно фільтра 10 зразків при 10 Гц = 1 с
T_TX_S = 2.2          # асоціація Wi-Fi + TLS-рукостискання + PUBLISH, с

BATTERY_MAH = 2000.0  # ємність батареї, мА·год
DERATE = 0.85         # коефіцієнт використання ємності (саморозряд, холод, КПД)

# (назва, період передачі, скільки вимірювань припадає на один сеанс зв'язку)
SCENARIOS = [
    ("передача кожні 10 с", 10.0, 1),
    ("передача кожні 60 с", 60.0, 1),
    ("пакет із 10 відліків раз на 100 с", 100.0, 10),
]


def evaluate(period_s: float, measures: int = 1) -> dict:
    """
    Розрахунок середнього струму та строку служби.
    За один період передачі вузол прокидається `measures` разів на
    вимірювання (по T_MEASURE_S кожне) і один раз виходить в ефір (T_TX_S).
    """
    t_active = measures * T_MEASURE_S + T_TX_S
    t_sleep = max(period_s - t_active, 0.0)
    duty = t_active / period_s

    # Заряд за один цикл, мА·с
    q_cycle = (I_MEASURE_MA * T_MEASURE_S * measures
               + I_TX_MA * T_TX_S
               + I_SLEEP_MA * t_sleep)
    i_avg_ma = q_cycle / period_s                 # середній струм, мА

    cycles_per_day = 86400.0 / period_s
    mah_per_day = i_avg_ma * 24.0                 # мА·год на добу
    life_days = BATTERY_MAH * DERATE / mah_per_day

    return {
        "період, с": period_s,
        "сеансів/добу": f"{cycles_per_day:.0f}",
        "вимірювань/сеанс": f"{measures}",
        "активний час, с/цикл": f"{t_active:.1f}",
        "робочий цикл, %": f"{100 * duty:.2f}",
        "сер. струм, мА": f"{i_avg_ma:.2f}",
        "мА·год/добу": f"{mah_per_day:.1f}",
        "строк служби, діб": f"{life_days:.1f}",
        "строк служби, міс": f"{life_days / 30.44:.1f}",
    }


def main() -> None:
    print("=" * 78)
    print(" Оцінка робочого циклу та споживання батарейного вузла обліку")
    print(f" ESP32: сон {I_SLEEP_MA} мА, вимірювання {I_MEASURE_MA} мА "
          f"({T_MEASURE_S} с), передача {I_TX_MA} мА ({T_TX_S} с)")
    print(f" Батарея {BATTERY_MAH:.0f} мА·год, коефіцієнт використання {DERATE}")
    print("=" * 78)

    rows = []
    for name, period, measures in SCENARIOS:
        r = {"Сценарій": name, **evaluate(period, measures)}
        rows.append(r)

    cols = list(rows[0].keys())
    w = {c: max(len(c), *(len(str(r[c])) for r in rows)) for c in cols}
    print(" | ".join(c.ljust(w[c]) for c in cols))
    print("-+-".join("-" * w[c] for c in cols))
    for r in rows:
        print(" | ".join(str(r[c]).ljust(w[c]) for c in cols))

    base = float(rows[0]["мА·год/добу"])
    print()
    for r in rows[1:]:
        v = float(r["мА·год/добу"])
        print(f"  «{r['Сценарій']}» споживає на "
              f"{100 * (1 - v / base):.1f} % менше, ніж базовий режим 10 с "
              f"({v:.1f} проти {base:.1f} мА·год/добу)")

    print("\nВисновок: при періоді 10 с вузол активний "
          f"{float(rows[0]['робочий цикл, %']):.1f} % часу, і батареї "
          f"{BATTERY_MAH:.0f} мА·год вистачає лише на "
          f"{float(rows[0]['строк служби, діб']):.1f} доби — "
          "тому вузол обліку живиться від мережі, а не від батареї.")


if __name__ == "__main__":
    main()
