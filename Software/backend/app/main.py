from __future__ import annotations

import asyncio
import csv
import io
import json
import math
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import REPO_ROOT
from app.models import (
    CandidateActionRequest,
    ControlMode,
    DriveCommand,
    FaultInjectionRequest,
    LocalisationGroundTruthRequest,
    MissionCreateRequest,
    TestBenchUpdateRequest,
)
from app.services import ConsoleEngine

engine = ConsoleEngine()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await engine.start()
    try:
        yield
    finally:
        await engine.stop()


app = FastAPI(title="SENTINEL-SAR Responder Console", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class LockRequest(BaseModel):
    client_id: str
    action: str = "acquire"  # acquire | release
    force: bool = False


class ModeRequest(BaseModel):
    mode: ControlMode


class SaveMapRequest(BaseModel):
    name: str


class HardwareYamlUpdate(BaseModel):
    raw_yaml: str


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "deployment_mode": engine.settings.get("deployment", {}).get("mode", "all_in_one"),
        "adapter": type(engine.adapter).__name__,
        "simulated": engine.adapter.is_simulated,
    }


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    return engine.get_snapshot_payload()


@app.websocket("/ws/console")
async def ws_console(websocket: WebSocket) -> None:
    await websocket.accept()
    engine.register_ws(websocket)
    try:
        await websocket.send_text(json.dumps(engine.get_snapshot_payload()))
        while True:
            msg = await websocket.receive_text()
            try:
                data = json.loads(msg)
                if data.get("type") == "drive":
                    await engine.handle_drive(
                        client_id=str(data.get("client_id", "ws")),
                        linear=float(data.get("linear", 0.0)),
                        angular=float(data.get("angular", 0.0)),
                        deadman_held=bool(data.get("deadman_held", False)),
                    )
            except Exception:
                pass
    except WebSocketDisconnect:
        pass
    finally:
        engine.unregister_ws(websocket)


# --- Video Feeds & Snapshots ---
@app.get("/api/cameras/{camera_id}/snapshot.jpg")
async def get_camera_snapshot(camera_id: str) -> Response:
    jpg = engine.camera_manager.get_latest_jpeg(camera_id)
    if jpg is None:
        raise HTTPException(status_code=404, detail="Camera frame not available")
    return Response(content=jpg, media_type="image/jpeg")


@app.get("/api/cameras/{camera_id}/mjpeg")
async def get_camera_mjpeg(camera_id: str) -> StreamingResponse:
    async def frame_generator():
        last_sent_t: float | None = None
        while True:
            feed = engine.camera_manager.feeds.get(camera_id)
            jpg = engine.camera_manager.get_latest_jpeg(camera_id)
            if jpg is not None and feed is not None and feed.last_frame_t != last_sent_t:
                last_sent_t = feed.last_frame_t
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"
                )
            await asyncio.sleep(0.03)

    return StreamingResponse(frame_generator(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/api/snapshots/{filename}")
async def get_saved_snapshot(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    fpath = engine.snapshots_dir / safe_name
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return FileResponse(fpath, media_type="image/jpeg")


# --- Control & Safety ---
@app.post("/api/control/lock")
async def control_lock(req: LockRequest) -> dict[str, Any]:
    if req.action == "release":
        released = engine.supervisor.release_lock(req.client_id)
        return {"released": released, "lock_holder_id": engine.supervisor.lock_holder_id}
    acquired, holder = engine.supervisor.acquire_lock(req.client_id, force=req.force)
    if acquired:
        engine.log_event("CONTROL_LOCK_ACQUIRED", req.client_id, f"Control lock held by {holder}")
    return {"acquired": acquired, "lock_holder_id": holder}


@app.post("/api/control/drive")
async def control_drive(cmd: DriveCommand) -> dict[str, Any]:
    return await engine.handle_drive(cmd.client_id, cmd.linear, cmd.angular, cmd.deadman_held)


@app.post("/api/control/software-stop")
async def control_software_stop() -> dict[str, Any]:
    return await engine.handle_software_stop()


@app.post("/api/control/clear-ladder")
async def control_clear_ladder() -> dict[str, Any]:
    ok, msg = await engine.handle_clear_ladder()
    return {"ok": ok, "message": msg, "safety": engine.supervisor.get_status()}


@app.post("/api/control/mode")
async def control_mode(req: ModeRequest) -> dict[str, Any]:
    ok, msg = await engine.handle_mode_change(req.mode)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg, "safety": engine.supervisor.get_status()}


@app.post("/api/control/manual-override")
async def control_manual_override() -> dict[str, Any]:
    return await engine.handle_manual_override()


@app.post("/api/control/autonomy-level")
async def control_autonomy_level(req: dict[str, Any]) -> dict[str, Any]:
    level = int(req.get("level", 60))
    return await engine.handle_autonomy_level(level)


@app.post("/api/sensors/pause-to-listen")
async def pause_to_listen() -> dict[str, Any]:
    return await engine.trigger_pause_to_listen()


# --- Candidate Review ---
@app.post("/api/candidates/{candidate_id}/action")
async def candidate_action(candidate_id: str, req: CandidateActionRequest) -> dict[str, Any]:
    updated = engine.handle_candidate_action(candidate_id, req.action, req.note, req.operator)
    if not updated:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return updated.model_dump()


# --- Simulator Fault Injection ---
@app.post("/api/simulator/fault")
async def simulator_fault(req: FaultInjectionRequest) -> dict[str, Any]:
    res = await engine.adapter.inject_fault(req.fault_type, req.active, req.target_sensor)
    if res.get("supported"):
        engine.log_event(
            "SIM_FAULT_INJECTION",
            "simulator",
            f"Fault '{req.fault_type}' active={req.active}",
            {"fault_type": req.fault_type, "active": req.active, "target_sensor": req.target_sensor},
        )
    return res


# --- Missions, Replay & Exports ---
@app.get("/api/missions")
async def list_missions() -> list[dict[str, Any]]:
    return engine.db.list_missions()


@app.post("/api/missions/start")
async def start_mission(req: MissionCreateRequest) -> dict[str, Any]:
    return await engine.start_mission(req.name, req.run_category, req.notes)


@app.post("/api/missions/stop")
async def stop_mission() -> dict[str, Any]:
    stopped = await engine.stop_mission()
    if not stopped:
        raise HTTPException(status_code=404, detail="No active mission")
    return stopped


@app.get("/api/missions/{mission_id}/replay")
async def replay_mission(mission_id: str) -> dict[str, Any]:
    mission = engine.db.get_mission(mission_id)
    if not mission:
        raise HTTPException(status_code=404, detail="Mission not found")
    trail = [p.model_dump() for p in engine.db.get_pose_trail(mission_id)]
    candidates = [c.model_dump() for c in engine.db.list_candidates(mission_id)]
    events = [e.model_dump() for e in engine.db.list_events(mission_id, limit=2000)]
    return {
        "mission": mission,
        "trail": trail,
        "candidates": candidates,
        "events": events,
    }


@app.get("/api/missions/{mission_id}/export.json")
async def export_mission_json(mission_id: str) -> Response:
    data = await replay_mission(mission_id)
    return Response(
        content=json.dumps(data, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{mission_id}.json"'},
    )


@app.get("/api/missions/{mission_id}/export.csv")
async def export_mission_csv(mission_id: str) -> Response:
    mission = engine.db.get_mission(mission_id)
    if not mission:
        raise HTTPException(status_code=404, detail="Mission not found")
    events = engine.db.list_events(mission_id, limit=2000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["event_id", "timestamp", "mission_id", "event_type", "source", "message", "simulated", "data_json"])
    for e in events:
        writer.writerow([e.id, e.t, e.mission_id, e.event_type, e.source, e.message, e.simulated, json.dumps(e.data)])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{mission_id}_events.csv"'},
    )


# --- Saved Maps ---
@app.get("/api/maps")
async def list_maps() -> list[dict[str, Any]]:
    return engine.db.list_maps()


@app.post("/api/maps/save")
async def save_map(req: SaveMapRequest) -> dict[str, Any]:
    map_id = f"map-{int(time.time())}-{uuid.uuid4().hex[:4]}"
    snap = engine.get_snapshot_payload()
    payload = {
        "trail": snap["trail"],
        "candidates": snap["candidates"],
        "map_layers": snap["map_layers"],
    }
    saved = engine.db.save_map(map_id, req.name, engine.adapter.is_simulated, payload)
    engine.log_event("MAP_SAVED", "operator", f"Saved map '{req.name}' ({map_id})")
    return saved


# --- Test Bench & Validation ---
@app.get("/api/test-bench")
async def get_test_bench(mission_id: Optional[str] = None, baseline_id: Optional[str] = None, assisted_id: Optional[str] = None) -> dict[str, Any]:
    rows = engine.db.list_test_bench_rows()
    feeds = engine.camera_manager.get_feed_statuses()
    primary_feed = feeds[0] if feeds else {}
    mid = mission_id or (engine.active_mission["id"] if engine.active_mission else None)
    auto_metrics = engine.test_bench.compute_auto_metrics(
        mission_id=mid,
        detector_fps=engine.detector.measured_fps,
        detector_latency_ms=engine.detector.last_latency_ms,
        camera_fps=primary_feed.get("fps"),
        camera_latency_ms=primary_feed.get("latency_ms"),
        link_loss_stop_ms=engine.supervisor.last_link_loss_stop_ms,
        cmd_timeout_stop_ms=engine.supervisor.last_cmd_timeout_stop_ms,
    )
    comparison = engine.test_bench.compare_runs(baseline_id=baseline_id, assisted_id=assisted_id)
    autonomy_ok, unmet = engine.db.are_autonomy_prereqs_passed()
    return {
        "rows": rows,
        "auto_metrics": auto_metrics,
        "comparison": comparison,
        "autonomy_prereqs_passed": autonomy_ok,
        "unmet_autonomy_prereqs": unmet,
    }


@app.patch("/api/test-bench/{row_id}")
async def update_test_bench_row(row_id: str, req: TestBenchUpdateRequest) -> dict[str, Any]:
    updated = engine.db.update_test_bench_row(row_id, req.model_dump())
    if not updated:
        raise HTTPException(status_code=404, detail="Test bench row not found")
    engine.log_event(
        "TEST_BENCH_UPDATED",
        req.operator or "operator",
        f"Test row '{updated['procedure']}' -> {updated['status']}",
        {"row_id": row_id, "status": updated["status"], "measured": updated["measured"]},
    )
    return updated


@app.post("/api/test-bench/localisation-check")
async def add_localisation_check(req: LocalisationGroundTruthRequest) -> dict[str, Any]:
    est_x = req.estimated_x
    est_y = req.estimated_y
    if est_x is None or est_y is None:
        if req.candidate_id and req.candidate_id in engine.candidates:
            cand = engine.candidates[req.candidate_id]
            est_x, est_y = cand.x, cand.y
        else:
            est_x, est_y = engine.live_pose.x, engine.live_pose.y
    err = round(math.hypot(req.true_x - est_x, req.true_y - est_y), 3)
    mid = engine.active_mission["id"] if engine.active_mission else None
    rec = engine.db.add_localisation_check(
        mission_id=mid,
        true_x=req.true_x,
        true_y=req.true_y,
        estimated_x=est_x,
        estimated_y=est_y,
        error_m=err,
        candidate_id=req.candidate_id,
        simulated=engine.adapter.is_simulated,
    )
    engine.log_event("LOCALISATION_CHECK", "operator", f"Localisation error measured: {err:.3f} m", rec)
    return rec


@app.get("/api/test-bench/export.csv")
async def export_test_bench_csv() -> Response:
    csv_text = engine.test_bench.export_csv()
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="sentinel_sar_test_bench.csv"'},
    )


@app.get("/api/test-bench/export.png")
async def export_test_bench_png() -> Response:
    png_bytes = engine.test_bench.export_png()
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Content-Disposition": 'attachment; filename="sentinel_sar_test_bench.png"'},
    )


# --- Settings & hardware.yaml ---
@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    return {
        "settings": engine.settings,
        "hardware": engine.hardware,
        "hardware_raw_yaml": engine.raw_hardware_yaml(),
    }


@app.put("/api/config/settings")
async def update_settings(new_settings: dict[str, Any]) -> dict[str, Any]:
    await engine.reload_all_configs(new_settings=new_settings)
    return {"ok": True, "settings": engine.settings}


@app.put("/api/config/hardware")
async def update_hardware(req: HardwareYamlUpdate) -> dict[str, Any]:
    try:
        await engine.reload_all_configs(raw_hw_yaml=req.raw_yaml)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid hardware.yaml: {exc}") from exc
    return {"ok": True, "hardware": engine.hardware}


# --- Static Frontend (offline bundle) ---
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/") or full_path.startswith("ws/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.exists() and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
