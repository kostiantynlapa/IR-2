#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-2, Завдання 3. Генерація та завантаження 24-годинної історії показників
трьох електролічильників у InfluxDB 2.7.

Модель даних:
  measurement : meter
  теги        : device_id (meter001..meter003), location, phase
  поля        : voltage (В), current (А), power (Вт), energy (кВт·год),
                alerts (бітова маска, int)
  крок        : 10 с  →  8640 точок на добу на пристрій, 25 920 усього

Дані реалістичні: добовий профіль навантаження з ранковим і вечірнім піком,
нічний мінімум, просадки напруги під навантаженням і кілька аварійних
інтервалів (перенапруга / перевантаження).

Запуск:
  python load_data.py                    # 24 год, 3 лічильники, крок 10 с
  python load_data.py --hours 2          # коротший прогін для перевірки
  python load_data.py --dry-run          # без запису, лише генерація

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import argparse
import math
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

from influxdb_client import InfluxDBClient, Point, WriteOptions
from influxdb_client.client.write_api import WriteType

HERE = Path(__file__).resolve().parent

# =============================================================================
# 1. Параметри підключення (читаються з .env поряд зі скриптом)
# =============================================================================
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
URL = os.environ.get("INFLUX_URL", ENV.get("INFLUX_URL", "http://localhost:8086"))
TOKEN = os.environ.get("INFLUX_TOKEN", ENV.get("INFLUX_TOKEN", ""))
ORG = os.environ.get("INFLUX_ORG", ENV.get("INFLUX_ORG", "kpi"))
BUCKET = os.environ.get("INFLUX_BUCKET", ENV.get("INFLUX_BUCKET", "energy"))

# =============================================================================
# 2. Парк лічильників (наступність із ПР-1: meter001 — той самий пристрій)
# =============================================================================
METERS = [
    {"device_id": "meter001", "location": "bldg-18-floor-1", "phase": "L1",
     "base_kw": 2.6, "seed": 1},
    {"device_id": "meter002", "location": "bldg-18-floor-2", "phase": "L2",
     "base_kw": 4.1, "seed": 2},
    {"device_id": "meter003", "location": "bldg-18-workshop", "phase": "L3",
     "base_kw": 7.3, "seed": 3},
]

STEP_S = 10            # крок дискретизації, с (як у прошивці)
NOMINAL_V = 230.0      # номінальна напруга, В

# Пороги алертів (ПР-1)
V_MIN_ALERT, V_MAX_ALERT = 200.0, 250.0
I_MAX_ALERT, P_MAX_ALERT = 80.0, 15000.0
ALERT_V_LOW, ALERT_V_HIGH, ALERT_I_HIGH, ALERT_P_HIGH = 0x01, 0x02, 0x04, 0x08

# Аварійні інтервали (година доби, тривалість у хвилинах, тип)
FAULTS = [
    (3.0, 12, "sag"),       # нічна глибока просадка напруги
    (9.5, 8, "surge"),      # ранкова перенапруга після скидання навантаження
    (19.2, 15, "overload"),  # вечірнє перевантаження по струму
]


# =============================================================================
# 3. Добовий профіль навантаження
# =============================================================================
def load_factor(hour: float) -> float:
    """
    Коефіцієнт навантаження (частка від базової потужності) залежно від
    години доби: нічний мінімум, ранковий пік ~8:00, вечірній пік ~20:00.
    Сума двох гаусівських піків на нічному тлі.
    """
    night = 0.35
    morning = 0.75 * math.exp(-((hour - 8.0) ** 2) / (2 * 1.4 ** 2))
    evening = 1.00 * math.exp(-((hour - 20.0) ** 2) / (2 * 2.0 ** 2))
    day = 0.30 * math.exp(-((hour - 14.0) ** 2) / (2 * 3.0 ** 2))
    return night + morning + evening + day


def fault_at(hour: float) -> str | None:
    """Чи потрапляє момент часу в аварійний інтервал."""
    for start, minutes, kind in FAULTS:
        if start <= hour < start + minutes / 60.0:
            return kind
    return None


# =============================================================================
# 4. Генерація точок
# =============================================================================
def generate(meter: dict, start: datetime, hours: float) -> list[Point]:
    """Генерує часовий ряд одного лічильника з кроком STEP_S."""
    rnd = random.Random(meter["seed"])
    n_points = int(hours * 3600 / STEP_S)
    points: list[Point] = []
    energy = 1500.0 + meter["seed"] * 120.0      # початковий показ лічильника

    for k in range(n_points):
        ts = start + timedelta(seconds=k * STEP_S)
        hour = ts.hour + ts.minute / 60.0 + ts.second / 3600.0

        # --- потужність за добовим профілем + випадкові коливання
        p_kw = meter["base_kw"] * load_factor(hour)
        p_kw *= 1.0 + rnd.gauss(0, 0.035)             # шум навантаження
        if rnd.random() < 0.004:                       # рідкі короткі пуски
            p_kw *= rnd.uniform(1.3, 1.8)

        # --- напруга: просідає під навантаженням (опір лінії) + шум
        voltage = NOMINAL_V - 6.0 * (p_kw / max(meter["base_kw"], 0.1)) \
            + rnd.gauss(0, 0.8)

        # --- аварійні інтервали
        kind = fault_at(hour)
        if kind == "sag":
            voltage -= 42.0
        elif kind == "surge":
            voltage += 32.0
        elif kind == "overload":
            p_kw *= 2.7

        power = max(p_kw * 1000.0, 0.0)                # Вт
        current = power / max(voltage, 1.0)            # А (cos φ = 1)
        energy += power * STEP_S / 3600.0 / 1000.0     # кВт·год

        alerts = 0
        if voltage < V_MIN_ALERT:
            alerts |= ALERT_V_LOW
        if voltage > V_MAX_ALERT:
            alerts |= ALERT_V_HIGH
        if current > I_MAX_ALERT:
            alerts |= ALERT_I_HIGH
        if power > P_MAX_ALERT:
            alerts |= ALERT_P_HIGH

        points.append(
            Point("meter")
            .tag("device_id", meter["device_id"])
            .tag("location", meter["location"])
            .tag("phase", meter["phase"])
            .field("voltage", round(voltage, 2))
            .field("current", round(current, 2))
            .field("power", round(power, 1))
            .field("energy", round(energy, 3))
            .field("alerts", int(alerts))
            .time(ts)
        )
    return points


# =============================================================================
# 5. Точка входу
# =============================================================================
def main() -> None:
    ap = argparse.ArgumentParser(description="Завантаження історії у InfluxDB")
    ap.add_argument("--hours", type=float, default=24.0,
                    help="глибина історії, годин (типово 24)")
    ap.add_argument("--batch-size", type=int, default=5000,
                    help="розмір батча запису (типово 5000)")
    ap.add_argument("--dry-run", action="store_true",
                    help="лише згенерувати дані, без запису в InfluxDB")
    args = ap.parse_args()

    start = (datetime.now(timezone.utc) - timedelta(hours=args.hours)) \
        .replace(microsecond=0)

    print("=" * 72)
    print(" ПР-2, Завдання 3. Завантаження даних електролічильників у InfluxDB")
    print(f" URL: {URL}   org: {ORG}   bucket: {BUCKET}")
    print(f" Токен: {TOKEN[:10]}…{'*' * 12} (замасковано)")
    print(f" Вікно: {start:%Y-%m-%d %H:%M:%S} UTC + {args.hours} год, крок {STEP_S} с")
    print("=" * 72)

    # --- Генерація
    t0 = time.perf_counter()
    all_points: list[tuple[str, list[Point]]] = []
    total = 0
    for m in METERS:
        pts = generate(m, start, args.hours)
        all_points.append((m["device_id"], pts))
        total += len(pts)
        print(f"  {m['device_id']} ({m['location']}, {m['phase']}): "
              f"{len(pts)} точок")
    t_gen = time.perf_counter() - t0
    print(f"\nЗгенеровано {total} точок за {t_gen:.2f} с "
          f"({total / t_gen:,.0f} точок/с)".replace(",", " "))

    if args.dry_run:
        print("\n--dry-run: запис у InfluxDB пропущено.")
        return

    if not TOKEN:
        raise SystemExit("INFLUX_TOKEN не задано — створіть .env з .env.example")

    # --- Запис батчами
    print(f"\nЗапис у bucket «{BUCKET}» батчами по {args.batch_size} точок…")
    t0 = time.perf_counter()
    with InfluxDBClient(url=URL, token=TOKEN, org=ORG, timeout=120_000) as client:
        opts = WriteOptions(write_type=WriteType.batching,
                            batch_size=args.batch_size,
                            flush_interval=2_000,
                            jitter_interval=0,
                            retry_interval=2_000,
                            max_retries=3)
        with client.write_api(write_options=opts) as write_api:
            for device_id, pts in all_points:
                write_api.write(bucket=BUCKET, org=ORG, record=pts)
                print(f"  → {device_id}: передано {len(pts)} точок у чергу запису")
        # контекстний менеджер write_api робить flush при виході
    t_write = time.perf_counter() - t0

    print(f"\nЗаписано {total} точок за {t_write:.2f} с "
          f"({total / t_write:,.0f} точок/с)".replace(",", " "))

    # --- Контрольна перевірка: скільки точок реально лежить у bucket
    with InfluxDBClient(url=URL, token=TOKEN, org=ORG, timeout=120_000) as client:
        flux = f'''
from(bucket: "{BUCKET}")
  |> range(start: -{int(args.hours) + 1}h)
  |> filter(fn: (r) => r._measurement == "meter" and r._field == "voltage")
  |> group(columns: ["device_id"])
  |> count()
'''
        print("\nКонтрольний підрахунок записаних точок (поле voltage):")
        for table in client.query_api().query(flux):
            for rec in table.records:
                print(f"  {rec.values.get('device_id')}: {rec.get_value()} точок")

    print("\nГотово. Дані доступні в InfluxDB UI: " + URL)


if __name__ == "__main__":
    main()
