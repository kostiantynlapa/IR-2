#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-2, Завдання 3. Візуалізація результатів Flux-запитів.

Скрипт виконує ті самі три запити, що й файли q1..q3.flux, і будує з їхніх
результатів графіки. Потрібен тому, що в середовищі виконання роботи немає
інструмента для знімання скріншотів вікна браузера з InfluxDB UI, —
графіки будуються з тих самих даних, що їх показує Data Explorer.

Результат:
  fig3_q1_raw.png        — сирий діапазон (крок 10 с)
  fig4_q2_aggregate.png  — середнє за 5-хвилинними вікнами, 3 лічильники
  fig5_q3_downsample.png — порівняння способів зменшення дискретизації
  out/q_stats.md         — кількість точок і коефіцієнти стиснення

Запуск:
  python plot_queries.py

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from influxdb_client import InfluxDBClient

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)

sys.path.insert(0, str(HERE))
from load_data import URL, TOKEN, ORG, BUCKET          # ті самі налаштування

BUCKET_DS = "energy_downsampled"


def run(client, flux: str) -> list[tuple[str, list, list]]:
    """Виконує Flux-запит і повертає список (підпис, час[], значення[])."""
    series = []
    for table in client.query_api().query(flux, org=ORG):
        if not table.records:
            continue
        v = table.records[0].values
        label = v.get("device_id") or v.get("result") or v.get("_field") or "series"
        res = v.get("result")
        if res and res != "_result":
            label = f"{label} / {res}"
        series.append((label,
                       [r.get_time() for r in table.records],
                       [r.get_value() for r in table.records]))
    return series


def style_time_axis(ax):
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax.grid(True, alpha=0.3)


def main() -> None:
    stats = ["# Завдання 3. Кількість точок у результатах запитів", ""]

    with InfluxDBClient(url=URL, token=TOKEN, org=ORG, timeout=180_000) as c:

        # ---------------- Q1: сирий діапазон -------------------------------
        q1 = f'''
from(bucket: "{BUCKET}")
  |> range(start: -1h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
'''
        s1 = run(c, q1)
        n1 = sum(len(x[1]) for x in s1)
        print(f"Q1 (сирий діапазон, 1 год, крок 10 с): {n1} точок")
        stats.append(f"- **Q1**, сирий діапазон за 1 год, крок 10 с: **{n1} точок**")

        fig, ax = plt.subplots(figsize=(11, 4.2))
        for label, t, v in s1:
            ax.plot(t, v, linewidth=0.9, label=f"{label}, voltage (10 с)")
        ax.axhline(200, linestyle=":", linewidth=1)
        ax.axhline(250, linestyle=":", linewidth=1)
        ax.set_title(f"Рис. 3. Запит 1 — сирий діапазон напруги meter001 "
                     f"за останню годину ({n1} точок, крок 10 с)")
        ax.set_xlabel("Час, UTC")
        ax.set_ylabel("Напруга, В")
        ax.legend(fontsize=8)
        style_time_axis(ax)
        fig.tight_layout()
        fig.savefig(HERE / "fig3_q1_raw.png", dpi=140)
        plt.close(fig)

        # ---------------- Q2: середнє за 5 хв -------------------------------
        q2a = f'''
from(bucket: "{BUCKET}")
  |> range(start: -6h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false)
'''
        q2raw = f'''
from(bucket: "{BUCKET}")
  |> range(start: -6h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
'''
        q2b = f'''
from(bucket: "{BUCKET}")
  |> range(start: -6h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r._field == "power")
  |> group(columns: ["device_id"])
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false)
'''
        s2a, s2raw, s2b = run(c, q2a), run(c, q2raw), run(c, q2b)
        n2a = sum(len(x[1]) for x in s2a)
        n2raw = sum(len(x[1]) for x in s2raw)
        n2b = sum(len(x[1]) for x in s2b)
        print(f"Q2 (середнє за 5 хв, 6 год): {n2raw} сирих → {n2a} агрегованих "
              f"точок (стиснення {n2raw / max(n2a, 1):.0f}:1); "
              f"усі 3 лічильники: {n2b} точок")
        stats.append(f"- **Q2**, вікно 6 год: сирих **{n2raw}** точок → "
                     f"після `aggregateWindow(every: 5m, fn: mean)` "
                     f"**{n2a}** точок (стиснення **{n2raw / max(n2a, 1):.0f}:1**)")
        stats.append(f"- **Q2 (варіант Б)**, потужність трьох лічильників, "
                     f"5-хв середні: **{n2b}** точок")

        fig, ax = plt.subplots(2, 1, figsize=(11, 7.5))
        for label, t, v in s2raw:
            ax[0].plot(t, v, linewidth=0.6, label=f"сирі дані, 10 с ({n2raw} точок)")
        for label, t, v in s2a:
            ax[0].plot(t, v, linewidth=2.0,
                       label=f"середнє за 5 хв ({n2a} точок)")
        ax[0].set_title("Рис. 4а. Запит 2 — напруга meter001: сирі відліки "
                        "та 5-хвилинні середні")
        ax[0].set_ylabel("Напруга, В")
        ax[0].legend(fontsize=8)
        style_time_axis(ax[0])

        for label, t, v in sorted(s2b):
            ax[1].plot(t, [x / 1000.0 for x in v], linewidth=1.4, label=label)
        ax[1].set_title("Рис. 4б. Запит 2 (варіант Б) — потужність трьох "
                        "лічильників, середнє за 5-хвилинними вікнами")
        ax[1].set_xlabel("Час, UTC")
        ax[1].set_ylabel("Потужність, кВт")
        ax[1].legend(fontsize=8)
        style_time_axis(ax[1])
        fig.tight_layout()
        fig.savefig(HERE / "fig4_q2_aggregate.png", dpi=140)
        plt.close(fig)

        # ---------------- Q3: зменшення дискретизації ------------------------
        q3raw = f'''
from(bucket: "{BUCKET}")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
'''
        q3mean = f'''
from(bucket: "{BUCKET}")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> aggregateWindow(every: 1h, fn: mean, createEmpty: false)
'''
        q3last = q3mean.replace("fn: mean", "fn: last")
        q3sample = f'''
from(bucket: "{BUCKET}")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> sample(n: 360, pos: 0)
'''
        q3ds = f'''
from(bucket: "{BUCKET_DS}")
  |> range(start: -25h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
'''
        s3raw = run(c, q3raw)
        s3mean = run(c, q3mean)
        s3last = run(c, q3last)
        s3samp = run(c, q3sample)
        s3ds = run(c, q3ds)

        n3raw = sum(len(x[1]) for x in s3raw)
        n3mean = sum(len(x[1]) for x in s3mean)
        n3samp = sum(len(x[1]) for x in s3samp)
        n3ds = sum(len(x[1]) for x in s3ds)
        ratio = n3raw / max(n3mean, 1)

        # Оцінка місця: один запис TSM ≈ 16 Б (8 Б час + 8 Б значення) до стиснення
        bytes_raw = n3raw * 16
        bytes_ds = n3mean * 16
        print(f"Q3 (24 год, meter001): сирих {n3raw} → годинних {n3mean} точок, "
              f"стиснення {ratio:.0f}:1; у bucket {BUCKET_DS} лежить {n3ds} точок")
        stats.append(f"- **Q3**, вікно 24 год, meter001: сирих **{n3raw}** точок "
                     f"(крок 10 с) → після `aggregateWindow(every: 1h, fn: mean)` "
                     f"**{n3mean}** точок; коефіцієнт стиснення **{ratio:.0f}:1**")
        stats.append(f"- Записано в bucket `{BUCKET_DS}` через `to()`: "
                     f"**{n3ds}** точок поля `voltage` для meter001")
        stats.append(f"- Оцінка місця (16 Б на запис «час+значення» до стиснення): "
                     f"**{bytes_raw / 1024:.1f} КБ → {bytes_ds / 1024:.2f} КБ** "
                     f"на добу на один часовий ряд, економія "
                     f"**{100 * (1 - bytes_ds / max(bytes_raw, 1)):.2f} %**")

        fig, ax = plt.subplots(2, 1, figsize=(11, 8))
        for label, t, v in s3raw:
            ax[0].plot(t, v, linewidth=0.5,
                       label=f"сирі дані, крок 10 с ({n3raw} точок)")
        for label, t, v in s3mean:
            ax[0].plot(t, v, linewidth=2.2, marker="o", markersize=3.5,
                       label=f"aggregateWindow(1h, mean) ({n3mean} точок)")
        for label, t, v in s3last:
            ax[0].plot(t, v, linewidth=1.4, linestyle="--",
                       label=f"aggregateWindow(1h, last) ({sum(len(x[1]) for x in s3last)} точок)")
        ax[0].set_title(f"Рис. 5а. Запит 3 — зменшення дискретизації напруги "
                        f"meter001 за 24 год, стиснення {ratio:.0f}:1")
        ax[0].set_ylabel("Напруга, В")
        ax[0].legend(fontsize=8)
        style_time_axis(ax[0])

        for label, t, v in s3samp:
            ax[1].plot(t, v, linewidth=1.0, marker=".", markersize=3,
                       label=f"sample(n: 360) — кожна 360-та точка ({n3samp})")
        for label, t, v in s3ds:
            ax[1].plot(t, v, linewidth=2.2, marker="s", markersize=3.5,
                       label=f"bucket {BUCKET_DS} ({n3ds} точок, записано через to())")
        ax[1].set_title("Рис. 5б. Порівняння способів апроксимації: просте "
                        "проріджування sample() проти годинних середніх")
        ax[1].set_xlabel("Час, UTC")
        ax[1].set_ylabel("Напруга, В")
        ax[1].legend(fontsize=8)
        style_time_axis(ax[1])
        fig.tight_layout()
        fig.savefig(HERE / "fig5_q3_downsample.png", dpi=140)
        plt.close(fig)

    stats.append("")
    stats.append("Отримано скриптом `plot_queries.py` (ті самі запити, "
                 "що у файлах `q1_raw_range.flux`, `q2_aggregate_5m.flux`, "
                 "`q3_downsample.flux`).")
    (OUT / "q_stats.md").write_text("\n".join(stats), encoding="utf-8")
    print("\n[out] fig3_q1_raw.png, fig4_q2_aggregate.png, "
          "fig5_q3_downsample.png, out/q_stats.md")


if __name__ == "__main__":
    main()
