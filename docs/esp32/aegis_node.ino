/*
  Aegis Facility Operations Engine — ESP32 Condition-Monitoring Node
  -------------------------------------------------------------------
  Hardware: ESP32 DevKit, DHT22, MPU6050, ACS712, YF-S201 water flow,
            LDR, MQ-2, buzzer, status LEDs.

  Features (v2 DSP + Cloud Ready):
    - 400 kHz I2C MPU6050 burst acquisition (128 samples @ 256 Hz, Nyquist 128 Hz)
    - Hann-windowed radix-2 Cooley-Tukey FFT on ESP32 (no external FFT lib needed)
    - Real Dominant Frequency detection (dominant_freq_hz) -> frequency-calibrated mm/s RMS
    - Time-domain Crest Factor (Peak / RMS) for early bearing spall impact detection
    - High-frequency BPFO bearing defect band energy (bpfo_band_rms)
    - Compatible with both Supabase Edge Function (/functions/v1/ingest-telemetry)
      and local Flask gateway (/api/public/ingest) using X-Ingest-Key authentication.

  Fill in WIFI_SSID / WIFI_PASS / DEVICE_ID / INGEST_KEY / ENDPOINT.
  The device ID, ingest key, and endpoint are shown in Settings -> Integration.

  Wiring:
    DHT22 data      -> GPIO 4    (10k pull-up to 3V3)
    MPU6050 SDA/SCL -> GPIO 21 / GPIO 22
    ACS712 out      -> GPIO 34   (analog in, divider to keep <3.3V)
    Flow sensor     -> GPIO 27   (interrupt, pulse counting)
    LDR divider     -> GPIO 35
    MQ-2 analog     -> GPIO 32
    Buzzer          -> GPIO 25
    Status LED      -> GPIO 26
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

// Cloud Supabase URL: "https://btyehwpavsnpakpcluji.supabase.co/functions/v1/ingest-telemetry"
// Local Flask URL:    "http://192.168.1.50:5000/api/public/ingest"
#define ENDPOINT    "https://btyehwpavsnpakpcluji.supabase.co/functions/v1/ingest-telemetry"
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

const unsigned long POST_INTERVAL_MS = 10000UL;
const float ACS_SENSITIVITY = 0.100f;
const float ACS_ZERO_V      = 2.5f;
const float FLOW_PULSES_PER_LITRE = 450.0f;

// FFT configuration: power of 2 burst over 400 kHz I2C
const int   FFT_N = 128;
const float TARGET_SAMPLE_HZ = 256.0f;
const unsigned long SAMPLE_PERIOD_US = (unsigned long)(1000000.0f / TARGET_SAMPLE_HZ);

DHT dht(DHT_PIN, DHT_TYPE);
Adafruit_MPU6050 mpu;

volatile unsigned long flowPulses = 0;
unsigned long lastPost = 0;

void IRAM_ATTR onFlowPulse() { flowPulses++; }

struct VibrationMetrics {
  float rmsMmS;
  float crestFactor;
  float dominantFreqHz;
  float bpfoBandMmS;
};

// In-place radix-2 iterative Cooley-Tukey FFT on real/imag arrays of length n (power of 2).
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

  for (int len = 2; len <= n; len <<= 1) {
    float angle = -2.0f * PI / (float)len;
    float wLenCos = cosf(angle);
    float wLenSin = sinf(angle);
    int halfLen = len >> 1;

    for (int i = 0; i < n; i += len) {
      float wCos = 1.0f;
      float wSin = 0.0f;
      for (int k = 0; k < halfLen; k++) {
        int evenIdx = i + k;
        int oddIdx  = i + k + halfLen;
        float tRe = wCos * vReal[oddIdx] - wSin * vImag[oddIdx];
        float tIm = wCos * vImag[oddIdx] + wSin * vReal[oddIdx];

        vReal[oddIdx]  = vReal[evenIdx] - tRe;
        vImag[oddIdx]  = vImag[evenIdx] - tIm;
        vReal[evenIdx] += tRe;
        vImag[evenIdx] += tIm;

        float nextCos = wCos * wLenCos - wSin * wLenSin;
        wSin = wCos * wLenSin + wSin * wLenCos;
        wCos = nextCos;
      }
    }
  }
}

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    digitalWrite(LED_PIN, !digitalRead(LED_PIN));
  }
  digitalWrite(LED_PIN, HIGH);
}

void setup() {
  Serial.begin(115200);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(LED_PIN, OUTPUT);
  pinMode(FLOW_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(FLOW_PIN), onFlowPulse, RISING);

  dht.begin();
  Wire.begin();
  Wire.setClock(400000); // 400 kHz fast-mode I2C for clean vibration burst rate
  if (!mpu.begin()) {
    Serial.println("MPU6050 not found");
  } else {
    mpu.setAccelerometerRange(MPU6050_RANGE_4_G);
    mpu.setFilterBandwidth(MPU6050_BAND_260_HZ);
  }

  connectWifi();
}

// Measures vibration RMS velocity (mm/s), Crest Factor, dominant FFT peak Hz, and 3.2x BPFO band RMS.
VibrationMetrics readVibrationDSP() {
  float raw[FFT_N];
  float vReal[FFT_N];
  float vImag[FFT_N];

  double sumVal = 0.0;
  unsigned long burstStartUs = micros();
  unsigned long nextSampleUs = burstStartUs;

  for (int i = 0; i < FFT_N; i++) {
    while ((long)(micros() - nextSampleUs) < 0) {
      // Wait for uniform sampling tick
    }
    nextSampleUs += SAMPLE_PERIOD_US;

    sensors_event_t a, g, t;
    mpu.getEvent(&a, &g, &t);
    float mag = sqrtf(a.acceleration.x * a.acceleration.x +
                      a.acceleration.y * a.acceleration.y +
                      a.acceleration.z * a.acceleration.z);
    raw[i] = mag;
    sumVal += (double)mag;
  }

  unsigned long elapsedUs = micros() - burstStartUs;
  float actualSampleHz = (elapsedUs > 0)
    ? ((float)FFT_N * 1000000.0f / (float)elapsedUs)
    : TARGET_SAMPLE_HZ;

  float meanVal = (float)(sumVal / FFT_N);
  double sumSq = 0.0;
  float peakAbs = 0.0f;

  for (int i = 0; i < FFT_N; i++) {
    float ac = raw[i] - meanVal; // Remove DC gravity baseline accurately
    sumSq += (double)ac * ac;
    float absAc = fabsf(ac);
    if (absAc > peakAbs) peakAbs = absAc;

    // Apply Hann window to minimize FFT spectral leakage
    float hann = 0.5f * (1.0f - cosf((2.0f * PI * i) / (float)(FFT_N - 1)));
    vReal[i] = ac * hann;
    vImag[i] = 0.0f;
  }

  float rmsAccel = sqrtf((float)(sumSq / FFT_N));
  float crestFactor = (rmsAccel > 0.001f) ? (peakAbs / rmsAccel) : 1.0f;

  computeFFT(vReal, vImag, FFT_N);

  float binHz = actualSampleHz / (float)FFT_N;
  float maxMag = 0.0f;
  float dominantFreqHz = (RATED_RPM / 60.0f); // Fallback to synchronous 1x RPM

  // Search mechanical vibration bins >= 5 Hz up to Nyquist
  for (int i = 1; i < FFT_N / 2; i++) {
    float freq = i * binHz;
    if (freq < 5.0f) continue;
    float mag = sqrtf(vReal[i] * vReal[i] + vImag[i] * vImag[i]) / (FFT_N * 0.25f);
    if (mag > maxMag) {
      maxMag = mag;
      dominantFreqHz = freq;
    }
  }

  float safeFreq = dominantFreqHz < 10.0f ? 10.0f : dominantFreqHz;
  float rmsMmS = (rmsAccel / (2.0f * PI * safeFreq)) * 1000.0f;

  // Bearing Outer-Race Pass Frequency (BPFO ~ 3.2x shaft speed) band RMS velocity
  float shaftHz = RATED_RPM / 60.0f;
  float bpfoTarget = 3.2f * shaftHz;
  double bpfoSumSq = 0.0;
  int bpfoCount = 0;
  for (int i = 1; i < FFT_N / 2; i++) {
    float freq = i * binHz;
    if (freq >= bpfoTarget * 0.85f && freq <= bpfoTarget * 1.15f) {
      float mag = sqrtf(vReal[i] * vReal[i] + vImag[i] * vImag[i]) / (FFT_N * 0.25f);
      bpfoSumSq += (double)mag * mag;
      bpfoCount++;
    }
  }
  float bpfoAccelRms = (bpfoCount > 0) ? sqrtf((float)(bpfoSumSq / bpfoCount)) : 0.0f;
  float bpfoBandMmS = (bpfoAccelRms / (2.0f * PI * bpfoTarget)) * 1000.0f;

  VibrationMetrics out;
  out.rmsMmS = rmsMmS;
  out.crestFactor = crestFactor;
  out.dominantFreqHz = dominantFreqHz;
  out.bpfoBandMmS = bpfoBandMmS;
  return out;
}

float readCurrentA() {
  const int samples = 500;
  double sumSq = 0;
  for (int i = 0; i < samples; i++) {
    float v = analogRead(ACS_PIN) * (3.3f / 4095.0f);
    float d = v - ACS_ZERO_V;
    sumSq += (double)d * d;
    delayMicroseconds(200);
  }
  float rmsV = sqrtf((float)(sumSq / samples));
  return rmsV / ACS_SENSITIVITY;
}

float readFlowLpm() {
  noInterrupts();
  unsigned long pulses = flowPulses;
  flowPulses = 0;
  interrupts();
  float litres = pulses / FLOW_PULSES_PER_LITRE;
  return litres * (60000.0f / (float)POST_INTERVAL_MS);
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();
  if (millis() - lastPost < POST_INTERVAL_MS) return;
  lastPost = millis();

  float temperature = dht.readTemperature();
  float humidity    = dht.readHumidity();
  VibrationMetrics vib = readVibrationDSP();
  float current     = readCurrentA();
  float flow        = readFlowLpm();
  float light       = analogRead(LDR_PIN) * (1000.0f / 4095.0f);
  float gas         = analogRead(MQ2_PIN) * (1000.0f / 4095.0f);

  if (isnan(temperature)) temperature = 0;
  if (isnan(humidity)) humidity = 0;

  // Local ISO 20816-3 Zone C + impulsive Crest Factor alarm trigger
  bool alarm = vib.rmsMmS > 2.8f || vib.crestFactor > 4.5f || temperature > 52.0f || gas > 300.0f;
  digitalWrite(BUZZER_PIN, alarm ? HIGH : LOW);

  String body = String("{\"device_id\":\"") + DEVICE_ID +
    "\",\"key\":\"" + INGEST_KEY +
    "\",\"asset\":\"" + ASSET_TAG + "\"," +
    "\"crest_factor\":" + String(vib.crestFactor, 2) + "," +
    "\"dominant_freq_hz\":" + String(vib.dominantFreqHz, 2) + "," +
    "\"bpfo_band_rms\":" + String(vib.bpfoBandMmS, 3) + "," +
    "\"readings\":[" +
    "{\"metric\":\"vibration\",\"value\":"        + String(vib.rmsMmS, 3)         + ",\"unit\":\"mm/s\"}," +
    "{\"metric\":\"current\",\"value\":"          + String(current, 3)            + ",\"unit\":\"A\"}," +
    "{\"metric\":\"temperature\",\"value\":"      + String(temperature, 2)        + ",\"unit\":\"C\"}," +
    "{\"metric\":\"humidity\",\"value\":"         + String(humidity, 2)           + ",\"unit\":\"%\"}," +
    "{\"metric\":\"flow\",\"value\":"             + String(flow, 2)               + ",\"unit\":\"L/min\"}," +
    "{\"metric\":\"light\",\"value\":"            + String(light, 1)              + ",\"unit\":\"lux\"}," +
    "{\"metric\":\"gas\",\"value\":"              + String(gas, 1)                + ",\"unit\":\"ppm\"}," +
    "{\"metric\":\"crest_factor\",\"value\":"     + String(vib.crestFactor, 2)    + ",\"unit\":\"ratio\"}," +
    "{\"metric\":\"dominant_freq_hz\",\"value\":" + String(vib.dominantFreqHz, 2) + ",\"unit\":\"Hz\"}," +
    "{\"metric\":\"bpfo_band_rms\",\"value\":"    + String(vib.bpfoBandMmS, 3)    + ",\"unit\":\"mm/s\"}" +
    "]}";

  HTTPClient http;
  http.begin(ENDPOINT);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Ingest-Key", INGEST_KEY);
  int code = http.POST(body);
  Serial.printf("POST -> %d | vib=%.2f mm/s CF=%.2f f=%.1f Hz\n",
                code, vib.rmsMmS, vib.crestFactor, vib.dominantFreqHz);
  http.end();
}
