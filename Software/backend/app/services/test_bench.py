from __future__ import annotations

import csv
import io
import math
import re
import time
from typing import Any, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from app.database import Database
from app.models import CandidateState


def _extract_first_number(text: str) -> Optional[float]:
    if not text or not text.strip():
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def compute_variance_pct(target: str, measured: str) -> str:
    t_val = _extract_first_number(target)
    m_val = _extract_first_number(measured)
    if t_val is None or m_val is None or t_val == 0:
        return ""
    pct = ((m_val - t_val) / abs(t_val)) * 100.0
    return f"{pct:+.1f}%"


class TestBenchService:
    """Computes Stage 3 validation metrics, baseline comparisons, and CSV/PNG exports."""

    __test__ = False

    def __init__(self, db: Database):
        self.db = db

    def compute_auto_metrics(
        self,
        mission_id: Optional[str],
        detector_fps: Optional[float],
        detector_latency_ms: Optional[float],
        camera_fps: Optional[float],
        camera_latency_ms: Optional[float],
        link_loss_stop_ms: Optional[float],
        cmd_timeout_stop_ms: Optional[float],
    ) -> dict[str, Any]:
        missions = self.db.list_missions()
        mission = next((m for m in missions if m["id"] == mission_id), None) if mission_id else (missions[0] if missions else None)

        candidates = self.db.list_candidates(mission["id"]) if mission else []
        events = self.db.list_events(mission["id"], limit=1000) if mission else []
        trail = self.db.get_pose_trail(mission["id"]) if mission else []
        loc_checks = self.db.list_localisation_checks(mission["id"] if mission else None)

        confirmed = sum(1 for c in candidates if c.state == CandidateState.OPERATOR_CONFIRMED)
        rejected = sum(1 for c in candidates if c.state == CandidateState.OPERATOR_REJECTED)
        total_labelled = confirmed + rejected

        precision = round(confirmed / total_labelled, 3) if total_labelled > 0 else None
        # Recall requires known ground-truth positives; report only if operator-confirmed + missed checks or leave None
        recall = None
        f1 = None
        if precision is not None and recall is not None and (precision + recall) > 0:
            f1 = round(2 * precision * recall / (precision + recall), 3)

        time_to_first_candidate_s: Optional[float] = None
        if mission and candidates:
            earliest = min(c.t_first for c in candidates)
            time_to_first_candidate_s = round(max(0.0, earliest - mission["start_t"]), 2)

        runtime_s: Optional[float] = None
        if mission:
            end_t = mission["end_t"] if mission["end_t"] is not None else time.time()
            runtime_s = round(max(0.0, end_t - mission["start_t"]), 1)

        area_m2: Optional[float] = None
        if trail:
            cells = {(round(p.x * 2) / 2.0, round(p.y * 2) / 2.0) for p in trail}
            area_m2 = round(len(cells) * 0.25, 2)

        loc_error_m: Optional[float] = None
        if loc_checks:
            loc_error_m = round(sum(float(c["error_m"]) for c in loc_checks) / len(loc_checks), 3)

        # Latest safety response times from events if supervisor hasn't kept one in memory
        ev_link_ms = link_loss_stop_ms
        ev_cmd_ms = cmd_timeout_stop_ms
        for ev in reversed(events):
            if ev_link_ms is None and ev.event_type == "SAFETY_WIFI_LOSS":
                ev_link_ms = ev.data.get("response_time_ms")
            if ev_cmd_ms is None and ev.event_type == "SAFETY_COMMAND_TIMEOUT":
                ev_cmd_ms = ev.data.get("response_time_ms")

        return {
            "mission_id": mission["id"] if mission else None,
            "mission_name": mission["name"] if mission else None,
            "detection_latency_ms": detector_latency_ms,
            "detector_fps": detector_fps,
            "camera_fps": camera_fps,
            "camera_latency_ms": camera_latency_ms,
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "confirmed_count": confirmed,
            "rejected_count": rejected,
            "localisation_error_m": loc_error_m,
            "localisation_samples": len(loc_checks),
            "time_to_first_candidate_s": time_to_first_candidate_s,
            "area_covered_m2": area_m2,
            "stop_time_link_loss_ms": ev_link_ms,
            "stop_time_cmd_timeout_ms": ev_cmd_ms,
            "runtime_s": runtime_s,
        }

    def compare_runs(self, baseline_id: Optional[str] = None, assisted_id: Optional[str] = None) -> dict[str, Any]:
        missions = self.db.list_missions()
        baseline = (
            next((m for m in missions if m["id"] == baseline_id), None)
            if baseline_id
            else next((m for m in missions if m["run_category"] == "teleop_baseline"), None)
        )
        assisted = (
            next((m for m in missions if m["id"] == assisted_id), None)
            if assisted_id
            else next((m for m in missions if m["run_category"] == "assisted_run"), None)
        )

        def summarize(m: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
            if not m:
                return None
            cands = self.db.list_candidates(m["id"])
            events = self.db.list_events(m["id"], limit=1000)
            trail = self.db.get_pose_trail(m["id"])
            loc = self.db.list_localisation_checks(m["id"])
            end_t = m["end_t"] if m["end_t"] is not None else time.time()
            cells = {(round(p.x * 2) / 2.0, round(p.y * 2) / 2.0) for p in trail}
            safety_triggers = sum(1 for e in events if e.event_type.startswith("SAFETY_"))
            confirmed = sum(1 for c in cands if c.state == CandidateState.OPERATOR_CONFIRMED)
            rejected = sum(1 for c in cands if c.state == CandidateState.OPERATOR_REJECTED)
            ttfc = round(min(c.t_first for c in cands) - m["start_t"], 2) if cands else None
            return {
                "id": m["id"],
                "name": m["name"],
                "simulated": m["simulated"],
                "runtime_s": round(max(0.0, end_t - m["start_t"]), 1),
                "area_covered_m2": round(len(cells) * 0.25, 2) if trail else m["area_covered_m2"],
                "candidates_total": len(cands),
                "confirmed": confirmed,
                "rejected": rejected,
                "time_to_first_candidate_s": ttfc,
                "safety_triggers": safety_triggers,
                "mean_localisation_error_m": round(sum(x["error_m"] for x in loc) / len(loc), 3) if loc else None,
            }

        return {
            "baseline": summarize(baseline),
            "assisted": summarize(assisted),
            "missions": [{"id": m["id"], "name": m["name"], "run_category": m["run_category"], "simulated": m["simulated"]} for m in missions],
        }

    def export_csv(self) -> str:
        rows = self.db.list_test_bench_rows()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Procedure", "Target", "Measured", "Variance %", "Status", "Date", "Operator", "Notes"])
        for r in rows:
            var_pct = compute_variance_pct(r["target"], r["measured"])
            writer.writerow([
                r["procedure"],
                r["target"],
                r["measured"],
                var_pct,
                r["status"],
                r["date"],
                r["operator"],
                r["notes"],
            ])
        return buf.getvalue()

    def export_png(self) -> bytes:
        rows = self.db.list_test_bench_rows()
        fig_height = max(6.5, 1.4 + len(rows) * 0.42)
        fig, ax = plt.subplots(figsize=(13.5, fig_height), dpi=150)
        fig.patch.set_facecolor("#0f172a")
        ax.set_facecolor("#0f172a")
        ax.axis("off")

        ax.text(
            0.01,
            0.97,
            "SENTINEL-SAR Test Bench & Validation Matrix",
            color="#f8fafc",
            fontsize=14,
            fontweight="bold",
            transform=ax.transAxes,
        )
        ax.text(
            0.01,
            0.94,
            "Prototype - concept stage - decision support only | Empty cells = Not measured",
            color="#94a3b8",
            fontsize=9,
            transform=ax.transAxes,
        )

        col_labels = ["Procedure", "Target", "Measured", "Variance %", "Status"]
        cell_text = []
        cell_colors = []
        status_bg = {
            "NOT MEASURED": "#1e293b",
            "PASSED": "#14532d",
            "FAILED": "#7f1d1d",
            "PARTIAL": "#78350f",
        }

        for r in rows:
            var_pct = compute_variance_pct(r["target"], r["measured"])
            cell_text.append([
                r["procedure"],
                r["target"],
                r["measured"],
                var_pct,
                r["status"],
            ])
            bg = "#111827"
            st_bg = status_bg.get(r["status"], "#1e293b")
            cell_colors.append([bg, bg, bg, bg, st_bg])

        table = ax.table(
            cellText=cell_text,
            colLabels=col_labels,
            cellColours=cell_colors,
            colColours=["#1e293b"] * 5,
            cellLoc="left",
            colWidths=[0.42, 0.14, 0.16, 0.12, 0.16],
            bbox=[0.01, 0.03, 0.98, 0.89],
        )
        table.auto_set_font_size(False)
        table.set_fontsize(8.5)

        for (_, _), cell in table.get_celld().items():
            cell.set_edgecolor("#334155")
            cell.set_text_props(color="#f1f5f9")

        out = io.BytesIO()
        plt.savefig(out, format="png", facecolor=fig.get_facecolor(), bbox_inches="tight")
        plt.close(fig)
        out.seek(0)
        return out.read()
