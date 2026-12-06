/*
 * SENTINEL-SAR Prototype V1 — ROVER ESP32 Firmware
 * Supports 2-WAY communication over BOTH:
 *   1) Wired USB Serial (protocol.md 0xAA 0x55 CRC-16)
 *   2) 2-Way nRF24L01 Radio (compact <=32-byte binary packets on 2508 MHz Ch 108)
 *
 * Sensors (MQ2 + DHT11 + 3x HC-SR04):
 *   - MQ2 Analog Out   -> GPIO 34 (use 1k/2k divider if 5V -> max 3.3V!)
 *   - DHT11 Data       -> GPIO 4  (with 10k pull-up to 3.3V)
 *   - US Front         -> TRIG 25, ECHO 26 (1k/2k divider on ECHO)
 *   - US Front-Left    -> TRIG 27, ECHO 14 (1k/2k divider on ECHO)
 *   - US Front-Right   -> TRIG 32, ECHO 33 (1k/2k divider on ECHO)
 *
 * nRF24L01 Wiring (VSPI, 3.3V ONLY + 10uF-100uF cap across VCC/GND!):
 *   - VCC -> 3.3V (NEVER 5V)
 *   - GND -> GND
 *   - CE  -> GPIO 16
 *   - CSN -> GPIO 5
 *   - SCK -> GPIO 18
 *   - MOSI-> GPIO 23
 *   - MISO-> GPIO 19
 *
 * Required Arduino Libraries:
 *   - DHT sensor library (Adafruit) + Adafruit Unified Sensor
 *   - RF24 (by TMRh20)
 */

#include <Arduino.h>
#include <SPI.h>
#include <RF24.h>
#include <DHT.h>

// ── Pin Definitions ──────────────────────────────────────────────────────────
#define MQ2_PIN         34
#define DHT_PIN          4
#define DHT_TYPE     DHT11

#define US_FRONT_TRIG   25
#define US_FRONT_ECHO   26
#define US_LEFT_TRIG    27
#define US_LEFT_ECHO    14
#define US_RIGHT_TRIG   32
#define US_RIGHT_ECHO   33

#define NRF_CE_PIN      16
#define NRF_CSN_PIN      5

// ── Protocol Constants ───────────────────────────────────────────────────────
#define SOF0             0xAA
#define SOF1             0x55
#define PROTO_VER        0x01
#define MSG_HEARTBEAT    0x01
#define MSG_DRIVE_CMD    0x02
#define MSG_SW_STOP      0x03
#define MSG_TELEMETRY    0x10

#define WATCHDOG_MS      500
#define TELEMETRY_MS     200  // 5 Hz telemetry
#define DHT_INTERVAL_MS 2000

// nRF24L01 2-way pipes & channel (Ch 108 = 2508 MHz, above Wi-Fi Ch 1-11)
const uint8_t PIPE_CMD[6]   = "SNT01"; // Ground -> Rover
const uint8_t PIPE_TELEM[6] = "SNT02"; // Rover  -> Ground

struct __attribute__((packed)) NrfCmdPacket {
  uint8_t  magic;        // 0xAA
  uint8_t  msg_type;     // 0x01 HB, 0x02 DRIVE, 0x03 SW_STOP
  uint16_t seq;
  int16_t  linear_x1000;
  int16_t  angular_x1000;
  uint8_t  crc8;
};

struct __attribute__((packed)) NrfTelemPacket {
  uint8_t  magic;        // 0xAA
  uint8_t  msg_type;     // 0x10
  uint16_t seq;
  uint16_t mq2_raw;
  int16_t  temp_x10;
  int16_t  hum_x10;
  uint16_t us_front_mm;
  uint16_t us_left_mm;
  uint16_t us_right_mm;
  uint8_t  flags;        // bit0: watchdog, bit1: dht_ok, bit2: usF, bit3: usL, bit4: usR
  uint8_t  crc8;
};

DHT dht(DHT_PIN, DHT_TYPE);
RF24 radio(NRF_CE_PIN, NRF_CSN_PIN);
bool nrfReady = false;

uint16_t txSeq = 0;
unsigned long lastHeartbeatMs = 0;
unsigned long lastTelemetryMs = 0;
unsigned long lastDhtMs = 0;
bool watchdogTripped = false;

float cmdLinear = 0.0f;
float cmdAngular = 0.0f;

float cachedTempC = NAN;
float cachedHumPct = NAN;
bool dhtHealthy = false;

// ── CRC Helpers ──────────────────────────────────────────────────────────────
uint8_t crc8_calc(const uint8_t *data, size_t len) {
  uint8_t crc = 0x00;
  for (size_t i = 0; i < len; i++) {
    crc ^= data[i];
    for (uint8_t b = 0; b < 8; b++) {
      crc = (crc & 0x80) ? ((crc << 1) ^ 0x07) : (crc << 1);
    }
  }
  return crc;
}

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
  uint8_t buf[600];
  memcpy(buf, hdr, 6);
  if (len > 0 && payload != nullptr) memcpy(buf + 6, payload, len);
  uint16_t crc = crc16_ccitt(buf, 6 + len);

  Serial.write(SOF0);
  Serial.write(SOF1);
  Serial.write(buf, 6 + len);
  Serial.write(crc & 0xFF);
  Serial.write((crc >> 8) & 0xFF);
}

// ── Ultrasonic Helper ────────────────────────────────────────────────────────
bool readUltrasonicM(uint8_t trigPin, uint8_t echoPin, float &outMeters) {
  digitalWrite(trigPin, LOW);
  delayMicroseconds(2);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);
  unsigned long dur = pulseIn(echoPin, HIGH, 25000);
  if (dur == 0) return false;
  outMeters = (dur * 0.000343f) * 0.5f;
  return (outMeters >= 0.02f && outMeters <= 4.0f);
}

void applyDriveCommand(float lin, float ang) {
  cmdLinear = constrain(lin, -1.0f, 1.0f);
  cmdAngular = constrain(ang, -1.0f, 1.0f);
  lastHeartbeatMs = millis();
  watchdogTripped = false;
  // TODO: Map cmdLinear / cmdAngular to your 6WD motor driver PWM pins here
}

void applyStop() {
  cmdLinear = 0.0f;
  cmdAngular = 0.0f;
  // TODO: Zero motor PWM outputs here
}

// ── Process Wired USB Serial Commands ────────────────────────────────────────
uint8_t rxBuf[256];
size_t rxLen = 0;

void processSerialRx() {
  while (Serial.available() && rxLen < sizeof(rxBuf)) {
    rxBuf[rxLen++] = (uint8_t)Serial.read();
  }
  while (rxLen >= 8) {
    if (rxBuf[0] != SOF0 || rxBuf[1] != SOF1) {
      memmove(rxBuf, rxBuf + 1, --rxLen);
      continue;
    }
    uint8_t ver = rxBuf[2];
    uint8_t msgType = rxBuf[3];
    uint16_t len = (uint16_t)rxBuf[6] | ((uint16_t)rxBuf[7] << 8);
    if (ver != PROTO_VER || len > 200) {
      memmove(rxBuf, rxBuf + 2, rxLen -= 2);
      continue;
    }
    size_t total = 2 + 6 + len + 2;
    if (rxLen < total) break;

    uint16_t expectedCrc = (uint16_t)rxBuf[8 + len] | ((uint16_t)rxBuf[9 + len] << 8);
    if (crc16_ccitt(rxBuf + 2, 6 + len) == expectedCrc) {
      if (msgType == MSG_HEARTBEAT) {
        lastHeartbeatMs = millis();
        watchdogTripped = false;
      } else if (msgType == MSG_DRIVE_CMD && len == 8) {
        float lin, ang;
        memcpy(&lin, rxBuf + 8, 4);
        memcpy(&ang, rxBuf + 12, 4);
        applyDriveCommand(lin, ang);
      } else if (msgType == MSG_SW_STOP) {
        applyStop();
      }
      memmove(rxBuf, rxBuf + total, rxLen -= total);
    } else {
      memmove(rxBuf, rxBuf + 2, rxLen -= 2);
    }
  }
}

// ── Process 2-Way nRF24L01 Commands ──────────────────────────────────────────
void processNrfRx() {
  if (!nrfReady) return;
  while (radio.available()) {
    NrfCmdPacket pkt;
    radio.read(&pkt, sizeof(pkt));
    if (pkt.magic != 0xAA) continue;
    if (crc8_calc((const uint8_t *)&pkt, sizeof(pkt) - 1) != pkt.crc8) continue;

    if (pkt.msg_type == MSG_HEARTBEAT) {
      lastHeartbeatMs = millis();
      watchdogTripped = false;
    } else if (pkt.msg_type == MSG_DRIVE_CMD) {
      applyDriveCommand(pkt.linear_x1000 / 1000.0f, pkt.angular_x1000 / 1000.0f);
    } else if (pkt.msg_type == MSG_SW_STOP) {
      applyStop();
    }
  }
}

void setup() {
  Serial.begin(115200);
  dht.begin();

  pinMode(US_FRONT_TRIG, OUTPUT); pinMode(US_FRONT_ECHO, INPUT);
  pinMode(US_LEFT_TRIG,  OUTPUT); pinMode(US_LEFT_ECHO,  INPUT);
  pinMode(US_RIGHT_TRIG, OUTPUT); pinMode(US_RIGHT_ECHO, INPUT);

  if (radio.begin()) {
    radio.setChannel(108);              // 2508 MHz (above Wi-Fi Ch 1-11)
    radio.setDataRate(RF24_250KBPS);    // Maximum range
    radio.setPALevel(RF24_PA_HIGH);     // Use RF24_PA_LOW if powering without 10uF cap
    radio.setRetries(3, 5);
    radio.openWritingPipe(PIPE_TELEM);
    radio.openReadingPipe(1, PIPE_CMD);
    radio.startListening();
    nrfReady = true;
  }

  lastHeartbeatMs = millis();
}

void loop() {
  unsigned long now = millis();
  processSerialRx();
  processNrfRx();

  // Safety watchdog: zero motor commands if both Serial & nRF heartbeats stop
  if (now - lastHeartbeatMs > WATCHDOG_MS) {
    applyStop();
    watchdogTripped = true;
  }

  // Update DHT11 every 2 seconds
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

  // Send Telemetry at 5 Hz over BOTH USB Serial and nRF24L01
  if (now - lastTelemetryMs >= TELEMETRY_MS) {
    lastTelemetryMs = now;
    txSeq++;

    uint16_t mq2Raw = (uint16_t)analogRead(MQ2_PIN);
    float dFront = 0.0f, dLeft = 0.0f, dRight = 0.0f;
    bool okFront = readUltrasonicM(US_FRONT_TRIG, US_FRONT_ECHO, dFront);
    delay(15);
    bool okLeft  = readUltrasonicM(US_LEFT_TRIG,  US_LEFT_ECHO,  dLeft);
    delay(15);
    bool okRight = readUltrasonicM(US_RIGHT_TRIG, US_RIGHT_ECHO, dRight);

    // 1) Transmit over nRF24L01 (18-byte compact packet)
    if (nrfReady) {
      NrfTelemPacket pkt;
      pkt.magic = 0xAA;
      pkt.msg_type = MSG_TELEMETRY;
      pkt.seq = txSeq;
      pkt.mq2_raw = mq2Raw;
      pkt.temp_x10 = dhtHealthy ? (int16_t)(cachedTempC * 10.0f) : INT16_MIN;
      pkt.hum_x10  = dhtHealthy ? (int16_t)(cachedHumPct * 10.0f) : INT16_MIN;
      pkt.us_front_mm = okFront ? (uint16_t)(dFront * 1000.0f) : 0xFFFF;
      pkt.us_left_mm  = okLeft  ? (uint16_t)(dLeft * 1000.0f)  : 0xFFFF;
      pkt.us_right_mm = okRight ? (uint16_t)(dRight * 1000.0f) : 0xFFFF;
      pkt.flags = (watchdogTripped ? 0x01 : 0x00)
                | (dhtHealthy ? 0x02 : 0x00)
                | (okFront ? 0x04 : 0x00)
                | (okLeft  ? 0x08 : 0x00)
                | (okRight ? 0x10 : 0x00);
      pkt.crc8 = crc8_calc((const uint8_t *)&pkt, sizeof(pkt) - 1);

      radio.stopListening();
      radio.write(&pkt, sizeof(pkt));
      radio.startListening();
    }

    // 2) Also send over USB Serial (if connected directly for bench testing)
    char json[512];
    char dhtStr[96];
    if (dhtHealthy) {
      snprintf(dhtStr, sizeof(dhtStr), "{\"temperature_c\":%.1f,\"humidity_pct\":%.1f,\"health\":\"OK\"}", cachedTempC, cachedHumPct);
    } else {
      snprintf(dhtStr, sizeof(dhtStr), "{\"temperature_c\":null,\"humidity_pct\":null,\"health\":\"FAULT\"}");
    }
    char usF[16], usL[16], usR[16];
    if (okFront) snprintf(usF, sizeof(usF), "%.3f", dFront); else strcpy(usF, "null");
    if (okLeft)  snprintf(usL, sizeof(usL), "%.3f", dLeft);  else strcpy(usL, "null");
    if (okRight) snprintf(usR, sizeof(usR), "%.3f", dRight); else strcpy(usR, "null");

    int n = snprintf(
      json, sizeof(json),
      "{\"esp32_state\":\"%s\",\"mq2\":{\"raw\":%u,\"health\":\"OK\"},\"dht11\":%s,"
      "\"ultrasonics\":["
        "{\"id\":\"us_front\",\"label\":\"Front\",\"distance_m\":%s,\"health\":\"%s\"},"
        "{\"id\":\"us_front_left\",\"label\":\"Front-Left\",\"distance_m\":%s,\"health\":\"%s\"},"
        "{\"id\":\"us_front_right\",\"label\":\"Front-Right\",\"distance_m\":%s,\"health\":\"%s\"}"
      "]}",
      watchdogTripped ? "WATCHDOG_TIMEOUT" : "OK",
      mq2Raw, dhtStr,
      usF, okFront ? "OK" : "FAULT",
      usL, okLeft  ? "OK" : "FAULT",
      usR, okRight ? "OK" : "FAULT"
    );
    if (n > 0 && n < (int)sizeof(json)) {
      sendSerialFrame(MSG_TELEMETRY, txSeq, (const uint8_t *)json, (uint16_t)n);
    }
  }
}
