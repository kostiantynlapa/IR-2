# Завдання 2. Виміряні показники рівнів QoS

Числа отримані з журналів `out/pub_*.json`, `out/sub_*.json` і дисекції `out/mqtt_*.pcap` через tshark, скрипт `analyze_qos.py`. По 20 повідомлень на кожен рівень QoS у кожному сценарії.

## Ціна надійності в каналі без втрат

Рахуються лише кадри циклу публікації (PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP); CONNECT, SUBSCRIBE, PINGREQ і DISCONNECT у ціну одного повідомлення не входять.

| QoS | PUBLISH | PUBACK | PUBREC | PUBREL | PUBCOMP | кадрів циклу | байтів циклу | кадрів на повідомлення | байтів на повідомлення | середній час до підтвердження, мс |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 20 | 0 | 0 | 0 | 0 | 20 | 4687 | 1.0 | 234.3 | 0.536 |
| 1 | 20 | 20 | 0 | 0 | 0 | 40 | 6127 | 2.0 | 306.4 | 1.038 |
| 2 | 20 | 0 | 20 | 20 | 20 | 80 | 8927 | 4.0 | 446.4 | 1.392 |

## Обсяг трафіку при 8640 повідомленнях на добу

Перенесення виміряної ціни одного повідомлення на режим роботи лічильника з ПР-1 і ПР-2.

| QoS | байтів на повідомлення | на добу, 1 лічильник | на місяць, 1 лічильник | на місяць, 1000 лічильників |
|---:|---:|---:|---:|---:|
| 0 | 234.3 | 1.93 МБ | 57.92 МБ | 56.56 ГБ |
| 1 | 306.4 | 2.52 МБ | 75.74 МБ | 73.96 ГБ |
| 2 | 446.4 | 3.68 МБ | 110.35 МБ | 107.76 ГБ |

## Поведінка за різних умов каналу

Стовпець «PUBLISH із DUP» узятий із захоплення на боці пристрою: це повторні передачі самого лічильника. Підписнику брокер віддає копію вже з очищеним прапорцем, тому дублікат там розпізнається за полем `seq` у payload.

| Умови каналу | QoS | надіслано | доставлено підписнику | унікальних | дублікатів | втрачено | PUBLISH із DUP | кадрів у мережі | байтів | повторних передач TCP | перепідключень | сер. підтвердження, мс | макс., мс |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| без втрат | 0 | 20 | 20 | 20 | 0 | 0 | 0 | 57 | 7184 | 0 | 0 | 0.536 | 0.898 |
| без втрат | 1 | 20 | 20 | 20 | 0 | 0 | 0 | 74 | 8426 | 0 | 0 | 1.038 | 1.4 |
| без втрат | 2 | 20 | 20 | 20 | 0 | 0 | 0 | 131 | 12348 | 0 | 0 | 1.392 | 1.775 |
| втрати 10 % | 0 | 20 | 20 | 20 | 0 | 0 | 0 | 57 | 7196 | 1 | 0 | 0.559 | 0.928 |
| втрати 10 % | 1 | 20 | 20 | 20 | 0 | 0 | 0 | 74 | 8442 | 1 | 0 | 21.64 | 208.735 |
| втрати 10 % | 2 | 20 | 20 | 20 | 0 | 0 | 0 | 133 | 12512 | 3 | 0 | 90.6 | 421.628 |
| втрати 30 % | 0 | 20 | 20 | 20 | 0 | 0 | 0 | 56 | 7130 | 2 | 0 | 0.463 | 0.684 |
| втрати 30 % | 1 | 20 | 20 | 20 | 0 | 0 | 0 | 68 | 8064 | 6 | 0 | 198.718 | 851.095 |
| втрати 30 % | 2 | 20 | 20 | 20 | 0 | 0 | 0 | 120 | 11702 | 10 | 0 | 300.782 | 979.94 |
| обрив каналу 6 с | 0 | 20 | 20 | 20 | 0 | 0 | 0 | 34 | 5658 | 0 | 0 | 0.414 | 0.756 |
| обрив каналу 6 с | 1 | 20 | 20 | 20 | 0 | 0 | 0 | 41 | 6240 | 0 | 0 | 2491.358 | 6775.762 |
| обрив каналу 6 с | 2 | 20 | 20 | 20 | 0 | 0 | 0 | 67 | 8128 | 0 | 0 | 2467.49 | 6748.754 |
| обрив каналу 20 с | 0 | 20 | 5 | 5 | 0 | 15 | 0 | 60 | 5597 | 1 | 1 | 0.456 | 0.748 |
| обрив каналу 20 с | 1 | 20 | 20 | 20 | 0 | 0 | 4 | 54 | 7820 | 7 | 1 | 8282.923 | 21516.873 |
| обрив каналу 20 с | 2 | 20 | 20 | 20 | 0 | 0 | 4 | 86 | 10104 | 8 | 1 | 9014.245 | 22518.412 |
| втрата підтверджень 20 с | 0 | 20 | 9 | 9 | 0 | 11 | 0 | 85 | 8679 | 16 | 1 | 0.454 | 0.684 |
| втрата підтверджень 20 с | 1 | 20 | 24 | 20 | 4 | 0 | 4 | 72 | 11151 | 16 | 1 | 8283.473 | 21516.614 |
| втрата підтверджень 20 с | 2 | 20 | 20 | 20 | 0 | 0 | 4 | 97 | 12294 | 17 | 1 | 9026.312 | 22517.866 |

## Втрачені номери повідомлень

| Умови каналу | QoS | втрачено | номери seq |
|---|---:|---:|---|
| обрив каналу 20 с | 0 | 15 | 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 |
| втрата підтверджень 20 с | 0 | 11 | 9 10 11 12 13 14 15 16 17 18 19 |

## Склад пакетів MQTT у кожному захопленні

| Прогін | типи пакетів MQTT | PUBLISH з DUP |
|---|---|---:|
| `mqtt_loss0_q0.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBLISH:20 | 0 |
| `mqtt_loss0_q1.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBACK:20, PUBLISH:20 | 0 |
| `mqtt_loss0_q2.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBCOMP:20, PUBLISH:20, PUBREC:20, PUBREL:20 | 0 |
| `mqtt_loss10_q0.pcap` | CONNACK:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBLISH:20 | 0 |
| `mqtt_loss10_q1.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBACK:20, PUBLISH:20 | 0 |
| `mqtt_loss10_q2.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBCOMP:20, PUBLISH:20, PUBREC:20, PUBREL:19 | 0 |
| `mqtt_loss30_q0.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBLISH:20 | 0 |
| `mqtt_loss30_q1.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBACK:20, PUBLISH:18 | 0 |
| `mqtt_loss30_q2.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBCOMP:20, PUBLISH:17, PUBREC:20, PUBREL:17 | 0 |
| `mqtt_break6_q0.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:2, PINGRESP:2, PUBLISH:20 | 0 |
| `mqtt_break6_q1.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:2, PINGRESP:2, PUBACK:20, PUBLISH:20 | 0 |
| `mqtt_break6_q2.pcap` | CONNACK:1, CONNECT:1, DISCONNECT:1, PINGREQ:2, PINGRESP:2, PUBCOMP:20, PUBLISH:20, PUBREC:20, PUBREL:20 | 0 |
| `mqtt_break20_q0.pcap` | CONNACK:2, CONNECT:2, DISCONNECT:1, PINGREQ:9, PINGRESP:9, PUBLISH:5 | 0 |
| `mqtt_break20_q1.pcap` | CONNACK:2, CONNECT:2, DISCONNECT:1, PINGREQ:1, PUBACK:20, PUBLISH:24 | 4 |
| `mqtt_break20_q2.pcap` | CONNACK:2, CONNECT:2, DISCONNECT:1, PUBCOMP:20, PUBLISH:20, PUBREC:20, PUBREL:20 | 4 |
| `mqtt_ackloss_q0.pcap` | CONNACK:2, CONNECT:2, DISCONNECT:1, PINGREQ:10, PINGRESP:10, PUBLISH:9 | 0 |
| `mqtt_ackloss_q1.pcap` | CONNACK:2, CONNECT:2, DISCONNECT:1, PINGREQ:1, PINGRESP:1, PUBACK:24, PUBLISH:24 | 4 |
| `mqtt_ackloss_q2.pcap` | CONNACK:2, CONNECT:2, DISCONNECT:1, PINGREQ:1, PUBCOMP:20, PUBLISH:24, PUBREC:20, PUBREL:20 | 4 |
