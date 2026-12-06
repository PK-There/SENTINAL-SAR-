from __future__ import annotations

import time
from typing import Any, Optional

import numpy as np

from app.adapters.base import RobotAdapter
from app.models import (
    ControlMode,
    DegradedLevel,
    LinkTelemetry,
    MotorTelemetry,
    Pose,
    Telemetry,
)

ROS2_TOPICS = ["/odom", "/imu", "/scan", "/robot_pose", "/survivor_candidates"]


class Ros2BridgeAdapter(RobotAdapter):
    """
    Optional ROS 2 bridge adapter (/odom, /imu, /scan, /robot_pose, /survivor_candidates).
    ROS 2 is optional and never required; degrades gracefully if rclpy is absent.
    """

    is_simulated: bool = False

    def __init__(self) -> None:
        self.rclpy_available = False
        self._node = None
        self._pose = Pose(t=time.time(), x=0.0, y=0.0, yaw=0.0, source="slam", confidence=None)
        self._latest_scan: list[dict[str, float]] = []
        self._ros_candidates: list[dict[str, Any]] = []
        try:
            import rclpy  # type: ignore  # noqa: F401
            self.rclpy_available = True
        except ImportError:
            self.rclpy_available = False

    async def start(self) -> None:
        if not self.rclpy_available:
            return
        # Real rclpy node initialisation would subscribe to ROS2_TOPICS here when rclpy is installed.

    async def stop(self) -> None:
        if self._node is not None:
            try:
                self._node.destroy_node()
            except Exception:
                pass

    async def set_velocity(self, linear: float, angular: float, seq: int) -> None:
        return

    async def software_stop(self) -> None:
        return

    async def get_pose(self) -> Pose:
        return self._pose

    async def get_telemetry(self) -> Telemetry:
        state = "ROS2_READY" if self.rclpy_available else "Not connected (ROS 2 optional)"
        return Telemetry(
            t=time.time(),
            mode=ControlMode.TELEOPERATION,
            degraded_level=DegradedLevel.FULL,
            battery_pct=None,
            battery_v=None,
            link=LinkTelemetry(wifi="Local Wi-Fi", rc="Not measured"),
            heartbeat_age_ms=None,
            motors=[MotorTelemetry(index=i, rpm=None, current_a=None, fault=None) for i in range(6)],
            esp32_state=state,
            hardware_estop="Hardware - not software-monitored",
            sensor_health={"ros2_bridge": "OK" if self.rclpy_available else "NOT_INSTALLED"},
            temps={},
            simulated=False,
        )

    async def get_sensor_cues(self) -> dict[str, Any]:
        return {
            "t": time.time(),
            "simulated": False,
            "ros2_available": self.rclpy_available,
            "topics": ROS2_TOPICS,
            "lidar": {"health": "NOT_CONNECTED", "ranges": self._latest_scan, "min_front_m": None},
            "ros_candidates": self._ros_candidates,
        }

    async def get_camera_frame(self, camera_id: str) -> Optional[np.ndarray]:
        return None
