from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from app.models import Candidate, EventRecord, Pose, TestStatus


# Pre-loaded Stage 3 validation test matrix (all cells empty until measured; targets blank/TBD)
SEED_TEST_BENCH_ROWS: list[dict[str, Any]] = [
    {
        "id": "tb-01",
        "row_order": 1,
        "procedure": "Motor and encoder bench test",
        "auto_metric_key": None,
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-02",
        "row_order": 2,
        "procedure": "Driver current and temperature",
        "auto_metric_key": None,
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-03",
        "row_order": 3,
        "procedure": "E-stop and RC override (elevated first, then low speed)",
        "auto_metric_key": None,
        "is_autonomy_prereq": True,
    },
    {
        "id": "tb-04",
        "row_order": 4,
        "procedure": "Rail voltage during motor start-up",
        "auto_metric_key": None,
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-05",
        "row_order": 5,
        "procedure": "Pi/ESP32 resets",
        "auto_metric_key": None,
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-06",
        "row_order": 6,
        "procedure": "Camera model FPS, latency and false positives",
        "auto_metric_key": "camera_fps_latency",
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-07",
        "row_order": 7,
        "procedure": "Thermal and acoustic in low light and motor noise",
        "auto_metric_key": None,
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-08",
        "row_order": 8,
        "procedure": "LiDAR obstacle check (if present)",
        "auto_metric_key": None,
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-09",
        "row_order": 9,
        "procedure": "Runtime test",
        "auto_metric_key": "runtime_s",
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-10",
        "row_order": 10,
        "procedure": "Wi-Fi loss -> motors stop",
        "auto_metric_key": "stop_time_link_loss_ms",
        "is_autonomy_prereq": True,
    },
    {
        "id": "tb-11",
        "row_order": 11,
        "procedure": "Command timeout",
        "auto_metric_key": "stop_time_cmd_timeout_ms",
        "is_autonomy_prereq": True,
    },
    {
        "id": "tb-12",
        "row_order": 12,
        "procedure": "Low battery -> safe state",
        "auto_metric_key": None,
        "is_autonomy_prereq": True,
    },
    {
        "id": "tb-13",
        "row_order": 13,
        "procedure": "False sensor signal keeps confidence below threshold",
        "auto_metric_key": None,
        "is_autonomy_prereq": False,
    },
    {
        "id": "tb-14",
        "row_order": 14,
        "procedure": "Person detected -> candidate appears on map",
        "auto_metric_key": "time_to_first_candidate_s",
        "is_autonomy_prereq": True,
    },
]


class Database:
    """Thread-safe SQLite store with strictly append-only event log."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._seed_test_bench()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    t REAL NOT NULL,
                    mission_id TEXT,
                    event_type TEXT NOT NULL,
                    source TEXT NOT NULL,
                    message TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    simulated INTEGER NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS missions (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    run_category TEXT NOT NULL DEFAULT 'standard',
                    start_t REAL NOT NULL,
                    end_t REAL,
                    status TEXT NOT NULL,
                    deployment_mode TEXT NOT NULL,
                    simulated INTEGER NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    area_covered_m2 REAL NOT NULL DEFAULT 0.0,
                    metrics_json TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS pose_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id TEXT NOT NULL,
                    t REAL NOT NULL,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    yaw REAL NOT NULL,
                    source TEXT NOT NULL,
                    confidence REAL,
                    simulated INTEGER NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS candidates (
                    id TEXT NOT NULL,
                    mission_id TEXT NOT NULL,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    uncertainty_m REAL NOT NULL,
                    t_first REAL NOT NULL,
                    t_last REAL NOT NULL,
                    confidence REAL NOT NULL,
                    state TEXT NOT NULL,
                    sources_json TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    snapshot_path TEXT,
                    status_history_json TEXT NOT NULL,
                    operator_action TEXT,
                    operator_note TEXT NOT NULL DEFAULT '',
                    simulated INTEGER NOT NULL,
                    PRIMARY KEY (id, mission_id)
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS test_bench_rows (
                    id TEXT PRIMARY KEY,
                    row_order INTEGER NOT NULL,
                    procedure TEXT NOT NULL,
                    target TEXT NOT NULL DEFAULT '',
                    measured TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'NOT MEASURED',
                    date TEXT NOT NULL DEFAULT '',
                    operator TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    auto_metric_key TEXT,
                    is_autonomy_prereq INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS maps (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created_t REAL NOT NULL,
                    simulated INTEGER NOT NULL,
                    data_json TEXT NOT NULL
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS localisation_checks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id TEXT,
                    t REAL NOT NULL,
                    true_x REAL NOT NULL,
                    true_y REAL NOT NULL,
                    estimated_x REAL NOT NULL,
                    estimated_y REAL NOT NULL,
                    error_m REAL NOT NULL,
                    candidate_id TEXT,
                    simulated INTEGER NOT NULL
                );
                """
            )
            self._conn.commit()

    def _seed_test_bench(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM test_bench_rows")
            count = cur.fetchone()[0]
            if count == 0:
                for row in SEED_TEST_BENCH_ROWS:
                    cur.execute(
                        """
                        INSERT INTO test_bench_rows
                        (id, row_order, procedure, target, measured, status, date, operator, notes, auto_metric_key, is_autonomy_prereq)
                        VALUES (?, ?, ?, '', '', ?, '', '', '', ?, ?)
                        """,
                        (
                            row["id"],
                            row["row_order"],
                            row["procedure"],
                            TestStatus.NOT_MEASURED.value,
                            row["auto_metric_key"],
                            1 if row["is_autonomy_prereq"] else 0,
                        ),
                    )
                self._conn.commit()

    # --- Append-only Event Log ---
    def append_event(self, event: EventRecord) -> EventRecord:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO events (t, mission_id, event_type, source, message, data_json, simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.t,
                    event.mission_id,
                    event.event_type,
                    event.source,
                    event.message,
                    json.dumps(event.data),
                    1 if event.simulated else 0,
                ),
            )
            self._conn.commit()
            event.id = cur.lastrowid
            return event

    def list_events(self, mission_id: Optional[str] = None, limit: int = 250) -> list[EventRecord]:
        with self._lock:
            cur = self._conn.cursor()
            if mission_id:
                cur.execute(
                    "SELECT * FROM events WHERE mission_id = ? ORDER BY id DESC LIMIT ?",
                    (mission_id, limit),
                )
            else:
                cur.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
            rows = cur.fetchall()
            out: list[EventRecord] = []
            for r in reversed(rows):
                out.append(
                    EventRecord(
                        id=r["id"],
                        t=r["t"],
                        mission_id=r["mission_id"],
                        event_type=r["event_type"],
                        source=r["source"],
                        message=r["message"],
                        data=json.loads(r["data_json"]),
                        simulated=bool(r["simulated"]),
                    )
                )
            return out

    # --- Missions ---
    def create_mission(
        self,
        mission_id: str,
        name: str,
        run_category: str,
        deployment_mode: str,
        simulated: bool,
        notes: str = "",
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO missions (id, name, run_category, start_t, end_t, status, deployment_mode, simulated, notes, area_covered_m2, metrics_json)
                VALUES (?, ?, ?, ?, NULL, 'ACTIVE', ?, ?, ?, 0.0, '{}')
                """,
                (mission_id, name, run_category, now, deployment_mode, 1 if simulated else 0, notes),
            )
            self._conn.commit()
            return self.get_mission(mission_id)  # type: ignore[return-value]

    def stop_mission(self, mission_id: str, area_covered_m2: float, metrics: dict[str, Any]) -> Optional[dict[str, Any]]:
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                UPDATE missions
                SET end_t = ?, status = 'COMPLETED', area_covered_m2 = ?, metrics_json = ?
                WHERE id = ?
                """,
                (now, area_covered_m2, json.dumps(metrics), mission_id),
            )
            self._conn.commit()
            return self.get_mission(mission_id)

    def get_mission(self, mission_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM missions WHERE id = ?", (mission_id,))
            r = cur.fetchone()
            if not r:
                return None
            return {
                "id": r["id"],
                "name": r["name"],
                "run_category": r["run_category"],
                "start_t": r["start_t"],
                "end_t": r["end_t"],
                "status": r["status"],
                "deployment_mode": r["deployment_mode"],
                "simulated": bool(r["simulated"]),
                "notes": r["notes"],
                "area_covered_m2": r["area_covered_m2"],
                "metrics": json.loads(r["metrics_json"]),
            }

    def list_missions(self) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM missions ORDER BY start_t DESC")
            return [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "run_category": r["run_category"],
                    "start_t": r["start_t"],
                    "end_t": r["end_t"],
                    "status": r["status"],
                    "deployment_mode": r["deployment_mode"],
                    "simulated": bool(r["simulated"]),
                    "notes": r["notes"],
                    "area_covered_m2": r["area_covered_m2"],
                    "metrics": json.loads(r["metrics_json"]),
                }
                for r in cur.fetchall()
            ]

    # --- Pose samples ---
    def record_pose(self, mission_id: str, pose: Pose, simulated: bool) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO pose_samples (mission_id, t, x, y, yaw, source, confidence, simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mission_id, pose.t, pose.x, pose.y, pose.yaw, pose.source, pose.confidence, 1 if simulated else 0),
            )
            self._conn.commit()

    def get_pose_trail(self, mission_id: str) -> list[Pose]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM pose_samples WHERE mission_id = ? ORDER BY t ASC", (mission_id,))
            return [
                Pose(
                    t=r["t"],
                    x=r["x"],
                    y=r["y"],
                    yaw=r["yaw"],
                    source=r["source"],
                    confidence=r["confidence"],
                )
                for r in cur.fetchall()
            ]

    # --- Candidates ---
    def upsert_candidate(self, mission_id: str, candidate: Candidate) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO candidates
                (id, mission_id, x, y, uncertainty_m, t_first, t_last, confidence, state, sources_json, evidence_json, snapshot_path, status_history_json, operator_action, operator_note, simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id, mission_id) DO UPDATE SET
                    x=excluded.x,
                    y=excluded.y,
                    uncertainty_m=excluded.uncertainty_m,
                    t_last=excluded.t_last,
                    confidence=excluded.confidence,
                    state=excluded.state,
                    sources_json=excluded.sources_json,
                    evidence_json=excluded.evidence_json,
                    snapshot_path=COALESCE(excluded.snapshot_path, candidates.snapshot_path),
                    status_history_json=excluded.status_history_json,
                    operator_action=excluded.operator_action,
                    operator_note=excluded.operator_note,
                    simulated=excluded.simulated
                """,
                (
                    candidate.id,
                    mission_id,
                    candidate.x,
                    candidate.y,
                    candidate.uncertainty_m,
                    candidate.t_first,
                    candidate.t_last,
                    candidate.confidence,
                    candidate.state.value,
                    json.dumps(candidate.sources),
                    json.dumps([e.model_dump() for e in candidate.evidence]),
                    candidate.snapshot_path,
                    json.dumps([h.model_dump() for h in candidate.status_history]),
                    candidate.operator_action,
                    candidate.operator_note,
                    1 if candidate.simulated else 0,
                ),
            )
            self._conn.commit()

    def list_candidates(self, mission_id: str) -> list[Candidate]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT * FROM candidates WHERE mission_id = ? ORDER BY confidence DESC, t_last DESC",
                (mission_id,),
            )
            out: list[Candidate] = []
            for r in cur.fetchall():
                out.append(
                    Candidate(
                        id=r["id"],
                        mission_id=r["mission_id"],
                        x=r["x"],
                        y=r["y"],
                        uncertainty_m=r["uncertainty_m"],
                        t_first=r["t_first"],
                        t_last=r["t_last"],
                        confidence=r["confidence"],
                        state=r["state"],
                        sources=json.loads(r["sources_json"]),
                        evidence=json.loads(r["evidence_json"]),
                        snapshot_path=r["snapshot_path"],
                        status_history=json.loads(r["status_history_json"]),
                        operator_action=r["operator_action"],
                        operator_note=r["operator_note"],
                        simulated=bool(r["simulated"]),
                    )
                )
            return out

    # --- Test Bench ---
    def list_test_bench_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM test_bench_rows ORDER BY row_order ASC")
            return [
                {
                    "id": r["id"],
                    "row_order": r["row_order"],
                    "procedure": r["procedure"],
                    "target": r["target"],
                    "measured": r["measured"],
                    "status": r["status"],
                    "date": r["date"],
                    "operator": r["operator"],
                    "notes": r["notes"],
                    "auto_metric_key": r["auto_metric_key"],
                    "is_autonomy_prereq": bool(r["is_autonomy_prereq"]),
                }
                for r in cur.fetchall()
            ]

    def update_test_bench_row(self, row_id: str, updates: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {"target", "measured", "status", "date", "operator", "notes"}
        filtered = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if not filtered:
            return self.get_test_bench_row(row_id)
        with self._lock:
            set_clause = ", ".join(f"{k} = ?" for k in filtered.keys())
            values = list(filtered.values()) + [row_id]
            cur = self._conn.cursor()
            cur.execute(f"UPDATE test_bench_rows SET {set_clause} WHERE id = ?", values)
            self._conn.commit()
            return self.get_test_bench_row(row_id)

    def get_test_bench_row(self, row_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM test_bench_rows WHERE id = ?", (row_id,))
            r = cur.fetchone()
            if not r:
                return None
            return {
                "id": r["id"],
                "row_order": r["row_order"],
                "procedure": r["procedure"],
                "target": r["target"],
                "measured": r["measured"],
                "status": r["status"],
                "date": r["date"],
                "operator": r["operator"],
                "notes": r["notes"],
                "auto_metric_key": r["auto_metric_key"],
                "is_autonomy_prereq": bool(r["is_autonomy_prereq"]),
            }

    def are_autonomy_prereqs_passed(self) -> tuple[bool, list[str]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT procedure, status FROM test_bench_rows WHERE is_autonomy_prereq = 1 ORDER BY row_order ASC")
            unmet = [r["procedure"] for r in cur.fetchall() if r["status"] != TestStatus.PASSED.value]
            return len(unmet) == 0, unmet

    # --- Saved Maps ---
    def save_map(self, map_id: str, name: str, simulated: bool, data: dict[str, Any]) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO maps (id, name, created_t, simulated, data_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, data_json=excluded.data_json
                """,
                (map_id, name, now, 1 if simulated else 0, json.dumps(data)),
            )
            self._conn.commit()
            return {"id": map_id, "name": name, "created_t": now, "simulated": simulated, "data": data}

    def list_maps(self) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM maps ORDER BY created_t DESC")
            return [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "created_t": r["created_t"],
                    "simulated": bool(r["simulated"]),
                    "data": json.loads(r["data_json"]),
                }
                for r in cur.fetchall()
            ]

    # --- Localisation checks ---
    def add_localisation_check(
        self,
        mission_id: Optional[str],
        true_x: float,
        true_y: float,
        estimated_x: float,
        estimated_y: float,
        error_m: float,
        candidate_id: Optional[str],
        simulated: bool,
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO localisation_checks
                (mission_id, t, true_x, true_y, estimated_x, estimated_y, error_m, candidate_id, simulated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mission_id,
                    now,
                    true_x,
                    true_y,
                    estimated_x,
                    estimated_y,
                    error_m,
                    candidate_id,
                    1 if simulated else 0,
                ),
            )
            self._conn.commit()
            return {
                "id": cur.lastrowid,
                "mission_id": mission_id,
                "t": now,
                "true_x": true_x,
                "true_y": true_y,
                "estimated_x": estimated_x,
                "estimated_y": estimated_y,
                "error_m": error_m,
                "candidate_id": candidate_id,
                "simulated": simulated,
            }

    def list_localisation_checks(self, mission_id: Optional[str] = None) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            if mission_id:
                cur.execute("SELECT * FROM localisation_checks WHERE mission_id = ? ORDER BY id DESC", (mission_id,))
            else:
                cur.execute("SELECT * FROM localisation_checks ORDER BY id DESC LIMIT 50")
            return [dict(r) for r in cur.fetchall()]
