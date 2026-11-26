// ПР-2, Завдання 3, Запит 3: зменшення дискретизації (downsampling)
// з апроксимацією та записом результату в окремий bucket.
//
// Вихідні дані: крок 10 с → 8640 точок на добу на пристрій.
// Після згортання у годинні вікна: 24 точки на добу на пристрій,
// тобто коефіцієнт стиснення 360:1.
//
// Запуск через CLI:
//   docker exec -it influxdb influx query -f /scripts/q3_downsample.flux --org kpi

// === Варіант 1 (основний): середнє за годину + запис у energy_downsampled ===
// mean зберігає енергетичний баланс (середня потужність за годину × 1 год = спожита енергія),
// тому саме він підходить для архівування показників лічильника.
from(bucket: "energy")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r._field == "voltage" or r._field == "power")
  |> aggregateWindow(every: 1h, fn: mean, createEmpty: false)
  |> set(key: "agg", value: "mean_1h")
  |> to(bucket: "energy_downsampled", org: "kpi")
  |> yield(name: "downsampled_mean_1h")

// === Варіант 2: last — останнє значення у вікні ===
// Підходить для монотонно зростаючих показників (energy, покази лічильника):
// середнє за годину для накопичувального лічильника не має фізичного сенсу.
from(bucket: "energy")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "energy")
  |> aggregateWindow(every: 1h, fn: last, createEmpty: false)
  |> yield(name: "downsampled_last_1h")

// === Варіант 3: sample — проріджування кожної n-ї точки ===
// Найдешевший спосіб, але втрачає піки й провали: не годиться для контролю
// якості напруги, придатний лише для попереднього перегляду.
from(bucket: "energy")
  |> range(start: -1h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> sample(n: 10, pos: 0)
  |> yield(name: "downsampled_sample_n10")

// === Варіант 4: movingAverage — «розумне» згладжування перед проріджуванням ===
// Спершу ковзне середнє по 6 відліках (1 хв), потім прорідження —
// так зберігається форма сигналу без різких стрибків квантування.
from(bucket: "energy")
  |> range(start: -1h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r.device_id == "meter001")
  |> filter(fn: (r) => r._field == "voltage")
  |> movingAverage(n: 6)
  |> yield(name: "downsampled_movingaverage_n6")

// === Контроль коефіцієнта стиснення: кількість точок до і після ===
raw = from(bucket: "energy")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "meter" and r._field == "voltage")
  |> group(columns: ["device_id"])
  |> count()
  |> set(key: "stage", value: "raw_10s")

agg = from(bucket: "energy")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "meter" and r._field == "voltage")
  |> aggregateWindow(every: 1h, fn: mean, createEmpty: false)
  |> group(columns: ["device_id"])
  |> count()
  |> set(key: "stage", value: "downsampled_1h")

union(tables: [raw, agg])
  |> yield(name: "compression_ratio")
