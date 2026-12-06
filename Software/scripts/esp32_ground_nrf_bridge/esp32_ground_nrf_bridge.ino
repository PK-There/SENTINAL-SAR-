/*
 * SENTINEL-SAR Prototype V1 — GROUND STATION BRIDGE (Arduino Nano / Uno / Mega + nRF24L01 <-> Laptop USB)
 *
 * Plug this Arduino (Nano, Uno, or Mega) into your Windows Laptop via USB.
 * Bridges 2-WAY between nRF24L01 (talking to the Rover ESP32) and SerialESP32Adapter (protocol.md):
 *   - Laptop -> Arduino USB -> nRF24L01 -> Rover ESP32 (Heartbeat, Drive, Software Stop)
 *   - Rover ESP32 -> nRF24L01 -> Arduino USB -> Laptop (MQ2, DHT11, 3x Ultrasonics)
 *
 * AVR-Safe: Uses integer formatting (%d.%d) and small buffers to fit inside Arduino Nano's 2 KB SRAM.
 *
 * nRF24L01 Wiring (3.3V ONLY + 10uF-100uF cap across VCC/GND!):
 *   - VCC  -> 3.3V (NEVER 5V — use an external 3.3V regulator if Nano 3.3V pin is weak)
 *   - GND  -> GND
 *   - CE   -> Pin 9
 *   - CSN  -> Pin 10
 *   - SCK  -> Pin 13 (Nano/Uno)  | Pin 52 (Mega)
 *   - MOSI -> Pin 11 (Nano/Uno)  | Pin 51 (Mega)
 *   - MISO -> Pin 12 (Nano/Uno)  | Pin 50 (Mega)
 *
 * Required Arduino Library:
 *   - RF24 (by TMRh20)
 */

#include <Arduino.h>
#include <SPI.h>
#include <RF24.h>

#define NRF_CE_PIN    9
#define NRF_CSN_PIN  10

#define SOF0             0xAA
#define SOF1             0x55
#define PROTO_VER        0x01
#define MSG_HEARTBEAT    0x01
#define MSG_DRIVE_CMD    0x02
#define MSG_SW_STOP      0x03
#define MSG_TELEMETRY    0x10
#define MSG_FAULT        0x12

#define NRF_LINK_TIMEOUT_MS 800

const uint8_t PIPE_CMD[6]   = "SNT01"; // Ground -> Rover
const uint8_t PIPE_TELEM[6] = "SNT02"; // Rover  -> Ground

struct __attribute__((packed)) NrfCmdPacket {
  uint8_t  magic;        // 0xAA
  uint8_t  msg_type;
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
  uint8_t  flags;
  uint8_t  crc8;
};

RF24 radio(NRF_CE_PIN, NRF_CSN_PIN);
bool nrfReady = false;
unsigned long lastNrfRxMs = 0;
bool linkLostReported = false;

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

uint16_t crc16_step(uint16_t crc, uint8_t byteVal) {
  crc ^= ((uint16_t)byteVal) << 8;
  for (uint8_t b = 0; b < 8; b++) {
    crc = (crc & 0x8000) ? ((crc << 1) ^ 0x1021) : (crc << 1);
  }
  return crc;
}

// Streams protocol.md frame without needing an extra 600-byte RAM copy buffer
void sendSerialFrame(uint8_t msgType, uint16_t seq, const uint8_t *payload, uint16_t len) {
  uint8_t hdr[6] = {
    PROTO_VER, msgType,
    (uint8_t)(seq & 0xFF), (uint8_t)(seq >> 8),
    (uint8_t)(len & 0xFF), (uint8_t)(len >> 8)
  };
  uint16_t crc = 0xFFFF;
  for (uint8_t i = 0; i < 6; i++) crc = crc16_step(crc, hdr[i]);
  for (uint16_t i = 0; i < len; i++) crc = crc16_step(crc, payload[i]);

  Serial.write(SOF0);
  Serial.write(SOF1);
  Serial.write(hdr, 6);
  if (len > 0 && payload != nullptr) Serial.write(payload, len);
  Serial.write(crc & 0xFF);
  Serial.write((crc >> 8) & 0xFF);
}

void forwardCmdToNrf(uint8_t msgType, uint16_t seq, float lin, float ang) {
  if (!nrfReady) return;
  if (lin > 1.0f) lin = 1.0f; else if (lin < -1.0f) lin = -1.0f;
  if (ang > 1.0f) ang = 1.0f; else if (ang < -1.0f) ang = -1.0f;

  NrfCmdPacket pkt;
  pkt.magic = 0xAA;
  pkt.msg_type = msgType;
  pkt.seq = seq;
  pkt.linear_x1000  = (int16_t)(lin * 1000.0f);
  pkt.angular_x1000 = (int16_t)(ang * 1000.0f);
  pkt.crc8 = crc8_calc((const uint8_t *)&pkt, sizeof(pkt) - 1);

  radio.stopListening();
  radio.write(&pkt, sizeof(pkt));
  radio.startListening();
}

// ── Laptop USB Serial RX -> nRF24L01 TX ──────────────────────────────────────
uint8_t rxBuf[64];
size_t rxLen = 0;

void processLaptopSerial() {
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
    uint16_t seq = (uint16_t)rxBuf[4] | ((uint16_t)rxBuf[5] << 8);
    uint16_t len = (uint16_t)rxBuf[6] | ((uint16_t)rxBuf[7] << 8);
    if (ver != PROTO_VER || len > 48) {
      memmove(rxBuf, rxBuf + 2, rxLen -= 2);
      continue;
    }
    size_t total = 2 + 6 + len + 2;
    if (rxLen < total) break;

    uint16_t crc = 0xFFFF;
    for (size_t i = 2; i < 8 + len; i++) crc = crc16_step(crc, rxBuf[i]);
    uint16_t expectedCrc = (uint16_t)rxBuf[8 + len] | ((uint16_t)rxBuf[9 + len] << 8);

    if (crc == expectedCrc) {
      if (msgType == MSG_HEARTBEAT) {
        forwardCmdToNrf(MSG_HEARTBEAT, seq, 0.0f, 0.0f);
      } else if (msgType == MSG_DRIVE_CMD && len == 8) {
        float lin, ang;
        memcpy(&lin, rxBuf + 8, 4);
        memcpy(&ang, rxBuf + 12, 4);
        forwardCmdToNrf(MSG_DRIVE_CMD, seq, lin, ang);
      } else if (msgType == MSG_SW_STOP) {
        forwardCmdToNrf(MSG_SW_STOP, seq, 0.0f, 0.0f);
      }
      memmove(rxBuf, rxBuf + total, rxLen -= total);
    } else {
      memmove(rxBuf, rxBuf + 2, rxLen -= 2);
    }
  }
}

void fmtMmToM(char *out, size_t outSz, bool ok, uint16_t mm) {
  if (!ok || mm == 0xFFFF) {
    strcpy(out, "null");
    return;
  }
  uint16_t whole = mm / 1000;
  uint16_t frac  = mm % 1000;
  snprintf(out, outSz, "%u.%03u", whole, frac);
}

// ── nRF24L01 RX -> Laptop USB Serial TX ──────────────────────────────────────
void processNrfTelemetry() {
  if (!nrfReady) return;
  while (radio.available()) {
    NrfTelemPacket pkt;
    radio.read(&pkt, sizeof(pkt));
    if (pkt.magic != 0xAA || pkt.msg_type != MSG_TELEMETRY) continue;
    if (crc8_calc((const uint8_t *)&pkt, sizeof(pkt) - 1) != pkt.crc8) continue;

    lastNrfRxMs = millis();
    linkLostReported = false;

    bool wdTripped = (pkt.flags & 0x01) != 0;
    bool dhtOk     = (pkt.flags & 0x02) != 0;
    bool usFOk     = (pkt.flags & 0x04) != 0;
    bool usLOk     = (pkt.flags & 0x08) != 0;
    bool usROk     = (pkt.flags & 0x10) != 0;

    char dhtStr[80];
    if (dhtOk) {
      int tW = pkt.temp_x10 / 10, tF = abs(pkt.temp_x10 % 10);
      int hW = pkt.hum_x10  / 10, hF = abs(pkt.hum_x10  % 10);
      snprintf(dhtStr, sizeof(dhtStr),
        "{\"temperature_c\":%d.%d,\"humidity_pct\":%d.%d,\"health\":\"OK\"}",
        tW, tF, hW, hF);
    } else {
      strcpy(dhtStr, "{\"temperature_c\":null,\"humidity_pct\":null,\"health\":\"FAULT\"}");
    }

    char usF[10], usL[10], usR[10];
    fmtMmToM(usF, sizeof(usF), usFOk, pkt.us_front_mm);
    fmtMmToM(usL, sizeof(usL), usLOk, pkt.us_left_mm);
    fmtMmToM(usR, sizeof(usR), usROk, pkt.us_right_mm);

    char json[340];
    int n = snprintf(
      json, sizeof(json),
      "{\"esp32_state\":\"%s\",\"mq2\":{\"raw\":%u,\"health\":\"OK\"},\"dht11\":%s,"
      "\"ultrasonics\":["
        "{\"id\":\"us_front\",\"label\":\"Front\",\"distance_m\":%s,\"health\":\"%s\"},"
        "{\"id\":\"us_front_left\",\"label\":\"Front-Left\",\"distance_m\":%s,\"health\":\"%s\"},"
        "{\"id\":\"us_front_right\",\"label\":\"Front-Right\",\"distance_m\":%s,\"health\":\"%s\"}"
      "]}",
      wdTripped ? "WATCHDOG_TIMEOUT" : "NRF_OK",
      pkt.mq2_raw, dhtStr,
      usF, usFOk ? "OK" : "FAULT",
      usL, usLOk ? "OK" : "FAULT",
      usR, usROk ? "OK" : "FAULT"
    );
    if (n > 0 && n < (int)sizeof(json)) {
      sendSerialFrame(MSG_TELEMETRY, pkt.seq, (const uint8_t *)json, (uint16_t)n);
    }
  }
}

void setup() {
  Serial.begin(115200);
  if (radio.begin()) {
    radio.setChannel(108);              // 2508 MHz (above Wi-Fi Ch 1-11)
    radio.setDataRate(RF24_250KBPS);    // Maximum range
    radio.setPALevel(RF24_PA_HIGH);
    radio.setRetries(3, 5);
    radio.openWritingPipe(PIPE_CMD);
    radio.openReadingPipe(1, PIPE_TELEM);
    radio.startListening();
    nrfReady = true;
  } else {
    const char *err = "NRF24L01_INIT_FAILED";
    sendSerialFrame(MSG_FAULT, 0, (const uint8_t *)err, strlen(err));
  }
  lastNrfRxMs = millis();
}

void loop() {
  processLaptopSerial();
  processNrfTelemetry();

  if (nrfReady && !linkLostReported && (millis() - lastNrfRxMs > NRF_LINK_TIMEOUT_MS)) {
    linkLostReported = true;
    const char *msg = "NRF_LINK_LOST";
    sendSerialFrame(MSG_FAULT, 0, (const uint8_t *)msg, strlen(msg));
  }
}
