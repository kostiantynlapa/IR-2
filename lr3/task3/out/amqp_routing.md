# Завдання 3. Маршрутизація в AMQP (RabbitMQ 3.13.7)

Таблиці побудовані скриптом `amqp_routing.py`; кількість повідомлень у чергах узята з Management API `GET /api/queues/%2F/<queue>` після кожної публікації.

## Прив'язки

| Exchange | Тип | Черга | Ключ прив'язки |
|---|---|---|---|
| `meter.direct` | direct | `q.direct.meter001` | `meter001` |
| `meter.direct` | direct | `q.direct.meter002` | `meter002` |
| `meter.direct` | direct | `q.direct.meter003` | `meter003` |
| `meter.topic` | topic | `q.topic.l1` | `meter.*.L1.*` |
| `meter.topic` | topic | `q.topic.all` | `meter.#` |
| `meter.topic` | topic | `q.topic.alerts` | `meter.*.*.alert` |
| `meter.fanout` | fanout | `q.fanout.influx` | `(порожній, fanout)` |
| `meter.fanout` | fanout | `q.fanout.archive` | `(порожній, fanout)` |
| `meter.fanout` | fanout | `q.fanout.billing` | `(порожній, fanout)` |

## Ключ маршрутизації -> черги, що отримали повідомлення

| № | Exchange | Тип | Ключ | Пояснення | Черг | Черги |
|---:|---|---|---|---|---:|---|
| 1 | `meter.direct` | direct | `meter001` | адресно на лічильник meter001 | 1 | `q.direct.meter001` |
| 2 | `meter.direct` | direct | `meter002` | адресно на лічильник meter002 | 1 | `q.direct.meter002` |
| 3 | `meter.direct` | direct | `meter003` | адресно на лічильник meter003 | 1 | `q.direct.meter003` |
| 4 | `meter.direct` | direct | `meter004` | лічильника немає в прив'язках | 0 | жодної |
| 5 | `meter.topic` | topic | `meter.meter001.L1.voltage` | напруга фази L1 | 2 | `q.topic.l1`, `q.topic.all` |
| 6 | `meter.topic` | topic | `meter.meter001.L2.voltage` | напруга фази L2 | 1 | `q.topic.all` |
| 7 | `meter.topic` | topic | `meter.meter001.L1.alert` | алерт по фазі L1 | 3 | `q.topic.l1`, `q.topic.all`, `q.topic.alerts` |
| 8 | `meter.topic` | topic | `meter.meter002.L3.alert` | алерт по фазі L3 | 2 | `q.topic.all`, `q.topic.alerts` |
| 9 | `meter.topic` | topic | `meter.meter003.L1.current` | струм фази L1 | 2 | `q.topic.l1`, `q.topic.all` |
| 10 | `meter.topic` | topic | `meter.meter001` | короткий ключ, лише два рівні | 1 | `q.topic.all` |
| 11 | `meter.fanout` | fanout | `meter001` | fanout ключ ігнорує | 3 | `q.fanout.influx`, `q.fanout.archive`, `q.fanout.billing` |
| 12 | `meter.fanout` | fanout | `будь.що` | fanout ключ ігнорує | 3 | `q.fanout.influx`, `q.fanout.archive`, `q.fanout.billing` |

## Кількість повідомлень у чергах після прогону

| Черга | Повідомлень |
|---|---:|
| `q.direct.meter001` | 1 |
| `q.direct.meter002` | 1 |
| `q.direct.meter003` | 1 |
| `q.topic.l1` | 3 |
| `q.topic.all` | 6 |
| `q.topic.alerts` | 2 |
| `q.fanout.influx` | 2 |
| `q.fanout.archive` | 2 |
| `q.fanout.billing` | 2 |

Усього опубліковано: 12 повідомлень, доставок у черги: 20.
