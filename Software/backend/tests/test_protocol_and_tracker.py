from app.adapters.serial_esp32 import MSG_DRIVE_CMD, build_frame, parse_frames
from app.models import Pose
from app.vision.detector import DetectionBox
from app.vision.tracker import TargetTracker


def test_serial_crc_frame_roundtrip_and_corruption_rejection():
    f1 = build_frame(MSG_DRIVE_CMD, seq=42, payload=b"\x01\x02\x03\x04")
    buf = bytearray(b"\x99\x00" + f1)  # leading garbage bytes
    parsed = parse_frames(buf)
    assert len(parsed) == 1
    msg_type, seq, payload = parsed[0]
    assert msg_type == MSG_DRIVE_CMD
    assert seq == 42
    assert payload == b"\x01\x02\x03\x04"

    # Corrupt one byte -> CRC must reject
    corrupt = bytearray(f1)
    corrupt[-3] ^= 0xFF
    assert parse_frames(corrupt) == []


def test_temporal_filter_n_of_m_and_duplicate_suppression():
    tracker = TargetTracker(temporal_n=3, temporal_m=5, duplicate_radius_m=1.2, duplicate_cooldown_s=15.0)
    pose = Pose(t=0.0, x=1.0, y=1.0, yaw=0.0, source="sim", confidence=0.95)
    box = DetectionBox(x1=300, y1=160, x2=340, y2=290, confidence=0.82)

    # Frames 1 and 2: below N=3
    assert tracker.update([box], pose, 640, 480) == []
    assert tracker.update([box], pose, 640, 480) == []

    # Frame 3: hits 3/3 -> emits non-suppressed detection
    res3 = tracker.update([box], pose, 640, 480)
    assert len(res3) == 1
    assert res3[0]["suppressed_duplicate"] is False

    # Frame 4: within duplicate suppression radius/cooldown -> suppressed_duplicate=True
    res4 = tracker.update([box], pose, 640, 480)
    assert len(res4) == 1
    assert res4[0]["suppressed_duplicate"] is True
