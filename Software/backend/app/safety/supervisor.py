from __future__ import annotations

import time
from typing import Any, Optional

from app.models import ControlMode, DegradedLevel, EventRecord, Telemetry

LADDER_RANK = {
    DegradedLevel.FULL: 0,
    DegradedLevel.REDUCED: 1,
    DegradedLevel.ASSISTED: 2,
    DegradedLevel.SAFE_STOP: 3,
}


class SafetySupervisor:
    """
    Software mirror of hardware safety.
    Manages degraded-mode ladder, single-controller lock, staged control modes,
    link/heartbeat/command timeout supervision, and measured response times.
    """

    def __init__(self, settings: dict[str, Any]):
        self._settings = settings
        self.mode: ControlMode = ControlMode.TELEOPERATION
        self.degraded_level: DegradedLevel = DegradedLevel.FULL
        self.software_stop_active: bool = False
        self.link_loss_banner: bool = False
        self.low_battery_prompt: bool = False
        self.active_reasons: list[str] = []

        # Single-controller lock
        self.lock_holder_id: Optional[str] = None
        self.lock_last_seen_t: float = 0.0

        # Command watchdog
        self.last_cmd_t: Optional[float] = None
        self.last_nonzero_cmd_t: Optional[float] = None
        self.cmd_timed_out: bool = False
        self.seq_num: int = 0

        # Measured response times for Test Bench metrics
        self.last_link_loss_stop_ms: Optional[float] = None
        self.last_cmd_timeout_stop_ms: Optional[float] = None

        # Track already-fired triggers to avoid log flooding
        self._active_triggers: set[str] = set()

    def update_settings(self, settings: dict[str, Any]) -> None:
        self._settings = settings

    # --- Single-controller lock ---
    def _prune_expired_lock(self, now: float) -> None:
        ttl = float(self._settings.get("control", {}).get("controller_lock_ttl_s", 30.0))
        if self.lock_holder_id is not None and (now - self.lock_last_seen_t) > ttl:
            self.lock_holder_id = None

    def acquire_lock(self, client_id: str, force: bool = False) -> tuple[bool, Optional[str]]:
        now = time.time()
        self._prune_expired_lock(now)
        if self.lock_holder_id is None or self.lock_holder_id == client_id or force:
            self.lock_holder_id = client_id
            self.lock_last_seen_t = now
            return True, self.lock_holder_id
        return False, self.lock_holder_id

    def release_lock(self, client_id: str) -> bool:
        if self.lock_holder_id == client_id:
            self.lock_holder_id = None
            return True
        return False

    def is_lock_holder(self, client_id: str) -> bool:
        now = time.time()
        self._prune_expired_lock(now)
        if self.lock_holder_id is None:
            return False
        if self.lock_holder_id == client_id:
            self.lock_last_seen_t = now
            return True
        return False

    # --- Ladder & Modes ---
    def _drop_ladder(self, target: DegradedLevel, reason: str) -> bool:
        changed = False
        if LADDER_RANK[target] > LADDER_RANK[self.degraded_level]:
            self.degraded_level = target
            changed = True
        if reason not in self.active_reasons:
            self.active_reasons.append(reason)
        return changed

    def clear_degraded_ladder(self, blocking_faults_present: bool) -> tuple[bool, str]:
        if blocking_faults_present:
            return False, "Cannot raise degraded ladder while active safety faults remain"
        self.degraded_level = DegradedLevel.FULL
        self.software_stop_active = False
        self.link_loss_banner = False
        self.low_battery_prompt = False
        self.cmd_timed_out = False
        self.active_reasons.clear()
        self._active_triggers.clear()
        return True, "Degraded ladder cleared to FULL by operator"

    def trigger_software_stop(self) -> None:
        self.software_stop_active = True
        self._drop_ladder(DegradedLevel.SAFE_STOP, "Software stop activated (not the emergency stop)")

    def set_mode(
        self,
        new_mode: ControlMode,
        autonomy_prereqs_passed: bool,
        unmet_prereqs: list[str],
    ) -> tuple[bool, str]:
        if self.degraded_level == DegradedLevel.SAFE_STOP:
            return False, "Cannot change mode while in SAFE_STOP; clear degraded ladder first"
        if new_mode == ControlMode.SUPERVISED_AUTONOMY and not autonomy_prereqs_passed:
            return (
                False,
                "Supervised autonomy disabled until Test Bench prerequisites pass: " + "; ".join(unmet_prereqs),
            )
        self.mode = new_mode
        return True, f"Mode set to {new_mode.value}"

    def manual_override(self) -> ControlMode:
        self.mode = ControlMode.TELEOPERATION
        return self.mode

    def next_seq(self) -> int:
        self.seq_num = (self.seq_num + 1) & 0xFFFF
        return self.seq_num

    def validate_drive_command(
        self,
        client_id: str,
        linear: float,
        angular: float,
        deadman_held: bool,
        cues: dict[str, Any],
        ultrasonics: Optional[list[Any]] = None,
    ) -> tuple[bool, float, float, str]:
        """
        Applies single-controller lock, deadman zeroing, speed limit,
        degraded-mode caps, and conservative obstacle stop in ASSISTED mode.
        """
        now = time.time()
        if not self.is_lock_holder(client_id):
            return False, 0.0, 0.0, f"Control lock held by {self.lock_holder_id or 'nobody'}"

        if self.software_stop_active or self.degraded_level == DegradedLevel.SAFE_STOP:
            return False, 0.0, 0.0, "SAFE_STOP active"

        if not deadman_held:
            self.last_cmd_t = now
            self.last_nonzero_cmd_t = None
            return True, 0.0, 0.0, "Deadman released -> zero command"

        # Manual drive input overrides autonomous modes immediately
        if self.mode == ControlMode.SUPERVISED_AUTONOMY and (abs(linear) > 0.02 or abs(angular) > 0.02):
            self.mode = ControlMode.TELEOPERATION

        max_lin_pct = float(self._settings.get("control", {}).get("max_linear_speed_pct", 60)) / 100.0
        max_ang_pct = float(self._settings.get("control", {}).get("max_angular_speed_pct", 60)) / 100.0

        if self.degraded_level == DegradedLevel.REDUCED:
            max_lin_pct *= 0.5
            max_ang_pct *= 0.6

        eff_lin = max(-1.0, min(1.0, linear)) * max_lin_pct
        eff_ang = max(-1.0, min(1.0, angular)) * max_ang_pct

        # Assisted conservative obstacle stop (if LiDAR or Ultrasonic range sensor reports obstacle below threshold)
        if self.mode in (ControlMode.ASSISTED, ControlMode.SUPERVISED_AUTONOMY) or self.degraded_level == DegradedLevel.ASSISTED:
            stop_dist = float(self._settings.get("control", {}).get("assisted_stop_distance_m", 0.55))
            min_front: Optional[float] = None
            source_name = "range sensor"

            lidar = cues.get("lidar")
            if isinstance(lidar, dict) and lidar.get("health") == "OK" and lidar.get("min_front_m") is not None:
                min_front = float(lidar["min_front_m"])
                source_name = "LiDAR"

            if ultrasonics:
                us_dists = [
                    float(u.distance_m)
                    for u in ultrasonics
                    if getattr(u, "health", None) == "OK" and getattr(u, "distance_m", None) is not None
                ]
                if us_dists:
                    us_min = min(us_dists)
                    if min_front is None or us_min < min_front:
                        min_front = us_min
                        source_name = "Ultrasonic"

            if min_front is not None and min_front < stop_dist and eff_lin > 0.0:
                eff_lin = 0.0
                self.last_cmd_t = now
                return True, 0.0, eff_ang, f"Assisted obstacle stop ({source_name}: {min_front:.2f}m < {stop_dist:.2f}m)"

        self.last_cmd_t = now
        if abs(eff_lin) > 0.001 or abs(eff_ang) > 0.001:
            self.last_nonzero_cmd_t = now
            self.cmd_timed_out = False
        else:
            self.last_nonzero_cmd_t = None

        return True, eff_lin, eff_ang, "OK"

    def evaluate(
        self,
        telemetry: Telemetry,
        mission_id: Optional[str],
        stop_callback_ms_fn: Any = None,
    ) -> tuple[bool, list[EventRecord]]:
        """
        Evaluates telemetry against safety thresholds.
        Returns (should_stop_motors, list_of_new_events).
        """
        now = time.time()
        safety_cfg = self._settings.get("safety", {})
        hb_timeout_ms = float(safety_cfg.get("heartbeat_timeout_ms", 500))
        cmd_timeout_ms = float(safety_cfg.get("command_timeout_ms", 400))
        low_pct = float(safety_cfg.get("low_battery_pct", 20.0))
        low_v = float(safety_cfg.get("low_battery_v", 10.8))
        crit_pct = float(safety_cfg.get("critical_battery_pct", 10.0))
        crit_v = float(safety_cfg.get("critical_battery_v", 10.2))

        events: list[EventRecord] = []
        should_stop = self.software_stop_active or self.degraded_level == DegradedLevel.SAFE_STOP

        # 1. Wi-Fi loss
        wifi_lost = telemetry.link.wifi in ("DISCONNECTED", "LOST")
        if wifi_lost:
            self.link_loss_banner = True
            should_stop = True
            self._drop_ladder(DegradedLevel.SAFE_STOP, "Wi-Fi link lost -> motors stopped (no auto RTB)")
            if "wifi_loss" not in self._active_triggers:
                t_detect = time.perf_counter()
                if stop_callback_ms_fn:
                    stop_callback_ms_fn()
                resp_ms = round((time.perf_counter() - t_detect) * 1000.0, 2)
                self.last_link_loss_stop_ms = resp_ms
                self._active_triggers.add("wifi_loss")
                events.append(
                    EventRecord(
                        t=now,
                        mission_id=mission_id,
                        event_type="SAFETY_WIFI_LOSS",
                        source="safety_supervisor",
                        message=f"Wi-Fi link lost -> Safe stop commanded in {resp_ms} ms (no automatic RTB)",
                        data={"response_time_ms": resp_ms},
                        simulated=telemetry.simulated,
                    )
                )
        else:
            self._active_triggers.discard("wifi_loss")

        # 2. RC loss
        rc_lost = telemetry.link.rc == "LOST"
        if rc_lost:
            self.link_loss_banner = True
            should_stop = True
            self._drop_ladder(DegradedLevel.SAFE_STOP, "FlySky RC link lost -> Safe stop commanded")
            if "rc_loss" not in self._active_triggers:
                t_detect = time.perf_counter()
                if stop_callback_ms_fn:
                    stop_callback_ms_fn()
                resp_ms = round((time.perf_counter() - t_detect) * 1000.0, 2)
                self._active_triggers.add("rc_loss")
                events.append(
                    EventRecord(
                        t=now,
                        mission_id=mission_id,
                        event_type="SAFETY_RC_LOSS",
                        source="safety_supervisor",
                        message=f"RC link lost -> Safe stop commanded in {resp_ms} ms",
                        data={"response_time_ms": resp_ms},
                        simulated=telemetry.simulated,
                    )
                )
        else:
            self._active_triggers.discard("rc_loss")

        # 3. Heartbeat timeout
        hb_expired = telemetry.heartbeat_age_ms is not None and telemetry.heartbeat_age_ms > hb_timeout_ms
        if hb_expired:
            should_stop = True
            self._drop_ladder(
                DegradedLevel.SAFE_STOP,
                f"Heartbeat timeout ({telemetry.heartbeat_age_ms:.0f} ms > {hb_timeout_ms:.0f} ms)",
            )
            if "heartbeat_timeout" not in self._active_triggers:
                t_detect = time.perf_counter()
                if stop_callback_ms_fn:
                    stop_callback_ms_fn()
                resp_ms = round((time.perf_counter() - t_detect) * 1000.0, 2)
                self._active_triggers.add("heartbeat_timeout")
                events.append(
                    EventRecord(
                        t=now,
                        mission_id=mission_id,
                        event_type="SAFETY_HEARTBEAT_TIMEOUT",
                        source="safety_supervisor",
                        message=f"Heartbeat timeout ({telemetry.heartbeat_age_ms:.0f} ms) -> Safe stop in {resp_ms} ms",
                        data={"response_time_ms": resp_ms, "heartbeat_age_ms": telemetry.heartbeat_age_ms},
                        simulated=telemetry.simulated,
                    )
                )
        else:
            self._active_triggers.discard("heartbeat_timeout")

        # 4. Stale-command detection
        if self.last_nonzero_cmd_t is not None and ((now - self.last_nonzero_cmd_t) * 1000.0) > cmd_timeout_ms:
            should_stop = True
            if not self.cmd_timed_out:
                t_detect = time.perf_counter()
                if stop_callback_ms_fn:
                    stop_callback_ms_fn()
                resp_ms = round((time.perf_counter() - t_detect) * 1000.0, 2)
                self.cmd_timed_out = True
                self.last_nonzero_cmd_t = None
                self.last_cmd_timeout_stop_ms = resp_ms
                events.append(
                    EventRecord(
                        t=now,
                        mission_id=mission_id,
                        event_type="SAFETY_COMMAND_TIMEOUT",
                        source="safety_supervisor",
                        message=f"Stale drive command (> {cmd_timeout_ms:.0f} ms) -> motors zeroed in {resp_ms} ms",
                        data={"response_time_ms": resp_ms, "command_timeout_ms": cmd_timeout_ms},
                        simulated=telemetry.simulated,
                    )
                )

        # 5. Battery supervision
        is_crit_batt = (
            (telemetry.battery_pct is not None and telemetry.battery_pct <= crit_pct)
            or (telemetry.battery_v is not None and telemetry.battery_v <= crit_v)
        )
        is_low_batt = (
            (telemetry.battery_pct is not None and telemetry.battery_pct <= low_pct)
            or (telemetry.battery_v is not None and telemetry.battery_v <= low_v)
        )
        if is_crit_batt:
            self.low_battery_prompt = True
            should_stop = True
            self._drop_ladder(DegradedLevel.SAFE_STOP, "Critical battery -> Safe stop (no automatic RTB)")
            if "critical_battery" not in self._active_triggers:
                self._active_triggers.add("critical_battery")
                events.append(
                    EventRecord(
                        t=now,
                        mission_id=mission_id,
                        event_type="SAFETY_CRITICAL_BATTERY",
                        source="safety_supervisor",
                        message="Critical battery level -> SAFE_STOP commanded",
                        data={"battery_pct": telemetry.battery_pct, "battery_v": telemetry.battery_v},
                        simulated=telemetry.simulated,
                    )
                )
        elif is_low_batt:
            self.low_battery_prompt = True
            self._drop_ladder(DegradedLevel.REDUCED, "Low battery -> Safe-state prompt")
            if "low_battery" not in self._active_triggers:
                self._active_triggers.add("low_battery")
                events.append(
                    EventRecord(
                        t=now,
                        mission_id=mission_id,
                        event_type="SAFETY_LOW_BATTERY",
                        source="safety_supervisor",
                        message="Low battery -> Safe-state prompt issued, ladder dropped to REDUCED",
                        data={"battery_pct": telemetry.battery_pct, "battery_v": telemetry.battery_v},
                        simulated=telemetry.simulated,
                    )
                )
        else:
            self._active_triggers.discard("critical_battery")
            self._active_triggers.discard("low_battery")

        # 6. Sensor dropout / motor stall -> REDUCED mode
        dropped_sensors = [k for k, v in telemetry.sensor_health.items() if v in ("FAULT", "STALE")]
        motor_faults = [m.index for m in telemetry.motors if m.fault]
        if dropped_sensors or motor_faults:
            self._drop_ladder(
                DegradedLevel.REDUCED,
                f"Subsystem fault (sensors={dropped_sensors}, motors={motor_faults})",
            )
            if "subsystem_fault" not in self._active_triggers:
                self._active_triggers.add("subsystem_fault")
                events.append(
                    EventRecord(
                        t=now,
                        mission_id=mission_id,
                        event_type="SAFETY_DEGRADED_REDUCED",
                        source="safety_supervisor",
                        message=f"Dropped to REDUCED mode: sensors={dropped_sensors}, motor_faults={motor_faults}",
                        data={"dropped_sensors": dropped_sensors, "motor_faults": motor_faults},
                        simulated=telemetry.simulated,
                    )
                )
        else:
            self._active_triggers.discard("subsystem_fault")

        if not wifi_lost and not rc_lost:
            self.link_loss_banner = False

        return should_stop, events

    def has_blocking_faults(self, telemetry: Telemetry) -> bool:
        safety_cfg = self._settings.get("safety", {})
        hb_timeout_ms = float(safety_cfg.get("heartbeat_timeout_ms", 500))
        if telemetry.link.wifi in ("DISCONNECTED", "LOST") or telemetry.link.rc == "LOST":
            return True
        if telemetry.heartbeat_age_ms is not None and telemetry.heartbeat_age_ms > hb_timeout_ms:
            return True
        if any(m.fault for m in telemetry.motors):
            return True
        if any(v == "FAULT" for v in telemetry.sensor_health.values()):
            return True
        return False

    def get_status(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "degraded_level": self.degraded_level.value,
            "software_stop_active": self.software_stop_active,
            "link_loss_banner": self.link_loss_banner,
            "low_battery_prompt": self.low_battery_prompt,
            "active_reasons": list(self.active_reasons),
            "lock_holder_id": self.lock_holder_id,
            "last_link_loss_stop_ms": self.last_link_loss_stop_ms,
            "last_cmd_timeout_stop_ms": self.last_cmd_timeout_stop_ms,
        }
