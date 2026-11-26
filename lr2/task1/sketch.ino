/*
 * ПР-2, Завдання 1. Перетворення даних на стороні пристрою (рівень приладів)
 * Система моніторингу показників електролічильників (продовження ПР-1)
 * Студент: Лапа Костянтин, гр. ТВ-22
 *
 * Платформа: ESP32 DevKit v1, Arduino framework, симуляція у Wokwi.
 * Канали (ті самі піни, що й у ПР-1):
 *   GPIO34 (ADC1_CH6) — канал напруги   (імітатор ZMPT101B — потенціометр)
 *   GPIO35 (ADC1_CH7) — канал струму    (імітатор ACS712   — потенціометр)
 *
 * Що демонструє скетч:
 *   1) модель похибки датчика: систематичне зміщення (offset), масштабна
 *      помилка (gain), випадковий шум, повільний дрейф, одиничні викиди;
 *   2) калібрування: calibrate(raw, offset, gain) = (raw - offset) / gain;
 *   3) фільтрацію на кільцевому буфері: ковзне середнє та медіана (N = 10);
 *   4) формування JSON-повідомлення для MQTT (сумісного з ПР-1).
 *
 * Дискретизація (зафіксовано для всієї ПР-2):
 *   - частота вибірки ADC            : 10 Гц   (крок 100 мс, вікно фільтра 10 зразків = 1 с)
 *   - частота публікації телеметрії   : 0.1 Гц (1 повідомлення / 10 с = 8640 повідомл./добу)
 *   - розрядність ADC                : 12 біт (0..4095), крок 240/4096 ≈ 0.0586 В
 */

#include <ArduinoJson.h>   // ArduinoJson 7.x — формування JSON для MQTT

// ----------------------------------------------------------------------------
// 1. Апаратна конфігурація та наступність із ПР-1
// ----------------------------------------------------------------------------
#define PIN_VOLTAGE   34            // ADC-канал напруги
#define PIN_CURRENT   35            // ADC-канал струму

#define DEVICE_ID     "meter001"    // ідентифікатор пристрою (як у ПР-1)
#define MQTT_TOPIC    "iot/electricity/meter001"

// Масштаби перетворення ADC → фізична величина (калібровка з ПР-1)
#define ADC_MAX       4095.0f       // 12-бітний ADC ESP32
#define V_SCALE       240.0f        // повна шкала каналу напруги, В
#define I_SCALE       100.0f        // повна шкала каналу струму, А

// ----------------------------------------------------------------------------
// 2. Пороги алертів (ті самі, що в ПР-1)
// ----------------------------------------------------------------------------
#define V_MIN_ALERT   200.0f        // просадка напруги, В
#define V_MAX_ALERT   250.0f        // перенапруга, В
#define I_MAX_ALERT    80.0f        // перевантаження по струму, А
#define P_MAX_ALERT  15000.0f       // перевищення потужності, Вт

// Бітові маски алертів (поле alerts у JSON — uint32, як у Завданні 2)
#define ALERT_V_LOW   0x01
#define ALERT_V_HIGH  0x02
#define ALERT_I_HIGH  0x04
#define ALERT_P_HIGH  0x08

// ----------------------------------------------------------------------------
// 3. Калібрувальні константи
//    Отримані двоточковою калібровкою (два відомі навантаження) та звірені
//    з паспортом датчиків: ZMPT101B дає систематичний зсув нуля близько
//    +4.5 В і завищує показ на ~3 % (gain = 1.03); ACS712-100A має зсув
//    напіврозмаху, що після перетворення дає ≈ +1.2 А.
// ----------------------------------------------------------------------------
constexpr float V_OFFSET = 4.5f;    // зміщення нуля каналу напруги, В
constexpr float V_GAIN   = 1.03f;   // масштабна помилка каналу напруги, б/р
constexpr float I_OFFSET = 1.2f;    // зміщення нуля каналу струму, А
constexpr float I_GAIN   = 1.00f;   // масштабна помилка каналу струму, б/р

// ----------------------------------------------------------------------------
// 4. Параметри змодельованої похибки (вносяться штучно, щоб фільтр мав що
//    згладжувати; у реальному пристрої ці викривлення дає сам датчик)
// ----------------------------------------------------------------------------
#define NOISE_AMP_V   1.5f          // амплітуда шуму каналу напруги, ±В
#define NOISE_AMP_I   0.6f          // амплітуда шуму каналу струму, ±А
#define DRIFT_AMP_V   2.0f          // амплітуда повільного дрейфу, В
#define DRIFT_PERIOD_S 120.0f       // період дрейфу, с (≈ 2 хв)
#define SPIKE_EVERY   20            // кожен 20-й зразок — викид
#define SPIKE_GAIN    3.0f          // кратність викиду

// ----------------------------------------------------------------------------
// 5. Параметри дискретизації та фільтрації
// ----------------------------------------------------------------------------
#define SAMPLE_PERIOD_MS  100       // 10 Гц — внутрішнє зчитування ADC
#define PUBLISH_PERIOD_MS 10000     // 10 с — публікація в MQTT
#define FILTER_N          10        // вікно фільтра, зразків (1 с при 10 Гц)
#define TABLE_EVERY       10        // читабельна таблиця кожні 10 зразків

// ----------------------------------------------------------------------------
// 6. Кільцеві буфери фільтрів
// ----------------------------------------------------------------------------
float bufV[FILTER_N];               // буфер відкаліброваної напруги
float bufI[FILTER_N];               // буфер відкаліброваного струму
int   bufHead  = 0;                 // позиція для наступного запису
int   bufCount = 0;                 // скільки елементів уже заповнено

uint32_t sampleNo   = 0;            // лічильник зразків
float    energyKWh  = 0.0f;         // накопичена енергія, кВт·год
uint32_t spikesSeen = 0;            // скільки викидів внесено моделлю
unsigned long tSample  = 0;         // мітка часу останнього зразка
unsigned long tPublish = 0;         // мітка часу останньої публікації

// ----------------------------------------------------------------------------
// 7. Крок калібрування
//    Зворотна модель похибки датчика: з показу знімаємо зміщення нуля,
//    потім прибираємо масштабну помилку.
// ----------------------------------------------------------------------------
float calibrate(float raw, float offset, float gain) {
  return (raw - offset) / gain;
}

// ----------------------------------------------------------------------------
// 8. Запис зразка у кільцевий буфер
// ----------------------------------------------------------------------------
void bufPush(float v, float i) {
  bufV[bufHead] = v;
  bufI[bufHead] = i;
  bufHead = (bufHead + 1) % FILTER_N;
  if (bufCount < FILTER_N) bufCount++;
}

// ----------------------------------------------------------------------------
// 9. Ковзне середнє (moving average) — середнє останніх N зразків.
//    Добре прибирає гаусів шум, але «розмазує» одиничні викиди по всьому вікну.
// ----------------------------------------------------------------------------
float movingAverage(const float *buf) {
  if (bufCount == 0) return 0.0f;
  float s = 0.0f;
  for (int k = 0; k < bufCount; k++) s += buf[k];
  return s / bufCount;
}

// ----------------------------------------------------------------------------
// 10. Медіанний фільтр — медіана останніх N зразків.
//     Сортується копія буфера (сортування вставками: N = 10, тому O(N^2)
//     цілком прийнятно і не потребує додаткової пам'яті).
//     Стійкий до різких викидів — одиничний спайк відкидається повністю.
// ----------------------------------------------------------------------------
float median(const float *buf) {
  if (bufCount == 0) return 0.0f;
  float tmp[FILTER_N];
  for (int k = 0; k < bufCount; k++) tmp[k] = buf[k];
  for (int k = 1; k < bufCount; k++) {          // сортування вставками
    float key = tmp[k];
    int j = k - 1;
    while (j >= 0 && tmp[j] > key) { tmp[j + 1] = tmp[j]; j--; }
    tmp[j + 1] = key;
  }
  if (bufCount % 2 == 1) return tmp[bufCount / 2];
  return 0.5f * (tmp[bufCount / 2 - 1] + tmp[bufCount / 2]);
}

// ----------------------------------------------------------------------------
// 11. Модель похибки датчика (накладається на «істинне» значення з потенціометра)
//     raw = true * gain + offset + шум + дрейф, кожен SPIKE_EVERY-й зразок × 3
// ----------------------------------------------------------------------------
float distortVoltage(float trueV, uint32_t n) {
  float noise = (random(-1000, 1001) / 1000.0f) * NOISE_AMP_V;          // ±1.5 В
  float drift = DRIFT_AMP_V * sin(2.0f * PI * (n * SAMPLE_PERIOD_MS / 1000.0f)
                                  / DRIFT_PERIOD_S);                     // дрейф ~2 хв
  float v = trueV * V_GAIN + V_OFFSET + noise + drift;
  if (n > 0 && n % SPIKE_EVERY == 0) { v *= SPIKE_GAIN; spikesSeen++; }  // викид
  return v;
}

float distortCurrent(float trueI, uint32_t n) {
  float noise = (random(-1000, 1001) / 1000.0f) * NOISE_AMP_I;           // ±0.6 А
  float i = trueI * I_GAIN + I_OFFSET + noise;
  if (n > 0 && n % SPIKE_EVERY == 0) i *= SPIKE_GAIN;
  return i;
}

// ----------------------------------------------------------------------------
// 12. Класифікація стану та побудова маски алертів
// ----------------------------------------------------------------------------
uint32_t buildAlerts(float v, float i, float p) {
  uint32_t a = 0;
  if (v < V_MIN_ALERT) a |= ALERT_V_LOW;
  if (v > V_MAX_ALERT) a |= ALERT_V_HIGH;
  if (i > I_MAX_ALERT) a |= ALERT_I_HIGH;
  if (p > P_MAX_ALERT) a |= ALERT_P_HIGH;
  return a;
}

const char* statusText(uint32_t alerts) {
  if (alerts == 0)                return "NORM";
  if (alerts & ALERT_V_LOW)       return "V_LOW";
  if (alerts & ALERT_V_HIGH)      return "V_HIGH";
  if (alerts & ALERT_I_HIGH)      return "I_HIGH";
  return "P_HIGH";
}

// ----------------------------------------------------------------------------
// 13. Формування JSON-повідомлення для MQTT.
//     Структура — як у ПР-1, розширена полями етапів обробки
//     (voltage_raw / voltage_cal / voltage_filt), щоб на сервері було видно,
//     що саме дала обробка на рівні приладів.
// ----------------------------------------------------------------------------
void publishTelemetry(float vRaw, float vCal, float vFilt,
                      float iRaw, float iCal, float iFilt,
                      float power, uint32_t alerts) {
  JsonDocument doc;
  doc["device_id"]    = DEVICE_ID;
  doc["timestamp"]    = millis() / 1000;        // у ПР-1 — секунди від старту
  doc["voltage_raw"]  = roundf(vRaw  * 100) / 100.0f;
  doc["voltage_cal"]  = roundf(vCal  * 100) / 100.0f;
  doc["voltage_filt"] = roundf(vFilt * 100) / 100.0f;
  doc["voltage"]      = roundf(vFilt * 100) / 100.0f;   // підсумкове значення
  doc["current_raw"]  = roundf(iRaw  * 100) / 100.0f;
  doc["current_cal"]  = roundf(iCal  * 100) / 100.0f;
  doc["current"]      = roundf(iFilt * 100) / 100.0f;
  doc["power"]        = roundf(power * 10)  / 10.0f;
  doc["energy"]       = roundf(energyKWh * 1000) / 1000.0f;
  doc["alerts"]       = alerts;
  doc["rssi"]         = -62;                     // типове значення Wi-Fi у ПР-1

  Serial.print(F("[MQTT] "));
  Serial.print(MQTT_TOPIC);
  Serial.print(F(" <- "));
  serializeJson(doc, Serial);
  Serial.println();
}

// ----------------------------------------------------------------------------
void setup() {
  Serial.begin(115200);
  delay(300);

  analogReadResolution(12);                 // 12 біт: 0..4095
  analogSetAttenuation(ADC_11db);           // діапазон входу ADC ≈ 0..3.3 В
  randomSeed(analogRead(PIN_VOLTAGE));      // ініціалізація ГПВЧ від шуму ADC

  Serial.println(F("==============================================================="));
  Serial.println(F(" ПР-2 / Завдання 1: калібрування та фільтрація на рівні приладів"));
  Serial.println(F(" Пристрій: meter001   Топік: iot/electricity/meter001"));
  Serial.println(F(" ADC 12 біт, вибірка 10 Гц, вікно фільтра 10 зразків, публікація 10 с"));
  Serial.print  (F(" Калібровка: V_OFFSET=")); Serial.print(V_OFFSET);
  Serial.print  (F(" В, V_GAIN="));            Serial.print(V_GAIN);
  Serial.print  (F(", I_OFFSET="));            Serial.print(I_OFFSET);
  Serial.println(F(" А"));
  Serial.println(F("==============================================================="));
  // Заголовок CSV — рядки нижче можна скопіювати у plot_before_after.py
  Serial.println(F("n,v_raw,v_cal,v_ma,v_med,i_raw,i_cal,i_med,power,status"));

  tSample  = millis();
  tPublish = millis();
}

// ----------------------------------------------------------------------------
void loop() {
  unsigned long now = millis();
  if (now - tSample < SAMPLE_PERIOD_MS) return;   // тримаємо частоту 10 Гц
  tSample = now;

  // --- Крок 1. Зчитування ADC і перетворення у фізичні величини -------------
  int   adcV  = analogRead(PIN_VOLTAGE);
  int   adcI  = analogRead(PIN_CURRENT);
  float trueV = adcV * V_SCALE / ADC_MAX;         // «істинне» значення (положення ручки)
  float trueI = adcI * I_SCALE / ADC_MAX;

  // --- Крок 2. Модель похибки датчика --------------------------------------
  float vRaw = distortVoltage(trueV, sampleNo);
  float iRaw = distortCurrent(trueI, sampleNo);

  // --- Крок 3. Калібрування -------------------------------------------------
  float vCal = calibrate(vRaw, V_OFFSET, V_GAIN);
  float iCal = calibrate(iRaw, I_OFFSET, I_GAIN);

  // --- Крок 4. Фільтрація (обидва фільтри на тому ж буфері) -----------------
  bufPush(vCal, iCal);
  float vMa  = movingAverage(bufV);
  float vMed = median(bufV);
  float iMed = median(bufI);

  // Для публікації беремо МЕДІАНУ: у мережі живлення переважають одиничні
  // кидки (комутація, наведення), і медіана відкидає їх повністю,
  // тоді як ковзне середнє розмазує викид на все вікно.
  float vOut = vMed;
  float iOut = iMed;
  float power = vOut * iOut;                      // активна потужність (cos φ = 1), Вт

  // Накопичення енергії: P[Вт] × 0.1 с → кВт·год
  energyKWh += power * (SAMPLE_PERIOD_MS / 1000.0f) / 3600000.0f;

  uint32_t alerts = buildAlerts(vOut, iOut, power);

  // --- Крок 5. CSV-рядок (для графіків «до/після») --------------------------
  Serial.print(sampleNo);           Serial.print(',');
  Serial.print(vRaw, 3);            Serial.print(',');
  Serial.print(vCal, 3);            Serial.print(',');
  Serial.print(vMa,  3);            Serial.print(',');
  Serial.print(vMed, 3);            Serial.print(',');
  Serial.print(iRaw, 3);            Serial.print(',');
  Serial.print(iCal, 3);            Serial.print(',');
  Serial.print(iMed, 3);            Serial.print(',');
  Serial.print(power, 1);           Serial.print(',');
  Serial.println(statusText(alerts));

  // --- Крок 6. Читабельна таблиця кожні 10 зразків -------------------------
  if (sampleNo % TABLE_EVERY == 0) {
    Serial.println(F("  +-------+-----------+-----------+-----------+-----------+--------+"));
    Serial.println(F("  | канал | сире      | калібр.   | ковз.сер. | медіана   | стан   |"));
    Serial.println(F("  +-------+-----------+-----------+-----------+-----------+--------+"));
    Serial.printf ("  | U, В  | %9.2f | %9.2f | %9.2f | %9.2f | %-6s |\n",
                   vRaw, vCal, vMa, vMed, statusText(alerts));
    Serial.printf ("  | I, А  | %9.2f | %9.2f | %9.2f | %9.2f | %-6s |\n",
                   iRaw, iCal, movingAverage(bufI), iMed, "-");
    Serial.println(F("  +-------+-----------+-----------+-----------+-----------+--------+"));
    Serial.printf ("  P = %.1f Вт, E = %.4f кВт*год, викидів внесено: %u\n",
                   power, energyKWh, spikesSeen);
  }

  // --- Крок 7. Публікація телеметрії раз на 10 с ---------------------------
  if (now - tPublish >= PUBLISH_PERIOD_MS) {
    tPublish = now;
    publishTelemetry(vRaw, vCal, vMed, iRaw, iCal, iMed, power, alerts);
  }

  sampleNo++;
}
