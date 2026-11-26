#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 1. Сервер CoAP на aiocoap (заміна coap-cli з методички,
бо Node.js у середовищі немає).

Ресурси:
  /iot/electricity/meter001 — GET віддає останній payload,
                              PUT приймає новий і відповідає 2.04 Changed;
  /hello                    — GET, короткий рядок (аналог coap://coap.me/hello).

Порт 5683/udp. Великі PUT aiocoap автоматично розбиває на блоки (Block1),
це видно в захопленні як кілька датаграм без встановлення з'єднання.

Запуск у контейнері: python coap_server.py
Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import asyncio
import logging
import os

import aiocoap
import aiocoap.resource as resource
from aiocoap.numbers.codes import Code

BIND_HOST = os.environ.get("COAP_BIND", "0.0.0.0")

LAST = b'{"device_id":"meter001","state":"empty"}'


class MeterResource(resource.Resource):
    """Телеметрія лічильника meter001."""

    async def render_get(self, request):
        return aiocoap.Message(code=Code.CONTENT, payload=LAST)

    async def render_put(self, request):
        global LAST
        LAST = request.payload
        print(f"PUT {len(LAST)} Б", flush=True)
        return aiocoap.Message(code=Code.CHANGED)   # 2.04, без тіла


class HelloResource(resource.Resource):
    async def render_get(self, request):
        return aiocoap.Message(code=Code.CONTENT, payload=b"hello from meter001")


async def main() -> None:
    root = resource.Site()
    root.add_resource(["iot", "electricity", "meter001"], MeterResource())
    root.add_resource(["hello"], HelloResource())
    await aiocoap.Context.create_server_context(root, bind=(BIND_HOST, 5683))
    print("CoAP-сервер на :5683/udp, ресурс /iot/electricity/meter001", flush=True)
    await asyncio.get_running_loop().create_future()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())
