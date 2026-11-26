#!/usr/bin/env sh
# ПР-3, Завдання 1. Повний прогін від підняття стенда до таблиць.
# Запуск із теки lr3/task1 у Git Bash:   sh run_capture.sh
# У Git Bash перед docker-командами потрібен MSYS_NO_PATHCONV=1,
# інакше шляхи виду /out/... підміняються на windows-шляхи.
set -e

PY=../.venv/Scripts/python.exe

echo "1/4 образ інструментів (tcpdump, tshark, curl, aiocoap)"
MSYS_NO_PATHCONV=1 docker build -t lr3-tools:1 ../tools/

echo "2/4 корисні навантаження 131, 1319, 4096, 8192 Б"
"$PY" make_payloads.py

echo "3/4 стенд: httpbin, власний HTTP-сервер, CoAP-сервер, клієнт"
MSYS_NO_PATHCONV=1 docker compose up -d
sleep 5

echo "4/4 прогони із захопленням і розбір"
MSYS_NO_PATHCONV=1 "$PY" run_task1.py
MSYS_NO_PATHCONV=1 "$PY" analyze_pcap.py --tshark

echo "Готово: out/results_task1.md, out/results_task1.csv, out/*.pcap"
echo "Зупинити стенд: MSYS_NO_PATHCONV=1 docker compose down"
