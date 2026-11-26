// ПР-2, Завдання 3. InfluxDB Task: автоматичне зменшення дискретизації
// щогодини. Створюється через UI (Tasks → Create Task) або CLI:
//   docker exec -it influxdb influx task create -f /scripts/task_downsample.flux --org kpi

option task = {
  name: "downsample_meter_1h",
  cron: "0 * * * *",        // щогодини, на початку години
  offset: 1m                 // затримка, щоб усі відліки встигли записатися
}

from(bucket: "energy")
  |> range(start: -1h)
  |> filter(fn: (r) => r._measurement == "meter")
  |> filter(fn: (r) => r._field == "voltage" or r._field == "current" or r._field == "power")
  |> aggregateWindow(every: 1h, fn: mean, createEmpty: false)
  |> set(key: "agg", value: "mean_1h")
  |> to(bucket: "energy_downsampled", org: "kpi")
