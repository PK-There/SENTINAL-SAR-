from __future__ import annotations

import numpy as np

from app.vision.camera_manager import CameraManager
from app.vision.detector import PersonDetector


def test_detector_onnx_standard_and_post_nms(monkeypatch) -> None:
    det = PersonDetector({"input_width": 640, "input_height": 640, "confidence_threshold": 0.4, "max_fps": 100})
    det._onnx_session = object()
    det._onnx_input_name = "images"

    # Case 1: Standard YOLO head [84, 8400] with 1 person detection at center (320, 320, 100x200)
    raw = np.zeros((1, 84, 100), dtype=np.float32)
    raw[0, 0, 0] = 320.0
    raw[0, 1, 0] = 320.0
    raw[0, 2, 0] = 100.0
    raw[0, 3, 0] = 200.0
    raw[0, 4, 0] = 0.85  # class 0 (person)
    monkeypatch.setattr(det, "sess_run", lambda blob: raw)

    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    res = det.process_frame(frame, is_simulated=False, camera_id="cam-front")
    assert res is not None
    boxes, _ = res
    assert len(boxes) == 1
    assert boxes[0].detector_backend == "onnx_yolo"
    assert abs(boxes[0].confidence - 0.85) < 1e-5
    assert 260 <= boxes[0].x1 <= 280
    assert 360 <= boxes[0].x2 <= 380

    # Case 2: Post-NMS [1, 2, 6] ignoring non-person class
    post_nms = np.array([[[10.0, 20.0, 110.0, 220.0, 0.9, 0.0], [10.0, 20.0, 110.0, 220.0, 0.95, 2.0]]], dtype=np.float32)
    monkeypatch.setattr(det, "sess_run", lambda blob: post_nms)
    res2 = det.process_frame(frame, is_simulated=False, camera_id="cam-rear")
    assert res2 is not None
    boxes2, _ = res2
    assert len(boxes2) == 1
    assert abs(boxes2[0].confidence - 0.9) < 1e-5


def test_camera_manager_multi_feed_config() -> None:
    cfg = {
        "cameras": [
            {"id": "cam-front", "name": "PiCam", "enabled": True, "source_type": "simulator", "source_uri": ""},
            {"id": "cam-rear", "name": "Drone", "enabled": True, "source_type": "simulator", "source_uri": ""},
        ]
    }
    cm = CameraManager(cfg)
    statuses = cm.get_feed_statuses()
    assert [s["id"] for s in statuses] == ["cam-front", "cam-rear"]
    assert "frame_width" in statuses[0]
    assert "frame_height" in statuses[0]
    cm.close_all()


def test_fallback_detects_close_skin_limb_region_when_enabled() -> None:
    det = PersonDetector(
        {
            "backend": "auto",
            "input_width": 640,
            "input_height": 640,
            "confidence_threshold": 0.45,
            "max_fps": 100,
            "enable_limb_cue": True,
        }
    )
    # Blank dark frame -> no detection
    blank = np.zeros((480, 640, 3), dtype=np.uint8)
    res_blank = det.process_frame(blank, is_simulated=False, camera_id="cam-front")
    assert res_blank is not None
    assert res_blank[0] == []

    # Synthetic skin-colored hand/limb rectangle in BGR (roughly B=110, G=145, R=205)
    hand_frame = np.zeros((480, 640, 3), dtype=np.uint8)
    hand_frame[140:340, 220:380] = (110, 145, 205)
    res_hand = det.process_frame(hand_frame, is_simulated=False, camera_id="cam-rear")
    assert res_hand is not None
    boxes, _ = res_hand
    assert len(boxes) == 1
    assert boxes[0].detector_backend == "opencv_hog+limb"
    assert 200 <= boxes[0].x1 <= 240
    assert 360 <= boxes[0].x2 <= 400


def test_onnx_backend_missing_model_reports_unavailable() -> None:
    det = PersonDetector({"backend": "onnx", "onnx_model_path": "models/does_not_exist.onnx", "max_fps": 100})
    assert det.model_loaded is False
    assert det.onnx_error is not None
    hand_frame = np.zeros((480, 640, 3), dtype=np.uint8)
    hand_frame[140:340, 220:380] = (110, 145, 205)
    res = det.process_frame(hand_frame, is_simulated=False, camera_id="cam-front")
    assert res is not None
    boxes, _ = res
    assert boxes == []
    assert det.active_backend == "onnx_unavailable"
