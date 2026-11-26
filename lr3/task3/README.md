# Завдання 3. AMQP і MQTT: маршрутизація

Стенд порівнює дві моделі доставки телеметрії електролічильників:
exchange і прив'язки в AMQP (RabbitMQ) проти шаблонів теми в MQTT (Mosquitto).

## Склад

| Файл | Призначення |
|---|---|
| `docker-compose.yml` | RabbitMQ 3-management, порти 5672 (AMQP) і 15672 (UI та HTTP API) |
| `.env.example` | зразок файлу оточення; `.env` із реальним паролем у git не потрапляє |
| `amqp_routing.py` | створює три exchange із прив'язаними чергами, публікує, будує таблицю «ключ -> черги» |
| `mqtt_routing.py` | та сама маршрутизація шаблонами `+` і `#` на Mosquitto із Завдання 2 |
| `make_screenshots.py` | скріншоти Management UI через Playwright |
| `out/` | машинні результати: `amqp_routing.md/.json`, `mqtt_routing.md/.json` |

## Порядок запуску

```
cp .env.example .env            # підставити власний пароль
docker compose up -d            # RabbitMQ; дочекатися healthy
cd ../task2 && docker compose up -d && cd ../task3   # Mosquitto для mqtt_routing.py

../.venv/Scripts/python.exe amqp_routing.py
../.venv/Scripts/python.exe mqtt_routing.py
../.venv/Scripts/python.exe -m playwright install chromium   # одноразово
../.venv/Scripts/python.exe make_screenshots.py
```

Скріншоти треба знімати після `amqp_routing.py`, інакше лічильники черг
на знімках будуть нульові.

## Топологія AMQP

| Exchange | Тип | Черги і ключі прив'язки |
|---|---|---|
| `meter.direct` | direct | `q.direct.meter001` <- `meter001`, `q.direct.meter002` <- `meter002`, `q.direct.meter003` <- `meter003` |
| `meter.topic` | topic | `q.topic.l1` <- `meter.*.L1.*`, `q.topic.all` <- `meter.#`, `q.topic.alerts` <- `meter.*.*.alert` |
| `meter.fanout` | fanout | `q.fanout.influx`, `q.fanout.archive`, `q.fanout.billing`, ключ не враховується |

У MQTT ті самі маршрути відтворені підписками: `meter001`, `meter/+/L1/+`,
`meter/#`, `meter/+/+/alert`, `#`. Ключ AMQP перекладається в тему MQTT
заміною точки на похилу риску.

## Чому лічильники беруться двічі

Статистика Management API збирається періодично і відстає від публікацій
на кілька секунд, тому для атрибуції «ключ -> черга» скрипт забирає
повідомлення через `basic_get` одразу після кожної публікації. Підсумкові
лічильники черг після контрольного прогону беруться вже з
`GET /api/queues/%2F/<queue>`, як вимагає методичка, і збігаються з
атрибуцією.
