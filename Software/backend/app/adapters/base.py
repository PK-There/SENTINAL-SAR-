from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional
import numpy as np

from app.models import Pose, Telemetry


class RobotAdapter(ABC):
    """Interchangeable hardware/simulator robot interface."""

    is_simulated: bool = False

    @abstractmethod
    async def start(self) -> None:
        ...

    @abstractmethod
    async def stop(self) -> None:
        ...

    @abstractmethod
    async def set_velocity(self, linear: float, angular: float, seq: int) -> None:
        ...

    @abstractmethod
    async def software_stop(self) -> None:
        ...

    @abstractmethod
    async def get_pose(self) -> Pose:
        ...

    @abstractmethod
    async def get_telemetry(self) -> Telemetry:
        ...

    @abstractmethod
    async def get_sensor_cues(self) -> dict[str, Any]:
        ...

    @abstractmethod
    async def get_camera_frame(self, camera_id: str) -> Optional[np.ndarray]:
        ...

    async def inject_fault(
        self, fault_type: str, active: bool, target_sensor: Optional[str] = None
    ) -> dict[str, Any]:
        return {"supported": False, "message": "Fault injection is only supported in simulator mode"}

    def get_arena_layout(self) -> Optional[dict[str, Any]]:
        return None
