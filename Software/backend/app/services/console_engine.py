from __future__ import annotations

import asyncio
import json
import math
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import cv2

from app.adapters import (
    RemoteAgentAdapter,
    RobotAdapter,
    Ros2BridgeAdapter,
    SerialESP32Adapter,
    SimulatorAdapter,
)
from app.config import (
    load_hardware,
    load_hardware_raw,
    load_settings,
    resolve_repo_path,
    save_hardware_raw,
    save_settings,
)
from app.database import Database
from app.models import (
    Candidate,
    CandidateState,
    ControlMode,
    DegradedLevel,
    EventRecord,
    Pose,
    StatusHistoryEntry,
    Telemetry,
)
from app.autonomy import AutonomousNavigator
from app.safety import SafetySupervisor
from app.sensors import OptionalSensorsManager
from app.services.test_bench import TestBenchService
from app.vision import CameraManager, EvidenceFuser, PersonDetector, TargetTracker


class ConsoleEngine:
    """
    Core orchestration service running the 10-20 Hz telemetry, safety,
    camera/detection, evidence fusion, and mission recording loop.
    """

    def __init__(self) -> None:
        self.settings = load_settings()
        self.hardware = load_hardware()
        db_path = resolve_repo_path(self.settings["storage"]["db_path"])
        self.snapshots_dir = resolve_repo_path(self.settings["storage"]["snapshots_dir"])
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.maps_dir = resolve_repo_path(self.settings["storage"]["maps_dir"])
        self.maps_dir.mkdir(parents=True, exist_ok=True)

        self.db = Database(db_path)
        self.supervisor = SafetySupervisor(self.settings)
        self.navigator = AutonomousNavigator(self.settings)
        self.camera_manager = CameraManager(
            self.hardware,
            stale_frame_ms=float(self.settings.get("safety", {}).get("stale_frame_ms", 1500)),
        )
        self.detector = PersonDetector(self.settings.get("detection", {}))
        det_cfg = self.settings.get("detection", {})
        self.tracker = TargetTracker(
            temporal_n=int(det_cfg.get("temporal_n", 3)),
            temporal_m=int(det_cfg.get("temporal_m", 5)),
            duplicate_radius_m=float(det_cfg.get("duplicate_radius_m", 1.2)),
            duplicate_cooldown_s=float(det_cfg.get("duplicate_cooldown_s", 15.0)),
        )
        self.fuser = EvidenceFuser(self.settings.get("fusion", {}))
        self.optional_sensors = OptionalSensorsManager()
        self.test_bench = TestBenchService(self.db)

        self.adapter: RobotAdapter = self._build_adapter()
        self._running = False
        self._loop_task: Optional[asyncio.Task[None]] = None
        self._det_task: Optional[asyncio.Task[None]] = None
        self._ws_clients: set[Any] = set()

        # Mission & live state
        self.active_mission: Optional[dict[str, Any]] = None
        self.live_pose: Pose = Pose(t=time.time(), x=0.0, y=0.0, yaw=0.0, source="sim", confidence=None)
        self.live_telemetry: Telemetry = Telemetry(t=time.time())
        self.live_cues: dict[str, Any] = {}
        self.live_trail: list[Pose] = []
        self.candidates: dict[str, Candidate] = {}
        self._next_cand_num = 1
        self._last_pose_log_t = 0.0
        self._last_det_boxes: list[dict[str, Any]] = []
        self._last_det_boxes_by_cam: dict[str, list[dict[str, Any]]] = {}
        self._pause_to_listen_until: float = 0.0
        self._false_signal_last_t: float = 0.0

    def _build_adapter(self) -> RobotAdapter:
        dep = self.settings.get("deployment", {})
        mode = dep.get("mode", "all_in_one")
        role = dep.get("split_role", "base_station")
        if mode == "split" and role == "base_station":
            return RemoteAgentAdapter(dep.get("robot_agent_url", "http://192.168.4.1:8001"))

        adapter_type = self.settings.get("adapter", {}).get("type", "simulator")
        if adapter_type == "serial_esp32":
            hb_hz = float(self.settings.get("safety", {}).get("heartbeat_hz", 10.0))
            return SerialESP32Adapter(self.hardware, heartbeat_hz=hb_hz)
        if adapter_type == "ros2":
            return Ros2BridgeAdapter()
        return SimulatorAdapter(self.hardware)

    async def start(self) -> None:
        if self._running:
            return
        await self.adapter.start()
        self._running = True
        self._loop_task = asyncio.create_task(self._main_loop())
        self.log_event(
            event_type="SYSTEM_START",
            source="console_engine",
            message=f"Console started (deployment={self.settings['deployment']['mode']}, adapter={type(self.adapter).__name__})",
            data={"simulated": self.adapter.is_simulated},
        )

    async def stop(self) -> None:
        self._running = False
        if self._loop_task:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
            self._loop_task = None
        await self.adapter.stop()

    def log_event(
        self,
        event_type: str,
        source: str,
        message: str,
        data: Optional[dict[str, Any]] = None,
    ) -> EventRecord:
        ev = EventRecord(
            t=time.time(),
            mission_id=self.active_mission["id"] if self.active_mission else None,
            event_type=event_type,
            source=source,
            message=message,
            data=data or {},
            simulated=self.adapter.is_simulated,
        )
        return self.db.append_event(ev)

    async def _main_loop(self) -> None:
        while self._running:
            t_start = time.perf_counter()
            now = time.time()

            # Pause-to-listen window expiry
            if self._pause_to_listen_until > 0 and now >= self._pause_to_listen_until:
                self._pause_to_listen_until = 0.0
                if isinstance(self.adapter, SimulatorAdapter):
                    self.adapter.set_pause_to_listen(False)
                self.log_event("ACOUSTIC_LISTEN_END", "optional_sensors", "Pause-to-listen window completed")

            # 1. Poll adapter
            pose = await self.adapter.get_pose()
            telemetry = await self.adapter.get_telemetry()
            cues = await self.adapter.get_sensor_cues()
            await self.camera_manager.poll_all(self.adapter)

            # Attach supervisor mode/degraded state into telemetry
            telemetry.mode = self.supervisor.mode
            telemetry.degraded_level = self.supervisor.degraded_level
            telemetry.software_stop_active = self.supervisor.software_stop_active
            telemetry.pause_to_listen_active = self._pause_to_listen_until > now

            # 2. Evaluate safety supervisor
            def _trigger_stop_sync() -> None:
                asyncio.create_task(self.adapter.software_stop())

            should_stop, safety_events = self.supervisor.evaluate(
                telemetry,
                self.active_mission["id"] if self.active_mission else None,
                stop_callback_ms_fn=_trigger_stop_sync,
            )
            if should_stop:
                await self.adapter.software_stop()
            for ev in safety_events:
                self.db.append_event(ev)

            # 2b. Simultaneous autonomous navigation when in SUPERVISED_AUTONOMY
            if (
                self.supervisor.mode == ControlMode.SUPERVISED_AUTONOMY
                and not should_stop
                and not self.supervisor.software_stop_active
                and self.supervisor.degraded_level != DegradedLevel.SAFE_STOP
            ):
                auto_lin, auto_ang, _ = self.navigator.step(
                    telemetry, pose, cues, self._last_det_boxes
                )
                self.supervisor.last_cmd_t = now
                await self.adapter.set_velocity(auto_lin, auto_ang, self.supervisor.next_seq())
            else:
                self.navigator.last_status = (
                    "Standby (Manual mode)"
                    if self.supervisor.mode == ControlMode.TELEOPERATION
                    else "Assisted mode (operator driving)"
                )

            # 3. Record pose trail
            self.live_pose = pose
            self.live_telemetry = telemetry
            self.live_cues = cues
            if not self.live_trail or math.hypot(pose.x - self.live_trail[-1].x, pose.y - self.live_trail[-1].y) >= 0.08:
                self.live_trail.append(pose)
                if len(self.live_trail) > 2500:
                    self.live_trail = self.live_trail[-2500:]
            if self.active_mission and (now - self._last_pose_log_t) >= 0.5:
                self._last_pose_log_t = now
                self.db.record_pose(self.active_mission["id"], pose, self.adapter.is_simulated)

            # 4. Run detection + tracking + evidence fusion in the background so YOLO never stalls video/telemetry
            if self._det_task is None or self._det_task.done():
                self._det_task = asyncio.create_task(
                    self._run_detection_and_fusion(pose, telemetry, cues, now)
                )

            # 5. Broadcast live state to WebSocket clients
            await self._broadcast_state()

            elapsed = time.perf_counter() - t_start
            await asyncio.sleep(max(0.015, 0.05 - elapsed))  # ~20 Hz polling so live MJPEG stays smooth

    async def _run_detection_and_fusion(
        self,
        pose: Pose,
        telemetry: Telemetry,
        cues: dict[str, Any],
        now: float,
    ) -> None:
        enabled_feeds = [f for f in self.camera_manager.feeds.values() if f.enabled]
        primary_id = enabled_feeds[0].id if enabled_feeds else None

        for feed in enabled_feeds:
            if feed.last_frame is None or feed.stale:
                continue
            frame_ref = feed.last_frame
            is_sim_feed = self.adapter.is_simulated and feed.source_type == "simulator"
            det_result = await asyncio.to_thread(
                self.detector.process_frame,
                frame_ref,
                is_sim_feed,
                feed.id,
            )
            if det_result is None:
                continue
            boxes, _latency_ms = det_result
            serialized = [
                {
                    "x1": b.x1,
                    "y1": b.y1,
                    "x2": b.x2,
                    "y2": b.y2,
                    "confidence": b.confidence,
                    "backend": b.detector_backend,
                }
                for b in boxes
            ]
            self._last_det_boxes_by_cam[feed.id] = serialized
            if feed.id == primary_id:
                self._last_det_boxes = serialized
                fh, fw = frame_ref.shape[:2]
                confirmed_tracks = self.tracker.update(
                    boxes,
                    pose,
                    fw,
                    fh,
                    fov_deg=feed.fov_deg,
                    lidar_cues=cues.get("lidar"),
                )
                for tr in confirmed_tracks:
                    if tr["suppressed_duplicate"]:
                        continue
                    self._create_or_update_candidate_from_track(tr, frame_ref, telemetry, cues, now)

        # Also handle false non-camera sensor signal scenario (no camera box, e.g. Test Bench row 13)
        if (
            isinstance(self.adapter, SimulatorAdapter)
            and self.adapter.faults.get("false_sensor_signal")
            and (now - self._last_pose_log_t) >= 0.0
            and (now - self._false_signal_last_t) >= 10.0
        ):
            self._false_signal_last_t = now
            sensor_inputs = self._build_sensor_inputs(camera_score=None, telemetry=telemetry, cues=cues)
            if sensor_inputs:
                conf, state, ev_list = self.fuser.fuse(sensor_inputs, simulated=True, now=now)
                self.log_event(
                    "FUSION_NON_CAMERA_ONLY",
                    "evidence_fuser",
                    f"Non-camera signal evaluated: confidence={conf}, state={state.value} (capped below high threshold)",
                    {"confidence": conf, "state": state.value, "sources": list(sensor_inputs.keys())},
                )

    def _build_sensor_inputs(
        self,
        camera_score: Optional[float],
        telemetry: Telemetry,
        cues: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        inputs: dict[str, dict[str, Any]] = {}
        if camera_score is not None:
            cam_health = telemetry.sensor_health.get("camera", "OK")
            inputs["camera"] = {
                "score": camera_score,
                "health": cam_health,
                "note": f"Person detector ({self.detector.active_backend}) score={camera_score:.2f}",
            }
        for sname in ("thermal", "acoustic", "radar", "co2"):
            sdata = cues.get(sname)
            if isinstance(sdata, dict):
                inputs[sname] = {
                    "score": float(sdata.get("score", 0.0)),
                    "health": str(sdata.get("health", "OK")),
                    "note": str(sdata.get("note", "")),
                }
        return inputs

    def _create_or_update_candidate_from_track(
        self,
        tr: dict[str, Any],
        frame: Any,
        telemetry: Telemetry,
        cues: dict[str, Any],
        now: float,
    ) -> None:
        # Check if an existing candidate is within duplicate_radius_m to update instead of duplicating
        dup_r = float(self.settings.get("detection", {}).get("duplicate_radius_m", 1.2))
        existing: Optional[Candidate] = None
        for c in self.candidates.values():
            if math.hypot(c.x - tr["est_x"], c.y - tr["est_y"]) <= dup_r:
                existing = c
                break

        sensor_inputs = self._build_sensor_inputs(camera_score=float(tr["confidence"]), telemetry=telemetry, cues=cues)
        conf, state, ev_list = self.fuser.fuse(sensor_inputs, simulated=self.adapter.is_simulated, now=now)

        if existing is not None:
            # Never overwrite operator decision
            if existing.state in (CandidateState.OPERATOR_CONFIRMED, CandidateState.OPERATOR_REJECTED):
                existing.t_last = now
                if self.active_mission:
                    self.db.upsert_candidate(self.active_mission["id"], existing)
                return
            prev = existing.state.value
            existing.x = tr["est_x"]
            existing.y = tr["est_y"]
            existing.uncertainty_m = tr["uncertainty_m"]
            existing.t_last = now
            existing.confidence = conf
            existing.state = state
            existing.sources = list(sensor_inputs.keys())
            existing.evidence = ev_list
            if prev != state.value:
                existing.status_history.append(
                    StatusHistoryEntry(
                        t=now,
                        from_state=prev,
                        to_state=state.value,
                        reason="Updated multi-sensor fusion",
                        actor="evidence_fuser",
                        simulated=self.adapter.is_simulated,
                    )
                )
            if self.active_mission:
                self.db.upsert_candidate(self.active_mission["id"], existing)
            return

        cid = f"V-{self._next_cand_num:02d}"
        self._next_cand_num += 1
        snap_rel: Optional[str] = None
        try:
            snap_img = frame.copy()
            b = tr["box"]
            cv2.rectangle(snap_img, (b.x1, b.y1), (b.x2, b.y2), (0, 210, 255), 2)
            cv2.putText(
                snap_img,
                f"{cid} ({conf:.2f}) est({tr['est_x']:.1f},{tr['est_y']:.1f})",
                (b.x1, max(18, b.y1 - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (0, 210, 255),
                2,
            )
            mission_tag = self.active_mission["id"] if self.active_mission else "live"
            fname = f"{mission_tag}_{cid}_{int(now)}.jpg"
            cv2.imwrite(str(self.snapshots_dir / fname), snap_img)
            snap_rel = f"/api/snapshots/{fname}"
        except Exception:
            snap_rel = None

        cand = Candidate(
            id=cid,
            mission_id=self.active_mission["id"] if self.active_mission else None,
            x=tr["est_x"],
            y=tr["est_y"],
            uncertainty_m=tr["uncertainty_m"],
            position_label="estimated",
            t_first=now,
            t_last=now,
            confidence=conf,
            state=state,
            sources=list(sensor_inputs.keys()),
            evidence=ev_list,
            snapshot_path=snap_rel,
            status_history=[
                StatusHistoryEntry(
                    t=now,
                    from_state=CandidateState.NO_EVIDENCE.value,
                    to_state=state.value,
                    reason=f"Temporal {tr['hits']}/{tr['window']} detection (track #{tr['track_id']})",
                    actor="tracker+fuser",
                    simulated=self.adapter.is_simulated,
                )
            ],
            simulated=self.adapter.is_simulated,
        )
        self.candidates[cid] = cand
        if self.active_mission:
            self.db.upsert_candidate(self.active_mission["id"], cand)
        self.log_event(
            "CANDIDATE_FLAGGED",
            "tracker+fuser",
            f"Candidate {cid} flagged at estimated ({cand.x:.2f}m, {cand.y:.2f}m +/-{cand.uncertainty_m:.2f}m) [{cand.state.value}]",
            {"candidate_id": cid, "confidence": conf, "state": state.value, "sources": cand.sources},
        )

    # --- Public control & API operations ---
    def get_snapshot_payload(self) -> dict[str, Any]:
        cands_sorted = sorted(
            self.candidates.values(),
            key=lambda c: (c.confidence, c.t_last),
            reverse=True,
        )
        autonomy_ok, unmet = self.db.are_autonomy_prereqs_passed()
        if self.settings.get("autonomy", {}).get("allow_without_test_bench", True):
            autonomy_ok = True
        sensors_cfg = self.hardware.get("sensors", {})
        lidar_enabled = bool(sensors_cfg.get("lidar", {}).get("enabled", False))
        slam_enabled = lidar_enabled and bool(sensors_cfg.get("lidar", {}).get("slam_enabled", False))

        # Camera FPS / latency summary
        feeds = self.camera_manager.get_feed_statuses()
        primary_feed = feeds[0] if feeds else {}

        return {
            "t": time.time(),
            "simulated": self.adapter.is_simulated,
            "deployment": self.settings.get("deployment", {}),
            "adapter_type": self.settings.get("adapter", {}).get("type", "simulator"),
            "pose": self.live_pose.model_dump(),
            "trail": [p.model_dump() for p in self.live_trail[-400:]],
            "telemetry": self.live_telemetry.model_dump(),
            "safety": {
                **self.supervisor.get_status(),
                "autonomy_enabled": autonomy_ok,
                "unmet_autonomy_prereqs": unmet,
                "autonomy_level": self.navigator.autonomy_level,
                "autonomy_status": self.navigator.last_status,
            },
            "feeds": feeds,
            "detection_boxes": self._last_det_boxes,
            "detection_boxes_by_camera": self._last_det_boxes_by_cam,
            "detector_stats": {
                "location": self.settings.get("detection", {}).get("location", "base_station"),
                "backend": self.detector.active_backend,
                "fps": self.detector.measured_fps,
                "latency_ms": self.detector.last_latency_ms,
                "camera_fps": primary_feed.get("fps"),
                "camera_latency_ms": primary_feed.get("latency_ms"),
                "model_loaded": self.detector.model_loaded,
                "model_error": self.detector.onnx_error,
            },
            "candidates": [c.model_dump() for c in cands_sorted],
            "optional_sensors": self.optional_sensors.build_panels(self.hardware, self.live_cues),
            "map_layers": {
                "obstacle_enabled": lidar_enabled,
                "lidar_ranges": self.live_cues.get("lidar", {}).get("ranges", []) if lidar_enabled else [],
                "slam_enabled": slam_enabled,
                "slam_grid": self.live_cues.get("slam_grid") if slam_enabled else None,
                "arena_layout": self.adapter.get_arena_layout() if self.adapter.is_simulated else None,
            },
            "mission": self.active_mission,
            "recent_events": [e.model_dump() for e in self.db.list_events(limit=60)],
        }

    async def _broadcast_state(self) -> None:
        if not self._ws_clients:
            return
        payload = json.dumps(self.get_snapshot_payload())
        dead: list[Any] = []
        for ws in list(self._ws_clients):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._ws_clients.discard(ws)

    def register_ws(self, ws: Any) -> None:
        self._ws_clients.add(ws)

    def unregister_ws(self, ws: Any) -> None:
        self._ws_clients.discard(ws)

    async def handle_drive(self, client_id: str, linear: float, angular: float, deadman_held: bool) -> dict[str, Any]:
        ok, eff_lin, eff_ang, reason = self.supervisor.validate_drive_command(
            client_id=client_id,
            linear=linear,
            angular=angular,
            deadman_held=deadman_held,
            cues=self.live_cues,
            ultrasonics=self.live_telemetry.ultrasonics,
        )
        if not ok:
            return {"accepted": False, "linear": 0.0, "angular": 0.0, "reason": reason}
        seq = self.supervisor.next_seq()
        await self.adapter.set_velocity(eff_lin, eff_ang, seq)
        return {"accepted": True, "linear": eff_lin, "angular": eff_ang, "reason": reason, "seq": seq}

    async def handle_software_stop(self, actor: str = "operator") -> dict[str, Any]:
        self.supervisor.trigger_software_stop()
        await self.adapter.software_stop()
        self.log_event(
            "SOFTWARE_STOP",
            actor,
            "Software stop activated (not the emergency stop)",
            {"degraded_level": self.supervisor.degraded_level.value},
        )
        return self.supervisor.get_status()

    async def handle_clear_ladder(self, actor: str = "operator") -> tuple[bool, str]:
        blocking = self.supervisor.has_blocking_faults(self.live_telemetry)
        ok, msg = self.supervisor.clear_degraded_ladder(blocking)
        self.log_event("LADDER_CLEAR_ATTEMPT", actor, msg, {"success": ok})
        return ok, msg

    async def handle_mode_change(self, mode: ControlMode, actor: str = "operator") -> tuple[bool, str]:
        autonomy_ok, unmet = self.db.are_autonomy_prereqs_passed()
        if self.settings.get("autonomy", {}).get("allow_without_test_bench", True):
            autonomy_ok = True
        ok, msg = self.supervisor.set_mode(mode, autonomy_ok, unmet)
        if ok and mode == ControlMode.TELEOPERATION:
            await self.adapter.set_velocity(0.0, 0.0, self.supervisor.next_seq())
        self.log_event("MODE_CHANGE", actor, msg, {"requested_mode": mode.value, "success": ok})
        return ok, msg

    async def handle_autonomy_level(self, level_pct: int, actor: str = "operator") -> dict[str, Any]:
        new_level = self.navigator.set_level(level_pct)
        self.log_event("AUTONOMY_LEVEL_CHANGED", actor, f"Autonomy level set to {new_level}%", {"level": new_level})
        return {"autonomy_level": new_level, "autonomy_status": self.navigator.last_status}

    async def handle_manual_override(self, actor: str = "operator") -> dict[str, Any]:
        new_mode = self.supervisor.manual_override()
        await self.adapter.software_stop()
        self.log_event("MANUAL_OVERRIDE", actor, f"Instant manual override -> {new_mode.value}")
        return self.supervisor.get_status()

    def handle_candidate_action(
        self, candidate_id: str, action: str, note: str, operator: str = "operator"
    ) -> Optional[Candidate]:
        cand = self.candidates.get(candidate_id)
        if not cand and self.active_mission:
            for c in self.db.list_candidates(self.active_mission["id"]):
                if c.id == candidate_id:
                    cand = c
                    break
        if not cand:
            return None
        updated = self.fuser.apply_operator_action(cand, action=action, note=note, operator=operator)
        self.candidates[candidate_id] = updated
        if updated.mission_id:
            self.db.upsert_candidate(updated.mission_id, updated)
        elif self.active_mission:
            updated.mission_id = self.active_mission["id"]
            self.db.upsert_candidate(self.active_mission["id"], updated)
        self.log_event(
            f"CANDIDATE_{action.upper()}",
            operator,
            f"Candidate {candidate_id} -> {updated.state.value} ({updated.operator_action})",
            {"candidate_id": candidate_id, "state": updated.state.value, "note": note},
        )
        return updated

    async def start_mission(self, name: str, run_category: str = "standard", notes: str = "") -> dict[str, Any]:
        if self.active_mission is not None:
            await self.stop_mission()
        mid = f"M-{int(time.time())}-{uuid.uuid4().hex[:4]}"
        self.candidates.clear()
        self._next_cand_num = 1
        self.live_trail = [self.live_pose]
        self.tracker.recent_emissions.clear()
        self.active_mission = self.db.create_mission(
            mission_id=mid,
            name=name,
            run_category=run_category,
            deployment_mode=self.settings["deployment"]["mode"],
            simulated=self.adapter.is_simulated,
            notes=notes,
        )
        self.db.record_pose(mid, self.live_pose, self.adapter.is_simulated)
        self.log_event("MISSION_START", "operator", f"Mission '{name}' started ({run_category})", {"mission_id": mid})
        return self.active_mission

    async def stop_mission(self) -> Optional[dict[str, Any]]:
        if not self.active_mission:
            return None
        mid = self.active_mission["id"]
        cells = {(round(p.x * 2) / 2.0, round(p.y * 2) / 2.0) for p in self.live_trail}
        area_m2 = round(len(cells) * 0.25, 2)
        metrics = self.test_bench.compute_auto_metrics(
            mission_id=mid,
            detector_fps=self.detector.measured_fps,
            detector_latency_ms=self.detector.last_latency_ms,
            camera_fps=None,
            camera_latency_ms=None,
            link_loss_stop_ms=self.supervisor.last_link_loss_stop_ms,
            cmd_timeout_stop_ms=self.supervisor.last_cmd_timeout_stop_ms,
        )
        stopped = self.db.stop_mission(mid, area_m2, metrics)
        self.log_event("MISSION_STOP", "operator", f"Mission '{self.active_mission['name']}' stopped", {"mission_id": mid})
        self.active_mission = None
        return stopped

    async def trigger_pause_to_listen(self) -> dict[str, Any]:
        dur = float(self.settings.get("safety", {}).get("pause_to_listen_duration_s", 3.0))
        self._pause_to_listen_until = time.time() + dur
        await self.adapter.software_stop()
        if isinstance(self.adapter, SimulatorAdapter):
            self.adapter.set_pause_to_listen(True)
        self.log_event("ACOUSTIC_LISTEN_START", "operator", f"Pause-to-listen activated for {dur:.1f}s")
        return {"active": True, "duration_s": dur}

    async def reload_all_configs(self, new_settings: Optional[dict[str, Any]] = None, raw_hw_yaml: Optional[str] = None) -> None:
        if new_settings is not None:
            self.settings = save_settings(new_settings)
        else:
            self.settings = load_settings()

        if raw_hw_yaml is not None:
            self.hardware = save_hardware_raw(raw_hw_yaml)
        else:
            self.hardware = load_hardware()

        self.supervisor.update_settings(self.settings)
        self.camera_manager.reload_config(
            self.hardware,
            stale_frame_ms=float(self.settings.get("safety", {}).get("stale_frame_ms", 1500)),
        )
        det_cfg = self.settings.get("detection", {})
        self.detector.update_config(det_cfg)
        self.tracker.update_params(
            temporal_n=int(det_cfg.get("temporal_n", 3)),
            temporal_m=int(det_cfg.get("temporal_m", 5)),
            duplicate_radius_m=float(det_cfg.get("duplicate_radius_m", 1.2)),
            duplicate_cooldown_s=float(det_cfg.get("duplicate_cooldown_s", 15.0)),
        )
        self.fuser.update_config(self.settings.get("fusion", {}))
        if isinstance(self.adapter, SimulatorAdapter):
            self.adapter.update_hardware_cfg(self.hardware)
        self.log_event("CONFIG_RELOADED", "operator", "Configuration / hardware.yaml updated")

    def raw_hardware_yaml(self) -> str:
        return load_hardware_raw()
