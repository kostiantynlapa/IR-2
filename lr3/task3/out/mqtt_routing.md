# Завдання 3. Та сама маршрутизація засобами MQTT

Таблиці побудовані скриптом `mqtt_routing.py` на брокері Mosquitto із Завдання 2. Кожна «черга» це окремий клієнт з однією підпискою, тому подвійного обліку немає.

## Підписки проти прив'язок AMQP

| Аналог exchange | Підписник | Шаблон теми MQTT | Ключ прив'язки AMQP |
|---|---|---|---|
| direct | `s.direct.meter001` | `meter001` | `meter001` |
| direct | `s.direct.meter002` | `meter002` | `meter002` |
| direct | `s.direct.meter003` | `meter003` | `meter003` |
| topic | `s.topic.l1` | `meter/+/L1/+` | `meter.*.L1.*` |
| topic | `s.topic.all` | `meter/#` | `meter.#` |
| topic | `s.topic.alerts` | `meter/+/+/alert` | `meter.*.*.alert` |
| fanout | `s.fanout.influx` | `#` | `(порожній, fanout)` |
| fanout | `s.fanout.archive` | `#` | `(порожній, fanout)` |
| fanout | `s.fanout.billing` | `#` | `(порожній, fanout)` |

## Топік -> підписники, що отримали повідомлення

| № | Група | Топік MQTT | Пояснення | Підписників | Підписники |
|---:|---|---|---|---:|---|
| 1 | direct | `meter001` | адресно на лічильник meter001 | 4 | `s.direct.meter001`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 2 | direct | `meter002` | адресно на лічильник meter002 | 4 | `s.direct.meter002`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 3 | direct | `meter003` | адресно на лічильник meter003 | 4 | `s.direct.meter003`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 4 | direct | `meter004` | лічильника немає в підписках | 3 | `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 5 | topic | `meter/meter001/L1/voltage` | напруга фази L1 | 5 | `s.topic.l1`, `s.topic.all`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 6 | topic | `meter/meter001/L2/voltage` | напруга фази L2 | 4 | `s.topic.all`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 7 | topic | `meter/meter001/L1/alert` | алерт по фазі L1 | 6 | `s.topic.l1`, `s.topic.all`, `s.topic.alerts`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 8 | topic | `meter/meter002/L3/alert` | алерт по фазі L3 | 5 | `s.topic.all`, `s.topic.alerts`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 9 | topic | `meter/meter003/L1/current` | струм фази L1 | 5 | `s.topic.l1`, `s.topic.all`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 10 | topic | `meter/meter001` | короткий топік, лише два рівні | 4 | `s.topic.all`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 11 | fanout | `meter001` | fanout: усі підписники на # | 4 | `s.direct.meter001`, `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |
| 12 | fanout | `будь/що` | fanout: усі підписники на # | 3 | `s.fanout.influx`, `s.fanout.archive`, `s.fanout.billing` |

## Усього отримано кожним підписником

| Підписник | Повідомлень |
|---|---:|
| `s.direct.meter001` | 2 |
| `s.direct.meter002` | 1 |
| `s.direct.meter003` | 1 |
| `s.topic.l1` | 3 |
| `s.topic.all` | 6 |
| `s.topic.alerts` | 2 |
| `s.fanout.influx` | 16 |
| `s.fanout.archive` | 16 |
| `s.fanout.billing` | 16 |

## Можливості MQTT, яких немає в моделі AMQP

| Можливість | Перевірка | Результат |
|---|---|---|
| retained-повідомлення | підписка на `iot/electricity/meter001/retained` після публікації | отримано 1 повідомлення з прапорцем retain |
| Last Will and Testament | аварійне закриття сокета клієнта `meter001-lwt` | брокер опублікував will у `iot/electricity/meter001/status`, отримано 1 |
| наскрізний топік системи | публікація в `iot/electricity/meter001`, підписка `iot/electricity/+` | отримано 1 |
