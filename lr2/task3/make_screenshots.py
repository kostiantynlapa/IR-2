#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-2, Завдання 3. Автоматичне знімання скріншотів InfluxDB UI через Playwright.

Скрипт відкриває веб-інтерфейс InfluxDB (http://localhost:8086), входить під
адміністратором і знімає екрани, перелічені в методичці:

  screens/02_buckets.png        — Buckets: energy (7 діб) і energy_downsampled (90 діб)
  screens/04_q1_graph.png       — Data Explorer: Q1, сирий діапазон (графік)
  screens/04_q1_table.png       — те саме у вигляді таблиці
  screens/05_q2_graph.png       — Data Explorer: Q2, середнє за 5-хвилинними вікнами
  screens/06_q3_graph.png       — Data Explorer: Q3, зменшення дискретизації
  screens/07_tasks.png          — Tasks: створений downsample_meter_1h
  screens/07_task_runs.png      — історія запусків Task

Запуск:
  python -m playwright install chromium     # одноразово
  python make_screenshots.py
  python make_screenshots.py --headed       # показати вікно браузера

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

HERE = Path(__file__).resolve().parent
SCREENS = HERE.parent / "screens"
SCREENS.mkdir(exist_ok=True)

sys.path.insert(0, str(HERE))
from load_data import load_env                      # той самий парсер .env

ENV = load_env(HERE / ".env")
BASE = ENV.get("INFLUX_URL", "http://localhost:8086").rstrip("/")
USER = ENV.get("INFLUX_USERNAME", "admin")
PASSWORD = ENV.get("INFLUX_PASSWORD", "")

VIEWPORT = {"width": 1680, "height": 1000}

# -----------------------------------------------------------------------------
# Flux-запити — ті самі, що у файлах q1..q3.flux (по одному yield на запит,
# бо Data Explorer будує графік лише для однієї результуючої таблиці).
# -----------------------------------------------------------------------------
Q1 = '''from(bucket: "energy")
  |> range(start: -1h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> yield(name: "raw_voltage")'''

Q2 = '''from(bucket: "energy")
  |> range(start: -6h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r._field == "power")
  |> group(columns: ["device_id"])
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false)
  |> yield(name: "mean_5m_all_devices")'''

Q3 = '''from(bucket: "energy")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> aggregateWindow(every: 1h, fn: mean, createEmpty: false)
  |> yield(name: "downsampled_mean_1h")'''


def shot(page, name: str) -> None:
    """Знімає скріншот у каталог lr2/screens."""
    path = SCREENS / name
    page.screenshot(path=str(path))
    print(f"  [screens] {name}")


def sign_in(page) -> str:
    """Вхід в UI; повертає orgID, витягнутий з URL після входу."""
    page.goto(f"{BASE}/signin", wait_until="networkidle")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_url("**/orgs/**", timeout=30_000)
    page.wait_for_load_state("networkidle")
    org_id = page.url.split("/orgs/")[1].split("/")[0]
    print(f"  вхід виконано, orgID = {org_id}")
    return org_id


def run_flux(page, org_id: str, flux: str) -> None:
    """
    Відкриває Data Explorer, перемикається у Script Editor, вставляє запит
    через буфер обміну (щоб Monaco не додавав парні дужки) і натискає Submit.
    """
    page.goto(f"{BASE}/orgs/{org_id}/data-explorer", wait_until="networkidle")
    page.wait_for_timeout(1500)

    # Перемикання з Query Builder у Script Editor (якщо кнопка ще є)
    for sel in ('button:has-text("SCRIPT EDITOR")',
                'button:has-text("Script Editor")'):
        btn = page.locator(sel)
        if btn.count() and btn.first.is_visible():
            btn.first.click()
            page.wait_for_timeout(800)
            break

    editor = page.locator(".monaco-editor").first
    editor.wait_for(state="visible", timeout=20_000)
    editor.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")

    # Вставка через буфер обміну: Monaco автоматично закриває дужки й лапки,
    # тому посимвольне введення зіпсувало б запит.
    page.evaluate("text => navigator.clipboard.writeText(text)", flux)
    page.keyboard.press("Control+V")
    page.wait_for_timeout(600)

    for sel in ('button:has-text("Submit")', '[data-testid="time-machine-submit-button"]'):
        btn = page.locator(sel)
        if btn.count() and btn.first.is_visible():
            btn.first.click()
            break
    page.wait_for_timeout(5000)          # час на виконання запиту й малювання


def switch_view(page, name: str) -> bool:
    """Перемикає тип візуалізації (Graph / Table) у Data Explorer."""
    try:
        dd = page.locator('[data-testid="view-type--dropdown"]')
        if not dd.count():
            dd = page.locator('.view-type-dropdown--button, .dropdown--button').first
        dd.first.click()
        page.wait_for_timeout(500)
        page.locator(f'[data-testid="view-type--{name}"]').first.click()
        page.wait_for_timeout(2500)
        return True
    except Exception as exc:
        print(f"    (не вдалося перемкнути вигляд на {name}: {type(exc).__name__})")
        return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true",
                    help="показати вікно браузера (типово headless)")
    args = ap.parse_args()

    if not PASSWORD:
        raise SystemExit("INFLUX_PASSWORD не знайдено у task3/.env")

    print("=" * 72)
    print(" Знімання скріншотів InfluxDB UI через Playwright")
    print(f" {BASE}, користувач {USER}")
    print("=" * 72)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed)
        ctx = browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=2,                 # чіткіші скріншоти для звіту
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = ctx.new_page()

        org_id = sign_in(page)

        # --- 2) Buckets ------------------------------------------------------
        page.goto(f"{BASE}/orgs/{org_id}/load-data/buckets", wait_until="networkidle")
        page.wait_for_timeout(2500)
        shot(page, "02_buckets.png")

        # --- 4) Q1: сирий діапазон ------------------------------------------
        print("  Q1 — сирий діапазон…")
        run_flux(page, org_id, Q1)
        shot(page, "04_q1_graph.png")
        if switch_view(page, "table"):
            shot(page, "04_q1_table.png")

        # --- 5) Q2: середнє за 5 хв ------------------------------------------
        print("  Q2 — середнє за 5-хвилинними вікнами…")
        run_flux(page, org_id, Q2)
        switch_view(page, "xy")
        shot(page, "05_q2_graph.png")

        # --- 6) Q3: зменшення дискретизації ----------------------------------
        print("  Q3 — зменшення дискретизації…")
        run_flux(page, org_id, Q3)
        switch_view(page, "xy")
        shot(page, "06_q3_graph.png")

        # --- 7) Tasks --------------------------------------------------------
        print("  Tasks…")
        page.goto(f"{BASE}/orgs/{org_id}/tasks", wait_until="networkidle")
        page.wait_for_timeout(2500)
        shot(page, "07_tasks.png")

        try:
            page.locator('a:has-text("downsample_meter_1h")').first.click()
            page.wait_for_timeout(3000)
            shot(page, "07_task_runs.png")
        except PWTimeout:
            print("    (сторінку запусків Task відкрити не вдалося)")

        ctx.close()
        browser.close()

    print(f"\nГотово. Скріншоти у {SCREENS}")


if __name__ == "__main__":
    main()
