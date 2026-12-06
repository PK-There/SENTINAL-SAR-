export type CandidateState =
  | "NO_EVIDENCE"
  | "POSSIBLE_HUMAN"
  | "POTENTIAL_SURVIVOR_HIGH"
  | "OPERATOR_CONFIRMED"
  | "OPERATOR_REJECTED";

export type ControlMode = "TELEOPERATION" | "ASSISTED" | "SUPERVISED_AUTONOMY";
export type DegradedLevel = "FULL" | "REDUCED" | "ASSISTED" | "SAFE_STOP";
export type TestStatus = "NOT MEASURED" | "PASSED" | "FAILED" | "PARTIAL";

export interface Pose {
  t: number;
  x: number;
  y: number;
  yaw: number;
  source: "encoders+imu" | "slam" | "sim";
  confidence: number | null;
}

export interface Evidence {
  sensor: "camera" | "thermal" | "acoustic" | "radar" | "co2";
  t: number;
  value: number;
  weight_used: number;
  health: string;
  note: string;
  simulated: boolean;
}

export interface StatusHistoryEntry {
  t: number;
  from_state: string | null;
  to_state: string;
  reason: string;
  actor: string;
  simulated: boolean;
}

export interface Candidate {
  id: string;
  mission_id?: string | null;
  x: number;
  y: number;
  uncertainty_m: number;
  position_label: string;
  t_first: number;
  t_last: number;
  confidence: number;
  state: CandidateState;
  sources: string[];
  evidence: Evidence[];
  snapshot_path?: string | null;
  status_history: StatusHistoryEntry[];
  operator_action?: string | null;
  operator_note: string;
  simulated: boolean;
}

export interface MotorTelemetry {
  index: number;
  rpm: number | null;
  current_a: number | null;
  fault: string | null;
}

export interface UltrasonicReading {
  id: string;
  label: string;
  distance_m: number | null;
  health: string; // OK | FAULT | NOT_CONNECTED
}

export interface MQ2Reading {
  raw: number | null;
  pct: number | null;
  state: string; // OK | WARN | ALARM | FAULT | NOT_CONNECTED
  health: string;
  note: string;
}

export interface DHT11Reading {
  temperature_c: number | null;
  humidity_pct: number | null;
  health: string; // OK | FAULT | NOT_CONNECTED
}

export interface IMUReading {
  ax: number | null;
  ay: number | null;
  az: number | null;
  gx: number | null;
  gy: number | null;
  gz: number | null;
  roll: number | null;
  pitch: number | null;
  yaw: number | null;
  health: string; // OK | FAULT | NOT_CONNECTED
}

export interface GPSReading {
  lat: number | null;
  lon: number | null;
  alt_m: number | null;
  satellites: number | null;
  fix: boolean;
  health: string; // OK | NO_FIX | NOT_CONNECTED
}

export interface Telemetry {
  t: number;
  mode: ControlMode;
  degraded_level: DegradedLevel;
  battery_pct: number | null;
  battery_v: number | null;
  link: {
    wifi: string;
    rc: string;
  };
  heartbeat_age_ms: number | null;
  motors: MotorTelemetry[];
  esp32_state: string;
  hardware_estop: string;
  sensor_health: Record<string, string>;
  temps: Record<string, number | null>;
  simulated: boolean;
  active_faults: string[];
  pause_to_listen_active: boolean;
  software_stop_active: boolean;
  ultrasonics: UltrasonicReading[];
  mq2: MQ2Reading;
  dht11: DHT11Reading;
  imu?: IMUReading;
  gps?: GPSReading;
}

export interface SafetyStatus {
  mode: ControlMode;
  degraded_level: DegradedLevel;
  software_stop_active: boolean;
  link_loss_banner: boolean;
  low_battery_prompt: boolean;
  active_reasons: string[];
  lock_holder_id: string | null;
  last_link_loss_stop_ms: number | null;
  last_cmd_timeout_stop_ms: number | null;
  autonomy_enabled: boolean;
  unmet_autonomy_prereqs: string[];
  autonomy_level?: number;
  autonomy_status?: string;
}

export interface CameraFeedStatus {
  id: string;
  name: string;
  source_type: string;
  status: "CONNECTED" | "STALE" | "FAILED" | "NOT_CONNECTED";
  fps: number | null;
  latency_ms: number | null;
  stale: boolean;
  frame_age_ms: number | null;
  frame_width?: number | null;
  frame_height?: number | null;
  error: string | null;
}

export interface OptionalSensorPanel {
  key: string;
  title: string;
  status: string;
  disclaimer: string;
  health: string;
  data: Record<string, unknown>;
}

export interface EventRecord {
  id?: number;
  t: number;
  mission_id?: string | null;
  event_type: string;
  source: string;
  message: string;
  data: Record<string, unknown>;
  simulated: boolean;
}

export interface Mission {
  id: string;
  name: string;
  run_category: "standard" | "teleop_baseline" | "assisted_run";
  start_t: number;
  end_t: number | null;
  status: string;
  deployment_mode: string;
  simulated: boolean;
  notes: string;
  area_covered_m2: number;
  metrics: Record<string, unknown>;
}

export interface ConsoleSnapshot {
  t: number;
  simulated: boolean;
  deployment: {
    mode: string;
    split_role: string;
  };
  adapter_type: string;
  pose: Pose;
  trail: Pose[];
  telemetry: Telemetry;
  safety: SafetyStatus;
  feeds: CameraFeedStatus[];
  detection_boxes: Array<{
    x1: number;
    y1: number;
    x2: number;
    y2: number;
    confidence: number;
    backend: string;
  }>;
  detection_boxes_by_camera?: Record<
    string,
    Array<{
      x1: number;
      y1: number;
      x2: number;
      y2: number;
      confidence: number;
      backend: string;
    }>
  >;
  detector_stats: {
    location: string;
    backend: string;
    fps: number | null;
    latency_ms: number | null;
    camera_fps: number | null;
    camera_latency_ms: number | null;
    model_loaded?: boolean;
    model_error?: string | null;
  };
  candidates: Candidate[];
  optional_sensors: OptionalSensorPanel[];
  map_layers: {
    obstacle_enabled: boolean;
    lidar_ranges: Array<{ angle_deg: number; range_m: number; x: number; y: number }>;
    slam_enabled: boolean;
    slam_grid: { resolution_m: number; width: number; height: number; data: number[][] } | null;
    arena_layout: {
      width_m: number;
      height_m: number;
      obstacles: number[][];
      mannequins: Array<{ id: string; x: number; y: number; label: string }>;
      simulated: boolean;
    } | null;
  };
  mission: Mission | null;
  recent_events: EventRecord[];
}

export interface TestBenchRow {
  id: string;
  row_order: number;
  procedure: string;
  target: string;
  measured: string;
  status: TestStatus;
  date: string;
  operator: string;
  notes: string;
  auto_metric_key: string | null;
  is_autonomy_prereq: boolean;
}
