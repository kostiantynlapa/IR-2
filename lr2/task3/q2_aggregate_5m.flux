// ПР-2, Завдання 3, Запит 2: агрегування за 5-хвилинними вікнами.
// Середнє значення напруги у вікнах по 5 хв за останні 6 годин.
// 10-секундні відліки (1800 точок на 5 год) згортаються у 72 точки,
// що прибирає шум і робить добовий профіль читабельним на графіку.
//
// Запуск через CLI:
//   docker exec -it influxdb influx query -f /scripts/q2_aggregate_5m.flux --org kpi

// --- Варіант А: один лічильник
from(bucket: "energy")
  |> range(start: -6h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false)
  |> yield(name: "mean_5m")

// --- Варіант Б: усі три лічильники, згруповані за device_id
from(bucket: "energy")
  |> range(start: -6h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r._field == "power")
  |> group(columns: ["device_id"])
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false)
  |> yield(name: "mean_5m_all_devices")
