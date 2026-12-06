# SENTINEL-SAR ESP32 Serial Protocol (`protocol.md`)

This document specifies the framed binary serial protocol between the Raspberry Pi (or host console) and the ESP32 6WD motor/safety controller.

> **Hardware-first safety note:** The ESP32 watchdog timer, FlySky RC override, and physical latching emergency stop operate independently of this software protocol. Software commands and `MSG_SOFTWARE_STOP` are advisory conveniences and never replace the physical e-stop.

---

## 1. Link Parameters

| Parameter | Value |
|---|---|
| Transport | UART over USB-CDC / TTL serial |
| Default Baud Rate | `115200` (8N1) |
| Byte Order | Little-endian (`<`) |
| Heartbeat Rate | `10 Hz` (100 ms period) |
| Watchdog Timeout (ESP32 side) | Recommended `500 ms` (zeros PWM if host heartbeat missing) |

---

## 2. Frame Layout

Every packet on the wire uses the following framing:

```
+--------+--------+-----+----------+--------+--------+----------------+--------+
| SOF[0] | SOF[1] | VER | MSG_TYPE | SEQ_LO | SEQ_HI | LEN_LO | LEN_HI | PAYLOAD ... | CRC_LO | CRC_HI |
+--------+--------+-----+----------+--------+--------+----------------+--------+
  0xAA     0x55     0x01   1 byte     uint16   uint16     0..1024 bytes    uint16
```

- **SOF**: 2 bytes `0xAA 0x55`
- **VER**: 1 byte protocol version (`0x01`)
- **MSG_TYPE**: 1 byte message identifier
- **SEQ**: `uint16` monotonically wrapping sequence number (`0..65535`) for command ordering & loss detection
- **LEN**: `uint16` payload byte length (`0..1024`)
- **PAYLOAD**: `LEN` bytes (binary struct or UTF-8 JSON depending on `MSG_TYPE`)
- **CRC16**: `uint16` **CRC-16-CCITT** computed over `[VER, MSG_TYPE, SEQ, LEN, PAYLOAD]`
  - Polynomial: `0x1021`
  - Initial value: `0xFFFF`
  - Final XOR: `0x0000` (no reflection)

Frames failing SOF, version, length, or CRC validation are discarded and the parser advances past SOF to resynchronize.

---

## 3. Message Types

### Host -> ESP32

| `MSG_TYPE` | Name | Payload Format | Description |
|---|---|---|---|
| `0x01` | `MSG_HEARTBEAT` | `uint32 host_ms` (4 bytes) | Sent continuously at **10 Hz** to feed ESP32 watchdog |
| `0x02` | `MSG_DRIVE_CMD` | `float32 linear, float32 angular` (8 bytes) | Normalized differential drive command `[-1.0, +1.0]` with command `SEQ` |
| `0x03` | `MSG_SOFTWARE_STOP` | Empty (`LEN=0`) | Software stop convenience command (zeros motor outputs) |

### ESP32 -> Host

| `MSG_TYPE` | Name | Payload Format | Description |
|---|---|---|---|
| `0x10` | `MSG_TELEMETRY` | UTF-8 JSON | Periodic status: `battery_pct`, `battery_v`, `esp32_state`, `rc`, optional `estop_sense`, `motors[6]{index,rpm,current_a,fault}`, `pose{x,y,yaw,confidence}` |
| `0x11` | `MSG_ACK` | `uint16 acked_seq` | Acknowledges receipt of a sequence-numbered command |
| `0x12` | `MSG_FAULT` | UTF-8 text | Asynchronous hardware fault (e.g. `WATCHDOG_TIMEOUT`, `RC_OVERRIDE_ACTIVE`, `MOTOR_OVERCURRENT`) |

---

## 4. Sequence Numbers & Watchdog Behaviour

1. Every `MSG_DRIVE_CMD` increments `SEQ` (`0..65535` wrap-around).
2. If the host stops sending `MSG_HEARTBEAT` for longer than `heartbeat_timeout_ms` (`500 ms` default), both the ESP32 hardware watchdog and the console `SafetySupervisor` independently zero motor commands.
3. If `MSG_DRIVE_CMD` ceases while non-zero velocity was active (`command_timeout_ms`, `400 ms` default), the console commands zero velocity (`deadman` / stale-command timeout) and logs `SAFETY_COMMAND_TIMEOUT` with measured response time.
4. FlySky RC override and the physical latching e-stop cut/override drive power directly at the hardware layer. Unless an isolated digital sense line is wired (`platform.physical_estop.sense_line_connected: true` in `hardware.yaml`), the console displays `"Hardware - not software-monitored"`.
