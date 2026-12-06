import time

from app.models import ControlMode, DegradedLevel, LinkTelemetry, MotorTelemetry, Telemetry
from app.safety.supervisor import SafetySupervisor


def _make_settings():
    return {
        "control": {
            "max_linear_speed_pct": 60,
            "max_angular_speed_pct": 60,
            "assisted_stop_distance_m": 0.55,
            "controller_lock_ttl_s": 30.0,
        },
        "safety": {
            "heartbeat_timeout_ms": 500,
            "command_timeout_ms": 400,
            "low_battery_pct": 20.0,
            "low_battery_v": 10.8,
            "critical_battery_pct": 10.0,
            "critical_battery_v": 10.2,
        },
    }


def _healthy_telemetry(**overrides) -> Telemetry:
    base = Telemetry(
        t=time.time(),
        mode=ControlMode.TELEOPERATION,
        degraded_level=DegradedLevel.FULL,
        battery_pct=80.0,
        battery_v=12.1,
        link=LinkTelemetry(wifi="LOCAL_WIFI_OK", rc="FLYSKY_OK"),
        heartbeat_age_ms=40.0,
        motors=[MotorTelemetry(index=i, rpm=0.0, current_a=0.4, fault=None) for i in range(6)],
        esp32_state="OK",
        sensor_health={"camera": "OK"},
        simulated=True,
    )
    for k, v in overrides.items():
        setattr(base, k, v)
    return base


def test_single_controller_lock_and_deadman():
    sup = SafetySupervisor(_make_settings())
    ok1, holder = sup.acquire_lock("op-1")
    assert ok1 and holder == "op-1"

    ok2, holder2 = sup.acquire_lock("op-2")
    assert not ok2 and holder2 == "op-1"

    # Non-holder drive rejected
    accepted, lin, ang, _ = sup.validate_drive_command("op-2", 0.5, 0.0, True, {})
    assert not accepted and lin == 0.0 and ang == 0.0

    # Deadman released -> zero command
    accepted, lin, ang, _ = sup.validate_drive_command("op-1", 0.8, 0.4, False, {})
    assert accepted and lin == 0.0 and ang == 0.0

    # Deadman held -> scaled by max_linear_speed_pct (60%)
    accepted, lin, ang, _ = sup.validate_drive_command("op-1", 1.0, 0.0, True, {})
    assert accepted and abs(lin - 0.6) < 1e-6


def test_wifi_loss_triggers_safe_stop_and_requires_operator_clear():
    sup = SafetySupervisor(_make_settings())
    tel_lost = _healthy_telemetry(link=LinkTelemetry(wifi="DISCONNECTED", rc="FLYSKY_OK"))
    should_stop, events = sup.evaluate(tel_lost, mission_id="M-1")
    assert should_stop
    assert sup.degraded_level == DegradedLevel.SAFE_STOP
    assert sup.link_loss_banner
    assert any(e.event_type == "SAFETY_WIFI_LOSS" and "response_time_ms" in e.data for e in events)

    # Even when Wi-Fi returns, ladder stays in SAFE_STOP until operator explicitly clears it
    tel_ok = _healthy_telemetry()
    sup.evaluate(tel_ok, mission_id="M-1")
    assert sup.degraded_level == DegradedLevel.SAFE_STOP

    cleared, _ = sup.clear_degraded_ladder(blocking_faults_present=False)
    assert cleared
    assert sup.degraded_level == DegradedLevel.FULL


def test_autonomy_disabled_until_prereqs_pass_and_manual_override():
    sup = SafetySupervisor(_make_settings())
    ok, msg = sup.set_mode(ControlMode.SUPERVISED_AUTONOMY, autonomy_prereqs_passed=False, unmet_prereqs=["Wi-Fi loss"])
    assert not ok
    assert "disabled" in msg.lower()

    ok, _ = sup.set_mode(ControlMode.SUPERVISED_AUTONOMY, autonomy_prereqs_passed=True, unmet_prereqs=[])
    assert ok
    assert sup.mode == ControlMode.SUPERVISED_AUTONOMY

    # Manual override returns immediately to TELEOPERATION
    mode = sup.manual_override()
    assert mode == ControlMode.TELEOPERATION


def test_sensor_dropout_and_low_battery_degraded_ladder():
    sup = SafetySupervisor(_make_settings())
    tel = _healthy_telemetry(battery_pct=15.0, battery_v=10.5, sensor_health={"camera": "FAULT"})
    should_stop, events = sup.evaluate(tel, mission_id="M-1")
    assert not should_stop
    assert sup.degraded_level == DegradedLevel.REDUCED
    assert sup.low_battery_prompt
    types = {e.event_type for e in events}
    assert "SAFETY_LOW_BATTERY" in types
    assert "SAFETY_DEGRADED_REDUCED" in types


def test_assisted_mode_obstacle_stop():
    sup = SafetySupervisor(_make_settings())
    sup.acquire_lock("op-1")
    sup.set_mode(ControlMode.ASSISTED, autonomy_prereqs_passed=False, unmet_prereqs=[])
    cues = {"lidar": {"health": "OK", "min_front_m": 0.40}}
    accepted, lin, ang, reason = sup.validate_drive_command("op-1", 0.8, 0.2, True, cues)
    assert accepted
    assert lin == 0.0  # blocked forward motion due to obstacle < 0.55m
    assert "obstacle stop" in reason.lower()
