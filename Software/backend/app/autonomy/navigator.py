from __future__ import annotations

import time
from typing import Any, Optional

from app.models import Pose, Telemetry


class AutonomousNavigator:
    """
    Separate autonomous driving module for SENTINEL-SAR.
    Runs simultaneously in the console loop when SUPERVISED_AUTONOMY is active,
    reading HC-SR04 ultrasonic distances, MPU6050/pose, and YOLO detection boxes
    to drive the rover with configurable autonomy intensity (0-100%).
    """

    def __init__(self, settings: dict[str, Any]):
        self._settings = settings
        auto_cfg = settings.get("autonomy", {})
        self.autonomy_level: int = max(0, min(100, int(auto_cfg.get("default_level_pct", 60))))
        self.obstacle_stop_m: float = float(auto_cfg.get("obstacle_stop_m", 0.50))
        self.obstacle_slow_m: float = float(auto_cfg.get("obstacle_slow_m", 1.00))
        self.last_status: str = "Standby (Manual mode)"
        self._turn_dir: float = 1.0
        self._last_dir_switch_t: float = time.time()

    def set_level(self, level_pct: int) -> int:
        self.autonomy_level = max(0, min(100, int(level_pct)))
        return self.autonomy_level

    @staticmethod
    def _extract_ultrasonics(telemetry: Telemetry) -> tuple[Optional[float], Optional[float], Optional[float]]:
        front: Optional[float] = None
        left: Optional[float] = None
        right: Optional[float] = None
        for u in telemetry.ultrasonics:
            if u.health != "OK" or u.distance_m is None:
                continue
            uid = u.id.lower()
            if "front" in uid and "left" not in uid and "right" not in uid:
                front = float(u.distance_m)
            elif "left" in uid:
                left = float(u.distance_m)
            elif "right" in uid:
                right = float(u.distance_m)
        return front, left, right

    def step(
        self,
        telemetry: Telemetry,
        pose: Pose,
        cues: dict[str, Any],
        detection_boxes: list[dict[str, Any]],
    ) -> tuple[float, float, str]:
        """
        Compute (linear, angular, status_note) for the current tick.
        Outputs are normalized in [-1.0, 1.0] and scaled by autonomy_level & speed caps.
        """
        if self.autonomy_level <= 0:
            self.last_status = "Autonomy 0% — holding position"
            return 0.0, 0.0, self.last_status

        # Pause gently if YOLO currently sees a potential human so operator can inspect
        if detection_boxes:
            self.last_status = "Potential human in frame — pausing for operator review"
            return 0.0, 0.0, self.last_status

        scale = self.autonomy_level / 100.0
        max_lin = float(self._settings.get("control", {}).get("max_linear_speed_pct", 60)) / 100.0
        max_ang = float(self._settings.get("control", {}).get("max_angular_speed_pct", 60)) / 100.0

        front, left, right = self._extract_ultrasonics(telemetry)

        # Fallback to LiDAR min_front_m if ultrasonics aren't reporting
        lidar = cues.get("lidar")
        if front is None and isinstance(lidar, dict) and lidar.get("health") == "OK" and lidar.get("min_front_m") is not None:
            front = float(lidar["min_front_m"])

        now = time.time()
        if now - self._last_dir_switch_t > 8.0:
            self._last_dir_switch_t = now
            self._turn_dir *= -1.0

        # 1. Obstacle avoidance
        if front is not None and front < self.obstacle_stop_m:
            # Turn toward whichever side has more clearance
            if left is not None and right is not None:
                turn = 0.85 if left > right else -0.85
            else:
                turn = 0.85 * self._turn_dir
            self.last_status = f"Obstacle ahead ({front:.2f}m) — turning clear"
            return 0.0, round(turn * max_ang * scale, 3), self.last_status

        # 2. Side clearance steering
        steer = 0.0
        if left is not None and left < self.obstacle_slow_m:
            steer -= 0.45 * (1.0 - left / self.obstacle_slow_m)
        if right is not None and right < self.obstacle_slow_m:
            steer += 0.45 * (1.0 - right / self.obstacle_slow_m)

        # 3. Forward cruise (slows down smoothly as front obstacle approaches)
        cruise = 0.65
        if front is not None and front < self.obstacle_slow_m:
            ratio = max(0.2, (front - self.obstacle_stop_m) / max(0.1, self.obstacle_slow_m - self.obstacle_stop_m))
            cruise *= ratio
            self.last_status = f"Cautious cruise ({front:.2f}m clear) @ {self.autonomy_level}%"
        else:
            self.last_status = f"Autonomous patrol @ {self.autonomy_level}%"

        lin = round(max(-1.0, min(1.0, cruise * max_lin * scale)), 3)
        ang = round(max(-1.0, min(1.0, steer * max_ang * scale)), 3)
        return lin, ang, self.last_status
