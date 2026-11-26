#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 3. Скріншоти RabbitMQ Management UI через Playwright.

Це єдиний веб-інтерфейс у роботі, тому тут знімки справжні, зняті
автоматично (Wireshark і MQTT Explorer це програми з графічним
інтерфейсом, їх агент зняти не може).

Знімає:
  screens/31_exchanges.png        — перелік exchange, видно meter.direct,
                                    meter.topic, meter.fanout;
  screens/32_bindings_topic.png   — прив'язки exchange meter.topic;
  screens/33_bindings_direct.png  — прив'язки exchange meter.direct;
  screens/34_bindings_fanout.png  — прив'язки exchange meter.fanout;
  screens/35_queues.png           — перелік черг із лічильниками повідомлень;
  screens/36_queue_topic_all.png  — черга q.topic.all зі своїми прив'язками;
  screens/37_overview.png         — Overview з версією RabbitMQ.

Перед зніманням має бути виконаний amqp_routing.py, щоб лічильники
в чергах були не нульові.

Запуск:
  ../.venv/Scripts/python.exe -m playwright install chromium   # одноразово
  ../.venv/Scripts/python.exe make_screenshots.py
  ../.venv/Scripts/python.exe make_screenshots.py --headed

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

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
SCREENS = HERE.parent / "screens"
SCREENS.mkdir(exist_ok=True)

sys.path.insert(0, str(HERE))
from amqp_routing import MGMT, USER, PASSWORD          # той самий парсер .env

VIEWPORT = {"width": 1500, "height": 900}


def shot(page, name: str) -> None:
    page.screenshot(path=str(SCREENS / name), full_page=True)
    print(f"  [screens] {name}")


def sign_in(page) -> None:
    page.goto(f"{MGMT}/", wait_until="domcontentloaded")
    page.wait_for_timeout(1200)
    if page.locator("#login input[name='username']").count():
        page.fill("#login input[name='username']", USER)
        page.fill("#login input[name='password']", PASSWORD)
        page.click("#login input[type='submit']")
    elif page.locator("input[name='username']").count():
        page.fill("input[name='username']", USER)
        page.fill("input[name='password']", PASSWORD)
        page.click("input[type='submit'], button[type='submit']")
    page.wait_for_timeout(2500)
    print("  вхід в Management UI виконано")


def open_tab(page, label: str) -> None:
    """Перехід на вкладку верхнього меню за її підписом."""
    page.click(f"#tabs a:has-text('{label}')")
    page.wait_for_timeout(2000)


def expand(page, *titles: str) -> None:
    """Розкриває згорнуті секції сторінки (у RabbitMQ UI вони на h2)."""
    for t in titles:
        h = page.locator(f"h2:has-text('{t}')").first
        if h.count() and "section-visible" not in (
                h.locator("xpath=..").get_attribute("class") or ""):
            try:
                h.click()
                page.wait_for_timeout(600)
            except Exception:                    # noqa: BLE001
                pass
    page.wait_for_timeout(1200)


def exchange_page(page, name: str) -> None:
    """Сторінка конкретного exchange із розкритим блоком прив'язок."""
    page.goto(f"{MGMT}/#/exchanges/%2F/{name}", wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    expand(page, "Bindings")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()

    if not PASSWORD:
        print("Немає RABBITMQ_PASSWORD: скопіюйте .env.example у .env",
              file=sys.stderr)
        sys.exit(2)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed)
        page = browser.new_context(viewport=VIEWPORT).new_page()

        sign_in(page)

        open_tab(page, "Exchanges")
        shot(page, "31_exchanges.png")

        exchange_page(page, "meter.topic")
        shot(page, "32_bindings_topic.png")
        exchange_page(page, "meter.direct")
        shot(page, "33_bindings_direct.png")
        exchange_page(page, "meter.fanout")
        shot(page, "34_bindings_fanout.png")

        open_tab(page, "Queues")
        shot(page, "35_queues.png")

        page.goto(f"{MGMT}/#/queues/%2F/q.topic.all",
                  wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        expand(page, "Bindings")
        shot(page, "36_queue_topic_all.png")

        open_tab(page, "Overview")
        shot(page, "37_overview.png")

        browser.close()
    print(f"Скріншоти в {SCREENS}")


if __name__ == "__main__":
    main()
