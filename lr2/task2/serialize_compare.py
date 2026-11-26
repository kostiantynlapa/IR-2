#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-2, Завдання 2. Порівняння форматів серіалізації телеметрії
електролічильника: JSON / CBOR / Protocol Buffers.

Що робить скрипт:
  1) будує три репрезентативні зразки payload:
       (а) типове вимірювання,
       (б) вимірювання з алертом (просадка напруги + перевантаження),
       (в) пакет із 10 вимірювань (batch);
  2) кодує кожен зразок у 5 варіантів:
       JSON (компактний), JSON (з відступами), CBOR (рядкові ключі),
       CBOR (числові ключі + float32), Protobuf (proto3);
  3) рахує розміри в байтах і % від компактного JSON;
  4) рахує добовий/місячний обсяг трафіку для 1, 100 і 1000 лічильників
     при 8640 повідомленнях на добу;
  5) окремо враховує накладні витрати MQTT + TCP/IP + TLS — для коротких
     payload саме вони домінують;
  6) зберігає бінарні зразки та їх hex-дампи, таблиці results_sizes.csv/.md.

Запуск:
  python serialize_compare.py

Залежності: cbor2, protobuf (+ meter_pb2.py, згенерований з meter.proto).
Студент: Лапа Костянтин, гр. ТВ-22
"""

from __future__ import annotations

import csv
import json
import struct
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import cbor2

HERE = Path(__file__).resolve().parent
SAMPLES = HERE / "samples"
SAMPLES.mkdir(exist_ok=True)
sys.path.insert(0, str(HERE))

# Protobuf-модуль, згенерований з meter.proto.
try:
    import meter_pb2
    PROTO_OK = True
    PROTO_NOTE = ("meter_pb2.py згенеровано командою "
                  "`python -m grpc_tools.protoc -I. --python_out=. meter.proto`")
except ImportError:
    PROTO_OK = False
    PROTO_NOTE = ("meter_pb2.py відсутній — Protobuf не вимірювався. "
                  "Згенеруйте: python -m grpc_tools.protoc -I. --python_out=. meter.proto")

# =============================================================================
# 1. Параметри системи (наступність із ПР-1 та Завданням 1)
# =============================================================================
DEVICE_ID = "meter001"
MQTT_TOPIC = "iot/electricity/meter001"

MSGS_PER_DAY = 8640          # 1 повідомлення / 10 с
DAYS_PER_MONTH = 30

# Накладні витрати транспорту (оцінка, пояснена у звіті):
IP_TCP_OVERHEAD = 40         # IPv4 (20 Б) + TCP (20 Б) без опцій
TLS_OVERHEAD = 29            # запис TLS 1.2 AES-GCM: 5 Б заголовок + 8 Б nonce + 16 Б тег

# Бітові маски алертів (ті самі, що в прошивці)
ALERT_V_LOW, ALERT_V_HIGH, ALERT_I_HIGH, ALERT_P_HIGH = 0x01, 0x02, 0x04, 0x08

# Числові ключі для CBOR-варіанта (економія для LPWAN): поле → тег
NUM_KEYS = {"device_id": 1, "ts": 2, "voltage": 3, "current": 4,
            "power": 5, "energy": 6, "alerts": 7, "rssi": 8}


# =============================================================================
# 2. Репрезентативні зразки payload
# =============================================================================
def reading(ts: int, v: float, i: float, e: float,
            alerts: int = 0, rssi: int = -62) -> dict:
    """Одне вимірювання у вигляді словника (поля — як у meter.proto)."""
    return {
        "device_id": DEVICE_ID,
        "ts": ts,
        "voltage": round(v, 2),
        "current": round(i, 2),
        "power": round(v * i, 1),
        "energy": round(e, 3),
        "alerts": alerts,
        "rssi": rssi,
    }


BASE_TS = 1764100000000          # довільна фіксована мітка, unix-мілісекунди

SAMPLE_TYPICAL = reading(BASE_TS, 230.14, 12.37, 1542.219)
SAMPLE_ALERT = reading(BASE_TS + 10_000, 194.80, 86.52, 1542.267,
                       alerts=ALERT_V_LOW | ALERT_I_HIGH, rssi=-81)
SAMPLE_BATCH = [
    reading(BASE_TS + k * 10_000,
            230.14 + 0.37 * k,
            12.37 + 0.11 * k,
            1542.219 + 0.008 * k)
    for k in range(10)
]


# =============================================================================
# 3. Кодувальники
# =============================================================================
def enc_json_compact(obj) -> bytes:
    """JSON без пробілів — те, що реально йде в MQTT."""
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


def enc_json_pretty(obj) -> bytes:
    """«Людський» JSON з відступами — показує ціну форматування."""
    return json.dumps(obj, indent=2).encode("utf-8")


def enc_cbor_str(obj) -> bytes:
    """CBOR (RFC 8949) з такими самими рядковими ключами, як у JSON."""
    return cbor2.dumps(obj)


def _to_f32(x):
    """Зводить число до точності float32 (як у Protobuf і в самому ESP32)."""
    return struct.unpack("f", struct.pack("f", float(x)))[0]


def _numeric_keys(d: dict) -> dict:
    """Замінює рядкові ключі на числові та зводить дробові поля до float32."""
    out = {}
    for k, v in d.items():
        nk = NUM_KEYS[k]
        out[nk] = _to_f32(v) if isinstance(v, float) else v
    return out


def enc_cbor_num(obj) -> bytes:
    """
    CBOR із числовими ключами (map int→value) і float32 замість float64.
    Реальна оптимізація для LPWAN: схема «ключ → номер поля» узгоджується
    між пристроєм і платформою один раз, самоопис частково втрачається.
    """
    if isinstance(obj, list):
        payload = [_numeric_keys(r) for r in obj]
    else:
        payload = _numeric_keys(obj)
    return cbor2.dumps(payload, canonical=True)


def _fill_pb(msg, d: dict):
    msg.device_id = d["device_id"]
    msg.ts = d["ts"]
    msg.voltage = d["voltage"]
    msg.current = d["current"]
    msg.power = d["power"]
    msg.energy = d["energy"]
    msg.alerts = d["alerts"]
    msg.rssi = d["rssi"]
    return msg


def enc_protobuf(obj) -> bytes:
    """Protobuf proto3: varint + fixed32 + length-delimited, без імен полів."""
    if not PROTO_OK:
        return b""
    if isinstance(obj, list):
        batch = meter_pb2.MeterBatch()
        for r in obj:
            _fill_pb(batch.readings.add(), r)
        return batch.SerializeToString()
    return _fill_pb(meter_pb2.MeterReading(), obj).SerializeToString()


ENCODERS = [
    ("JSON (компактний)", enc_json_compact),
    ("JSON (з відступами)", enc_json_pretty),
    ("CBOR (рядкові ключі)", enc_cbor_str),
    ("CBOR (числові ключі, float32)", enc_cbor_num),
    ("Protobuf (proto3)", enc_protobuf),
]


# =============================================================================
# 4. Накладні витрати MQTT / TCP / TLS
# =============================================================================
def varint_len(n: int) -> int:
    """Довжина поля Remaining Length MQTT (1..4 байти)."""
    L = 1
    while n >= 128:
        n //= 128
        L += 1
    return L


def mqtt_packet_size(payload_len: int, topic: str = MQTT_TOPIC) -> int:
    """
    Розмір пакета MQTT PUBLISH, QoS 0:
      1 Б тип/прапорці + Remaining Length (varint)
      + 2 Б довжина топіка + сам топік + payload.
    """
    variable = 2 + len(topic.encode()) + payload_len
    return 1 + varint_len(variable) + variable


def wire_size(payload_len: int, tls: bool = True) -> int:
    """Повний обсяг «на дроті»: MQTT + TLS-запис + TCP/IP."""
    s = mqtt_packet_size(payload_len) + IP_TCP_OVERHEAD
    return s + TLS_OVERHEAD if tls else s


# =============================================================================
# 5. Форматування обсягів
# =============================================================================
def human(nbytes: float) -> str:
    """Байти → КБ/МБ/ГБ (двійкові префікси)."""
    for unit, div in (("ГБ", 1024 ** 3), ("МБ", 1024 ** 2), ("КБ", 1024)):
        if nbytes >= div:
            return f"{nbytes / div:.2f} {unit}"
    return f"{nbytes:.0f} Б"


# =============================================================================
# 6. Hex-дамп (у стилі xxd)
# =============================================================================
def hexdump(data: bytes, width: int = 16) -> str:
    lines = []
    for off in range(0, len(data), width):
        chunk = data[off:off + width]
        hexpart = " ".join(f"{b:02x}" for b in chunk)
        ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{off:08x}  {hexpart:<{width * 3 - 1}}  |{ascii_part}|")
    return "\n".join(lines)


# =============================================================================
# 7. Основний прохід
# =============================================================================
def main() -> None:
    print("=" * 78)
    print(" ПР-2, Завдання 2. Порівняння форматів серіалізації телеметрії")
    print(f" Пристрій: {DEVICE_ID}   Топік: {MQTT_TOPIC}")
    print(f" Періодичність передачі: 1 повідомлення / 10 с = "
          f"{MSGS_PER_DAY} повідомл./добу")
    print(f" Protobuf: {'доступний' if PROTO_OK else 'НЕДОСТУПНИЙ'} — {PROTO_NOTE}")
    print("=" * 78)

    samples = [
        ("а) типове вимірювання", SAMPLE_TYPICAL),
        ("б) вимірювання з алертом", SAMPLE_ALERT),
        ("в) пакет із 10 вимірювань", SAMPLE_BATCH),
    ]

    # ---- 7.1 Розміри всіх зразків у всіх форматах ---------------------------
    encoded: dict[tuple[str, str], bytes] = {}
    for sname, sobj in samples:
        for fname, fn in ENCODERS:
            encoded[(sname, fname)] = fn(sobj)

    base = {s: len(encoded[(s, "JSON (компактний)")]) for s, _ in samples}

    print("\n--- 7.1 Розміри закодованих зразків, байт ---")
    hdr = f"{'формат':<32}" + "".join(f"{s.split(')')[0] + ')':>14}" for s, _ in samples)
    print(hdr)
    print("-" * len(hdr))
    for fname, _ in ENCODERS:
        row = f"{fname:<32}"
        for sname, _o in samples:
            n = len(encoded[(sname, fname)])
            row += f"{(n if n else '—'):>14}"
        print(row)

    # ---- 7.2 Зведена таблиця ------------------------------------------------
    table: list[dict] = []
    for fname, _ in ENCODERS:
        n1 = len(encoded[("а) типове вимірювання", fname)])
        n_alert = len(encoded[("б) вимірювання з алертом", fname)])
        n_batch = len(encoded[("в) пакет із 10 вимірювань", fname)])
        if n1 == 0:
            continue
        pct = 100.0 * n1 / base["а) типове вимірювання"]
        per_msg_wire = wire_size(n1)
        day_1 = n1 * MSGS_PER_DAY
        day_1_wire = per_msg_wire * MSGS_PER_DAY
        table.append({
            "Формат": fname,
            "1 повідомл., Б": n1,
            "% від JSON": f"{pct:.1f}",
            "з алертом, Б": n_alert,
            "batch×10, Б": n_batch,
            "на 1 відлік у batch, Б": f"{n_batch / 10:.1f}",
            "payload/добу на 1 пристрій": human(day_1),
            "на дроті/добу на 1 пристрій": human(day_1_wire),
            "payload/міс на 1000 пристроїв": human(day_1 * DAYS_PER_MONTH * 1000),
            "на дроті/міс на 1000 пристроїв": human(day_1_wire * DAYS_PER_MONTH * 1000),
        })

    print("\n--- 7.2 Зведена таблиця (payload і повний обсяг «на дроті») ---")
    cols = list(table[0].keys())
    widths = {c: max(len(c), *(len(str(r[c])) for r in table)) for c in cols}
    print(" | ".join(c.ljust(widths[c]) for c in cols))
    print("-+-".join("-" * widths[c] for c in cols))
    for r in table:
        print(" | ".join(str(r[c]).ljust(widths[c]) for c in cols))

    # ---- 7.3 Добовий обсяг для парку лічильників ----------------------------
    print("\n--- 7.3 Добовий та місячний обсяг для парку лічильників ---")
    print(f"Накладні витрати на одне повідомлення: MQTT "
          f"{mqtt_packet_size(0)} Б (топік «{MQTT_TOPIC}», {len(MQTT_TOPIC)} симв.) "
          f"+ TCP/IP {IP_TCP_OVERHEAD} Б + TLS {TLS_OVERHEAD} Б = "
          f"{mqtt_packet_size(0) + IP_TCP_OVERHEAD + TLS_OVERHEAD} Б\n")
    volume_rows: list[dict] = []
    for fname, _ in ENCODERS:
        n1 = len(encoded[("а) типове вимірювання", fname)])
        if n1 == 0:
            continue
        w = wire_size(n1)
        for fleet in (1, 100, 1000):
            volume_rows.append({
                "Формат": fname,
                "Лічильників": fleet,
                "payload/добу": human(n1 * MSGS_PER_DAY * fleet),
                "на дроті/добу": human(w * MSGS_PER_DAY * fleet),
                "payload/міс": human(n1 * MSGS_PER_DAY * fleet * DAYS_PER_MONTH),
                "на дроті/міс": human(w * MSGS_PER_DAY * fleet * DAYS_PER_MONTH),
                "частка корисних даних, %": f"{100.0 * n1 / w:.1f}",
            })
    vcols = list(volume_rows[0].keys())
    vw = {c: max(len(c), *(len(str(r[c])) for r in volume_rows)) for c in vcols}
    print(" | ".join(c.ljust(vw[c]) for c in vcols))
    print("-+-".join("-" * vw[c] for c in vcols))
    for r in volume_rows:
        print(" | ".join(str(r[c]).ljust(vw[c]) for c in vcols))

    # ---- 7.4 Виграш від пакетування ----------------------------------------
    print("\n--- 7.4 Ефект пакетування (10 відліків в одному повідомленні) ---")
    batch_rows: list[dict] = []
    for fname, _ in ENCODERS:
        n1 = len(encoded[("а) типове вимірювання", fname)])
        nb = len(encoded[("в) пакет із 10 вимірювань", fname)])
        if n1 == 0:
            continue
        single_wire = 10 * wire_size(n1)      # 10 окремих повідомлень
        batch_wire = wire_size(nb)            # одне повідомлення на 10 відліків
        batch_rows.append({
            "Формат": fname,
            "10 окремих, Б": single_wire,
            "1 batch, Б": batch_wire,
            "економія, %": f"{100.0 * (1 - batch_wire / single_wire):.1f}",
        })
    bcols = list(batch_rows[0].keys())
    bw = {c: max(len(c), *(len(str(r[c])) for r in batch_rows)) for c in bcols}
    print(" | ".join(c.ljust(bw[c]) for c in bcols))
    print("-+-".join("-" * bw[c] for c in bcols))
    for r in batch_rows:
        print(" | ".join(str(r[c]).ljust(bw[c]) for c in bcols))

    # ---- 7.5 Збереження зразків і hex-дампів --------------------------------
    print("\n--- 7.5 Збережені зразки та hex-дампи ---")
    files = {
        "sample.json": encoded[("а) типове вимірювання", "JSON (компактний)")],
        "sample_pretty.json": encoded[("а) типове вимірювання", "JSON (з відступами)")],
        "sample.cbor": encoded[("а) типове вимірювання", "CBOR (рядкові ключі)")],
        "sample_num.cbor": encoded[("а) типове вимірювання", "CBOR (числові ключі, float32)")],
        "sample.pb": encoded[("а) типове вимірювання", "Protobuf (proto3)")],
        "sample_alert.json": encoded[("б) вимірювання з алертом", "JSON (компактний)")],
        "sample_alert.pb": encoded[("б) вимірювання з алертом", "Protobuf (proto3)")],
        "sample_batch.json": encoded[("в) пакет із 10 вимірювань", "JSON (компактний)")],
        "sample_batch.cbor": encoded[("в) пакет із 10 вимірювань", "CBOR (рядкові ключі)")],
        "sample_batch.pb": encoded[("в) пакет із 10 вимірювань", "Protobuf (proto3)")],
    }
    dump_lines = ["# Hex-дампи закодованих зразків (Завдання 2)", ""]
    for name, data in files.items():
        if not data:
            continue
        (SAMPLES / name).write_bytes(data)
        print(f"  samples/{name:<20} {len(data):>5} Б")
        dump_lines += [f"## {name} — {len(data)} байт", "", "```", hexdump(data), "```", ""]
    (SAMPLES / "hexdumps.md").write_text("\n".join(dump_lines), encoding="utf-8")
    print(f"  samples/hexdumps.md  — hex-дампи всіх зразків")

    # ---- 7.6 Перевірка зворотного декодування -------------------------------
    print("\n--- 7.6 Перевірка коректності (round-trip) ---")
    j = json.loads(files["sample.json"])
    c = cbor2.loads(files["sample.cbor"])
    ok_json = j == SAMPLE_TYPICAL
    ok_cbor = c == SAMPLE_TYPICAL
    print(f"  JSON  round-trip: {'OK' if ok_json else 'ПОМИЛКА'}")
    print(f"  CBOR  round-trip: {'OK' if ok_cbor else 'ПОМИЛКА'}")
    if PROTO_OK:
        m = meter_pb2.MeterReading()
        m.ParseFromString(files["sample.pb"])
        ok_pb = (m.device_id == SAMPLE_TYPICAL["device_id"]
                 and m.ts == SAMPLE_TYPICAL["ts"]
                 and abs(m.voltage - SAMPLE_TYPICAL["voltage"]) < 1e-3
                 and m.rssi == SAMPLE_TYPICAL["rssi"])
        print(f"  Protobuf round-trip: {'OK' if ok_pb else 'ПОМИЛКА'} "
              f"(voltage={m.voltage:.2f} В, rssi={m.rssi} дБм; "
              f"float32 → точність ~7 знач. цифр)")

    # ---- 7.7 Запис таблиць --------------------------------------------------
    with (HERE / "results_sizes.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(table)

    md = ["# Завдання 2. Порівняння форматів серіалізації — виміряні розміри", "",
          f"Пристрій `{DEVICE_ID}`, топік `{MQTT_TOPIC}`, "
          f"{MSGS_PER_DAY} повідомлень на добу (1 / 10 с).", "",
          f"Накладні витрати транспорту на одне повідомлення: MQTT PUBLISH "
          f"{mqtt_packet_size(0)} Б + TCP/IP {IP_TCP_OVERHEAD} Б + TLS "
          f"{TLS_OVERHEAD} Б = **{mqtt_packet_size(0) + IP_TCP_OVERHEAD + TLS_OVERHEAD} Б** "
          f"незалежно від формату.", "",
          "## Розміри та обсяги", "",
          "| " + " | ".join(cols) + " |",
          "|" + "|".join("---" for _ in cols) + "|"]
    md += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in table]

    md += ["", "## Обсяг трафіку для парку лічильників", "",
           "| " + " | ".join(vcols) + " |",
           "|" + "|".join("---" for _ in vcols) + "|"]
    md += ["| " + " | ".join(str(r[c]) for c in vcols) + " |" for r in volume_rows]

    md += ["", "## Ефект пакетування (10 відліків в одному повідомленні)", "",
           "| " + " | ".join(bcols) + " |",
           "|" + "|".join("---" for _ in bcols) + "|"]
    md += ["| " + " | ".join(str(r[c]) for c in bcols) + " |" for r in batch_rows]

    md += ["", f"Отримано скриптом `serialize_compare.py`. {PROTO_NOTE}", ""]
    (HERE / "results_sizes.md").write_text("\n".join(md), encoding="utf-8")
    print("\n[out] results_sizes.csv, results_sizes.md")


if __name__ == "__main__":
    main()
