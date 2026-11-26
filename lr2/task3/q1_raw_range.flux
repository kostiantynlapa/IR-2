// ПР-2, Завдання 3, Запит 1: сирий діапазон (raw range query).
// Повертає всі відліки напруги лічильника meter001 за останню годину
// з кроком дискретизації 10 с → очікувано 360 точок.
//
// Запуск через CLI:
//   docker exec -it influxdb influx query -f /scripts/q1_raw_range.flux --org kpi

from(bucket: "energy")
  |> range(start: -1h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> yield(name: "raw_voltage")
