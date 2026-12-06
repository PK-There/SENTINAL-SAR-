from __future__ import annotations

"""
Lightweight Raspberry Pi Robot Agent for Split Deployment Mode (B).
Handles hardware cameras, serial link to ESP32, telemetry, and optional onboard person detection.
Run with: uvicorn app.agent_main:app --host 0.0.0.0 --port 8001
"""

import asyncio
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel

from app.adapters import Ros2BridgeAdapter, SerialESP32Adapter, SimulatorAdapter
from app.config import load_hardware, load_settings
from app.vision import CameraManager, PersonDetector

settings = load_settings()
hardware = load_hardware()

adapter_type = settings.get("adapter", {}).get("type", "serial_esp32")
if adapter_type == "simulator":
    adapter = SimulatorAdapter(hardware)
elif adapter_type == "ros2":
    adapter = Ros2BridgeAdapter()
else:
    adapter = SerialESP32Adapter(hardware, heartbeat_hz=float(settings.get("safety", {}).get("heartbeat_hz", 10.0)))

cam_mgr = CameraManager(hardware, stale_frame_ms=float(settings.get("safety", {}).get("stale_frame_ms", 1500)))
detector = PersonDetector(settings.get("detection", {}))
_poll_task = None


async def _agent_loop() -> None:
    while True:
        await cam_mgr.poll_all(adapter)
        if settings.get("detection", {}).get("location") == "onboard":
            feed = next((f for f in cam_mgr.feeds.values() if f.enabled), None)
            if feed and feed.last_frame is not None:
                detector.process_frame(feed.last_frame, adapter.is_simulated)
        await asyncio.sleep(0.05)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _poll_task
    await adapter.start()
    _poll_task = asyncio.create_task(_agent_loop())
    try:
        yield
    finally:
        if _poll_task:
            _poll_task.cancel()
        await adapter.stop()


app = FastAPI(title="SENTINEL-SAR Pi Robot Agent", version="0.1.0", lifespan=lifespan)


class AgentDriveReq(BaseModel):
    linear: float
    angular: float
    seq: int = 0


@app.get("/agent/health")
async def agent_health() -> dict[str, Any]:
    return {
        "ok": True,
        "role": "robot_agent",
        "adapter": type(adapter).__name__,
        "detection_location": settings.get("detection", {}).get("location", "base_station"),
        "detector_fps": detector.measured_fps,
        "detector_latency_ms": detector.last_latency_ms,
    }


@app.get("/agent/pose")
async def agent_pose() -> dict[str, Any]:
    return (await adapter.get_pose()).model_dump()


@app.get("/agent/telemetry")
async def agent_telemetry() -> dict[str, Any]:
    return (await adapter.get_telemetry()).model_dump()


@app.get("/agent/cues")
async def agent_cues() -> dict[str, Any]:
    return await adapter.get_sensor_cues()


@app.post("/agent/drive")
async def agent_drive(req: AgentDriveReq) -> dict[str, Any]:
    await adapter.set_velocity(req.linear, req.angular, req.seq)
    return {"ok": True}


@app.post("/agent/software-stop")
async def agent_stop() -> dict[str, Any]:
    await adapter.software_stop()
    return {"ok": True}


@app.get("/agent/camera/{camera_id}.jpg")
async def agent_camera_jpg(camera_id: str) -> Response:
    jpg = cam_mgr.get_latest_jpeg(camera_id)
    if jpg is None:
        raise HTTPException(status_code=404, detail="Frame unavailable")
    return Response(content=jpg, media_type="image/jpeg")
