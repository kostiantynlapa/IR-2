#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 1. Розбір захоплених .pcap і побудова таблиць порівняння.

Розбір власний, на стандартній бібліотеці: формат classic pcap простий
(глобальний заголовок, далі заголовок кадру + сам кадр), а tshark на хості
(Windows 10) не встановлений. Для перехресної перевірки ті самі файли
прогоняються через tshark усередині контейнера lr3-client (ключ --tshark),
його вивід складається в out/tshark/.

Що рахується на кожен прогін:
  пакетів, байтів на дроті (сума довжин кадрів), байтів даних транспортного
  рівня, частка накладних витрат відносно корисного навантаження лічильника,
  час тристороннього рукостискання TCP (SYN -> SYN-ACK -> ACK),
  час від першого пакета з даними запиту до останнього пакета з даними
  відповіді, номери характерних кадрів.

Запуск:
  ../.venv/Scripts/python.exe analyze_pcap.py [--tshark]

Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import csv
import json
import struct
import subprocess
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
CLIENT = "lr3-client"

# Розміри корисного навантаження лічильника, за якими названо прогони.
USEFUL = (131, 1319, 4096, 8192)


class Packet:
    __slots__ = ("no", "ts", "wire", "proto", "src", "dst", "sport", "dport",
                 "flags", "l4len")

    def __init__(self, no, ts, wire, proto, src, dst, sport, dport, flags, l4len):
        self.no, self.ts, self.wire = no, ts, wire
        self.proto, self.src, self.dst = proto, src, dst
        self.sport, self.dport, self.flags, self.l4len = sport, dport, flags, l4len

    @property
    def syn(self) -> bool:
        return bool(self.flags & 0x02)

    @property
    def ack(self) -> bool:
        return bool(self.flags & 0x10)

    @property
    def fin(self) -> bool:
        return bool(self.flags & 0x01)

    @property
    def rst(self) -> bool:
        return bool(self.flags & 0x04)

    def flag_str(self) -> str:
        if self.proto != "TCP":
            return ""
        names = [n for bit, n in ((0x02, "SYN"), (0x10, "ACK"), (0x08, "PSH"),
                                  (0x01, "FIN"), (0x04, "RST"))
                 if self.flags & bit]
        return "+".join(names)


def ipv4(buf: bytes) -> str:
    return ".".join(str(b) for b in buf)


def parse_pcap(path: Path) -> list[Packet]:
    """Список пакетів із файлу classic pcap (обидва порядки байтів)."""
    data = path.read_bytes()
    if len(data) < 24:
        return []
    magic = data[:4]
    if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1"):
        endian, nano = "<", magic[0] == 0x4D
    elif magic in (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d"):
        endian, nano = ">", magic[3] == 0x4D
    else:
        raise ValueError(f"{path.name}: не classic pcap (magic {magic.hex()})")
    linktype = struct.unpack(endian + "I", data[20:24])[0]

    pkts: list[Packet] = []
    off, no = 24, 0
    while off + 16 <= len(data):
        _tsec, _tusec, caplen, origlen = struct.unpack(endian + "IIII",
                                                       data[off:off + 16])
        off += 16
        frame = data[off:off + caplen]
        off += caplen
        no += 1
        ts = _tsec + _tusec / (1e9 if nano else 1e6)

        if linktype == 1:            # Ethernet
            if len(frame) < 14:
                continue
            ethertype = struct.unpack("!H", frame[12:14])[0]
            l3 = frame[14:]
        elif linktype == 113:        # LINUX_SLL
            if len(frame) < 16:
                continue
            ethertype = struct.unpack("!H", frame[14:16])[0]
            l3 = frame[16:]
        else:
            raise ValueError(f"{path.name}: linktype {linktype} не підтримано")

        if ethertype == 0x0800 and len(l3) >= 20:          # IPv4
            ihl = (l3[0] & 0x0F) * 4
            total_len = struct.unpack("!H", l3[2:4])[0]
            proto_num = l3[9]
            src, dst = ipv4(l3[12:16]), ipv4(l3[16:20])
            l4 = l3[ihl:total_len] if total_len else l3[ihl:]
        else:
            pkts.append(Packet(no, ts, origlen, "OTHER", "", "", 0, 0, 0, 0))
            continue

        if proto_num == 6 and len(l4) >= 20:               # TCP
            sport, dport = struct.unpack("!HH", l4[0:4])
            doff = (l4[12] >> 4) * 4
            pkts.append(Packet(no, ts, origlen, "TCP", src, dst, sport, dport,
                               l4[13], max(0, len(l4) - doff)))
        elif proto_num == 17 and len(l4) >= 8:             # UDP
            sport, dport, ulen = struct.unpack("!HHH", l4[0:6])
            pkts.append(Packet(no, ts, origlen, "UDP", src, dst, sport, dport,
                               0, max(0, ulen - 8)))
        else:
            pkts.append(Packet(no, ts, origlen, "IP", src, dst, 0, 0, 0, 0))
    return pkts


def metrics(name: str, pkts: list[Packet], useful: int) -> dict:
    m: dict = {"run": name, "packets": len(pkts),
               "wire_bytes": sum(p.wire for p in pkts),
               "l4_bytes": sum(p.l4len for p in pkts)}
    if not pkts:
        return m

    client = pkts[0].src          # клієнт це джерело першого пакета
    up = [p for p in pkts if p.src == client]
    down = [p for p in pkts if p.src != client]
    m["proto"] = pkts[0].proto
    m["useful_bytes"] = useful
    m["pkts_up"], m["pkts_down"] = len(up), len(down)
    m["wire_up"] = sum(p.wire for p in up)
    m["wire_down"] = sum(p.wire for p in down)
    m["l4_up"] = sum(p.l4len for p in up)
    m["l4_down"] = sum(p.l4len for p in down)
    m["data_pkts_up"] = sum(1 for p in up if p.l4len > 0)
    m["data_pkts_down"] = sum(1 for p in down if p.l4len > 0)
    m["t_total_ms"] = round((pkts[-1].ts - pkts[0].ts) * 1000, 3)

    if useful:
        m["overhead_pct"] = round((m["wire_bytes"] - useful) / m["wire_bytes"] * 100, 2)
        m["wire_per_useful"] = round(m["wire_bytes"] / useful, 3)

    if m["proto"] == "TCP":
        syn = next((p for p in pkts if p.syn and not p.ack), None)
        synack = next((p for p in pkts if p.syn and p.ack), None)
        ack = None
        if synack:
            ack = next((p for p in pkts if p.no > synack.no and p.ack
                        and not p.syn and p.src == client), None)
        if syn and synack and ack:
            m["handshake_ms"] = round((ack.ts - syn.ts) * 1000, 3)
            m["frames_handshake"] = f"{syn.no},{synack.no},{ack.no}"
            m["handshake_bytes"] = syn.wire + synack.wire + ack.wire
        m["fin_rst_pkts"] = sum(1 for p in pkts if p.fin or p.rst)

    first_req = next((p for p in up if p.l4len > 0), None)
    last_resp = next((p for p in reversed(down) if p.l4len > 0), None)
    if first_req and last_resp:
        m["t_req_resp_ms"] = round((last_resp.ts - first_req.ts) * 1000, 3)
        m["frames_req_resp"] = f"{first_req.no}..{last_resp.no}"
    elif first_req:
        m["frames_req_resp"] = f"{first_req.no}, відповіді немає"
    return m


def frame_table(pkts: list[Packet], limit: int = 40) -> str:
    """Перелік кадрів, щоб у звіті можна було посилатися на їхні номери."""
    t0 = pkts[0].ts if pkts else 0.0
    head = (f"{'кадр':>5} {'час, мс':>10} {'прот.':<6} {'джерело':<16}{'порт':>6}"
            f" -> {'отримувач':<16}{'порт':>6} {'кадр, Б':>8} {'дані L4, Б':>11}"
            f"  прапорці")
    lines = [head, "-" * len(head)]
    for p in pkts[:limit]:
        lines.append(f"{p.no:>5} {(p.ts - t0) * 1000:>10.3f} {p.proto:<6} "
                     f"{p.src:<16}{p.sport:>6} -> {p.dst:<16}{p.dport:>6} "
                     f"{p.wire:>8} {p.l4len:>11}  {p.flag_str()}")
    if len(pkts) > limit:
        lines.append(f"... усього кадрів {len(pkts)}")
    return "\n".join(lines)


def tshark_cross_check(names: list[str]) -> dict:
    """Ті самі файли через tshark у контейнері: контроль власного розбору."""
    tdir = OUT / "tshark"
    tdir.mkdir(exist_ok=True)
    res = {}
    for n in names:
        cmds = {
            "io_stat": f"tshark -r /out/{n}.pcap -q -z io,stat,0",
            "conv": f"tshark -r /out/{n}.pcap -q -z conv,tcp -z conv,udp",
            "frames": (f"tshark -r /out/{n}.pcap -T fields -E header=y "
                       f"-e frame.number -e frame.time_relative -e ip.src "
                       f"-e ip.dst -e frame.len -e tcp.flags.str -e tcp.len "
                       f"-e udp.length -e _ws.col.Info"),
        }
        for key, cmd in cmds.items():
            cp = subprocess.run(["docker", "exec", CLIENT, "sh", "-c", cmd],
                                capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
            (tdir / f"{n}.{key}.txt").write_text(
                cp.stdout + ("\n" + cp.stderr if cp.returncode else ""),
                encoding="utf-8")
        cp = subprocess.run(
            ["docker", "exec", CLIENT, "sh", "-c",
             f"tshark -r /out/{n}.pcap -T fields -e frame.len 2>/dev/null"],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        vals = [int(x) for x in cp.stdout.split() if x.isdigit()]
        res[n] = {"ts_packets": len(vals), "ts_wire_bytes": sum(vals)}
    return res


def useful_for(name: str) -> int:
    for s in USEFUL:
        if name.endswith(f"_{s}"):
            return s
    return 0


LABEL = {
    "http_min_post": "HTTP POST (власний сервер, 204)",
    "http_bin_post": "HTTP POST (httpbin /post, ехо тіла)",
    "coap_put": "CoAP PUT (aiocoap, 2.04)",
}


def main() -> None:
    do_tshark = "--tshark" in sys.argv
    log = OUT / "runs_task1.json"
    runs_log = ({r["run"]: r for r in json.loads(log.read_text(encoding="utf-8"))}
                if log.exists() else {})

    rows: list[dict] = []
    parsed: dict[str, list[Packet]] = {}
    for f in sorted(OUT.glob("*.pcap")):
        name = f.stem
        pkts = parse_pcap(f)
        parsed[name] = pkts
        m = metrics(name, pkts, useful_for(name))
        try:
            j = json.loads(runs_log.get(name, {}).get("stdout", ""))
            if "time_total_s" in j:
                m["app_total_ms"] = round(j["time_total_s"] * 1000, 3)
                m["app_connect_ms"] = round(j["time_connect_s"] * 1000, 3)
                m["http_code"] = j.get("http_code")
                m["size_request"] = j.get("size_request")
                m["size_download"] = j.get("size_download")
            elif "app_rtt_ms" in j:
                m["app_total_ms"] = j["app_rtt_ms"]
                m["coap_code"] = j.get("code") or j.get("error")
        except (ValueError, TypeError):
            pass
        rows.append(m)

    fields: list[str] = []
    for r in rows:
        for k in r:
            if k not in fields:
                fields.append(k)
    with (OUT / "results_task1.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    cross = tshark_cross_check([r["run"] for r in rows]) if do_tshark else {}
    by = {r["run"]: r for r in rows}

    md = ["# Завдання 1. Виміряні показники прогонів", "",
          "Числа отримані розбором `out/*.pcap` скриптом `analyze_pcap.py`. "
          "Корисне навантаження це JSON електролічильника з ПР-2.", ""]

    md += ["## Основне порівняння: HTTP/TCP проти CoAP/UDP", "",
           "| Протокол | payload, Б | пакетів | байтів на дроті | "
           "накладні витрати, % | на дроті / payload | рукостискання, мс | "
           "запит -> відповідь, мс |",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for pref in ("http_min_post", "http_bin_post", "coap_put"):
        for s in USEFUL:
            r = by.get(f"{pref}_{s}")
            if not r:
                continue
            hs = r.get("handshake_ms")
            md.append(f"| {LABEL[pref]} | {s} | {r['packets']} | {r['wire_bytes']} "
                      f"| {r.get('overhead_pct', '')} | "
                      f"{r.get('wire_per_useful', '')} | "
                      f"{hs if hs is not None else 'немає'} | "
                      f"{r.get('t_req_resp_ms', '')} |")

    md += ["", "## У скільки разів CoAP дешевший за HTTP (власний сервер)", "",
           "| payload, Б | пакетів HTTP | пакетів CoAP | разів | байтів HTTP | "
           "байтів CoAP | разів |", "|---:|---:|---:|---:|---:|---:|---:|"]
    for s in USEFUL:
        h, c = by.get(f"http_min_post_{s}"), by.get(f"coap_put_{s}")
        if not (h and c):
            continue
        md.append(f"| {s} | {h['packets']} | {c['packets']} | "
                  f"{h['packets'] / c['packets']:.2f} | {h['wire_bytes']} | "
                  f"{c['wire_bytes']} | {h['wire_bytes'] / c['wire_bytes']:.2f} |")

    md += ["", "## Структура обміну за напрямками", "",
           "| Прогін | пакетів вгору | пакетів вниз | з даними вгору | "
           "з даними вниз | байтів L4 вгору | байтів L4 вниз | FIN/RST |",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        md.append(f"| `{r['run']}` | {r.get('pkts_up', '')} | "
                  f"{r.get('pkts_down', '')} | {r.get('data_pkts_up', '')} | "
                  f"{r.get('data_pkts_down', '')} | {r.get('l4_up', '')} | "
                  f"{r.get('l4_down', '')} | {r.get('fin_rst_pkts', '')} |")

    md += ["", "## Усі прогони", "",
           "| Прогін | прот. | пакетів | байтів на дроті | байтів L4 | "
           "рукостискання, мс | кадри рукостискання | повний обмін, мс | "
           "час на боці застосунку, мс |",
           "|---|---|---:|---:|---:|---:|---|---:|---:|"]
    for r in rows:
        md.append(f"| `{r['run']}` | {r.get('proto', '')} | {r['packets']} | "
                  f"{r['wire_bytes']} | {r['l4_bytes']} | "
                  f"{r.get('handshake_ms', '')} | {r.get('frames_handshake', '')} | "
                  f"{r.get('t_total_ms', '')} | {r.get('app_total_ms', '')} |")

    if cross:
        md += ["", "## Перехресна перевірка tshark", "",
               "| Прогін | пакетів (власний розбір) | пакетів (tshark) | "
               "байтів (власний розбір) | байтів (tshark) | збіг |",
               "|---|---:|---:|---:|---:|---|"]
        for r in rows:
            c = cross.get(r["run"], {})
            same = (c.get("ts_packets") == r["packets"]
                    and c.get("ts_wire_bytes") == r["wire_bytes"])
            md.append(f"| `{r['run']}` | {r['packets']} | {c.get('ts_packets', '')} "
                      f"| {r['wire_bytes']} | {c.get('ts_wire_bytes', '')} | "
                      f"{'так' if same else 'ні'} |")

    (OUT / "results_task1.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    for n in ("http_min_post_131", "coap_put_131", "http_min_post_8192",
              "coap_put_8192", "public_coap_coap_me"):
        if parsed.get(n):
            (OUT / f"frames_{n}.txt").write_text(frame_table(parsed[n]) + "\n",
                                                 encoding="utf-8")

    print(f"Розібрано файлів: {len(rows)}")
    print(f"  {OUT / 'results_task1.md'}")
    print(f"  {OUT / 'results_task1.csv'}")
    if cross:
        bad = [r["run"] for r in rows
               if cross.get(r["run"], {}).get("ts_packets") != r["packets"]]
        print(f"  перехресна перевірка tshark: розбіжностей {len(bad)} {bad}")


if __name__ == "__main__":
    main()
