from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

from app.models import Pose
from app.vision.detector import DetectionBox


@dataclass
class TrackState:
    track_id: int
    last_cx: float
    last_cy: float
    last_box: DetectionBox
    history: deque[bool] = field(default_factory=lambda: deque(maxlen=5))
    last_seen_t: float = 0.0
    last_emitted_t: float = 0.0
    est_x: float = 0.0
    est_y: float = 0.0
    uncertainty_m: float = 1.0


class TargetTracker:
    """
    Centroid tracker with N-of-M temporal filter, duplicate suppression,
    and camera-geometry map position estimation (explicitly labelled 'estimated' with uncertainty radius).
    """

    def __init__(
        self,
        temporal_n: int = 3,
        temporal_m: int = 5,
        duplicate_radius_m: float = 1.2,
        duplicate_cooldown_s: float = 15.0,
    ):
        self.temporal_n = max(1, temporal_n)
        self.temporal_m = max(self.temporal_n, temporal_m)
        self.duplicate_radius_m = duplicate_radius_m
        self.duplicate_cooldown_s = duplicate_cooldown_s
        self._next_track_id = 1
        self.tracks: dict[int, TrackState] = {}
        self.recent_emissions: list[tuple[float, float, float]] = []  # (x, y, t)

    def update_params(
        self,
        temporal_n: int,
        temporal_m: int,
        duplicate_radius_m: float,
        duplicate_cooldown_s: float,
    ) -> None:
        self.temporal_n = max(1, temporal_n)
        self.temporal_m = max(self.temporal_n, temporal_m)
        self.duplicate_radius_m = duplicate_radius_m
        self.duplicate_cooldown_s = duplicate_cooldown_s

    @staticmethod
    def estimate_map_position(
        pose: Pose,
        box: DetectionBox,
        frame_w: int,
        frame_h: int,
        fov_deg: float = 72.0,
        lidar_cues: Optional[dict[str, Any]] = None,
    ) -> tuple[float, float, float]:
        """
        Projects bounding box bearing + estimated range onto 2D map coordinates.
        Returns (est_x, est_y, uncertainty_m).
        """
        cx = (box.x1 + box.x2) / 2.0
        box_h = max(12.0, float(box.y2 - box.y1))
        rel_norm = (cx / max(1.0, float(frame_w))) - 0.5
        bearing_offset = -rel_norm * math.radians(fov_deg)  # +yaw is left in image x? Standard: +x right -> -yaw

        # Pinhole range estimate assuming nominal 1.65m standing/crouched stature scaled to 480px ref
        scale_h = box_h * (480.0 / max(1.0, float(frame_h)))
        est_range_m = max(0.6, min(9.0, 270.0 / scale_h))
        uncertainty_m = round(0.45 + est_range_m * 0.16, 2)

        # Refine range if LiDAR beam near bearing is available
        if isinstance(lidar_cues, dict) and lidar_cues.get("health") == "OK":
            bearing_deg = math.degrees(bearing_offset)
            best_r = None
            best_diff = 999.0
            for pt in lidar_cues.get("ranges", []):
                diff = abs(pt["angle_deg"] - bearing_deg)
                if diff < best_diff:
                    best_diff = diff
                    best_r = pt["range_m"]
            if best_r is not None and best_diff <= 7.0 and abs(best_r - est_range_m) < 2.0:
                est_range_m = best_r
                uncertainty_m = round(0.28 + est_range_m * 0.08, 2)

        world_ang = pose.yaw - (rel_norm * math.radians(fov_deg))
        est_x = round(pose.x + est_range_m * math.cos(world_ang), 2)
        est_y = round(pose.y + est_range_m * math.sin(world_ang), 2)
        return est_x, est_y, uncertainty_m

    def update(
        self,
        boxes: list[DetectionBox],
        pose: Pose,
        frame_w: int,
        frame_h: int,
        fov_deg: float = 72.0,
        lidar_cues: Optional[dict[str, Any]] = None,
    ) -> list[dict[str, Any]]:
        """
        Updates active tracks with current frame detections.
        Returns confirmed temporal-filtered targets that pass duplicate suppression.
        """
        now = time.time()
        matched_tracks: set[int] = set()
        results: list[dict[str, Any]] = []

        for box in boxes:
            cx = (box.x1 + box.x2) / 2.0
            cy = (box.y1 + box.y2) / 2.0
            best_tid: Optional[int] = None
            best_dist = 90.0  # pixel centroid gate

            for tid, tr in self.tracks.items():
                if tid in matched_tracks:
                    continue
                d = math.hypot(cx - tr.last_cx, cy - tr.last_cy)
                if d < best_dist:
                    best_dist = d
                    best_tid = tid

            est_x, est_y, unc_m = self.estimate_map_position(pose, box, frame_w, frame_h, fov_deg, lidar_cues)

            if best_tid is None:
                tid = self._next_track_id
                self._next_track_id += 1
                tr = TrackState(
                    track_id=tid,
                    last_cx=cx,
                    last_cy=cy,
                    last_box=box,
                    history=deque([True], maxlen=self.temporal_m),
                    last_seen_t=now,
                    est_x=est_x,
                    est_y=est_y,
                    uncertainty_m=unc_m,
                )
                self.tracks[tid] = tr
                matched_tracks.add(tid)
            else:
                tr = self.tracks[best_tid]
                if tr.history.maxlen != self.temporal_m:
                    tr.history = deque(tr.history, maxlen=self.temporal_m)
                tr.last_cx = cx
                tr.last_cy = cy
                tr.last_box = box
                tr.history.append(True)
                tr.last_seen_t = now
                tr.est_x = est_x
                tr.est_y = est_y
                tr.uncertainty_m = unc_m
                matched_tracks.add(best_tid)

        # Mark missed frames for unmatched tracks and prune stale tracks
        stale_ids = []
        for tid, tr in self.tracks.items():
            if tid not in matched_tracks:
                tr.history.append(False)
                if (now - tr.last_seen_t) > 3.0:
                    stale_ids.append(tid)
        for tid in stale_ids:
            del self.tracks[tid]

        # Clean expired duplicate suppression windows
        self.recent_emissions = [
            (rx, ry, rt) for (rx, ry, rt) in self.recent_emissions if (now - rt) <= self.duplicate_cooldown_s
        ]

        # Check temporal N-of-M and duplicate suppression
        for tid in matched_tracks:
            tr = self.tracks[tid]
            hits = sum(1 for h in tr.history if h)
            if hits < self.temporal_n:
                continue

            # Duplicate suppression by spatial radius within cooldown
            is_dup = any(
                math.hypot(tr.est_x - rx, tr.est_y - ry) <= self.duplicate_radius_m
                for (rx, ry, _) in self.recent_emissions
            )
            results.append(
                {
                    "track_id": tid,
                    "box": tr.last_box,
                    "confidence": tr.last_box.confidence,
                    "est_x": tr.est_x,
                    "est_y": tr.est_y,
                    "uncertainty_m": tr.uncertainty_m,
                    "hits": hits,
                    "window": len(tr.history),
                    "suppressed_duplicate": is_dup,
                }
            )
            if not is_dup:
                tr.last_emitted_t = now
                self.recent_emissions.append((tr.est_x, tr.est_y, now))

        return results
