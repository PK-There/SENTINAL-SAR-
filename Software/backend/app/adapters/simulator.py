from __future__ import annotations

import asyncio
import math
import random
import threading
import time
from typing import Any, Optional

import cv2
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


class SimulatorAdapter(RobotAdapter):
    """
    2D SAR arena simulator with kinematics, mannequin camera rendering,
    noisy optional sensor cues, and fault injection.
    All records produced carry simulated=True.
    """

    is_simulated: bool = True

    def __init__(self, hardware_cfg: dict[str, Any]):
        self._hardware_cfg = hardware_cfg
        self._lock = threading.RLock()
        self._running = False
        self._task: Optional[asyncio.Task[None]] = None

        # Arena dimensions in meters (0..12 x, 0..10 y)
        self.arena_width_m = 12.0
        self.arena_height_m = 10.0

        # Obstacles [x1, y1, x2, y2] axis-aligned boxes
        self.obstacles: list[tuple[float, float, float, float]] = [
            (3.2, 0.0, 3.6, 3.8),   # interior wall with doorway above y=3.8
            (3.2, 5.4, 3.6, 10.0),  # doorway gap from y=3.8 to y=5.4
            (6.8, 2.5, 7.4, 6.2),   # collapsed pillar / block
            (8.6, 6.8, 10.2, 7.3),  # barrier
        ]

        # Simulated mannequins (potential survivors) in arena
        self.mannequins: list[dict[str, Any]] = [
            {"id": "sim-mannequin-1", "x": 5.3, "y": 4.5, "height_m": 1.65, "label": "Mannequin A"},
            {"id": "sim-mannequin-2", "x": 9.8, "y": 4.2, "height_m": 1.65, "label": "Mannequin B"},
        ]

        # Rover state
        self.x = 1.4
        self.y = 4.6
        self.yaw = 0.0  # radians, facing +X toward the doorway
        self.rover_radius_m = 0.28
        self.cmd_linear = 0.0
        self.cmd_angular = 0.0
        self.last_cmd_t = time.time()

        # Telemetry state
        self.battery_pct = 86.0
        self.battery_v = 12.2
        self.esp32_state = "SIM_OK"
        self.last_heartbeat_t = time.time()
        self.pause_to_listen = False

        # Fault flags
        self.faults: dict[str, bool] = {
            "wifi_loss": False,
            "rc_loss": False,
            "sensor_dropout": False,
            "motor_stall": False,
            "low_battery": False,
            "heartbeat_timeout": False,
            "false_sensor_signal": False,
        }
        self.dropout_sensor: Optional[str] = "camera"

        # Simulated SLAM occupancy grid (0.25m resolution -> 48x40)
        self.grid_res_m = 0.25
        self.grid_w = int(self.arena_width_m / self.grid_res_m)
        self.grid_h = int(self.arena_height_m / self.grid_res_m)
        self.occupancy_grid = np.full((self.grid_h, self.grid_w), -1, dtype=np.int8)

    def update_hardware_cfg(self, hardware_cfg: dict[str, Any]) -> None:
        with self._lock:
            self._hardware_cfg = hardware_cfg

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._sim_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _sim_loop(self) -> None:
        dt = 0.05  # 20 Hz simulation tick
        while self._running:
            t0 = time.time()
            self._step(dt, t0)
            await asyncio.sleep(dt)

    def _collides(self, nx: float, ny: float) -> bool:
        r = self.rover_radius_m
        if nx - r < 0.05 or nx + r > self.arena_width_m - 0.05:
            return True
        if ny - r < 0.05 or ny + r > self.arena_height_m - 0.05:
            return True
        for x1, y1, x2, y2 in self.obstacles:
            cx = max(x1, min(nx, x2))
            cy = max(y1, min(ny, y2))
            if (nx - cx) ** 2 + (ny - cy) ** 2 < r ** 2:
                return True
        return False

    def _step(self, dt: float, now: float) -> None:
        with self._lock:
            if not self.faults["heartbeat_timeout"]:
                self.last_heartbeat_t = now

            eff_lin = self.cmd_linear
            eff_ang = self.cmd_angular
            if self.faults["motor_stall"]:
                eff_lin *= 0.25
            if self.pause_to_listen:
                eff_lin = 0.0
                eff_ang = 0.0

            # Max physical sim speed ~0.75 m/s linear, 1.4 rad/s angular
            v = eff_lin * 0.75
            w = eff_ang * 1.4

            new_yaw = (self.yaw + w * dt + math.pi) % (2 * math.pi) - math.pi
            nx = self.x + v * math.cos(new_yaw) * dt
            ny = self.y + v * math.sin(new_yaw) * dt

            if not self._collides(nx, ny):
                self.x = nx
                self.y = ny
                self.yaw = new_yaw
            elif not self._collides(nx, self.y):
                self.x = nx
                self.yaw = new_yaw
            elif not self._collides(self.x, ny):
                self.y = ny
                self.yaw = new_yaw
            else:
                self.yaw = new_yaw

            # Gentle simulated battery discharge when driving
            if not self.faults["low_battery"]:
                drain = (0.002 + 0.006 * (abs(eff_lin) + abs(eff_ang))) * dt
                self.battery_pct = max(25.0, self.battery_pct - drain)
                self.battery_v = round(10.8 + (self.battery_pct / 100.0) * 1.8, 2)
            else:
                self.battery_pct = 14.0
                self.battery_v = 10.5

            # Update SLAM grid if lidar & slam enabled
            sensors = self._hardware_cfg.get("sensors", {})
            lidar_cfg = sensors.get("lidar", {})
            if lidar_cfg.get("enabled") and lidar_cfg.get("slam_enabled"):
                self._update_slam_grid()

    def _raycast(self, ox: float, oy: float, angle: float, max_range: float = 8.0) -> float:
        step = 0.1
        dist = 0.1
        ca = math.cos(angle)
        sa = math.sin(angle)
        while dist <= max_range:
            px = ox + dist * ca
            py = oy + dist * sa
            if px <= 0.0 or px >= self.arena_width_m or py <= 0.0 or py >= self.arena_height_m:
                return dist
            for x1, y1, x2, y2 in self.obstacles:
                if x1 <= px <= x2 and y1 <= py <= y2:
                    return dist
            dist += step
        return max_range

    def _has_line_of_sight(self, tx: float, ty: float) -> tuple[bool, float]:
        dx = tx - self.x
        dy = ty - self.y
        dist = math.hypot(dx, dy)
        angle = math.atan2(dy, dx)
        hit = self._raycast(self.x, self.y, angle, max_range=dist + 0.2)
        return hit >= dist - 0.15, dist

    def _update_slam_grid(self) -> None:
        max_r = 6.0
        for deg in range(-90, 91, 10):
            ang = self.yaw + math.radians(deg)
            hit = self._raycast(self.x, self.y, ang, max_range=max_r)
            steps = int(hit / self.grid_res_m)
            for s in range(steps):
                px = self.x + (s * self.grid_res_m) * math.cos(ang)
                py = self.y + (s * self.grid_res_m) * math.sin(ang)
                gx = int(px / self.grid_res_m)
                gy = int(py / self.grid_res_m)
                if 0 <= gx < self.grid_w and 0 <= gy < self.grid_h:
                    self.occupancy_grid[gy, gx] = 0
            if hit < max_r - 0.05:
                hx = int((self.x + hit * math.cos(ang)) / self.grid_res_m)
                hy = int((self.y + hit * math.sin(ang)) / self.grid_res_m)
                if 0 <= hx < self.grid_w and 0 <= hy < self.grid_h:
                    self.occupancy_grid[hy, hx] = 100

    async def set_velocity(self, linear: float, angular: float, seq: int) -> None:
        with self._lock:
            self.cmd_linear = max(-1.0, min(1.0, linear))
            self.cmd_angular = max(-1.0, min(1.0, angular))
            self.last_cmd_t = time.time()

    async def software_stop(self) -> None:
        with self._lock:
            self.cmd_linear = 0.0
            self.cmd_angular = 0.0

    async def get_pose(self) -> Pose:
        with self._lock:
            return Pose(
                t=time.time(),
                x=round(self.x, 3),
                y=round(self.y, 3),
                yaw=round(self.yaw, 4),
                source="sim",
                confidence=0.95,
            )

    async def get_telemetry(self) -> Telemetry:
        with self._lock:
            now = time.time()
            hb_age_ms = (now - self.last_heartbeat_t) * 1000.0
            motors = []
            for i in range(6):
                base_rpm = (self.cmd_linear * 90.0) + (self.cmd_angular * (25.0 if i >= 3 else -25.0))
                if self.pause_to_listen:
                    base_rpm = 0.0
                if self.faults["motor_stall"] and i == 2:
                    motors.append(MotorTelemetry(index=i, rpm=0.0, current_a=4.8, fault="STALL_DETECTED"))
                else:
                    curr = round(0.45 + abs(base_rpm) * 0.02 + random.uniform(0.0, 0.05), 2)
                    motors.append(MotorTelemetry(index=i, rpm=round(base_rpm, 1), current_a=curr, fault=None))

            sensors_cfg = self._hardware_cfg.get("sensors", {})
            sensor_health: dict[str, str] = {}
            cam_healthy = not (self.faults["sensor_dropout"] and self.dropout_sensor in (None, "camera"))
            sensor_health["camera"] = "OK" if cam_healthy else "FAULT"
            for name, scfg in sensors_cfg.items():
                if scfg.get("enabled"):
                    if self.faults["sensor_dropout"] and self.dropout_sensor in (None, name):
                        sensor_health[name] = "FAULT"
                    else:
                        sensor_health[name] = "OK"

            active_faults = [k for k, v in self.faults.items() if v]

            # ── Simulated ultrasonic (3 sensors: front, front-left, front-right) ──
            us_cfg = self._hardware_cfg.get("sensors", {}).get("ultrasonic", {})
            us_enabled = us_cfg.get("enabled", False)
            us_readings: list[UltrasonicReading] = []
            if us_enabled:
                dropped_us = self.faults["sensor_dropout"] and self.dropout_sensor in (None, "ultrasonic")
                us_defs = [
                    ("us_front",       "Front",       0.0),
                    ("us_front_left",  "Front-Left",  math.radians(35)),
                    ("us_front_right", "Front-Right", math.radians(-35)),
                ]
                for uid, ulabel, offset_rad in us_defs:
                    if dropped_us:
                        us_readings.append(UltrasonicReading(id=uid, label=ulabel, distance_m=None, health="FAULT"))
                    else:
                        angle = self.yaw + offset_rad
                        raw_d = self._raycast(self.x, self.y, angle, max_range=4.0)
                        d_m = round(raw_d + random.uniform(-0.02, 0.02), 3)
                        us_readings.append(UltrasonicReading(id=uid, label=ulabel, distance_m=max(0.02, d_m), health="OK"))

            # ── Simulated MQ2 Gas Sensor ──────────────────────────────────────────
            mq2_cfg = self._hardware_cfg.get("sensors", {}).get("mq2", {})
            mq2_enabled = mq2_cfg.get("enabled", False)
            if mq2_enabled:
                dropped_mq2 = self.faults["sensor_dropout"] and self.dropout_sensor in (None, "mq2")
                if dropped_mq2:
                    mq2 = MQ2Reading(health="FAULT", state="FAULT", note="Sensor dropout (simulated)")
                else:
                    # Idle baseline ~150 ADC; false signal spikes to 750
                    if self.faults.get("false_sensor_signal"):
                        raw = int(750 + random.uniform(-20, 20))
                    else:
                        raw = int(150 + random.uniform(-15, 15))
                    warn_raw = int(mq2_cfg.get("warn_raw", 400))
                    alarm_raw = int(mq2_cfg.get("alarm_raw", 700))
                    pct = round(min(100.0, (raw / 4095.0) * 100.0), 1)
                    state = "ALARM" if raw >= alarm_raw else ("WARN" if raw >= warn_raw else "OK")
                    mq2 = MQ2Reading(raw=raw, pct=pct, state=state, health="OK", note="SIMULATED gas reading")
            else:
                mq2 = MQ2Reading()

            # ── Simulated DHT11 Temp & Humidity ───────────────────────────────────
            dht11_cfg = self._hardware_cfg.get("sensors", {}).get("dht11", {})
            dht11_enabled = dht11_cfg.get("enabled", False)
            if dht11_enabled:
                dropped_dht = self.faults["sensor_dropout"] and self.dropout_sensor in (None, "dht11")
                if dropped_dht:
                    dht11 = DHT11Reading(health="FAULT")
                else:
                    dht11 = DHT11Reading(
                        temperature_c=round(28.0 + random.uniform(-0.5, 0.5), 1),
                        humidity_pct=round(55.0 + random.uniform(-2.0, 2.0), 1),
                        health="OK",
                    )
            else:
                dht11 = DHT11Reading()

            return Telemetry(
                t=now,
                mode=ControlMode.TELEOPERATION,
                degraded_level=DegradedLevel.FULL,
                battery_pct=round(self.battery_pct, 1),
                battery_v=self.battery_v,
                link=LinkTelemetry(
                    wifi="DISCONNECTED" if self.faults["wifi_loss"] else "SIM_LOCAL_WIFI_OK",
                    rc="LOST" if self.faults["rc_loss"] else "SIM_FLYSKY_STANDBY",
                ),
                heartbeat_age_ms=round(hb_age_ms, 1),
                motors=motors,
                esp32_state="WATCHDOG_TIMEOUT" if self.faults["heartbeat_timeout"] else self.esp32_state,
                hardware_estop="Hardware - not software-monitored",
                sensor_health=sensor_health,
                temps={"esp32_c": 41.2, "pi_cpu_c": 52.4, "driver_c": 48.0 if self.faults["motor_stall"] else 37.5},
                simulated=True,
                active_faults=active_faults,
                pause_to_listen_active=self.pause_to_listen,
                ultrasonics=us_readings,
                mq2=mq2,
                dht11=dht11,
                imu=IMUReading(
                    ax=round(random.uniform(-0.15, 0.15), 2),
                    ay=round(random.uniform(-0.15, 0.15), 2),
                    az=round(9.81 + random.uniform(-0.08, 0.08), 2),
                    gx=round(random.uniform(-0.5, 0.5), 2),
                    gy=round(random.uniform(-0.5, 0.5), 2),
                    gz=round(self.angular_vel * 57.2958, 2),
                    roll=round(random.uniform(-1.0, 1.0), 1),
                    pitch=round(random.uniform(-1.0, 1.0), 1),
                    yaw=round(self.yaw, 3),
                    health="OK",
                ),
                gps=GPSReading(
                    lat=round(18.5204 + self.y * 0.000009, 6),
                    lon=round(73.8567 + self.x * 0.000009, 6),
                    alt_m=560.0,
                    satellites=8,
                    fix=True,
                    health="OK",
                ),
            )

    async def get_sensor_cues(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            sensors_cfg = self._hardware_cfg.get("sensors", {})
            cues: dict[str, Any] = {"t": now, "simulated": True}

            # Find closest mannequin in line of sight
            nearest_los_dist: Optional[float] = None
            nearest_any_dist = 999.0
            for m in self.mannequins:
                los, dist = self._has_line_of_sight(m["x"], m["y"])
                nearest_any_dist = min(nearest_any_dist, dist)
                if los and (nearest_los_dist is None or dist < nearest_los_dist):
                    nearest_los_dist = dist

            false_sig = self.faults["false_sensor_signal"]

            # Thermal FLIR Lepton 3.5 (160x120) - line of sight only ("does not see through walls")
            if sensors_cfg.get("thermal", {}).get("enabled"):
                dropped = self.faults["sensor_dropout"] and self.dropout_sensor in (None, "thermal")
                if dropped:
                    cues["thermal"] = {"health": "FAULT", "score": 0.0, "peak_c": None, "note": "Sensor dropout"}
                elif false_sig:
                    cues["thermal"] = {
                        "health": "OK",
                        "score": 0.72,
                        "peak_c": 36.1,
                        "note": "SIMULATED hot spot (injected false signal)",
                    }
                elif nearest_los_dist is not None and nearest_los_dist < 5.0:
                    score = max(0.2, min(0.95, 1.0 - (nearest_los_dist / 5.5) + random.uniform(-0.05, 0.05)))
                    peak_c = round(35.8 - nearest_los_dist * 0.4 + random.uniform(-0.3, 0.3), 1)
                    cues["thermal"] = {
                        "health": "OK",
                        "score": round(score, 3),
                        "peak_c": peak_c,
                        "note": f"Line-of-sight thermal signature ({peak_c} C) - does not see through walls",
                    }
                else:
                    cues["thermal"] = {
                        "health": "OK",
                        "score": round(random.uniform(0.02, 0.08), 3),
                        "peak_c": round(22.5 + random.uniform(-0.5, 0.5), 1),
                        "note": "Ambient thermal background",
                    }

            # 4-Mic acoustic array with motor-noise gating & pause-to-listen
            if sensors_cfg.get("acoustic", {}).get("enabled"):
                dropped = self.faults["sensor_dropout"] and self.dropout_sensor in (None, "acoustic")
                motors_moving = (abs(self.cmd_linear) + abs(self.cmd_angular)) > 0.05 and not self.pause_to_listen
                if dropped:
                    cues["acoustic"] = {"health": "FAULT", "score": 0.0, "gated": False, "note": "Mic array dropout"}
                elif false_sig:
                    cues["acoustic"] = {
                        "health": "OK",
                        "score": 0.68,
                        "gated": False,
                        "note": "SIMULATED acoustic spike (injected false signal)",
                    }
                elif motors_moving and sensors_cfg["acoustic"].get("motor_noise_gating", True):
                    cues["acoustic"] = {
                        "health": "OK",
                        "score": 0.05,
                        "gated": True,
                        "note": "Motor-noise gating active while driving (use Pause-to-Listen for clean capture)",
                    }
                elif nearest_any_dist < 5.0:
                    score = max(0.15, min(0.9, 1.0 - nearest_any_dist / 5.5 + random.uniform(-0.08, 0.08)))
                    cues["acoustic"] = {
                        "health": "OK",
                        "score": round(score, 3),
                        "gated": False,
                        "note": "Periodic tapping / vocal cue detected (clean window)" if self.pause_to_listen else "Acoustic cue",
                    }
                else:
                    cues["acoustic"] = {"health": "OK", "score": 0.04, "gated": False, "note": "Background noise"}

            # 60 GHz Radar (Experimental - no through-wall claims)
            if sensors_cfg.get("radar", {}).get("enabled"):
                dropped = self.faults["sensor_dropout"] and self.dropout_sensor in (None, "radar")
                if dropped:
                    cues["radar"] = {"health": "FAULT", "score": 0.0, "note": "Radar dropout"}
                elif nearest_los_dist is not None and nearest_los_dist < 4.0:
                    cues["radar"] = {
                        "health": "OK",
                        "score": round(max(0.2, 0.8 - nearest_los_dist * 0.15 + random.uniform(-0.08, 0.08)), 3),
                        "note": "Experimental micro-motion cue (no through-wall claims)",
                    }
                else:
                    cues["radar"] = {"health": "OK", "score": 0.05, "note": "No experimental micro-motion"}

            # SCD41 CO2 (Optional - context only, not a human detector)
            if sensors_cfg.get("co2", {}).get("enabled"):
                dropped = self.faults["sensor_dropout"] and self.dropout_sensor in (None, "co2")
                if dropped:
                    cues["co2"] = {"health": "FAULT", "score": 0.0, "ppm": None, "note": "CO2 dropout"}
                else:
                    base_ppm = 425.0 + (140.0 if (nearest_los_dist is not None and nearest_los_dist < 3.5) else 0.0)
                    if false_sig:
                        base_ppm = 780.0
                    ppm = round(base_ppm + random.uniform(-12.0, 12.0), 1)
                    score = round(min(0.6, max(0.0, (ppm - 420.0) / 500.0)), 3)
                    cues["co2"] = {
                        "health": "OK",
                        "score": score,
                        "ppm": ppm,
                        "note": f"{ppm} ppm (Optional - context only, not a human detector)",
                    }

            # 2D LiDAR obstacle & SLAM
            if sensors_cfg.get("lidar", {}).get("enabled"):
                dropped = self.faults["sensor_dropout"] and self.dropout_sensor in (None, "lidar")
                if dropped:
                    cues["lidar"] = {"health": "FAULT", "ranges": [], "min_front_m": None}
                else:
                    ranges = []
                    min_front = 8.0
                    for deg in range(-90, 91, 5):
                        ang = self.yaw + math.radians(deg)
                        r = round(self._raycast(self.x, self.y, ang, max_range=6.0) + random.uniform(-0.03, 0.03), 2)
                        r = max(0.1, r)
                        px = round(self.x + r * math.cos(ang), 2)
                        py = round(self.y + r * math.sin(ang), 2)
                        ranges.append({"angle_deg": deg, "range_m": r, "x": px, "y": py})
                        if -25 <= deg <= 25 and r < min_front:
                            min_front = r
                    cues["lidar"] = {
                        "health": "OK",
                        "ranges": ranges,
                        "min_front_m": round(min_front, 2),
                    }
                    if sensors_cfg["lidar"].get("slam_enabled"):
                        cues["slam_grid"] = {
                            "resolution_m": self.grid_res_m,
                            "width": self.grid_w,
                            "height": self.grid_h,
                            "data": self.occupancy_grid.tolist(),
                        }

            # IMU
            if sensors_cfg.get("imu", {}).get("enabled"):
                cues["imu"] = {
                    "health": "OK",
                    "yaw_rad": round(self.yaw, 4),
                    "pitch_deg": round(random.uniform(-1.0, 1.0), 2),
                    "roll_deg": round(random.uniform(-1.0, 1.0), 2),
                }

            # GPS (only if enabled; simulator is indoor, so report no-fix or sim lat/lon if enabled)
            if sensors_cfg.get("gps", {}).get("enabled"):
                cues["gps"] = {
                    "health": "NO_FIX",
                    "note": "Indoor arena - no GNSS fix (no indoor GPS localisation)",
                }

            return cues

    def get_visible_mannequins(self, fov_deg: float = 72.0) -> list[dict[str, Any]]:
        """Returns ground-truth simulated mannequins currently within camera FOV and line of sight."""
        with self._lock:
            if self.faults["sensor_dropout"] and self.dropout_sensor in (None, "camera"):
                return []
            half_fov = math.radians(fov_deg / 2.0)
            visible = []
            for m in self.mannequins:
                los, dist = self._has_line_of_sight(m["x"], m["y"])
                if not los or dist > 8.5 or dist < 0.35:
                    continue
                ang = math.atan2(m["y"] - self.y, m["x"] - self.x)
                rel_ang = (ang - self.yaw + math.pi) % (2 * math.pi) - math.pi
                if abs(rel_ang) <= half_fov:
                    visible.append({**m, "dist_m": dist, "rel_angle_rad": rel_ang})
            return visible

    async def get_camera_frame(self, camera_id: str) -> Optional[np.ndarray]:
        with self._lock:
            if self.faults["sensor_dropout"] and self.dropout_sensor in (None, "camera"):
                return None

            w, h = 640, 480
            img = np.zeros((h, w, 3), dtype=np.uint8)
            # Dark concrete floor & ceiling gradient
            img[: h // 2, :] = (32, 36, 42)
            img[h // 2 :, :] = (46, 50, 56)

            # Horizon & floor perspective grid lines
            horizon_y = h // 2
            cv2.line(img, (0, horizon_y), (w, horizon_y), (70, 78, 88), 1)
            for offset in (-260, -160, -80, 0, 80, 160, 260):
                cv2.line(img, (w // 2 + offset // 3, horizon_y), (w // 2 + offset, h), (64, 70, 78), 1)

            # Raycast columns for simple 2.5D wall projection
            fov_rad = math.radians(72.0)
            num_cols = 80
            col_w = w // num_cols
            for i in range(num_cols):
                ray_ang = self.yaw - fov_rad / 2.0 + (i / max(1, num_cols - 1)) * fov_rad
                dist = self._raycast(self.x, self.y, ray_ang, max_range=10.0)
                corr_dist = max(0.3, dist * math.cos(ray_ang - self.yaw))
                wall_h = min(h - 40, int(260.0 / corr_dist))
                y1 = max(0, horizon_y - wall_h // 2)
                y2 = min(h, horizon_y + wall_h // 2)
                shade = max(35, min(140, int(155 - corr_dist * 13)))
                cv2.rectangle(img, (i * col_w, y1), ((i + 1) * col_w, y2), (shade, shade + 4, shade + 8), -1)

            # Render visible mannequins in 2.5D perspective
            for m in self.mannequins:
                los, dist = self._has_line_of_sight(m["x"], m["y"])
                if not los or dist < 0.35 or dist > 9.0:
                    continue
                ang = math.atan2(m["y"] - self.y, m["x"] - self.x)
                rel = (ang - self.yaw + math.pi) % (2 * math.pi) - math.pi
                if abs(rel) > fov_rad / 2.0:
                    continue

                cx = int((0.5 + (rel / fov_rad)) * w)
                person_h = max(32, min(360, int(270.0 / dist)))
                person_w = max(16, int(person_h * 0.38))
                top_y = max(10, horizon_y - person_h // 2)
                bot_y = min(h - 10, horizon_y + person_h // 2)

                # Legs
                leg_top = top_y + int(person_h * 0.52)
                cv2.rectangle(img, (cx - person_w // 3, leg_top), (cx - 2, bot_y), (60, 75, 110), -1)
                cv2.rectangle(img, (cx + 2, leg_top), (cx + person_w // 3, bot_y), (60, 75, 110), -1)
                # Hi-vis orange SAR mannequin torso
                torso_top = top_y + int(person_h * 0.18)
                cv2.rectangle(img, (cx - person_w // 2, torso_top), (cx + person_w // 2, leg_top), (35, 125, 235), -1)
                # Reflective stripe
                stripe_y = torso_top + int((leg_top - torso_top) * 0.45)
                cv2.rectangle(img, (cx - person_w // 2, stripe_y), (cx + person_w // 2, stripe_y + max(3, person_h // 25)), (210, 235, 240), -1)
                # Head
                head_r = max(5, person_h // 11)
                cv2.circle(img, (cx, top_y + head_r), head_r, (150, 175, 205), -1)

            # Telemetry stamp on simulated camera feed (neutral color so it does not match hi-vis orange mask)
            cv2.putText(img, f"SIMULATED FEED [{camera_id}]", (12, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (220, 235, 245), 2)
            cv2.putText(
                img,
                f"Pose x={self.x:.2f}m y={self.y:.2f}m yaw={math.degrees(self.yaw):.0f}deg",
                (12, h - 14),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                (190, 200, 210),
                1,
            )
            return img

    async def inject_fault(
        self, fault_type: str, active: bool, target_sensor: Optional[str] = None
    ) -> dict[str, Any]:
        with self._lock:
            if fault_type == "clear_all":
                for k in self.faults:
                    self.faults[k] = False
                self.dropout_sensor = None
                return {"supported": True, "faults": dict(self.faults)}
            if fault_type in self.faults:
                self.faults[fault_type] = active
                if fault_type == "sensor_dropout":
                    self.dropout_sensor = target_sensor
                if fault_type == "low_battery" and not active:
                    self.battery_pct = 80.0
                    self.battery_v = 12.1
                return {"supported": True, "faults": dict(self.faults)}
            return {"supported": False, "message": f"Unknown fault_type: {fault_type}"}

    def set_pause_to_listen(self, active: bool) -> None:
        with self._lock:
            self.pause_to_listen = active

    def get_arena_layout(self) -> Optional[dict[str, Any]]:
        with self._lock:
            return {
                "width_m": self.arena_width_m,
                "height_m": self.arena_height_m,
                "obstacles": [list(o) for o in self.obstacles],
                "mannequins": [{"id": m["id"], "x": m["x"], "y": m["y"], "label": m["label"]} for m in self.mannequins],
                "simulated": True,
            }
