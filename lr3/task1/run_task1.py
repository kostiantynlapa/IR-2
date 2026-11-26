#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 1. Прогони HTTP/TCP і CoAP/UDP із захопленням трафіку.

Схема одного прогону:
  1) у контейнері lr3-client стартує tcpdump із BPF-фільтром прогону
     (`timeout N tcpdump …`, тому він гарантовано завершується сам);
  2) після паузи виконується сам запит (curl для HTTP, coap_client.py
     для CoAP) і його машинний вивід зберігається;
  3) tcpdump дописує файл out/<ім'я>.pcap.

Захоплення саме в контейнері, бо tshark/Npcap на хості (Windows 10) немає.
Кожен .pcap потім розбирає analyze_pcap.py.

Запуск (стенд має бути піднятий `docker compose up -d`):
  ../.venv/Scripts/python.exe run_task1.py

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)

CLIENT = "lr3-client"
SIZES = (131, 1319, 4096, 8192)      # 8192 Б — варіант 8 (припущення, див. звіт)
PATH = "/iot/electricity/meter001"

# Формат виводу curl: усі часи в секундах, розміри в байтах.
CURL_W = ("{\"http_code\":%{http_code},\"size_request\":%{size_request},"
          "\"size_upload\":%{size_upload},\"size_download\":%{size_download},"
          "\"size_header\":%{size_header},\"time_connect_s\":%{time_connect},"
          "\"time_starttransfer_s\":%{time_starttransfer},"
          "\"time_total_s\":%{time_total},\"num_connects\":%{num_connects}}")


def dock(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def container_ip(name: str) -> str:
    cp = dock(["inspect", "-f",
               "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", name])
    ip = cp.stdout.strip()
    if not ip:
        raise RuntimeError(f"не знайдено IP контейнера {name}: {cp.stderr.strip()}")
    return ip


def run_capture(name: str, bpf: str, cmd: str, window: int = 8,
                pre: float = 1.5, post: float = 1.5) -> dict:
    """Один прогін: tcpdump у фоні, потім запит, потім дочекатися tcpdump."""
    pcap = f"/out/{name}.pcap"
    tcpd = subprocess.Popen(
        ["docker", "exec", CLIENT, "sh", "-c",
         f"timeout {window} tcpdump -i eth0 -s 0 -U -n -w {pcap} '{bpf}' 2>/tmp/{name}.err; "
         f"cat /tmp/{name}.err"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    time.sleep(pre)
    t0 = time.perf_counter()
    cp = dock(["exec", CLIENT, "sh", "-c", cmd])
    wall = (time.perf_counter() - t0) * 1000.0
    time.sleep(post)
    try:
        tcpd_out = tcpd.communicate(timeout=window + 10)[0]
    except subprocess.TimeoutExpired:
        tcpd.kill()
        tcpd_out = "tcpdump не завершився, процес знято"

    rec = {"run": name, "bpf": bpf, "cmd": cmd, "pcap": f"out/{name}.pcap",
           "wall_ms": round(wall, 1), "rc": cp.returncode,
           "stdout": cp.stdout.strip(), "stderr": cp.stderr.strip()[:400],
           "tcpdump": (tcpd_out or "").strip()[:400]}
    size = (OUT / f"{name}.pcap").stat().st_size if (OUT / f"{name}.pcap").exists() else 0
    rec["pcap_file_bytes"] = size
    status = "ok" if cp.returncode == 0 and size > 24 else "ПОМИЛКА"
    print(f"  {name:28s} {status:8s} pcap {size:7d} Б   {rec['stdout'][:90]}")
    return rec


def build_plan(ip: dict) -> list[tuple]:
    """Перелік прогонів: (ім'я, BPF-фільтр, команда в контейнері, kwargs)."""
    plan: list[tuple] = []

    # HTTP/TCP, власний мінімальний сервер (відповідь 204, без тіла)
    for s in SIZES:
        plan.append((
            f"http_min_post_{s}",
            f"tcp port 80 and host {ip['lr3-httpsrv']}",
            f"curl -s -o /dev/null -X POST -H 'Content-Type: application/json' "
            f"--data-binary @/work/payloads/payload_{s}.json "
            f"-w '{CURL_W}' http://{ip['lr3-httpsrv']}{PATH}", {}))

    plan.append((
        "http_min_get_last",
        f"tcp port 80 and host {ip['lr3-httpsrv']}",
        f"curl -s -o /dev/null -w '{CURL_W}' http://{ip['lr3-httpsrv']}{PATH}", {}))

    # HTTP/TCP, httpbin із методички (повертає тіло запиту назад)
    for s in SIZES:
        plan.append((
            f"http_bin_post_{s}",
            f"tcp port 8080 and host {ip['lr3-httpbin']}",
            f"curl -s -o /dev/null -X POST -H 'Content-Type: application/json' "
            f"--data-binary @/work/payloads/payload_{s}.json "
            f"-w '{CURL_W}' http://{ip['lr3-httpbin']}:8080/post", {}))

    # CoAP/UDP
    for s in SIZES:
        plan.append((
            f"coap_put_{s}",
            f"udp port 5683 and host {ip['lr3-coapsrv']}",
            f"python /work/coap_client.py PUT "
            f"coap://{ip['lr3-coapsrv']}{PATH} /work/payloads/payload_{s}.json", {}))

    plan.append((
        "coap_get_last",
        f"udp port 5683 and host {ip['lr3-coapsrv']}",
        f"python /work/coap_client.py GET coap://{ip['lr3-coapsrv']}{PATH}", {}))

    # Загальнодоступні точки (умова методички); затримки не контрольовані
    plan.append((
        "public_http_httpbin_org",
        f"tcp port 80 and not host {ip['lr3-httpsrv']}",
        f"curl -s -o /dev/null -w '{CURL_W}' http://httpbin.org/get",
        {"window": 20, "post": 2.0}))
    plan.append((
        "public_coap_californium",
        "udp port 5683 and not host " + ip["lr3-coapsrv"],
        "python /work/coap_client.py GET coap://californium.eclipseprojects.io/",
        {"window": 25, "post": 2.5}))
    # coap.me із методички не відповідає: прогін лишено як доказ повторних передач CON
    plan.append((
        "public_coap_coap_me",
        "udp port 5683 and not host " + ip["lr3-coapsrv"],
        "timeout 40 python /work/coap_client.py GET coap://coap.me/hello",
        {"window": 45, "post": 2.0}))
    return plan


def main() -> None:
    wanted = sys.argv[1:]            # необов'язкові префікси імен прогонів
    ip = {n: container_ip(n) for n in ("lr3-httpsrv", "lr3-httpbin", "lr3-coapsrv")}
    print("IP контейнерів стенда:")
    for k, v in ip.items():
        print(f"  {k:14s} {v}")
    print()

    log = OUT / "runs_task1.json"
    prev = ({r["run"]: r for r in json.loads(log.read_text(encoding="utf-8"))}
            if log.exists() else {})

    for name, bpf, cmd, kw in build_plan(ip):
        if wanted and not any(name.startswith(w) for w in wanted):
            continue
        prev[name] = run_capture(name, bpf, cmd, **kw)

    log.write_text(json.dumps(list(prev.values()), ensure_ascii=False, indent=2),
                   encoding="utf-8")
    bad = [r["run"] for r in prev.values() if r["rc"] != 0]
    print()
    print(f"Прогонів у журналі: {len(prev)}, з помилкою: {len(bad)} {bad}")
    print(f"Журнал: {log}")


if __name__ == "__main__":
    main()
