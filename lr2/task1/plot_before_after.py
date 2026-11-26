#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-2, Завдання 1. Побудова діаграм «до/після» для каналів напруги та струму.

Скрипт має два режими:

  1) --csv serial_log.csv   — читає готовий CSV, скопійований із Serial Monitor
                              Wokwi (формат рядка такий самий, як друкує sketch.ino):
                              n,v_raw,v_cal,v_ma,v_med,i_raw,i_cal,i_med,power,status

  2) --simulate             — повторює на Python ТУ САМУ модель похибки датчика
                              (offset + gain + шум + дрейф + викиди) і ТУ САМУ
                              логіку фільтрів (ковзне середнє та медіана на
                              кільцевому буфері з 10 зразків), що й прошивка.
                              Потрібен для відтворюваності графіків без
                              фізичного ESP32.

Результат:
  fig1_before_after_voltage.png — напруга: сире / калібр. / медіанний фільтр
  fig2_before_after_current.png — струм:   сире / калібр. / медіанний фільтр
  serial_log.csv                — вивід симуляції у форматі Serial (режим --simulate)
  metrics.md / metrics.csv      — таблиця метрик якості обробки

Запуск:
  python plot_before_after.py --simulate --n 300
  python plot_before_after.py --csv serial_log.csv

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import argparse
import csv
import math
import random
import sys
from pathlib import Path

# Консоль Windows типово використовує cp1251 — переводимо вивід у UTF-8,
# щоб українські підписи й символи «×», «≤» друкувалися без помилок.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import matplotlib
matplotlib.use("Agg")                 # збереження у файл без графічного вікна
import matplotlib.pyplot as plt

# =============================================================================
# 1. Константи — повністю ідентичні до sketch.ino
# =============================================================================
ADC_MAX = 4095.0          # 12-бітний ADC ESP32
V_SCALE = 240.0           # повна шкала каналу напруги, В
I_SCALE = 100.0           # повна шкала каналу струму, А

V_OFFSET = 4.5            # зміщення нуля каналу напруги, В
V_GAIN = 1.03             # масштабна помилка каналу напруги
I_OFFSET = 1.2            # зміщення нуля каналу струму, А
I_GAIN = 1.00             # масштабна помилка каналу струму

NOISE_AMP_V = 1.5         # шум каналу напруги, ±В
NOISE_AMP_I = 0.6         # шум каналу струму, ±А
DRIFT_AMP_V = 2.0         # амплітуда повільного дрейфу, В
DRIFT_PERIOD_S = 120.0    # період дрейфу, с
SPIKE_EVERY = 20          # кожен 20-й зразок — викид
SPIKE_GAIN = 3.0          # кратність викиду

SAMPLE_PERIOD_MS = 100    # 10 Гц
FILTER_N = 10             # вікно фільтра, зразків

# Пороги алертів (ПР-1)
V_MIN_ALERT, V_MAX_ALERT = 200.0, 250.0
I_MAX_ALERT, P_MAX_ALERT = 80.0, 15000.0

# Положення «ручок» потенціометрів у Wokwi, що відповідають робочій точці
# лічильника: 230 В і 12 А. Через них відтворюємо коди ADC.
TRUE_V_NOMINAL = 230.0
TRUE_I_NOMINAL = 12.0

OUT_DIR = Path(__file__).resolve().parent


# =============================================================================
# 2. Обробка на стороні пристрою (дзеркало функцій прошивки)
# =============================================================================
def calibrate(raw: float, offset: float, gain: float) -> float:
    """Крок калібрування: знімаємо зміщення нуля, потім масштабну помилку."""
    return (raw - offset) / gain


def moving_average(buf: list[float]) -> float:
    """Ковзне середнє останніх N зразків."""
    return sum(buf) / len(buf) if buf else 0.0


def median(buf: list[float]) -> float:
    """Медіана останніх N зразків (сортується копія буфера)."""
    if not buf:
        return 0.0
    s = sorted(buf)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def build_status(v: float, i: float, p: float) -> str:
    """Класифікація стану за порогами ПР-1."""
    if v < V_MIN_ALERT:
        return "V_LOW"
    if v > V_MAX_ALERT:
        return "V_HIGH"
    if i > I_MAX_ALERT:
        return "I_HIGH"
    if p > P_MAX_ALERT:
        return "P_HIGH"
    return "NORM"


# =============================================================================
# 3. Режим --simulate: модель похибки датчика + фільтри
# =============================================================================
def simulate(n_samples: int, seed: int = 22) -> list[dict]:
    """
    Повторює поведінку прошивки: формує «істинне» значення (положення
    потенціометра), вносить похибку датчика, калібрує і фільтрує.
    Повертає список рядків із додатковими колонками v_true/i_true,
    потрібними для обчислення метрик якості.
    """
    rnd = random.Random(seed)
    buf_v: list[float] = []
    buf_i: list[float] = []
    rows: list[dict] = []
    spikes = 0

    for n in range(n_samples):
        t = n * SAMPLE_PERIOD_MS / 1000.0          # час від старту, с

        # --- «Істинна» величина: робоча точка + повільна зміна навантаження.
        # Імітує те, що оператор у Wokwi поволі крутить ручку потенціометра.
        true_v = TRUE_V_NOMINAL + 3.0 * math.sin(2 * math.pi * t / 60.0)
        true_i = TRUE_I_NOMINAL + 4.0 * math.sin(2 * math.pi * t / 45.0)
        # Квантування 12-бітним ADC — так само, як у реальному пристрої
        true_v = round(true_v * ADC_MAX / V_SCALE) * V_SCALE / ADC_MAX
        true_i = round(true_i * ADC_MAX / I_SCALE) * I_SCALE / ADC_MAX

        # --- Модель похибки датчика
        noise_v = rnd.uniform(-1.0, 1.0) * NOISE_AMP_V
        drift_v = DRIFT_AMP_V * math.sin(2 * math.pi * t / DRIFT_PERIOD_S)
        v_raw = true_v * V_GAIN + V_OFFSET + noise_v + drift_v

        noise_i = rnd.uniform(-1.0, 1.0) * NOISE_AMP_I
        i_raw = true_i * I_GAIN + I_OFFSET + noise_i

        is_spike = n > 0 and n % SPIKE_EVERY == 0
        if is_spike:
            v_raw *= SPIKE_GAIN
            i_raw *= SPIKE_GAIN
            spikes += 1

        # --- Калібрування
        v_cal = calibrate(v_raw, V_OFFSET, V_GAIN)
        i_cal = calibrate(i_raw, I_OFFSET, I_GAIN)

        # --- Фільтрація на кільцевому буфері
        buf_v.append(v_cal)
        buf_i.append(i_cal)
        if len(buf_v) > FILTER_N:
            buf_v.pop(0)
            buf_i.pop(0)
        v_ma = moving_average(buf_v)
        v_med = median(buf_v)
        i_ma = moving_average(buf_i)
        i_med = median(buf_i)

        power = v_med * i_med                     # публікуємо медіану

        rows.append({
            "n": n,
            "v_raw": v_raw, "v_cal": v_cal, "v_ma": v_ma, "v_med": v_med,
            "i_raw": i_raw, "i_cal": i_cal, "i_ma": i_ma, "i_med": i_med,
            "power": power,
            "status": build_status(v_med, i_med, power),
            "v_true": true_v, "i_true": true_i,
            "spike": int(is_spike),
        })

    print(f"[sim] згенеровано {n_samples} зразків "
          f"({n_samples * SAMPLE_PERIOD_MS / 1000.0:.1f} с при 10 Гц), "
          f"внесено викидів: {spikes}")
    return rows


# =============================================================================
# 4. Читання реального Serial-логу
# =============================================================================
def load_csv(path: Path) -> list[dict]:
    """Читає CSV у форматі, який друкує sketch.ino (без колонок *_true)."""
    rows: list[dict] = []
    with path.open(newline="", encoding="utf-8") as f:
        for rec in csv.DictReader(f):
            if rec.get("n") in (None, "", "n"):
                continue
            try:
                row = {k: float(rec[k]) for k in
                       ("n", "v_raw", "v_cal", "v_ma", "v_med",
                        "i_raw", "i_cal", "i_med", "power")}
            except (KeyError, TypeError, ValueError):
                continue        # пропускаємо рядки читабельної таблиці та [MQTT]
            row["n"] = int(row["n"])
            row["i_ma"] = float("nan")
            row["status"] = rec.get("status", "")
            row["spike"] = 0
            rows.append(row)
    print(f"[csv] прочитано {len(rows)} зразків з {path.name}")
    return rows


# =============================================================================
# 5. Збереження CSV у форматі Serial-виводу прошивки
# =============================================================================
SERIAL_COLS = ["n", "v_raw", "v_cal", "v_ma", "v_med",
               "i_raw", "i_cal", "i_med", "power", "status"]


def save_serial_csv(rows: list[dict], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(SERIAL_COLS)
        for r in rows:
            w.writerow([
                r["n"],
                f"{r['v_raw']:.3f}", f"{r['v_cal']:.3f}",
                f"{r['v_ma']:.3f}", f"{r['v_med']:.3f}",
                f"{r['i_raw']:.3f}", f"{r['i_cal']:.3f}", f"{r['i_med']:.3f}",
                f"{r['power']:.1f}", r["status"],
            ])
    print(f"[out] {path.name}: {len(rows)} рядків")


# =============================================================================
# 6. Метрики якості обробки
# =============================================================================
def rmse(pairs) -> float:
    """Середньоквадратичне відхилення (RMSE)."""
    vals = [(a - b) ** 2 for a, b in pairs]
    return math.sqrt(sum(vals) / len(vals)) if vals else float("nan")


def mean_err(pairs) -> float:
    """Середнє (систематичне) відхилення."""
    vals = [a - b for a, b in pairs]
    return sum(vals) / len(vals) if vals else float("nan")


def compute_metrics(rows: list[dict]) -> list[dict]:
    """
    Рахує метрики щодо еталона. У режимі --simulate еталон відомий точно
    (колонка v_true). Для реального Serial-логу еталон невідомий, тому за
    опорне значення беремо медіану всього масиву каліброваних відліків —
    про це обов'язково зазначається у звіті.
    """
    has_truth = "v_true" in rows[0]
    warm = [r for r in rows if r["n"] >= FILTER_N]      # після заповнення вікна

    if has_truth:
        ref_v = {r["n"]: r["v_true"] for r in rows}
        ref_i = {r["n"]: r["i_true"] for r in rows}
        ref_note = "еталон — відоме істинне значення моделі"
    else:
        mv = median([r["v_cal"] for r in rows])
        mi = median([r["i_cal"] for r in rows])
        ref_v = {r["n"]: mv for r in rows}
        ref_i = {r["n"]: mi for r in rows}
        ref_note = "еталон — медіана всього масиву каліброваних відліків"

    # Систематичне зміщення оцінюємо на зразках БЕЗ штучних викидів: викид ×3
    # є грубим промахом, а не складовою зміщення датчика, і при усередненні
    # повністю маскує ефект калібрування.
    clean = [r for r in rows if not r.get("spike")]

    m = []
    # --- Канал напруги
    m.append({"Метрика": "Середнє відхилення, сире (raw) проти еталона, В (без викидів)",
              "Значення": f"{mean_err([(r['v_raw'], ref_v[r['n']]) for r in clean]):+.3f}"})
    m.append({"Метрика": "Середнє відхилення після калібрування, В (без викидів)",
              "Значення": f"{mean_err([(r['v_cal'], ref_v[r['n']]) for r in clean]):+.3f}"})
    m.append({"Метрика": "RMSE до фільтрації (v_cal), В",
              "Значення": f"{rmse([(r['v_cal'], ref_v[r['n']]) for r in warm]):.3f}"})
    m.append({"Метрика": "RMSE після ковзного середнього (v_ma), В",
              "Значення": f"{rmse([(r['v_ma'], ref_v[r['n']]) for r in warm]):.3f}"})
    m.append({"Метрика": "RMSE після медіанного фільтра (v_med), В",
              "Значення": f"{rmse([(r['v_med'], ref_v[r['n']]) for r in warm]):.3f}"})
    # --- Канал струму
    m.append({"Метрика": "Середнє відхилення, сире (raw) проти еталона, А (без викидів)",
              "Значення": f"{mean_err([(r['i_raw'], ref_i[r['n']]) for r in clean]):+.3f}"})
    m.append({"Метрика": "Середнє відхилення після калібрування, А (без викидів)",
              "Значення": f"{mean_err([(r['i_cal'], ref_i[r['n']]) for r in clean]):+.3f}"})
    m.append({"Метрика": "RMSE до фільтрації (i_cal), А",
              "Значення": f"{rmse([(r['i_cal'], ref_i[r['n']]) for r in warm]):.3f}"})
    m.append({"Метрика": "RMSE після медіанного фільтра (i_med), А",
              "Значення": f"{rmse([(r['i_med'], ref_i[r['n']]) for r in warm]):.3f}"})

    # --- Робота з викидами
    spikes = [r for r in rows if r.get("spike")] or \
             [r for r in rows if r["v_cal"] > 1.8 * ref_v[r["n"]]]
    spikes_warm = [r for r in spikes if r["n"] >= FILTER_N]
    TOL = 5.0        # допуск «викид зрізано», В
    cut_med = sum(1 for r in spikes_warm if abs(r["v_med"] - ref_v[r["n"]]) <= TOL)
    cut_ma = sum(1 for r in spikes_warm if abs(r["v_ma"] - ref_v[r["n"]]) <= TOL)

    m.append({"Метрика": "Внесено викидів (×3) усього",
              "Значення": f"{len(spikes)}"})
    m.append({"Метрика": f"Зрізано медіанним фільтром (похибка ≤ {TOL:.0f} В)",
              "Значення": f"{cut_med} з {len(spikes_warm)}"})
    m.append({"Метрика": f"Зрізано ковзним середнім (похибка ≤ {TOL:.0f} В)",
              "Значення": f"{cut_ma} з {len(spikes_warm)}"})
    m.append({"Метрика": "Макс. похибка у момент викиду: ковзне середнє, В",
              "Значення": f"{max((abs(r['v_ma'] - ref_v[r['n']]) for r in spikes_warm), default=float('nan')):.2f}"})
    m.append({"Метрика": "Макс. похибка у момент викиду: медіана, В",
              "Значення": f"{max((abs(r['v_med'] - ref_v[r['n']]) for r in spikes_warm), default=float('nan')):.2f}"})
    m.append({"Метрика": "Примітка про еталон", "Значення": ref_note})
    return m


def save_metrics(metrics: list[dict], rows: list[dict]) -> None:
    with (OUT_DIR / "metrics.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["Метрика", "Значення"])
        w.writeheader()
        w.writerows(metrics)
    lines = ["# Метрики якості обробки на рівні приладів", "",
             f"Вибірка: {len(rows)} зразків, частота 10 Гц, вікно фільтра "
             f"{FILTER_N} зразків.", "",
             "| Метрика | Значення |", "|---|---|"]
    lines += [f"| {m['Метрика']} | {m['Значення']} |" for m in metrics]
    lines.append("")
    lines.append("Отримано скриптом `plot_before_after.py` "
                 "(`python plot_before_after.py --simulate`).")
    (OUT_DIR / "metrics.md").write_text("\n".join(lines), encoding="utf-8")
    print("[out] metrics.md, metrics.csv")
    for m in metrics:
        print(f"    {m['Метрика']:<58} {m['Значення']}")


# =============================================================================
# 7. Діаграми «до/після»
# =============================================================================
def plot_voltage(rows: list[dict]) -> None:
    t = [r["n"] * SAMPLE_PERIOD_MS / 1000.0 for r in rows]
    fig, ax = plt.subplots(3, 1, figsize=(11, 10.5), sharex=True)

    ax[0].plot(t, [r["v_raw"] for r in rows], linewidth=0.9,
               label="сире значення датчика (raw)")
    if "v_true" in rows[0]:
        ax[0].plot(t, [r["v_true"] for r in rows], linewidth=1.8,
                   linestyle="--", label="еталон (істинна напруга)")
    ax[0].set_title("Канал напруги: до обробки — зміщення, масштабна помилка,\n"
                    "шум, дрейф і викиди ×3")
    ax[0].set_ylabel("Напруга, В")
    ax[0].legend(loc="upper right", fontsize=8)
    ax[0].grid(True, alpha=0.3)

    ax[1].plot(t, [r["v_cal"] for r in rows], linewidth=0.8,
               label="після калібрування (v_cal)")
    ax[1].plot(t, [r["v_ma"] for r in rows], linewidth=1.4,
               label="ковзне середнє, N=10 (v_ma)")
    ax[1].plot(t, [r["v_med"] for r in rows], linewidth=1.8,
               label="медіанний фільтр, N=10 (v_med)")
    if "v_true" in rows[0]:
        ax[1].plot(t, [r["v_true"] for r in rows], linewidth=1.2,
                   linestyle="--", label="еталон")
    ax[1].axhline(V_MIN_ALERT, linestyle=":", linewidth=1)
    ax[1].axhline(V_MAX_ALERT, linestyle=":", linewidth=1)
    ax[1].set_title("Канал напруги: після калібрування та фільтрації "
                    "(пунктир — пороги алертів 200/250 В)")
    ax[1].set_ylabel("Напруга, В")
    ax[1].legend(loc="upper right", fontsize=8)
    ax[1].grid(True, alpha=0.3)

    # --- Третя панель: той самий графік у збільшеному масштабі по осі Y.
    # Викиди ×3 «придавлюють» решту, тому зміщення, масштабну помилку та
    # шум видно лише у вузькому вікні навколо робочої точки.
    ax[2].plot(t, [r["v_raw"] for r in rows], linewidth=0.8,
               label="сире значення (raw)")
    ax[2].plot(t, [r["v_cal"] for r in rows], linewidth=0.8,
               label="після калібрування (v_cal)")
    ax[2].plot(t, [r["v_ma"] for r in rows], linewidth=1.4,
               label="ковзне середнє (v_ma)")
    ax[2].plot(t, [r["v_med"] for r in rows], linewidth=1.8,
               label="медіанний фільтр (v_med)")
    if "v_true" in rows[0]:
        ax[2].plot(t, [r["v_true"] for r in rows], linewidth=1.2,
                   linestyle="--", label="еталон")
        base = [r["v_true"] for r in rows]
    else:
        base = [r["v_med"] for r in rows]
    lo, hi = min(base), max(base)
    ax[2].set_ylim(lo - 12, hi + 18)
    ax[2].set_title("Те саме у збільшеному масштабі: видно зміщення +4.5 В, "
                    "масштабну помилку 3 %, шум ±1.5 В і дрейф")
    ax[2].set_xlabel("Час, с (частота вибірки 10 Гц)")
    ax[2].set_ylabel("Напруга, В")
    ax[2].legend(loc="upper right", fontsize=8, ncol=2)
    ax[2].grid(True, alpha=0.3)

    fig.suptitle("Рис. 1. Перетворення даних на стороні пристрою: канал напруги "
                 "(meter001, GPIO34)", fontsize=11)
    fig.tight_layout()
    out = OUT_DIR / "fig1_before_after_voltage.png"
    fig.savefig(out, dpi=140)
    plt.close(fig)
    print(f"[out] {out.name}")


def plot_current(rows: list[dict]) -> None:
    t = [r["n"] * SAMPLE_PERIOD_MS / 1000.0 for r in rows]
    fig, ax = plt.subplots(2, 1, figsize=(11, 7.5), sharex=True)

    ax[0].plot(t, [r["i_raw"] for r in rows], linewidth=0.9,
               label="сире значення датчика (raw)")
    if "i_true" in rows[0]:
        ax[0].plot(t, [r["i_true"] for r in rows], linewidth=1.8,
                   linestyle="--", label="еталон (істинний струм)")
    ax[0].set_title("Канал струму: до обробки — зміщення +1.2 А, шум і викиди ×3")
    ax[0].set_ylabel("Струм, А")
    ax[0].legend(loc="upper right", fontsize=8)
    ax[0].grid(True, alpha=0.3)

    ax[1].plot(t, [r["i_cal"] for r in rows], linewidth=0.8,
               label="після калібрування (i_cal)")
    ax[1].plot(t, [r["i_med"] for r in rows], linewidth=1.8,
               label="медіанний фільтр, N=10 (i_med)")
    if "i_true" in rows[0]:
        ax[1].plot(t, [r["i_true"] for r in rows], linewidth=1.2,
                   linestyle="--", label="еталон")
    ax[1].set_title("Канал струму: після калібрування та медіанної фільтрації")
    ax[1].set_xlabel("Час, с (частота вибірки 10 Гц)")
    ax[1].set_ylabel("Струм, А")
    ax[1].legend(loc="upper right", fontsize=8)
    ax[1].grid(True, alpha=0.3)

    fig.suptitle("Рис. 2. Перетворення даних на стороні пристрою: канал струму "
                 "(meter001, GPIO35)", fontsize=11)
    fig.tight_layout()
    out = OUT_DIR / "fig2_before_after_current.png"
    fig.savefig(out, dpi=140)
    plt.close(fig)
    print(f"[out] {out.name}")


# =============================================================================
# 8. Точка входу
# =============================================================================
def main() -> None:
    ap = argparse.ArgumentParser(
        description="Діаграми «до/після» для Завдання 1 ПР-2")
    ap.add_argument("--csv", type=Path,
                    help="шлях до CSV, скопійованого з Serial Monitor Wokwi")
    ap.add_argument("--simulate", action="store_true",
                    help="відтворити модель похибки та фільтри на Python")
    ap.add_argument("--n", type=int, default=300,
                    help="кількість зразків у режимі --simulate (типово 300 = 30 с)")
    ap.add_argument("--seed", type=int, default=22,
                    help="початкове значення ГПВЧ (для відтворюваності)")
    args = ap.parse_args()

    if args.csv:
        rows = load_csv(args.csv)
    else:
        if not args.simulate:
            print("Режим не вказано — виконується --simulate "
                  "(реального Serial-логу не передано).")
        rows = simulate(args.n, args.seed)
        save_serial_csv(rows, OUT_DIR / "serial_log.csv")

    if not rows:
        raise SystemExit("Немає даних для побудови графіків.")

    plot_voltage(rows)
    plot_current(rows)
    save_metrics(compute_metrics(rows), rows)


if __name__ == "__main__":
    main()
