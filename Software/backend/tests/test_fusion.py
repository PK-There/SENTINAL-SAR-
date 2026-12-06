from app.models import CandidateState
from app.vision.fusion import EvidenceFuser


def test_non_camera_only_capped_at_possible_human():
    fuser = EvidenceFuser(
        {
            "mode": "weighted",
            "weights": {"camera": 0.55, "thermal": 0.22, "acoustic": 0.15, "radar": 0.05, "co2": 0.03},
            "thresholds": {"possible_human": 0.30, "potential_survivor_high": 0.65},
            "unhealthy_ceiling_penalty": 0.20,
        }
    )
    # Strong thermal + acoustic + radar + CO2, but NO camera detection
    conf, state, evidence = fuser.fuse(
        {
            "thermal": {"score": 0.95, "health": "OK", "note": "hot spot"},
            "acoustic": {"score": 0.95, "health": "OK", "note": "tapping"},
            "radar": {"score": 0.95, "health": "OK", "note": "experimental cue"},
            "co2": {"score": 0.95, "health": "OK", "note": "elevated CO2"},
        },
        simulated=True,
    )
    assert conf < 0.65
    assert state in (CandidateState.NO_EVIDENCE, CandidateState.POSSIBLE_HUMAN)
    assert state != CandidateState.POTENTIAL_SURVIVOR_HIGH
    assert state != CandidateState.OPERATOR_CONFIRMED
    assert len(evidence) == 4


def test_camera_plus_complementary_reaches_high_candidate_never_auto_confirmed():
    fuser = EvidenceFuser(
        {
            "mode": "weighted",
            "weights": {"camera": 0.55, "thermal": 0.22, "acoustic": 0.15, "radar": 0.05, "co2": 0.03},
            "thresholds": {"possible_human": 0.30, "potential_survivor_high": 0.65},
            "unhealthy_ceiling_penalty": 0.20,
        }
    )
    conf, state, _ = fuser.fuse(
        {
            "camera": {"score": 0.90, "health": "OK", "note": "person detected"},
            "thermal": {"score": 0.80, "health": "OK", "note": "warm torso"},
        },
        simulated=True,
    )
    assert conf >= 0.65
    assert state == CandidateState.POTENTIAL_SURVIVOR_HIGH
    assert state != CandidateState.OPERATOR_CONFIRMED


def test_unhealthy_sensor_drops_confidence_ceiling():
    fuser = EvidenceFuser(
        {
            "mode": "weighted",
            "weights": {"camera": 0.55, "thermal": 0.22, "acoustic": 0.15, "radar": 0.05, "co2": 0.03},
            "thresholds": {"possible_human": 0.30, "potential_survivor_high": 0.65},
            "unhealthy_ceiling_penalty": 0.25,
        }
    )
    conf_healthy, _, _ = fuser.fuse(
        {
            "camera": {"score": 0.95, "health": "OK", "note": "ok"},
            "thermal": {"score": 0.85, "health": "OK", "note": "ok"},
        },
        simulated=False,
    )
    conf_unhealthy, _, _ = fuser.fuse(
        {
            "camera": {"score": 0.95, "health": "OK", "note": "ok"},
            "thermal": {"score": 0.85, "health": "FAULT", "note": "dropout"},
            "acoustic": {"score": 0.70, "health": "STALE", "note": "stale"},
        },
        simulated=False,
    )
    assert conf_unhealthy <= 0.50
    assert conf_unhealthy < conf_healthy


def test_log_odds_mode_respects_camera_ceiling():
    fuser = EvidenceFuser(
        {
            "mode": "log_odds",
            "weights": {"camera": 0.55, "thermal": 0.22, "acoustic": 0.15, "radar": 0.05, "co2": 0.03},
            "thresholds": {"possible_human": 0.30, "potential_survivor_high": 0.65},
            "unhealthy_ceiling_penalty": 0.20,
        }
    )
    conf, state, _ = fuser.fuse(
        {
            "thermal": {"score": 0.99, "health": "OK", "note": "heat"},
            "acoustic": {"score": 0.99, "health": "OK", "note": "voice"},
        },
        simulated=True,
    )
    assert conf <= 0.60
    assert state == CandidateState.POSSIBLE_HUMAN
