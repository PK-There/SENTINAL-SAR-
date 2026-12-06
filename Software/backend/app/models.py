from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class CandidateState(str, Enum):
    NO_EVIDENCE = "NO_EVIDENCE"
    POSSIBLE_HUMAN = "POSSIBLE_HUMAN"
    POTENTIAL_SURVIVOR_HIGH = "POTENTIAL_SURVIVOR_HIGH"
    OPERATOR_CONFIRMED = "OPERATOR_CONFIRMED"
    OPERATOR_REJECTED = "OPERATOR_REJECTED"


class ControlMode(str, Enum):
    TELEOPERATION = "TELEOPERATION"
    ASSISTED = "ASSISTED"
    SUPERVISED_AUTONOMY = "SUPERVISED_AUTONOMY"


class DegradedLevel(str, Enum):
    FULL = "FULL"
    REDUCED = "REDUCED"
    ASSISTED = "ASSISTED"
    SAFE_STOP = "SAFE_STOP"


class TestStatus(str, Enum):
    NOT_MEASURED = "NOT MEASURED"
    PASSED = "PASSED"
    FAILED = "FAILED"
    PARTIAL = "PARTIAL"


class Pose(BaseModel):
    t: float
    x: float
    y: float
    yaw: float
    source: Literal["encoders+imu", "slam", "sim"]
    confidence: Optional[float] = None


class Evidence(BaseModel):
    sensor: Literal["camera", "thermal", "acoustic", "radar", "co2"]
    t: float
    value: float
    weight_used: float
    health: str
    note: str
    simulated: bool = False


class StatusHistoryEntry(BaseModel):
    t: float
    from_state: Optional[str] = None
    to_state: str
    reason: str
    actor: str = "system"
    simulated: bool = False


class Candidate(BaseModel):
    id: str
    mission_id: Optional[str] = None
    x: float
    y: float
    uncertainty_m: float
    position_label: str = "estimated"
    t_first: float
    t_last: float
    confidence: float = Field(ge=0.0, le=1.0)
    state: CandidateState = CandidateState.NO_EVIDENCE
    sources: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    snapshot_path: Optional[str] = None
    status_history: list[StatusHistoryEntry] = Field(default_factory=list)
    operator_action: Optional[str] = None
    operator_note: str = ""
    simulated: bool = False


class MotorTelemetry(BaseModel):
    index: int
    rpm: Optional[float] = None
    current_a: Optional[float] = None
    fault: Optional[str] = None


class LinkTelemetry(BaseModel):
    wifi: str = "Not connected"
    rc: str = "Not connected"


class UltrasonicReading(BaseModel):
    id: str                            # "us_front" | "us_front_left" | "us_front_right"
    label: str
    distance_m: Optional[float] = None  # None = Not measured / sensor fault
    health: str = "NOT_CONNECTED"       # OK | FAULT | NOT_CONNECTED


class MQ2Reading(BaseModel):
    raw: Optional[int] = None           # Raw ADC value (0-4095 on ESP32)
    pct: Optional[float] = None         # Normalised 0-100 for display bar
    state: str = "NOT_CONNECTED"        # OK | WARN | ALARM | FAULT | NOT_CONNECTED
    health: str = "NOT_CONNECTED"
    note: str = ""


class DHT11Reading(BaseModel):
    temperature_c: Optional[float] = None
    humidity_pct: Optional[float] = None
    health: str = "NOT_CONNECTED"       # OK | FAULT | NOT_CONNECTED


class IMUReading(BaseModel):
    ax: Optional[float] = None
    ay: Optional[float] = None
    az: Optional[float] = None
    gx: Optional[float] = None
    gy: Optional[float] = None
    gz: Optional[float] = None
    roll: Optional[float] = None
    pitch: Optional[float] = None
    yaw: Optional[float] = None
    health: str = "NOT_CONNECTED"       # OK | FAULT | NOT_CONNECTED


class GPSReading(BaseModel):
    lat: Optional[float] = None
    lon: Optional[float] = None
    alt_m: Optional[float] = None
    satellites: Optional[int] = None
    fix: bool = False
    health: str = "NOT_CONNECTED"       # OK | NO_FIX | NOT_CONNECTED


class Telemetry(BaseModel):
    t: float
    mode: ControlMode = ControlMode.TELEOPERATION
    degraded_level: DegradedLevel = DegradedLevel.FULL
    battery_pct: Optional[float] = None
    battery_v: Optional[float] = None
    link: LinkTelemetry = Field(default_factory=LinkTelemetry)
    heartbeat_age_ms: Optional[float] = None
    motors: list[MotorTelemetry] = Field(default_factory=list)
    esp32_state: str = "Not connected"
    hardware_estop: str = "Hardware - not software-monitored"
    sensor_health: dict[str, str] = Field(default_factory=dict)
    temps: dict[str, Optional[float]] = Field(default_factory=dict)
    simulated: bool = False
    active_faults: list[str] = Field(default_factory=list)
    pause_to_listen_active: bool = False
    software_stop_active: bool = False
    # ── New sensors ──────────────────────────────────────────────────────────
    ultrasonics: list[UltrasonicReading] = Field(default_factory=list)
    mq2: MQ2Reading = Field(default_factory=MQ2Reading)
    dht11: DHT11Reading = Field(default_factory=DHT11Reading)
    imu: IMUReading = Field(default_factory=IMUReading)
    gps: GPSReading = Field(default_factory=GPSReading)


class EventRecord(BaseModel):
    id: Optional[int] = None
    t: float
    mission_id: Optional[str] = None
    event_type: str
    source: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    simulated: bool = False


class DriveCommand(BaseModel):
    linear: float = Field(default=0.0, ge=-1.0, le=1.0)
    angular: float = Field(default=0.0, ge=-1.0, le=1.0)
    client_id: str = "unknown"
    deadman_held: bool = False


class CandidateActionRequest(BaseModel):
    action: Literal["confirm", "reject", "inspect"]
    note: str = ""
    operator: str = "operator"


class MissionCreateRequest(BaseModel):
    name: str
    run_category: Literal["standard", "teleop_baseline", "assisted_run"] = "standard"
    notes: str = ""


class TestBenchUpdateRequest(BaseModel):
    target: Optional[str] = None
    measured: Optional[str] = None
    status: Optional[TestStatus] = None
    date: Optional[str] = None
    operator: Optional[str] = None
    notes: Optional[str] = None


class LocalisationGroundTruthRequest(BaseModel):
    true_x: float
    true_y: float
    estimated_x: Optional[float] = None
    estimated_y: Optional[float] = None
    candidate_id: Optional[str] = None


class FaultInjectionRequest(BaseModel):
    fault_type: Literal[
        "wifi_loss",
        "rc_loss",
        "sensor_dropout",
        "motor_stall",
        "low_battery",
        "heartbeat_timeout",
        "false_sensor_signal",
        "clear_all",
    ]
    active: bool = True
    target_sensor: Optional[str] = None
