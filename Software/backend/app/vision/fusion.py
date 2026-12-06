from __future__ import annotations

import math
import time
from typing import Any, Optional

from app.models import Candidate, CandidateState, Evidence, StatusHistoryEntry


class EvidenceFuser:
    """
    Transparent multi-sensor evidence fusion.
    - Weighted sum (default) or log-odds mode behind a setting.
    - Camera + tracking is primary; thermal & acoustic complementary;
      radar experimental; CO2 optional context only.
    - A candidate supported ONLY by non-camera sensors can reach POSSIBLE_HUMAN at most.
    - Confidence ceiling drops when a contributing sensor is unhealthy.
    - Weights are labelled 'illustrative, not validated'.
    - Never auto-confirms survivors.
    """

    def __init__(self, fusion_cfg: dict[str, Any]):
        self.cfg = fusion_cfg

    def update_config(self, fusion_cfg: dict[str, Any]) -> None:
        self.cfg = fusion_cfg

    def fuse(
        self,
        sensor_inputs: dict[str, dict[str, Any]],
        simulated: bool,
        now: Optional[float] = None,
    ) -> tuple[float, CandidateState, list[Evidence]]:
        """
        sensor_inputs: mapping sensor_name -> {"score": float 0..1, "health": str, "note": str}
        Returns: (confidence 0..1, state, evidence_list)
        """
        t_now = now or time.time()
        mode = self.cfg.get("mode", "weighted")
        weights: dict[str, float] = self.cfg.get(
            "weights",
            {"camera": 0.55, "thermal": 0.22, "acoustic": 0.15, "radar": 0.05, "co2": 0.03},
        )
        thresholds = self.cfg.get("thresholds", {"possible_human": 0.30, "potential_survivor_high": 0.65})
        possible_thresh = float(thresholds.get("possible_human", 0.30))
        high_thresh = float(thresholds.get("potential_survivor_high", 0.65))
        unhealthy_penalty = float(self.cfg.get("unhealthy_ceiling_penalty", 0.20))

        evidence_list: list[Evidence] = []
        camera_active = False
        unhealthy_contributors = 0

        total_weight_present = 0.0
        weighted_sum = 0.0
        log_odds = -1.6  # Prior log-odds (~0.168 baseline)

        for sensor_name in ("camera", "thermal", "acoustic", "radar", "co2"):
            sdata = sensor_inputs.get(sensor_name)
            if not sdata:
                continue
            score = max(0.0, min(1.0, float(sdata.get("score", 0.0))))
            health = str(sdata.get("health", "OK"))
            weight = float(weights.get(sensor_name, 0.0))
            note = str(sdata.get("note", ""))

            if health != "OK":
                unhealthy_contributors += 1
                # Degraded/faulty sensor contributes zero positive confidence
                eff_score = 0.0
            else:
                eff_score = score

            if sensor_name == "camera" and health == "OK" and eff_score >= 0.35:
                camera_active = True

            evidence_list.append(
                Evidence(
                    sensor=sensor_name,  # type: ignore[arg-type]
                    t=t_now,
                    value=round(score, 3),
                    weight_used=weight,
                    health=health,
                    note=note,
                    simulated=simulated,
                )
            )

            total_weight_present += weight
            weighted_sum += eff_score * weight

            # Log-odds update (clamped likelihood ratio per sensor)
            p_s = max(0.05, min(0.95, 0.5 + (eff_score - 0.35) * 0.8))
            lr = math.log(p_s / (1.0 - p_s)) * max(0.1, weight * 2.5)
            log_odds += lr

        if mode == "log_odds":
            raw_conf = 1.0 / (1.0 + math.exp(-log_odds))
        else:
            # Weighted score normalized against active weight or full weight sum
            denom = max(0.55, sum(float(weights.get(s, 0.0)) for s in ("camera", "thermal", "acoustic", "radar", "co2")))
            raw_conf = weighted_sum / denom
            # Boost primary camera+tracking when camera strongly detects & complementary sensors absent/enabled
            if camera_active:
                cam_score = float(sensor_inputs["camera"]["score"])
                raw_conf = max(raw_conf, cam_score * 0.72 + weighted_sum * 0.28)

        # Ceiling rules
        ceiling = 1.0
        if not camera_active:
            # Non-camera sensors alone can reach POSSIBLE_HUMAN at most (strictly below potential_survivor_high)
            ceiling = min(ceiling, max(0.0, high_thresh - 0.05))
        if unhealthy_contributors > 0:
            ceiling = min(ceiling, max(0.25, 1.0 - unhealthy_contributors * unhealthy_penalty))

        confidence = round(max(0.0, min(ceiling, raw_conf)), 3)

        if confidence >= high_thresh and camera_active:
            state = CandidateState.POTENTIAL_SURVIVOR_HIGH
        elif confidence >= possible_thresh:
            state = CandidateState.POSSIBLE_HUMAN
        else:
            state = CandidateState.NO_EVIDENCE

        return confidence, state, evidence_list

    def apply_operator_action(
        self,
        candidate: Candidate,
        action: str,
        note: str,
        operator: str = "operator",
    ) -> Candidate:
        now = time.time()
        prev_state = candidate.state.value
        if action == "confirm":
            candidate.state = CandidateState.OPERATOR_CONFIRMED
            candidate.operator_action = "Operator-confirmed"
        elif action == "reject":
            candidate.state = CandidateState.OPERATOR_REJECTED
            candidate.operator_action = "Operator-rejected"
        elif action == "inspect":
            candidate.operator_action = "Inspected"

        if note:
            candidate.operator_note = note

        candidate.status_history.append(
            StatusHistoryEntry(
                t=now,
                from_state=prev_state,
                to_state=candidate.state.value,
                reason=note or f"Operator action: {action}",
                actor=operator,
                simulated=candidate.simulated,
            )
        )
        return candidate
