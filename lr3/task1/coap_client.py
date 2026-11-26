#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 1. Клієнт CoAP із замірюванням часу на боці застосунку.

Замінює coap-cli з методички (Node.js у середовищі немає) і дає машинний
вивід JSON, щоб результат не переписувався руками.

Запуск у контейнері:
  AIOCOAP_CLIENT_TRANSPORT=udp6 python coap_client.py GET coap://coapsrv/hello
  AIOCOAP_CLIENT_TRANSPORT=udp6 python coap_client.py PUT \
      coap://coapsrv/iot/electricity/meter001 /work/payloads/payload_131.json

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
os.environ.setdefault("AIOCOAP_CLIENT_TRANSPORT", "udp6")

import aiocoap                      # noqa: E402
from aiocoap.numbers.codes import Code   # noqa: E402

CF_JSON = 50   # application/json


async def main() -> int:
    method = sys.argv[1].upper()
    uri = sys.argv[2]
    payload = b""
    if len(sys.argv) > 3:
        payload = Path(sys.argv[3]).read_bytes()

    ctx = await aiocoap.Context.create_client_context()
    msg = aiocoap.Message(code=getattr(Code, method), uri=uri, payload=payload)
    if payload:
        msg.opt.content_format = CF_JSON

    t0 = time.perf_counter()
    try:
        resp = await ctx.request(msg).response
        dt = (time.perf_counter() - t0) * 1000.0
        out = {"method": method, "uri": uri, "payload_bytes": len(payload),
               "code": str(resp.code), "resp_bytes": len(resp.payload),
               "app_rtt_ms": round(dt, 3), "ok": True}
        rc = 0
    except Exception as exc:                       # noqa: BLE001
        dt = (time.perf_counter() - t0) * 1000.0
        out = {"method": method, "uri": uri, "payload_bytes": len(payload),
               "error": f"{type(exc).__name__}: {exc}",
               "app_rtt_ms": round(dt, 3), "ok": False}
        rc = 1
    finally:
        await ctx.shutdown()

    print(json.dumps(out, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
