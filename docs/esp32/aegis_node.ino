/*
  AEGIS Smart Predictive Maintenance Node — ESP32 Firmware v2.1 (DSP + Push-to-Learn Baseline)
  --------------------------------------------------------------------------------------------
  Hardware (VIT Chennai Kit + Optional I2C Accelerometer):
    - ACS712 Current Sensor  -> GPIO 34 (ADC1_CH6) via 1kΩ + 1kΩ 5V->3.3V resistor divider
    - YF-S201 Water Flow     -> GPIO 27 (Hardware Interrupt, RISING) via 1kΩ divider / pull-up
    - DHT22 Temp & Humidity  -> GPIO 4  (10kΩ pull-up to 3.3V recommended)
    - LDR Photoresistor      -> GPIO 35 (ADC1_CH7)
    - MQ-2 Gas / Smoke       -> GPIO 32 (ADC1_CH4)
    - MPU6050 Accelerometer  -> GPIO 21 (SDA), GPIO 22 (SCL) [Optional — auto-detected on boot]
    - Status LED / Alert LED -> GPIO 26 / Buzzer -> GPIO 25
    - BOOT Button (Push-to-Learn Baseline) -> GPIO 0 (Hold 3 seconds to capture 30s baseline)

  Fill in WIFI_SSID / WIFI_PASS / DEVICE_ID / INGEST_KEY / ENDPOINT in docs/esp32/secrets.h.
*/

#include <math.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <DHT.h>
#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>

// Credentials live in gitignored docs/esp32/secrets.h (copy from secrets.example.h)
#if __has_include("secrets.h")
  #include "secrets.h"
#else
  #define WIFI_SSID   "YOUR_WIFI"
  #define WIFI_PASS   "YOUR_PASSWORD"
  #define DEVICE_ID   "aegis-node-01"
  #define INGEST_KEY  "PASTE_INGEST_KEY_HERE"
#endif

// Default Supabase Edge Function endpoint (or override to Flask http://<PC_IP>:5000/api/sensor-data)
#ifndef ENDPOINT
  #define ENDPOINT    "https://btyehwpavsnpakpcluji.supabase.co/functions/v1/ingest-telemetry"
#endif
#define ASSET_TAG   "AHU-03"
#define RATED_RPM   1750.0f

#define DHT_PIN      4
#define DHT_TYPE     DHT22
#define ACS_PIN      34
#define LDR_PIN      35
#define MQ2_PIN      32
#define FLOW_PIN     27
#define BUZZER_PIN   25
#define LED_PIN      26
#define BOOT_PIN     0

const unsigned long POST_INTERVAL_MS     = 10000UL;
const unsigned long CAL_POST_INTERVAL_MS = 2000UL;
const unsigned long CAL_HOLD_MS          = 3000UL;
const unsigned long CAL_WINDOW_MS        = 30000UL;

// ACS712-20A (0.100 V/A) stepped down from 5V to <=3.3V via symmetrical 1kΩ + 1kΩ divider (scale=2.0)
const float ACS_SENSITIVITY    = 0.100f;
const float ACS_DIVIDER_SCALE  = 2.0f;
float acsZeroPinV              = 1.25f;

const float FLOW_PULSES_PER_LITRE = 450.0f;

// 256-point burst at 512 Hz gives 2.0 Hz frequency resolution across 0..256 Hz Nyquist
const int   FFT_N = 256;
const float TARGET_SAMPLE_HZ = 512.0f;
const unsigned long SAMPLE_PERIOD_US = (unsigned long)(1000000.0f / TARGET_SAMPLE_HZ);

DHT dht(DHT_PIN, DHT_TYPE);
Adafruit_MPU6050 mpu;
bool hasMpu = false;

volatile unsigned long flowPulseCount = 0;
unsigned long lastFlowCalcMs = 0;
unsigned long lastPostMs = 0;
unsigned long bootPressedSinceMs = 0;
unsigned long calibratingUntilMs = 0;

void IRAM_ATTR onFlowPulse() {
  flowPulseCount++;
}

// In-place radix-2 Cooley-Tukey FFT
void computeFFT(float* vReal, float* vImag, int n) {
  int j = 0;
  for (int i = 0; i < n; i++) {
    if (i < j) {
      float tr = vReal[i]; vReal[i] = vReal[j]; vReal[j] = tr;
      float ti = vImag[i]; vImag[i] = vImag[j]; vImag[j] = ti;
    }
    int m = n >> 1;
    while (m >= 1 && j >= m) {
      j -= m;
      m >>= 1;
    }
    j += m;
  }

  for (int size = 2; size <= n; size <<= 1) {
    int half = size >> 1;
    float angleStep = -2.0f * PI / (float)size;
    for (int i = 0; i < n; i += size) {
      for (int k = 0; k < half; k++) {
        float angle = angleStep * k;
        float wr = cosf(angle);
        float wi = sinf(angle);
        int idxEven = i + k;
        int idxOdd  = idxEven + half;
        float tr = wr * vReal[idxOdd] - wi * vImag[idxOdd];
        float ti = wr * vImag[idxOdd] + wi * vReal[idxOdd];
        vReal[idxOdd]  = vReal[idxEven] - tr;
        vImag[idxOdd]  = vImag[idxEven] - ti;
        vReal[idxEven] += tr;
        vImag[idxEven] += ti;
      }
    }
  }
}

void tareAcsZeroOffset() {
  double sumMv = 0.0;
  const int nTare = 200;
  for (int i = 0; i < nTare; i++) {
    sumMv += (double)analogReadMilliVolts(ACS_PIN);
    delay(2);
  }
  acsZeroPinV = (float)(sumMv / (double)nTare) / 1000.0f;
  Serial.printf("[CAL] Auto-tared ACS712 baseline pin voltage: %.4f V (with %.1fx divider)\n", acsZeroPinV, ACS_DIVIDER_SCALE);
}

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("[WIFI] Connecting");
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
  }
  Serial.printf("\n[WIFI] Connected. IP: %s\n", WiFi.localIP().toString().c_str());
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(BOOT_PIN, INPUT_PULLUP);
  pinMode(FLOW_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(FLOW_PIN), onFlowPulse, RISING);

  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);

  dht.begin();
  Wire.begin(21, 22);
  Wire.setClock(400000);

  if (mpu.begin()) {
    hasMpu = true;
    mpu.setAccelerometerRange(MPU6050_RANGE_8_G);
    mpu.setFilterBandwidth(MPU6050_BAND_260_HZ);
    Serial.println("[DSP] MPU6050 attached (256-pt FFT @ 512 Hz ready).");
  } else {
    hasMpu = false;
    Serial.println("[WARN] MPU6050 not detected on GPIO 21/22 — running 4-sensor electrical/thermal/flow mode.");
  }

  tareAcsZeroOffset();
  connectWifi();
  lastFlowCalcMs = millis();
}

void readVibrationDSP(float& outVelMmS, float& outCrest, float& outDomHz, float& outBpfoRms) {
  float raw[FFT_N];
  float vReal[FFT_N];
  float vImag[FFT_N];

  double sumVal = 0.0;
  unsigned long burstStartUs = micros();
  unsigned long nextTick = burstStartUs;

  for (int i = 0; i < FFT_N; i++) {
    while ((long)(micros() - nextTick) < 0) {
      // Wait for precise deterministic sampling tick
    }
    nextTick += SAMPLE_PERIOD_US;

    sensors_event_t a, g, temp;
    mpu.getEvent(&a, &g, &temp);
    float mag = sqrtf(
      a.acceleration.x * a.acceleration.x +
      a.acceleration.y * a.acceleration.y +
      a.acceleration.z * a.acceleration.z
    );
    raw[i] = mag;
    sumVal += mag;
  }

  unsigned long elapsedUs = micros() - burstStartUs;
  float actualSampleHz = (elapsedUs > 0)
    ? ((float)FFT_N * 1000000.0f / (float)elapsedUs)
    : TARGET_SAMPLE_HZ;

  float meanVal = (float)(sumVal / FFT_N);
  double sumSq = 0.0;
  float peakAccel = 0.0f;

  for (int i = 0; i < FFT_N; i++) {
    float ac = raw[i] - meanVal;
    float absAc = fabsf(ac);
    if (absAc > peakAccel) peakAccel = absAc;
    sumSq += (double)ac * (double)ac;

    // Hann window
    float hann = 0.5f * (1.0f - cosf((2.0f * PI * i) / (float)(FFT_N - 1)));
    vReal[i] = ac * hann;
    vImag[i] = 0.0f;
  }

  float rmsAccel = sqrtf((float)(sumSq / FFT_N));
  outCrest = (rmsAccel > 0.001f) ? (peakAccel / rmsAccel) : 1.0f;

  computeFFT(vReal, vImag, FFT_N);

  float binHz = actualSampleHz / (float)FFT_N;
  float maxMag = 0.0f;
  int maxIdx = 1;
  double velMsSum = 0.0;

  // Frequency-domain velocity integration (10 Hz .. 0.45*Fs)
  for (int i = 1; i < FFT_N / 2; i++) {
    float freq = i * binHz;
    float mag = sqrtf(vReal[i] * vReal[i] + vImag[i] * vImag[i]) / (FFT_N * 0.25f);
    if (mag > maxMag) {
      maxMag = mag;
      maxIdx = i;
    }
    if (freq >= 10.0f && freq <= actualSampleHz * 0.45f) {
      float binVelRmsMmS = (mag * 0.70710678f) * (1000.0f / (2.0f * PI * freq));
      velMsSum += (double)binVelRmsMmS * (double)binVelRmsMmS;
    }
  }
  outDomHz = maxIdx * binHz;
  outVelMmS = sqrtf((float)velMsSum);

  // Compute BPFO bearing passband RMS (2.6x .. 4.2x rotational shaft Hz)
  float shaftHz = RATED_RPM / 60.0f;
  float bpfoLow  = fmaxf(40.0f, shaftHz * 2.6f);
  float bpfoHigh = fmaxf(bpfoLow + 20.0f, shaftHz * 4.2f);
  double bpfoSqSum = 0.0;
  int bpfoCount = 0;

  for (int i = 1; i < FFT_N / 2; i++) {
    float freq = i * binHz;
    if (freq >= bpfoLow && freq <= bpfoHigh) {
      float mag = sqrtf(vReal[i] * vReal[i] + vImag[i] * vImag[i]) / (FFT_N * 0.25f);
      bpfoSqSum += (double)mag * (double)mag;
      bpfoCount++;
    }
  }
  outBpfoRms = (bpfoCount > 0) ? sqrtf((float)(bpfoSqSum / bpfoCount)) : 0.0f;
}

float readCurrentA() {
  double sqSum = 0.0;
  const int samples = 400;
  for (int i = 0; i < samples; i++) {
    float vPin = (float)analogReadMilliVolts(ACS_PIN) / 1000.0f;
    float amps = ((vPin - acsZeroPinV) * ACS_DIVIDER_SCALE) / ACS_SENSITIVITY;
    sqSum += (double)amps * (double)amps;
    delayMicroseconds(250);
  }
  return sqrtf((float)(sqSum / samples));
}

float readFlowLpm() {
  unsigned long now = millis();
  unsigned long dtMs = now - lastFlowCalcMs;
  if (dtMs == 0) return 0.0f;
  noInterrupts();
  unsigned long pulses = flowPulseCount;
  flowPulseCount = 0;
  interrupts();
  lastFlowCalcMs = now;
  float minutes = (float)dtMs / 60000.0f;
  return (pulses / FLOW_PULSES_PER_LITRE) / minutes;
}

void checkBootCalibrationButton(unsigned long now) {
  if (digitalRead(BOOT_PIN) == LOW) {
    if (bootPressedSinceMs == 0) {
      bootPressedSinceMs = now;
    } else if ((now - bootPressedSinceMs) >= CAL_HOLD_MS && now >= calibratingUntilMs) {
      calibratingUntilMs = now + CAL_WINDOW_MS;
      Serial.println("[CAL] Push-to-Learn triggered! Recording 30s healthy baseline...");
      tone(BUZZER_PIN, 1800, 120);
    }
  } else {
    bootPressedSinceMs = 0;
  }
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();

  unsigned long now = millis();
  checkBootCalibrationButton(now);

  bool inCalMode = (now < calibratingUntilMs);
  unsigned long interval = inCalMode ? CAL_POST_INTERVAL_MS : POST_INTERVAL_MS;
  if (inCalMode) {
    digitalWrite(LED_PIN, ((now / 150) % 2) == 0 ? HIGH : LOW);
  }

  if (now - lastPostMs < interval) {
    delay(20);
    return;
  }
  lastPostMs = now;

  float tempC = dht.readTemperature();
  float humPct = dht.readHumidity();
  if (isnan(tempC)) tempC = 0.0f;   // 0/0 tells AEGIS Hardware Doctor to check GPIO 4
  if (isnan(humPct)) humPct = 0.0f;

  float currentA = readCurrentA();
  float flowLpm  = readFlowLpm();
  int   gasRaw   = analogRead(MQ2_PIN);
  int   lightRaw = analogRead(LDR_PIN);

  float vibMmS = 0.0f, crestFactor = 1.0f, domFreqHz = 0.0f, bpfoRms = 0.0f;
  if (hasMpu) {
    readVibrationDSP(vibMmS, crestFactor, domFreqHz, bpfoRms);
    if (!inCalMode) {
      bool alert = (vibMmS > 2.5f) || (crestFactor > 4.5f) || (tempC > 48.0f) || (currentA > 16.5f);
      digitalWrite(LED_PIN, alert ? HIGH : LOW);
      if (alert) tone(BUZZER_PIN, 2400, 180);
    }
  } else if (!inCalMode) {
    bool alert = (tempC > 48.0f) || (currentA > 16.5f);
    digitalWrite(LED_PIN, alert ? HIGH : LOW);
  }

  char payload[512];
  if (hasMpu) {
    snprintf(
      payload,
      sizeof(payload),
      "{\"device_id\":\"%s\",\"asset\":\"%s\",\"mpu_connected\":true,\"calibration_mode\":%s,"
      "\"temperature\":%.2f,\"humidity\":%.2f,\"vibration\":%.3f,\"current\":%.2f,\"flow\":%.2f,"
      "\"light\":%d,\"gas\":%d,\"crest_factor\":%.3f,\"dominant_freq_hz\":%.2f,\"bpfo_band_rms\":%.4f}",
      DEVICE_ID, ASSET_TAG, inCalMode ? "true" : "false",
      tempC, humPct, vibMmS, currentA, flowLpm, lightRaw, gasRaw, crestFactor, domFreqHz, bpfoRms
    );
  } else {
    snprintf(
      payload,
      sizeof(payload),
      "{\"device_id\":\"%s\",\"asset\":\"%s\",\"mpu_connected\":false,\"calibration_mode\":%s,"
      "\"temperature\":%.2f,\"humidity\":%.2f,\"current\":%.2f,\"flow\":%.2f,\"light\":%d,\"gas\":%d}",
      DEVICE_ID, ASSET_TAG, inCalMode ? "true" : "false",
      tempC, humPct, currentA, flowLpm, lightRaw, gasRaw
    );
  }

  HTTPClient http;
  http.begin(ENDPOINT);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Ingest-Key", INGEST_KEY);

  int code = http.POST(payload);
  Serial.printf("[POST] HTTP %d | %s\n", code, payload);
  http.end();
}
