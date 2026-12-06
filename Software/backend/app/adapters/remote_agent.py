from __future__ import annotations

import time
from typing import Any, Optional

import cv2
import httpx
import numpy as np

from app.adapters.base import RobotAdapter
from app.models import LinkTelemetry, MotorTelemetry, Pose, Telemetry


class RemoteAgentAdapter(RobotAdapter):
    """
    Base-station adapter for Split Deployment Mode (B).
    Connects over local Wi-Fi to the lightweight robot_agent running on the Raspberry Pi.
    """

    is_simulated: bool = False

    def __init__(self, agent_url: str):
        self.agent_url = agent_url.rstrip("/")
        self._client: Optional[httpx.AsyncClient] = None
        self._last_pose = Pose(t=time.time(), x=0.0, y=0.0, yaw=0.0, source="encoders+imu", confidence=None)
        self._connected = False

    async def start(self) -> None:
        self._client = httpx.AsyncClient(base_url=self.agent_url, timeout=1.0)

    async def stop(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    async def set_velocity(self, linear: float, angular: float, seq: int) -> None:
        if not self._client:
            return
        try:
            await self._client.post("/agent/drive", json={"linear": linear, "angular": angular, "seq": seq})
            self._connected = True
        except Exception:
            self._connected = False

    async def software_stop(self) -> None:
        if not self._client:
            return
        try:
            await self._client.post("/agent/software-stop")
        except Exception:
            self._connected = False

    async def get_pose(self) -> Pose:
        if not self._client:
            return self._last_pose
        try:
            r = await self._client.get("/agent/pose")
            r.raise_for_status()
            self._last_pose = Pose(**r.json())
            self._connected = True
        except Exception:
            self._connected = False
        return self._last_pose

    async def get_telemetry(self) -> Telemetry:
        if not self._client:
            return Telemetry(
                t=time.time(),
                link=LinkTelemetry(wifi="Not connected", rc="Not measured"),
                motors=[MotorTelemetry(index=i) for i in range(6)],
                esp32_state="Not connected",
            )
        try:
            r = await self._client.get("/agent/telemetry")
            r.raise_for_status()
            self._connected = True
            return Telemetry(**r.json())
        except Exception:
            self._connected = False
            return Telemetry(
                t=time.time(),
                link=LinkTelemetry(wifi="DISCONNECTED", rc="Not measured"),
                motors=[MotorTelemetry(index=i) for i in range(6)],
                esp32_state="Robot agent unreachable",
                active_faults=["wifi_loss"],
            )

    async def get_sensor_cues(self) -> dict[str, Any]:
        if not self._client:
            return {"t": time.time(), "simulated": False}
        try:
            r = await self._client.get("/agent/cues")
            r.raise_for_status()
            return r.json()
        except Exception:
            return {"t": time.time(), "simulated": False}

    async def get_camera_frame(self, camera_id: str) -> Optional[np.ndarray]:
        if not self._client:
            return None
        try:
            r = await self._client.get(f"/agent/camera/{camera_id}.jpg")
            if r.status_code != 200:
                return None
            arr = np.frombuffer(r.content, dtype=np.uint8)
            return cv2.imdecode(arr, cv2.IMREAD_COLOR)
        except Exception:
            return None
