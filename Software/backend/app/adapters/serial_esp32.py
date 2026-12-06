from __future__ import annotations

import asyncio
import json
import struct
import time
from typing import Any, Optional

import numpy as np

from app.adapters.base import RobotAdapter
from app.models import (
    ControlMode,
    DegradedLevel,
    DHT11Reading,
    GPSReading,
    IMUReading,
    LinkTelemetry,
    MotorTelemetry,
    MQ2Reading,
    Pose,
    Telemetry,
    UltrasonicReading,
)

SOF_BYTES = b"\xAA\x55"
PROTO_VERSION = 1

# Message types (documented in protocol.md)
MSG_HEARTBEAT = 0x01
MSG_DRIVE_CMD = 0x02
MSG_SOFTWARE_STOP = 0x03
MSG_TELEMETRY = 0x10
MSG_ACK = 0x11
MSG_FAULT = 0x12


def crc16_ccitt(data: bytes, init: int = 0xFFFF) -> int:
    crc = init
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def build_frame(msg_type: int, seq: int, payload: bytes = b"") -> bytes:
    header = struct.pack("<BBHH", PROTO_VERSION, msg_type, seq & 0xFFFF, len(payload))
    crc = crc16_ccitt(header + payload)
    return SOF_BYTES + header + payload + struct.pack("<H", crc)


def parse_frames(buffer: bytearray) -> list[tuple[int, int, bytes]]:
    """Extracts all valid CRC-verified frames from a mutable byte buffer."""
    frames: list[tuple[int, int, bytes]] = []
    while True:
        idx = buffer.find(SOF_BYTES)
        if idx < 0:
            buffer.clear()
            break
        if idx > 0:
            del buffer[:idx]
        if len(buffer) < 8:
            break
        ver, msg_type, seq, length = struct.unpack("<BBHH", buffer[2:8])
        if ver != PROTO_VERSION or length > 1024:
            del buffer[:2]
            continue
        total_len = 2 + 6 + length + 2
        if len(buffer) < total_len:
            break
        body = bytes(buffer[2 : 8 + length])
        expected_crc = struct.unpack("<H", buffer[8 + length : total_len])[0]
        actual_crc = crc16_ccitt(body)
        if actual_crc == expected_crc:
            frames.append((msg_type, seq, bytes(buffer[8 : 8 + length])))
            del buffer[:total_len]
        else:
            del buffer[:2]
    return frames


class SerialESP32Adapter(RobotAdapter):
    """
    ESP32 serial adapter using framed CRC-16-CCITT messages, 10 Hz heartbeat,
    and command sequence numbers. Never fabricates telemetry when disconnected.
    """

    is_simulated: bool = False

    def __init__(self, hardware_cfg: dict[str, Any], heartbeat_hz: float = 10.0):
        self._hardware_cfg = hardware_cfg
        self._heartbeat_hz = heartbeat_hz
        self._serial = None
        self._connected = False
        self._running = False
        self._task: Optional[asyncio.Task[None]] = None
        self._rx_buf = bytearray()
        self._seq = 0
        self._last_rx_t: Optional[float] = None
        self._pose = Pose(t=time.time(), x=0.0, y=0.0, yaw=0.0, source="encoders+imu", confidence=None)
        self._telemetry = Telemetry(
            t=time.time(),
            mode=ControlMode.TELEOPERATION,
            degraded_level=DegradedLevel.FULL,
            battery_pct=None,
            battery_v=None,
            link=LinkTelemetry(wifi="Local Wi-Fi", rc="Not measured"),
            heartbeat_age_ms=None,
            motors=[MotorTelemetry(index=i, rpm=None, current_a=None, fault=None) for i in range(6)],
            esp32_state="Not connected",
            hardware_estop="Hardware - not software-monitored",
            sensor_health={},
            temps={},
            simulated=False,
        )

    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFFFF
        return self._seq

    def _try_open(self) -> None:
        try:
            import serial  # type: ignore
        except ImportError:
            self._connected = False
            self._telemetry.esp32_state = "pyserial not installed"
            return

        mc = self._hardware_cfg.get("platform", {}).get("motor_controller", {})
        port = str(mc.get("serial_port", "COM3"))
        baud = int(mc.get("baud_rate", 115200))
        try:
            if "://" in port:
                self._serial = serial.serial_for_url(port, baudrate=baud, timeout=0.02)
            else:
                self._serial = serial.Serial(port, baudrate=baud, timeout=0.02)
            self._connected = True
            self._telemetry.esp32_state = "CONNECTED_AWAITING_TELEMETRY"
        except Exception:
            self._serial = None
            self._connected = False
            self._telemetry.esp32_state = "Not connected"

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._try_open()
        self._task = asyncio.create_task(self._io_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None
        self._connected = False

    async def _io_loop(self) -> None:
        period = 1.0 / max(1.0, self._heartbeat_hz)
        while self._running:
            if not self._connected or self._serial is None:
                await asyncio.sleep(1.0)
                self._try_open()
                continue
            try:
                hb_frame = build_frame(MSG_HEARTBEAT, self._next_seq(), struct.pack("<I", int(time.time() * 1000) & 0xFFFFFFFF))
                self._serial.write(hb_frame)
                waiting = getattr(self._serial, "in_waiting", 0)
                if waiting:
                    self._rx_buf.extend(self._serial.read(waiting))
                    for msg_type, seq, payload in parse_frames(self._rx_buf):
                        self._handle_frame(msg_type, seq, payload)
            except Exception:
                self._connected = False
                self._telemetry.esp32_state = "Not connected"
                self._telemetry.heartbeat_age_ms = None
            await asyncio.sleep(period)

    def _handle_frame(self, msg_type: int, seq: int, payload: bytes) -> None:
        now = time.time()
        self._last_rx_t = now
        if msg_type == MSG_TELEMETRY:
            try:
                data = json.loads(payload.decode("utf-8"))
                self._telemetry.t = now
                self._telemetry.battery_pct = data.get("battery_pct")
                self._telemetry.battery_v = data.get("battery_v")
                self._telemetry.esp32_state = data.get("esp32_state", "OK")
                if "rc" in data:
                    self._telemetry.link.rc = data["rc"]
                if "estop_sense" in data:
                    self._telemetry.hardware_estop = data["estop_sense"]
                if "motors" in data and isinstance(data["motors"], list):
                    self._telemetry.motors = [MotorTelemetry(**m) for m in data["motors"][:6]]
                if "pose" in data and isinstance(data["pose"], dict):
                    p = data["pose"]
                    self._pose = Pose(
                        t=now,
                        x=float(p.get("x", self._pose.x)),
                        y=float(p.get("y", self._pose.y)),
                        yaw=float(p.get("yaw", self._pose.yaw)),
                        source="encoders+imu",
                        confidence=p.get("confidence"),
                    )

                # ── MQ2 Gas Sensor ───────────────────────────────────────────────────
                if "mq2" in data and isinstance(data["mq2"], dict):
                    mq2d = data["mq2"]
                    raw = mq2d.get("raw")
                    pct = round(min(100.0, (raw / 4095.0) * 100.0), 1) if raw is not None else None
                    mq2_cfg = self._hardware_cfg.get("sensors", {}).get("mq2", {})
                    warn_raw = int(mq2_cfg.get("warn_raw", 400))
                    alarm_raw = int(mq2_cfg.get("alarm_raw", 700))
                    if raw is None:
                        state = "FAULT"
                    elif raw >= alarm_raw:
                        state = "ALARM"
                    elif raw >= warn_raw:
                        state = "WARN"
                    else:
                        state = "OK"
                    health = mq2d.get("health", "OK")
                    self._telemetry.mq2 = MQ2Reading(raw=raw, pct=pct, state=state, health=health, note="")

                # ── DHT11 Temperature & Humidity ─────────────────────────────────────
                if "dht11" in data and isinstance(data["dht11"], dict):
                    dht = data["dht11"]
                    self._telemetry.dht11 = DHT11Reading(
                        temperature_c=dht.get("temperature_c"),
                        humidity_pct=dht.get("humidity_pct"),
                        health=dht.get("health", "OK"),
                    )

                # ── Ultrasonic Sensors ───────────────────────────────────────────────
                if "ultrasonics" in data and isinstance(data["ultrasonics"], list):
                    readings = []
                    for us in data["ultrasonics"]:
                        readings.append(UltrasonicReading(
                            id=us.get("id", "unknown"),
                            label=us.get("label", us.get("id", "?")),
                            distance_m=us.get("distance_m"),
                            health=us.get("health", "OK"),
                        ))
                    self._telemetry.ultrasonics = readings

                # ── MPU6050 IMU ──────────────────────────────────────────────────────
                if "imu" in data and isinstance(data["imu"], dict):
                    im = data["imu"]
                    self._telemetry.imu = IMUReading(
                        ax=im.get("ax"),
                        ay=im.get("ay"),
                        az=im.get("az"),
                        gx=im.get("gx"),
                        gy=im.get("gy"),
                        gz=im.get("gz"),
                        roll=im.get("roll"),
                        pitch=im.get("pitch"),
                        yaw=im.get("yaw"),
                        health=im.get("health", "OK"),
                    )

                # ── NEO-6M GPS ───────────────────────────────────────────────────────
                if "gps" in data and isinstance(data["gps"], dict):
                    gp = data["gps"]
                    self._telemetry.gps = GPSReading(
                        lat=gp.get("lat"),
                        lon=gp.get("lon"),
                        alt_m=gp.get("alt_m"),
                        satellites=gp.get("satellites"),
                        fix=bool(gp.get("fix", False)),
                        health=gp.get("health", "OK" if gp.get("fix") else "NO_FIX"),
                    )

            except Exception:
                pass
        elif msg_type == MSG_FAULT:
            try:
                msg = payload.decode("utf-8", errors="replace")
                if msg not in self._telemetry.active_faults:
                    self._telemetry.active_faults.append(msg)
            except Exception:
                pass

    async def set_velocity(self, linear: float, angular: float, seq: int) -> None:
        if not self._connected or self._serial is None:
            return
        payload = struct.pack("<ff", float(linear), float(angular))
        frame = build_frame(MSG_DRIVE_CMD, seq, payload)
        try:
            self._serial.write(frame)
        except Exception:
            self._connected = False

    async def software_stop(self) -> None:
        if not self._connected or self._serial is None:
            return
        frame = build_frame(MSG_SOFTWARE_STOP, self._next_seq(), b"")
        try:
            self._serial.write(frame)
        except Exception:
            self._connected = False

    async def get_pose(self) -> Pose:
        return self._pose

    async def get_telemetry(self) -> Telemetry:
        now = time.time()
        self._telemetry.t = now
        if self._last_rx_t is not None and self._connected:
            self._telemetry.heartbeat_age_ms = round((now - self._last_rx_t) * 1000.0, 1)
        else:
            self._telemetry.heartbeat_age_ms = None
        sense_connected = self._hardware_cfg.get("platform", {}).get("physical_estop", {}).get("sense_line_connected", False)
        if not sense_connected:
            self._telemetry.hardware_estop = "Hardware - not software-monitored"
        return self._telemetry

    async def get_sensor_cues(self) -> dict[str, Any]:
        return {"t": time.time(), "simulated": False}

    async def get_camera_frame(self, camera_id: str) -> Optional[np.ndarray]:
        return None
