#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 1. Мінімальний HTTP-сервер прийому телеметрії.

Потрібен поруч із httpbin: httpbin віддає тіло запиту назад у відповіді,
через що відповідь більша за запит і порівняння з CoAP перекошується.
Цей сервер читає тіло повністю і відповідає коротко, як CoAP 2.04 Changed:
  POST /iot/electricity/meter001 -> 204 No Content
  GET  /iot/electricity/meter001 -> 200 + останній збережений payload
  GET  /ok                       -> 200 + {"ok":true}

Запуск у контейнері: python http_server.py 0.0.0.0 80
Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PATH = "/iot/electricity/meter001"
LAST = {"payload": b'{"device_id":"meter001","state":"empty"}'}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "lr3-meter/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):  # тихий лог, щоб не змішувати з виводом прогону
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def _read_body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_POST(self):
        body = self._read_body()
        if self.path == PATH:
            LAST["payload"] = body
            self.send_response(204)          # без тіла: мінімальна відповідь
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_error(404)

    do_PUT = do_POST

    def do_GET(self):
        if self.path == PATH:
            body = LAST["payload"]
        elif self.path == "/ok":
            body = json.dumps({"ok": True}, separators=(",", ":")).encode()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    host = sys.argv[1] if len(sys.argv) > 1 else "0.0.0.0"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 80
    print(f"HTTP-сервер лічильника на {host}:{port}{PATH}", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()
