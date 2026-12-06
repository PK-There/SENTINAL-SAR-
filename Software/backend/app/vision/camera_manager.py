from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import cv2
import numpy as np

from app.adapters.base import RobotAdapter


class _CaptureWorker:
    """
    Background thread that continuously drains a VideoCapture into a 1-frame
    latest buffer, with automatic reconnect on stream drop.
    """

    def __init__(self, source_type: str, source_uri: str):
        self.source_type = source_type
        self.source_uri = source_uri.strip()
        self._lock = threading.Lock()
        self._frame: Optional[np.ndarray] = None
        self._frame_t: Optional[float] = None
        self._latency_ms: Optional[float] = None
        self._error: Optional[str] = None
        self._running = True
        self._cap: Optional[cv2.VideoCapture] = None
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _open(self) -> Optional[cv2.VideoCapture]:
        if not self.source_uri and self.source_type != "picamera":
            return None
        try:
            if self.source_type == "usb":
                target: Any = int(self.source_uri) if self.source_uri.isdigit() else self.source_uri
            elif self.source_type == "picamera" and self.source_uri.isdigit():
                target = int(self.source_uri)
            else:
                target = self.source_uri
            cap = cv2.VideoCapture(target)
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass
            if cap.isOpened():
                return cap
            cap.release()
        except Exception as exc:
            with self._lock:
                self._error = str(exc)
        return None

    def _close_cap(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None

    def _loop(self) -> None:
        consecutive_failures = 0
        while self._running:
            if self._cap is None or not self._cap.isOpened():
                self._close_cap()
                self._cap = self._open()
                if self._cap is None:
                    with self._lock:
                        if not self._error:
                            self._error = "Unable to open stream"
                    time.sleep(1.5)
                    continue

            t0 = time.perf_counter()
            try:
                ok, frame = self._cap.read()
            except Exception as exc:
                ok, frame = False, None
                with self._lock:
                    self._error = str(exc)

            if not ok or frame is None:
                consecutive_failures += 1
                if consecutive_failures >= 5:
                    self._close_cap()
                    consecutive_failures = 0
                    with self._lock:
                        self._error = "Stream read failed; reconnecting"
                    time.sleep(1.0)
                else:
                    time.sleep(0.05)
                continue

            consecutive_failures = 0
            cap_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            now = time.time()
            with self._lock:
                self._frame = frame
                self._frame_t = now
                self._latency_ms = cap_ms
                self._error = None

        self._close_cap()

    def take_latest(self) -> tuple[Optional[np.ndarray], Optional[float], Optional[float], Optional[str]]:
        with self._lock:
            frame = self._frame
            self._frame = None
            return frame, self._frame_t, self._latency_ms, self._error

    def stop(self) -> None:
        self._running = False


@dataclass
class CameraFeedState:
    id: str
    name: str
    enabled: bool
    source_type: str
    source_uri: str
    fov_deg: float
    status: str = "NOT_CONNECTED"  # CONNECTED | STALE | FAILED | NOT_CONNECTED
    fps: Optional[float] = None
    latency_ms: Optional[float] = None
    stale: bool = False
    last_frame_t: Optional[float] = None
    last_frame: Optional[np.ndarray] = None
    last_jpeg: Optional[bytes] = None
    frame_width: Optional[int] = None
    frame_height: Optional[int] = None
    error: Optional[str] = None
    _timestamps: list[float] = field(default_factory=list)


class CameraManager:
    """
    Manages up to 3 simultaneous configurable camera feeds (simulator, MJPEG, RTSP, USB, Pi camera).
    Real camera feeds are drained in isolated background threads so a stalled stream never
    blocks the console loop or other feeds.
    """

    def __init__(self, hardware_cfg: dict[str, Any], stale_frame_ms: float = 1500.0):
        self.stale_frame_ms = stale_frame_ms
        self.feeds: dict[str, CameraFeedState] = {}
        self._workers: dict[str, _CaptureWorker] = {}
        self.reload_config(hardware_cfg, stale_frame_ms)

    def close_all(self) -> None:
        for worker in self._workers.values():
            worker.stop()
        self._workers.clear()

    def reload_config(self, hardware_cfg: dict[str, Any], stale_frame_ms: float = 1500.0) -> None:
        self.stale_frame_ms = stale_frame_ms
        self.close_all()

        new_feeds: dict[str, CameraFeedState] = {}
        for cam in hardware_cfg.get("cameras", [])[:3]:
            cid = cam["id"]
            feed = CameraFeedState(
                id=cid,
                name=cam.get("name", cid),
                enabled=bool(cam.get("enabled", False)),
                source_type=cam.get("source_type", "simulator"),
                source_uri=str(cam.get("source_uri", "")),
                fov_deg=float(cam.get("fov_deg", 72.0)),
            )
            new_feeds[cid] = feed
            if feed.enabled and feed.source_type in ("mjpeg", "rtsp", "usb", "picamera"):
                if feed.source_uri.strip() or feed.source_type == "picamera":
                    self._workers[cid] = _CaptureWorker(feed.source_type, feed.source_uri)
        self.feeds = new_feeds

    async def poll_all(self, adapter: RobotAdapter) -> None:
        now = time.time()
        for cid, feed in self.feeds.items():
            if not feed.enabled:
                feed.status = "NOT_CONNECTED"
                feed.fps = None
                feed.latency_ms = None
                feed.stale = False
                continue

            t_start = time.perf_counter()
            frame: Optional[np.ndarray] = None
            capture_ms: Optional[float] = None
            worker_err: Optional[str] = None

            try:
                if feed.source_type == "simulator":
                    frame = await adapter.get_camera_frame(cid)
                    if frame is not None:
                        capture_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
                elif feed.source_type in ("mjpeg", "rtsp", "usb", "picamera"):
                    worker = self._workers.get(cid)
                    if worker is not None:
                        frame, _ft, capture_ms, worker_err = worker.take_latest()
                    if frame is None and not getattr(adapter, "is_simulated", False):
                        frame = await adapter.get_camera_frame(cid)
                        if frame is not None:
                            capture_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
                else:
                    frame = await adapter.get_camera_frame(cid)
                    if frame is not None:
                        capture_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
            except Exception as exc:
                feed.status = "FAILED"
                feed.error = str(exc)
                feed.stale = True
                continue

            if frame is None:
                if worker_err:
                    feed.error = worker_err
                if feed.last_frame_t is None:
                    feed.status = "NOT_CONNECTED"
                    feed.fps = None
                    feed.latency_ms = None
                    feed.stale = False
                else:
                    age_ms = (now - feed.last_frame_t) * 1000.0
                    feed.stale = age_ms > self.stale_frame_ms
                    feed.status = "STALE" if feed.stale else "CONNECTED"
                continue

            fh, fw = frame.shape[:2]
            feed.last_frame = frame
            feed.frame_width = int(fw)
            feed.frame_height = int(fh)
            feed.last_frame_t = now
            feed.latency_ms = capture_ms
            feed.stale = False
            feed.status = "CONNECTED"
            feed.error = None

            feed._timestamps.append(now)
            cutoff = now - 2.0
            feed._timestamps = [ts for ts in feed._timestamps if ts >= cutoff]
            if len(feed._timestamps) >= 2:
                span = feed._timestamps[-1] - feed._timestamps[0]
                if span > 0:
                    feed.fps = round((len(feed._timestamps) - 1) / span, 1)

            ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok:
                feed.last_jpeg = jpg.tobytes()

    def get_feed_statuses(self) -> list[dict[str, Any]]:
        now = time.time()
        out = []
        for feed in self.feeds.values():
            if not feed.enabled:
                continue
            age_ms = round((now - feed.last_frame_t) * 1000.0, 1) if feed.last_frame_t else None
            if age_ms is not None and age_ms > self.stale_frame_ms:
                feed.stale = True
                if feed.status == "CONNECTED":
                    feed.status = "STALE"
            out.append(
                {
                    "id": feed.id,
                    "name": feed.name,
                    "source_type": feed.source_type,
                    "status": feed.status,
                    "fps": feed.fps,
                    "latency_ms": feed.latency_ms,
                    "stale": feed.stale,
                    "frame_age_ms": age_ms,
                    "frame_width": feed.frame_width,
                    "frame_height": feed.frame_height,
                    "error": feed.error,
                }
            )
        return out

    def get_latest_jpeg(self, camera_id: str) -> Optional[bytes]:
        feed = self.feeds.get(camera_id)
        if not feed or not feed.enabled:
            return None
        return feed.last_jpeg

    def get_latest_frame(self, camera_id: str) -> Optional[np.ndarray]:
        feed = self.feeds.get(camera_id)
        if not feed or not feed.enabled:
            return None
        return feed.last_frame
