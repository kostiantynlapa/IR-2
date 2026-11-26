#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ПР-3, Завдання 2. Прогони QoS 0/1/2 за різних умов каналу.

Clumsy з методички це програма з графічним інтерфейсом, тому втрати
вносяться tc netem на вихідному інтерфейсі контейнера lr3-pub
(напрямок лічильник -> шлюз). Правило щоразу перевіряється командою
`tc qdisc show` і її вивід зберігається як доказ у out/tc_<сценарій>.txt.

Сценарії:
  loss0   — канал без втрат, базова ціна кожного рівня QoS;
  loss10  — 10 % втрат пакетів;
  loss30  — 30 % втрат пакетів;
  break   — повний обрив (loss 100 %) на 6 с посередині серії:
            саме тут видно втрату повідомлень при QoS 0 і дублікати
            з прапорцем DUP при QoS 1 і 2.

Один прогін: tcpdump у lr3-pub -> підписник у lr3-sub -> 20 публікацій
у lr3-pub -> збір журналів.

Запуск (стенд піднятий `docker compose up -d`):
  ../.venv/Scripts/python.exe run_loss_test.py [сценарій ...]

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

PUB, SUB, BROKER = "lr3-pub", "lr3-sub", "lr3-mosq"
COUNT = 20          # повідомлень на кожен рівень QoS, як вимагає методичка
TOPIC = "iot/electricity/meter001"

SCENARIOS: dict[str, dict] = {
    # базові втрати, канал не рветься
    "loss0": {"loss": 0, "brk": None, "interval": 0.3,
              "pub_wait": 15.0, "sub_secs": 24.0, "keepalive": 5},
    "loss10": {"loss": 10, "brk": None, "interval": 0.3,
               "pub_wait": 15.0, "sub_secs": 24.0, "keepalive": 5},
    "loss30": {"loss": 30, "brk": None, "interval": 0.3,
               "pub_wait": 15.0, "sub_secs": 24.0, "keepalive": 5},
    # короткий обрив: TCP переживає його повторними передачами
    "break6": {"loss": 0, "brk": (3.0, 6.0), "interval": 0.5,
               "pub_wait": 30.0, "sub_secs": 55.0, "keepalive": 5},
    # довгий обрив: спрацьовує keepalive, з'єднання розривається і
    # перепідключається, саме тут видно втрату повідомлень при QoS 0
    "break20": {"loss": 0, "brk": (5.0, 20.0), "interval": 1.5,
                "pub_wait": 45.0, "sub_secs": 75.0, "keepalive": 5},
    # втрата лише підтверджень: netem у мережевому просторі брокера відкидає
    # пакети, адресовані публікатору, а доставка підписнику не зачіпається.
    # Повідомлення до брокера доходять, PUBACK назад не доходить, тому після
    # перепідключення публікатор повторює PUBLISH із прапорцем DUP.
    "ackloss": {"loss": 0, "brk": None, "ack_brk": (5.0, 20.0), "interval": 1.5,
                "pub_wait": 45.0, "sub_secs": 75.0, "keepalive": 5},
}


def run(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def dex(container: str, cmd: str) -> subprocess.CompletedProcess:
    return run(["docker", "exec", container, "sh", "-c", cmd])


def container_ip(name: str) -> str:
    cp = run(["docker", "inspect", "-f",
              "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", name])
    ip = cp.stdout.strip()
    if not ip:
        raise RuntimeError(f"не знайдено IP {name}: {cp.stderr.strip()}")
    return ip


def broker_ip() -> str:
    return container_ip(BROKER)


def pub_ip() -> str:
    return container_ip(PUB)


def netem_clear() -> None:
    dex(PUB, "tc qdisc del dev eth0 root 2>/dev/null; true")


def netem_set(loss: int) -> str:
    """Ставить правило втрат і повертає вивід `tc qdisc show` як доказ."""
    netem_clear()
    if loss > 0:
        cp = dex(PUB, f"tc qdisc add dev eth0 root netem loss {loss}%")
        if cp.returncode:
            raise RuntimeError(f"tc netem loss {loss}%: {cp.stderr.strip()}")
    return dex(PUB, "tc qdisc show dev eth0").stdout.strip()


def broker_tc(cmd: str) -> str:
    """Виконує tc у мережевому просторі брокера: в образі mosquitto немає
    iproute2, тому запускається допоміжний контейнер із --net=container:."""
    cp = run(["docker", "run", "--rm", f"--net=container:{BROKER}",
              "--cap-add=NET_ADMIN", "lr3-tools:1", "sh", "-c", cmd])
    return (cp.stdout + cp.stderr).strip()


def ack_loss_on(pub_ip: str) -> str:
    """Відкидає лише пакети брокера, адресовані публікатору (підтвердження)."""
    broker_tc("tc qdisc del dev eth0 root 2>/dev/null; true")
    broker_tc(
        "tc qdisc add dev eth0 root handle 1: prio && "
        "tc qdisc add dev eth0 parent 1:3 handle 30: netem loss 100% && "
        f"tc filter add dev eth0 protocol ip parent 1:0 prio 3 u32 "
        f"match ip dst {pub_ip} flowid 1:3")
    return broker_tc("tc qdisc show dev eth0; tc filter show dev eth0")


def ack_loss_off() -> None:
    broker_tc("tc qdisc del dev eth0 root 2>/dev/null; true")


def netem_change(loss: int) -> str:
    cp = dex(PUB, f"tc qdisc change dev eth0 root netem loss {loss}% "
                  f"2>/dev/null || tc qdisc add dev eth0 root netem loss {loss}%")
    _ = cp
    return dex(PUB, "tc qdisc show dev eth0").stdout.strip()


def one_run(scenario: str, qos: int, ip: str, cfg: dict) -> dict:
    tag = f"{scenario}_q{qos}"
    pcap = f"/out/mqtt_{tag}.pcap"
    loss, brk = cfg["loss"], cfg["brk"]
    interval, pub_wait = cfg["interval"], cfg["pub_wait"]
    sub_secs, keepalive = cfg["sub_secs"], cfg["keepalive"]
    cap_win = int(sub_secs + 6)

    # 1. захоплення трафіку публікатора
    tcpd = subprocess.Popen(
        ["docker", "exec", PUB, "sh", "-c",
         f"timeout {cap_win} tcpdump -i eth0 -s 0 -U -n -w {pcap} "
         f"'tcp port 1883' 2>/dev/null"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)

    # 2. підписник у окремому контейнері, без втрат
    sub = subprocess.Popen(
        ["docker", "exec", SUB, "sh", "-c",
         f"python /work/qos_subscriber.py --qos {qos} --host {ip} "
         f"--seconds {sub_secs} --out /out/sub_{tag}.json"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace")
    time.sleep(2.0)

    # 3. публікація
    pub = subprocess.Popen(
        ["docker", "exec", PUB, "sh", "-c",
         f"python /work/qos_publisher.py --qos {qos} --count {COUNT} "
         f"--host {ip} --interval {interval} --wait {pub_wait} "
         f"--keepalive {keepalive} --out /out/pub_{tag}.json"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace")

    tc_during = ""
    ack_brk = cfg.get("ack_brk")
    if brk:
        start, dur = brk
        time.sleep(start)
        tc_during = netem_change(100)
        (OUT / f"tc_{scenario}_during.txt").write_text(
            f"$ tc qdisc show dev eth0   # контейнер {PUB}, обрив каналу\n"
            f"{tc_during}\n", encoding="utf-8")
        time.sleep(dur)
        netem_clear()
        ack_loss_off()
    elif ack_brk:
        start, dur = ack_brk
        time.sleep(start)
        tc_during = ack_loss_on(pub_ip())
        (OUT / f"tc_{scenario}_during.txt").write_text(
            f"$ tc qdisc show dev eth0; tc filter show dev eth0\n"
            f"# мережевий простір {BROKER}, відкидаються лише пакети "
            f"до публікатора\n{tc_during}\n", encoding="utf-8")
        time.sleep(dur)
        ack_loss_off()

    pub_out, pub_err = pub.communicate(timeout=180)
    sub_out, sub_err = sub.communicate(timeout=180)
    try:
        tcpd.wait(timeout=cap_win + 15)
    except subprocess.TimeoutExpired:
        tcpd.kill()

    def load(name: str) -> dict:
        f = OUT / name
        if not f.exists():
            return {}
        return json.loads(f.read_text(encoding="utf-8")).get("summary", {})

    ps, ss = load(f"pub_{tag}.json"), load(f"sub_{tag}.json")
    uniq = set(ss.get("unique_seq") or [])
    missing = [s for s in range(1, COUNT + 1) if s not in uniq]
    pcap_bytes = (OUT / f"mqtt_{tag}.pcap").stat().st_size \
        if (OUT / f"mqtt_{tag}.pcap").exists() else 0

    rec = {
        "scenario": scenario, "loss_pct": loss,
        "break_s": f"{brk[0]:.0f}..{brk[0] + brk[1]:.0f}" if brk else "",
        "interval_s": interval, "keepalive_s": keepalive,
        "qos": qos, "sent": COUNT,
        "received": ss.get("received"), "unique": ss.get("unique"),
        "duplicates": ss.get("duplicates"), "dup_flag_set": ss.get("dup_flag_set"),
        "missing": len(missing), "missing_seq": missing,
        "acked": ps.get("acked"), "not_acked": ps.get("not_acked"),
        "ack_ms_avg": ps.get("ack_ms_avg"), "ack_ms_max": ps.get("ack_ms_max"),
        "ack_ms_p50": ps.get("ack_ms_p50"),
        "payload_bytes": ps.get("payload_bytes"),
        "reconnects": ps.get("reconnects"), "pub_wall_s": ps.get("wall_s"),
        "pcap": f"out/mqtt_{tag}.pcap", "pcap_file_bytes": pcap_bytes,
        "tc_during_break": tc_during,
        "pub_stdout": (pub_out or "").strip()[:300],
        "pub_stderr": (pub_err or "").strip()[-300:],
        "sub_stderr": (sub_err or "").strip()[-300:],
    }
    print(f"  QoS {qos}: надіслано {COUNT}, отримано {rec['received']}, "
          f"унікальних {rec['unique']}, дублікатів {rec['duplicates']}, "
          f"DUP={rec['dup_flag_set']}, втрачено {rec['missing']}, "
          f"ack сер. {rec['ack_ms_avg']} мс, перепідключень {rec['reconnects']}")
    return rec


def main() -> None:
    wanted = [a for a in sys.argv[1:] if a in SCENARIOS] or list(SCENARIOS)
    ip = broker_ip()
    print(f"Брокер {BROKER} = {ip}:1883, топік {TOPIC}, "
          f"по {COUNT} повідомлень на рівень QoS\n")

    log = OUT / "runs_qos.json"
    prev = ({f"{r['scenario']}_q{r['qos']}": r
             for r in json.loads(log.read_text(encoding="utf-8"))}
            if log.exists() else {})

    for scenario in wanted:
        cfg = SCENARIOS[scenario]
        tc_text = netem_set(cfg["loss"])
        (OUT / f"tc_{scenario}.txt").write_text(
            f"$ tc qdisc show dev eth0   # контейнер {PUB}, сценарій {scenario}\n"
            f"{tc_text}\n", encoding="utf-8")
        brk = cfg["brk"]
        ack_brk = cfg.get("ack_brk")
        print(f"Сценарій {scenario}: втрати {cfg['loss']} %"
              + (f", обрив {brk[1]:.0f} с, починаючи з {brk[0]:.0f} с" if brk else "")
              + (f", втрата підтверджень {ack_brk[1]:.0f} с, починаючи з "
                 f"{ack_brk[0]:.0f} с" if ack_brk else "")
              + f"\n  tc qdisc: {tc_text}")
        for qos in (0, 1, 2):
            prev[f"{scenario}_q{qos}"] = one_run(scenario, qos, ip, cfg)
        netem_clear()
        ack_loss_off()
        print()

    log.write_text(json.dumps(list(prev.values()), ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"Журнал прогонів: {log}")


if __name__ == "__main__":
    main()
