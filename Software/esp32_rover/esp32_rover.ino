/*
 * SENTINEL-SAR — Rover ESP32 DevKit V1 Firmware (30-Pin)
 * Matches: final esp32 donncections.docx
 *
 * Sensors -> ESP32:
 *   - HC-SR04 Front : TRIG GPIO 13, ECHO GPIO 34 (voltage divider 5V->3.3V)
 *   - HC-SR04 Left  : TRIG GPIO 14, ECHO GPIO 35 (voltage divider 5V->3.3V)
 *   - HC-SR04 Right : TRIG GPIO 23, ECHO GPIO 36 (voltage divider 5V->3.3V)
 *   - MPU6050 IMU   : SDA GPIO 21, SCL GPIO 22 (I2C)
 *   - DHT11         : DATA GPIO 4 (with 10k pull-up to 3.3V)
 *   - MQ2 Gas       : AO GPIO 39 (voltage divider 5V->3.3V)
 *   - NEO-6M GPS    : TX -> ESP32 UART2 RX GPIO 33 (9600 baud)
 *   - FlySky FS-iA10B: iBUS -> ESP32 UART1 RX GPIO 19 (115200 baud)
 *   - nRF24L01 (opt): SCK 12, MOSI 2, MISO 15, CE 1 (conflicts with USB UART0 TX!), CSN 0
 *                     Keep ENABLE_NRF24 = 0 when using USB Serial to Raspberry Pi.
 *
 * Actuators <- ESP32:
 *   - 3x L298N (parallel): IN1=25, IN2=26, IN3=27, IN4=32
 *   - 4x Servo motors    : FL=16, FR=17, RL=18, RR=5
 *
 * Communication:
 *   - USB Serial @ 115200 baud (Raspberry Pi 3B+ or Laptop)
 *   - Framed CRC-16-CCITT (SOF 0xAA 0x55, Proto v1)
 *
 * Required Arduino Libraries:
 *   - DHT sensor library (Adafruit) + Adafruit Unified Sensor
 *   - ESP32Servo
 *   - TinyGPSPlus
 *   - IBusBM (or built-in lightweight iBUS parser included below)
 */

#include <Arduino.h>
#include <Wire.h>
#include <DHT.h>
#include <ESP32Servo.h>
#include <TinyGPSPlus.h>

// Set to 1 ONLY if using nRF24L01 (disconnect during USB upload; GPIO1 = UART0 TX)
#define ENABLE_NRF24 0

// ── Pin Definitions (per final esp32 donncections.docx) ──────────────────────
#define SERVO_FL_PIN     16
#define SERVO_FR_PIN     17
#define SERVO_RL_PIN     18
#define SERVO_RR_PIN      5

#define L298N_IN1        25
#define L298N_IN2        26
#define L298N_IN3        27
#define L298N_IN4        32

#define US_FRONT_TRIG    13
#define US_FRONT_ECHO    34
#define US_LEFT_TRIG     14
#define US_LEFT_ECHO     35
#define US_RIGHT_TRIG    23
#define US_RIGHT_ECHO    36

#define MPU_SDA_PIN      21
#define MPU_SCL_PIN      22
#define MPU6050_ADDR     0x68

#define DHT_PIN           4
#define DHT_TYPE      DHT11
#define MQ2_PIN          39
#define GPS_RX_PIN       33
#define IBUS_RX_PIN      19

// ── Protocol Constants (software/protocol.md) ────────────────────────────────
#define SOF0             0xAA
#define SOF1             0x55
#define PROTO_VER        0x01
#define MSG_HEARTBEAT    0x01
#define MSG_DRIVE_CMD    0x02
#define MSG_SW_STOP      0x03
#define MSG_TELEMETRY    0x10

#define WATCHDOG_MS      500
#define TELEMETRY_MS     200   // 5 Hz telemetry
#define DHT_INTERVAL_MS 2000

// ── Objects & State ──────────────────────────────────────────────────────────
DHT dht(DHT_PIN, DHT_TYPE);
TinyGPSPlus gps;
HardwareSerial gpsSerial(2);   // UART2 for NEO-6M GPS
HardwareSerial ibusSerial(1);  // UART1 for FlySky iBUS

Servo servoFL, servoFR, servoRL, servoRR;

uint16_t txSeq = 0;
unsigned long lastHeartbeatMs = 0;
unsigned long lastTelemetryMs = 0;
unsigned long lastDhtMs = 0;
unsigned long lastImuMs = 0;
bool watchdogTripped = false;

float cmdLinear = 0.0f;
float cmdAngular = 0.0f;

// Cached sensor values
float cachedTempC = NAN;
float cachedHumPct = NAN;
bool dhtHealthy = false;

bool mpuHealthy = false;
float imuAx = 0, imuAy = 0, imuAz = 0;
float imuGx = 0, imuGy = 0, imuGz = 0;
float imuRoll = 0, imuPitch = 0, imuYaw = 0;

// FlySky iBUS channels (1000..2000 us, center 1500)
uint16_t ibusCh[10] = {1500, 1500, 1500, 1500, 1500, 1500, 1500, 1500, 1500, 1500};
unsigned long lastIbusMs = 0;
bool rcOverrideActive = false;

// ── CRC-16-CCITT ─────────────────────────────────────────────────────────────
uint16_t crc16_ccitt(const uint8_t *data, size_t len) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < len; i++) {
    crc ^= ((uint16_t)data[i]) << 8;
    for (uint8_t b = 0; b < 8; b++) {
      crc = (crc & 0x8000) ? ((crc << 1) ^ 0x1021) : (crc << 1);
    }
  }
  return crc;
}

void sendSerialFrame(uint8_t msgType, uint16_t seq, const uint8_t *payload, uint16_t len) {
  uint8_t hdr[6] = {
    PROTO_VER, msgType,
    (uint8_t)(seq & 0xFF), (uint8_t)(seq >> 8),
    (uint8_t)(len & 0xFF), (uint8_t)(len >> 8)
  };
  uint8_t buf[768];
  if (6 + len > sizeof(buf)) return;
  memcpy(buf, hdr, 6);
  if (len > 0 && payload != nullptr) memcpy(buf + 6, payload, len);
  uint16_t crc = crc16_ccitt(buf, 6 + len);

  Serial.write(SOF0);
  Serial.write(SOF1);
  Serial.write(buf, 6 + len);
  Serial.write(crc & 0xFF);
  Serial.write((crc >> 8) & 0xFF);
}

// ── Motor & Servo Control ────────────────────────────────────────────────────
void setMotorChannel(uint8_t inA, uint8_t inB, float speed) {
  // Deadband
  if (fabsf(speed) < 0.08f) {
    digitalWrite(inA, LOW);
    digitalWrite(inB, LOW);
  } else if (speed > 0.0f) {
    digitalWrite(inA, HIGH);
    digitalWrite(inB, LOW);
  } else {
    digitalWrite(inA, LOW);
    digitalWrite(inB, HIGH);
  }
}

void applyDriveCommand(float lin, float ang) {
  cmdLinear = constrain(lin, -1.0f, 1.0f);
  cmdAngular = constrain(ang, -1.0f, 1.0f);

  // Differential drive mix for parallel L298N boards (Left: IN1/IN2, Right: IN3/IN4)
  float leftCmd  = constrain(cmdLinear - cmdAngular, -1.0f, 1.0f);
  float rightCmd = constrain(cmdLinear + cmdAngular, -1.0f, 1.0f);

  setMotorChannel(L298N_IN1, L298N_IN2, leftCmd);
  setMotorChannel(L298N_IN3, L298N_IN4, rightCmd);

  // Subtle steering trim on the 4 servos around 90 deg center
  int steerOffset = (int)(cmdAngular * 25.0f);
  servoFL.write(constrain(90 - steerOffset, 45, 135));
  servoFR.write(constrain(90 - steerOffset, 45, 135));
  servoRL.write(constrain(90 + steerOffset, 45, 135));
  servoRR.write(constrain(90 + steerOffset, 45, 135));
}

void stopMotors() {
  cmdLinear = 0.0f;
  cmdAngular = 0.0f;
  digitalWrite(L298N_IN1, LOW);
  digitalWrite(L298N_IN2, LOW);
  digitalWrite(L298N_IN3, LOW);
  digitalWrite(L298N_IN4, LOW);
  servoFL.write(90);
  servoFR.write(90);
  servoRL.write(90);
  servoRR.write(90);
}

// ── Ultrasonic Helper (sequential trigger to prevent cross-talk) ─────────────
bool readUltrasonicM(uint8_t trigPin, uint8_t echoPin, float &outMeters) {
  digitalWrite(trigPin, LOW);
  delayMicroseconds(2);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);
  unsigned long dur = pulseIn(echoPin, HIGH, 22000);
  if (dur == 0) return false;
  outMeters = (dur * 0.000343f) * 0.5f;
  return (outMeters >= 0.02f && outMeters <= 4.0f);
}

// ── MPU6050 Helper ───────────────────────────────────────────────────────────
void initMPU6050() {
  Wire.begin(MPU_SDA_PIN, MPU_SCL_PIN);
  Wire.beginTransmission(MPU6050_ADDR);
  Wire.write(0x6B); // PWR_MGMT_1
  Wire.write(0x00); // Wake up
  mpuHealthy = (Wire.endTransmission(true) == 0);
}

void readMPU6050() {
  unsigned long now = millis();
  float dt = (lastImuMs == 0) ? 0.02f : (now - lastImuMs) / 1000.0f;
  lastImuMs = now;

  Wire.beginTransmission(MPU6050_ADDR);
  Wire.write(0x3B);
  if (Wire.endTransmission(false) != 0) {
    mpuHealthy = false;
    return;
  }
  if (Wire.requestFrom((uint8_t)MPU6050_ADDR, (uint8_t)14, (uint8_t)true) < 14) {
    mpuHealthy = false;
    return;
  }
  mpuHealthy = true;
  int16_t rawAx = (Wire.read() << 8) | Wire.read();
  int16_t rawAy = (Wire.read() << 8) | Wire.read();
  int16_t rawAz = (Wire.read() << 8) | Wire.read();
  Wire.read(); Wire.read(); // temp
  int16_t rawGx = (Wire.read() << 8) | Wire.read();
  int16_t rawGy = (Wire.read() << 8) | Wire.read();
  int16_t rawGz = (Wire.read() << 8) | Wire.read();

  imuAx = (rawAx / 16384.0f) * 9.80665f;
  imuAy = (rawAy / 16384.0f) * 9.80665f;
  imuAz = (rawAz / 16384.0f) * 9.80665f;
  imuGx = rawGx / 131.0f;
  imuGy = rawGy / 131.0f;
  imuGz = rawGz / 131.0f;

  imuRoll  = atan2f(imuAy, imuAz) * 57.2958f;
  imuPitch = atan2f(-imuAx, sqrtf(imuAy * imuAy + imuAz * imuAz)) * 57.2958f;
  if (fabsf(imuGz) > 0.5f) {
    imuYaw += (imuGz * 0.0174533f) * dt; // radians
  }
}

// ── FlySky iBUS Parser (32-byte frame: 0x20 0x40 + 14x uint16 + checksum) ────
void pollIBus() {
  static uint8_t ibuf[32];
  static uint8_t idx = 0;
  while (ibusSerial.available()) {
    uint8_t b = ibusSerial.read();
    if (idx == 0 && b != 0x20) continue;
    if (idx == 1 && b != 0x40) { idx = 0; continue; }
    ibuf[idx++] = b;
    if (idx == 32) {
      idx = 0;
      uint16_t sum = 0xFFFF;
      for (int i = 0; i < 30; i++) sum -= ibuf[i];
      uint16_t rxSum = ibuf[30] | (ibuf[31] << 8);
      if (sum == rxSum) {
        for (int c = 0; c < 10; c++) {
          ibusCh[c] = ibuf[2 + c * 2] | (ibuf[3 + c * 2] << 8);
        }
        lastIbusMs = millis();
      }
    }
  }

  // CH5 (>1700) or non-centered sticks (CH2 throttle, CH1 steering) trigger RC override
  bool connected = (millis() - lastIbusMs) < 500 && lastIbusMs > 0;
  if (connected) {
    float rcAng = ((int)ibusCh[0] - 1500) / 500.0f;
    float rcLin = ((int)ibusCh[1] - 1500) / 500.0f;
    bool swOverride = (ibusCh[4] > 1700);
    if (swOverride || fabsf(rcLin) > 0.12f || fabsf(rcAng) > 0.12f) {
      rcOverrideActive = true;
      applyDriveCommand(rcLin, -rcAng);
    } else {
      rcOverrideActive = false;
    }
  } else {
    rcOverrideActive = false;
  }
}

// ── Incoming USB Serial Frame Parser ─────────────────────────────────────────
uint8_t rxBuf[256];
size_t rxLen = 0;

void handleCommand(uint8_t msgType, const uint8_t *payload, uint16_t len) {
  if (msgType == MSG_HEARTBEAT) {
    lastHeartbeatMs = millis();
    watchdogTripped = false;
  } else if (msgType == MSG_DRIVE_CMD && len >= 8) {
    lastHeartbeatMs = millis();
    watchdogTripped = false;
    if (!rcOverrideActive) {
      float lin = 0.0f, ang = 0.0f;
      memcpy(&lin, payload, 4);
      memcpy(&ang, payload + 4, 4);
      applyDriveCommand(lin, ang);
    }
  } else if (msgType == MSG_SW_STOP) {
    watchdogTripped = true;
    stopMotors();
  }
}

void pollSerialRx() {
  while (Serial.available()) {
    if (rxLen >= sizeof(rxBuf)) rxLen = 0;
    rxBuf[rxLen++] = Serial.read();
  }

  while (rxLen >= 2) {
    size_t sof = 0;
    bool found = false;
    for (size_t i = 0; i + 1 < rxLen; i++) {
      if (rxBuf[i] == SOF0 && rxBuf[i + 1] == SOF1) {
        sof = i;
        found = true;
        break;
      }
    }
    if (!found) {
      rxLen = 0;
      break;
    }
    if (sof > 0) {
      memmove(rxBuf, rxBuf + sof, rxLen - sof);
      rxLen -= sof;
    }
    if (rxLen < 8) break;
    uint8_t ver = rxBuf[2];
    uint8_t mtype = rxBuf[3];
    uint16_t plen = rxBuf[6] | (rxBuf[7] << 8);
    if (ver != PROTO_VER || plen > 200) {
      memmove(rxBuf, rxBuf + 2, rxLen - 2);
      rxLen -= 2;
      continue;
    }
    size_t total = 2 + 6 + plen + 2;
    if (rxLen < total) break;
    uint16_t expCrc = rxBuf[8 + plen] | (rxBuf[9 + plen] << 8);
    uint16_t actCrc = crc16_ccitt(rxBuf + 2, 6 + plen);
    if (expCrc == actCrc) {
      handleCommand(mtype, rxBuf + 8, plen);
      memmove(rxBuf, rxBuf + total, rxLen - total);
      rxLen -= total;
    } else {
      memmove(rxBuf, rxBuf + 2, rxLen - 2);
      rxLen -= 2;
    }
  }
}

// ── Setup & Loop ─────────────────────────────────────────────────────────────
void setup() {
  Serial.begin(115200);

  pinMode(L298N_IN1, OUTPUT);
  pinMode(L298N_IN2, OUTPUT);
  pinMode(L298N_IN3, OUTPUT);
  pinMode(L298N_IN4, OUTPUT);

  servoFL.attach(SERVO_FL_PIN);
  servoFR.attach(SERVO_FR_PIN);
  servoRL.attach(SERVO_RL_PIN);
  servoRR.attach(SERVO_RR_PIN);
  stopMotors();

  pinMode(US_FRONT_TRIG, OUTPUT); pinMode(US_FRONT_ECHO, INPUT);
  pinMode(US_LEFT_TRIG,  OUTPUT); pinMode(US_LEFT_ECHO,  INPUT);
  pinMode(US_RIGHT_TRIG, OUTPUT); pinMode(US_RIGHT_ECHO, INPUT);

  dht.begin();
  initMPU6050();
  gpsSerial.begin(9600, SERIAL_8N1, GPS_RX_PIN, -1);
  ibusSerial.begin(115200, SERIAL_8N1, IBUS_RX_PIN, -1);

  lastHeartbeatMs = millis();
}

void loop() {
  pollSerialRx();
  pollIBus();

  while (gpsSerial.available()) {
    gps.encode(gpsSerial.read());
  }

  unsigned long now = millis();

  // Watchdog safe-stop when USB host heartbeat stops (unless FlySky RC is actively driving)
  if (!rcOverrideActive && (now - lastHeartbeatMs > WATCHDOG_MS)) {
    if (!watchdogTripped) {
      watchdogTripped = true;
      stopMotors();
    }
  }

  if (now - lastDhtMs >= DHT_INTERVAL_MS) {
    lastDhtMs = now;
    float t = dht.readTemperature();
    float h = dht.readHumidity();
    if (!isnan(t) && !isnan(h)) {
      cachedTempC = t;
      cachedHumPct = h;
      dhtHealthy = true;
    } else {
      dhtHealthy = false;
    }
  }

  if (now - lastTelemetryMs >= TELEMETRY_MS) {
    lastTelemetryMs = now;
    readMPU6050();

    int mq2Raw = analogRead(MQ2_PIN);
    float dF = 0, dL = 0, dR = 0;
    bool okF = readUltrasonicM(US_FRONT_TRIG, US_FRONT_ECHO, dF);
    delay(10); // avoid acoustic cross-talk
    bool okL = readUltrasonicM(US_LEFT_TRIG, US_LEFT_ECHO, dL);
    delay(10);
    bool okR = readUltrasonicM(US_RIGHT_TRIG, US_RIGHT_ECHO, dR);

    char payload[640];
    snprintf(
      payload, sizeof(payload),
      "{\"esp32_state\":\"%s\",\"rc\":\"%s\","
      "\"mq2\":{\"raw\":%d,\"health\":\"OK\"},"
      "\"dht11\":{\"temperature_c\":%s,\"humidity_pct\":%s,\"health\":\"%s\"},"
      "\"ultrasonics\":["
        "{\"id\":\"us_front\",\"label\":\"Front HC-SR04\",\"distance_m\":%s,\"health\":\"%s\"},"
        "{\"id\":\"us_front_left\",\"label\":\"Left HC-SR04\",\"distance_m\":%s,\"health\":\"%s\"},"
        "{\"id\":\"us_front_right\",\"label\":\"Right HC-SR04\",\"distance_m\":%s,\"health\":\"%s\"}"
      "],"
      "\"imu\":{\"ax\":%.2f,\"ay\":%.2f,\"az\":%.2f,\"gx\":%.2f,\"gy\":%.2f,\"gz\":%.2f,"
        "\"roll\":%.1f,\"pitch\":%.1f,\"yaw\":%.3f,\"health\":\"%s\"},"
      "\"gps\":{\"lat\":%s,\"lon\":%s,\"alt_m\":%s,\"satellites\":%lu,\"fix\":%s,\"health\":\"%s\"},"
      "\"pose\":{\"x\":0.0,\"y\":0.0,\"yaw\":%.3f}"
      "}",
      watchdogTripped ? "WATCHDOG_STOP" : "OK",
      rcOverrideActive ? "FLYSKY_OVERRIDE" : ((millis() - lastIbusMs < 500 && lastIbusMs > 0) ? "FLYSKY_OK" : "Not connected"),
      mq2Raw,
      dhtHealthy ? String(cachedTempC, 1).c_str() : "null",
      dhtHealthy ? String(cachedHumPct, 1).c_str() : "null",
      dhtHealthy ? "OK" : "FAULT",
      okF ? String(dF, 2).c_str() : "null", okF ? "OK" : "FAULT",
      okL ? String(dL, 2).c_str() : "null", okL ? "OK" : "FAULT",
      okR ? String(dR, 2).c_str() : "null", okR ? "OK" : "FAULT",
      imuAx, imuAy, imuAz, imuGx, imuGy, imuGz, imuRoll, imuPitch, imuYaw,
      mpuHealthy ? "OK" : "FAULT",
      gps.location.isValid() ? String(gps.location.lat(), 6).c_str() : "null",
      gps.location.isValid() ? String(gps.location.lng(), 6).c_str() : "null",
      gps.altitude.isValid() ? String(gps.altitude.meters(), 1).c_str() : "null",
      (unsigned long)gps.satellites.value(),
      gps.location.isValid() ? "true" : "false",
      gps.charsProcessed() > 10 ? (gps.location.isValid() ? "OK" : "NO_FIX") : "NOT_CONNECTED",
      imuYaw
    );
    sendSerialFrame(MSG_TELEMETRY, ++txSeq, (const uint8_t *)payload, strlen(payload));
  }
}
