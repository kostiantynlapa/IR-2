# Завдання 3. Зберігання часових рядів в InfluxDB 2.7 (Docker)

Система моніторингу показників електролічительників, лічильники `meter001`–`meter003`.
Студент: Лапа Костянтин, гр. ТВ-22.

## Склад каталогу

| Файл | Призначення |
|---|---|
| `docker-compose.yml` | розгортання InfluxDB 2.7 OSS із автоматичною ініціалізацією |
| `.env.example` | шаблон файлу оточення (пароль і токен задає користувач) |
| `load_data.py` | генерація 24 год історії для 3 лічильників і пакетний запис |
| `q1_raw_range.flux` | запит сирого діапазону |
| `q2_aggregate_5m.flux` | агрегувальний запит, середнє за 5-хвилинними вікнами |
| `q3_downsample.flux` | зменшення дискретизації (4 варіанти) + коефіцієнт стиснення |
| `task_downsample.flux` | InfluxDB Task для автоматичного downsampling щогодини |
| `out/` | збережені текстові виводи запитів |

---

## Крок 1. Підготовка оточення

```bash
cd lr2/task3
cp .env.example .env
# у .env задати INFLUX_PASSWORD (≥ 8 символів) та INFLUX_TOKEN (довільний рядок)
```

## Крок 2. Розгортання InfluxDB

```bash
docker compose up -d
docker compose ps
curl -s localhost:8086/health
```

Очікуваний вивід `health`:

```json
{"name":"influxdb","message":"ready for queries and writes","status":"pass","version":"v2.7.12","commit":"..."}
```

**Альтернатива без compose** — одна команда `docker run`:

```bash
docker run -d --name influxdb -p 8086:8086 \
  -v influxdb-data:/var/lib/influxdb2 \
  -v influxdb-config:/etc/influxdb2 \
  -e DOCKER_INFLUXDB_INIT_MODE=setup \
  -e DOCKER_INFLUXDB_INIT_USERNAME=admin \
  -e DOCKER_INFLUXDB_INIT_PASSWORD='<пароль>' \
  -e DOCKER_INFLUXDB_INIT_ORG=kpi \
  -e DOCKER_INFLUXDB_INIT_BUCKET=energy \
  -e DOCKER_INFLUXDB_INIT_RETENTION=7d \
  -e DOCKER_INFLUXDB_INIT_ADMIN_TOKEN='<токен>' \
  influxdb:2.7
```

## Крок 3. Другий bucket для прорідженних даних

Основний bucket `energy` має термін зберігання 7 діб (сирі дані, крок 10 с).
Для архіву створюється `energy_downsampled` із терміном 90 діб:

```bash
docker exec influxdb influx bucket create \
  --name energy_downsampled --org kpi --retention 90d

docker exec influxdb influx bucket list --org kpi
```

## Крок 4. Завантаження даних

```bash
../.venv/Scripts/python.exe load_data.py          # Windows, venv у lr2/.venv
# або:  python load_data.py
```

Скрипт генерує 8640 точок на кожен із трьох лічильників (25 920 усього),
пише їх батчами по 5000 через `WriteOptions(batch_size=5000)` і друкує
швидкість запису в точках за секунду, а потім робить контрольний підрахунок.

## Крок 5. Виконання запитів

**Через UI:** http://localhost:8086 → Data Explorer → Script Editor →
вставити вміст відповідного `.flux` файлу → Submit.

**Через CLI** (каталог змонтовано в контейнер як `/scripts`):

```bash
docker exec influxdb influx query -f /scripts/q1_raw_range.flux --org kpi
docker exec influxdb influx query -f /scripts/q2_aggregate_5m.flux --org kpi
docker exec influxdb influx query -f /scripts/q3_downsample.flux --org kpi
```

Текстові виводи збережено в `out/q1_output.txt`, `out/q2_output.txt`,
`out/q3_output.txt`.

## Крок 6. Автоматизація downsampling через InfluxDB Task

```bash
docker exec influxdb influx task create -f /scripts/task_downsample.flux --org kpi
docker exec influxdb influx task list --org kpi
```

Task `downsample_meter_1h` виконується за розкладом `cron: "0 * * * *"`
(щогодини) і дописує годинні середні у bucket `energy_downsampled`.

## Зупинка

```bash
docker compose down        # дані лишаються у volume
docker compose down -v     # повне очищення разом із даними
```
