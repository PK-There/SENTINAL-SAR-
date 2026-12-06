from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

logger = logging.getLogger("sentinel.detector")

ONNX_BACKEND = "onnx_yolo"  # label shown on the dashboard / used in events


@dataclass
class DetectionBox:
    x1: int
    y1: int
    x2: int
    y2: int
    confidence: float
    label: str = "potential_human"
    detector_backend: str = "unknown"


class PersonDetector:
    """
    Person detector.
    Backends:
      - ONNX runtime (YOLO11 / YOLO26 person class)  <- use this for the real PiCam
      - OpenCV HOG people detector (weak offline fallback, only if backend is "auto"/"opencv_hog")
      - Simulator mannequin silhouette detector (HSV/contour on rendered frames)
    The skin-colour "limb" cue is OFF by default (it fires on beige walls / wood / skin-toned
    objects). Enable it only with detection.enable_limb_cue: true.
    Exposes measured FPS and frame-to-detection latency.
    """

    def __init__(self, detection_cfg: dict[str, Any]):
        self._cfg = detection_cfg
        self._onnx_session = None
        self._onnx_input_name: Optional[str] = None
        self._model_size: Optional[int] = None  # static input size read from the model, if any
        self.onnx_error: Optional[str] = None
        self._hog = None
        if hasattr(cv2, "HOGDescriptor") and hasattr(cv2, "HOGDescriptor_getDefaultPeopleDetector"):
            try:
                self._hog = cv2.HOGDescriptor()
                self._hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            except Exception:
                self._hog = None
        self._last_run_by_cam: dict[str, float] = {}
        self._infer_timestamps: list[float] = []
        self.measured_fps: Optional[float] = None
        self.last_latency_ms: Optional[float] = None
        self.active_backend: str = "uninitialized"
        self._load_onnx_if_configured()

    # ------------------------------------------------------------------ config / model loading
    @property
    def model_loaded(self) -> bool:
        return self._onnx_session is not None

    def update_config(self, detection_cfg: dict[str, Any]) -> None:
        old_path = self._cfg.get("onnx_model_path", "")
        old_threads = self._cfg.get("onnx_threads")
        self._cfg = detection_cfg
        if detection_cfg.get("onnx_model_path", "") != old_path or detection_cfg.get("onnx_threads") != old_threads:
            self._load_onnx_if_configured()

    @staticmethod
    def _resolve_model_path(raw: str) -> Path:
        p = Path(raw)
        if p.is_absolute():
            return p
        try:
            from app.config import resolve_repo_path  # same helper the engine uses for data paths

            return Path(resolve_repo_path(raw))
        except Exception:
            return Path.cwd() / p

    def _load_onnx_if_configured(self) -> None:
        self._onnx_session = None
        self._onnx_input_name = None
        self._model_size = None
        self.onnx_error = None

        raw = str(self._cfg.get("onnx_model_path", "")).strip()
        if not raw:
            self.onnx_error = "detection.onnx_model_path is empty"
            logger.warning("ONNX model not loaded: %s", self.onnx_error)
            return
        path = self._resolve_model_path(raw)
        if not path.exists():
            self.onnx_error = f"model file not found: {path}"
            logger.warning("ONNX model not loaded: %s", self.onnx_error)
            return
        try:
            import onnxruntime as ort  # type: ignore

            so = ort.SessionOptions()
            threads = int(self._cfg.get("onnx_threads", min(8, os.cpu_count() or 4)))
            so.intra_op_num_threads = max(1, threads)
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
            inp = sess.get_inputs()[0]
            shape = inp.shape  # e.g. [1, 3, 640, 640]
            if len(shape) == 4 and isinstance(shape[2], int) and isinstance(shape[3], int):
                self._model_size = int(max(shape[2], shape[3]))
            self._onnx_session = sess
            self._onnx_input_name = inp.name
            self.active_backend = ONNX_BACKEND
            logger.info("ONNX model loaded: %s (input %s)", path, shape)
        except Exception as exc:  # noqa: BLE001
            self._onnx_session = None
            self.onnx_error = f"failed to load {path}: {exc}"
            logger.error("ONNX model not loaded: %s", self.onnx_error)

    # ------------------------------------------------------------------ ONNX path
    @staticmethod
    def _letterbox(img: np.ndarray, size: int) -> tuple[np.ndarray, float, int, int]:
        h, w = img.shape[:2]
        r = min(size / float(h), size / float(w))
        nh, nw = int(round(h * r)), int(round(w * r))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((size, size, 3), 114, dtype=np.uint8)
        top, left = (size - nh) // 2, (size - nw) // 2
        canvas[top : top + nh, left : left + nw] = resized
        return canvas, r, left, top

    def sess_run(self, blob: np.ndarray) -> np.ndarray:
        assert self._onnx_session is not None and self._onnx_input_name is not None
        return self._onnx_session.run(None, {self._onnx_input_name: np.ascontiguousarray(blob)})[0]

    def _detect_onnx(self, frame: np.ndarray, threshold: float) -> list[DetectionBox]:
        if self._onnx_session is None or self._onnx_input_name is None:
            return []
        h0, w0 = frame.shape[:2]
        cfg_size = int(max(int(self._cfg.get("input_width", 640)), int(self._cfg.get("input_height", 640))))
        size = self._model_size or cfg_size  # trust the model's own static input size
        iou_thresh = float(self._cfg.get("iou_threshold", 0.5))

        img, r, left, top = self._letterbox(frame, size)
        blob = img[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        out = self.sess_run(blob)
        if out.ndim == 3:
            out = np.squeeze(out, 0)
        if out.ndim != 2 or out.size == 0:
            return []

        xyxy: list[list[float]] = []
        sel_scores: list[float] = []

        if out.shape[0] < out.shape[1] and out.shape[0] > 6:
            # Standard YOLO head (YOLO11): [4 + classes, anchors] -> class 0 (person) + NMS
            pred = out.T
            cls0 = pred[:, 4]
            keep = cls0 >= threshold
            pred, cls0 = pred[keep], cls0[keep]
            raw_boxes: list[list[float]] = []
            raw_scores: list[float] = []
            for (cx, cy, bw, bh), s in zip(pred[:, :4], cls0):
                raw_boxes.append([float(cx - bw / 2.0), float(cy - bh / 2.0), float(bw), float(bh)])
                raw_scores.append(float(s))
            if raw_boxes:
                idx = cv2.dnn.NMSBoxes(raw_boxes, raw_scores, threshold, iou_thresh)
                for i in np.array(idx).flatten():
                    x, y, bw, bh = raw_boxes[int(i)]
                    xyxy.append([x, y, x + bw, y + bh])
                    sel_scores.append(raw_scores[int(i)])
        elif out.shape[1] >= 6:
            # End-to-end / post-NMS export (YOLO26): [N, 6] = [x1, y1, x2, y2, score, class_id]
            mask = (out[:, 4] >= threshold) & (out[:, 5] == 0)
            xyxy = out[mask, :4].tolist()
            sel_scores = [float(s) for s in out[mask, 4].tolist()]

        boxes: list[DetectionBox] = []
        for (x1, y1, x2, y2), score in zip(xyxy, sel_scores):
            ux1 = max(0, int(round((x1 - left) / r)))
            uy1 = max(0, int(round((y1 - top) / r)))
            ux2 = min(w0 - 1, int(round((x2 - left) / r)))
            uy2 = min(h0 - 1, int(round((y2 - top) / r)))
            if ux2 > ux1 and uy2 > uy1:
                boxes.append(
                    DetectionBox(
                        x1=ux1,
                        y1=uy1,
                        x2=ux2,
                        y2=uy2,
                        confidence=min(1.0, float(score)),
                        detector_backend=ONNX_BACKEND,
                    )
                )
        return boxes

    # ------------------------------------------------------------------ simulator path
    def _detect_sim_mannequin(self, frame: np.ndarray, threshold: float) -> list[DetectionBox]:
        """Detects the rendered hi-vis SAR mannequin silhouette in the frame."""
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, np.array([8, 130, 100]), np.array([26, 255, 255]))
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        fh, fw = frame.shape[:2]
        boxes: list[DetectionBox] = []
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < 60:
                continue
            tx, ty, tw, th = cv2.boundingRect(cnt)
            if ty < int(fh * 0.12) or tw > th * 2.5:
                continue
            est_h = int(th * 2.8)
            y1 = max(0, ty - int(est_h * 0.18))
            y2 = min(fh - 1, y1 + est_h)
            x1 = max(0, tx - 2)
            x2 = min(fw - 1, tx + tw + 2)
            conf = min(0.92, max(0.55, 0.55 + (area / 5000.0) * 0.35))
            if conf >= threshold:
                boxes.append(
                    DetectionBox(
                        x1=x1,
                        y1=y1,
                        x2=x2,
                        y2=y2,
                        confidence=round(conf, 3),
                        detector_backend="sim_silhouette",
                    )
                )
        return boxes

    # ------------------------------------------------------------------ weak real-camera fallbacks
    def _detect_skin_limb(self, frame: np.ndarray, threshold: float) -> list[DetectionBox]:
        """
        Skin-colour cue. DISABLED by default (detection.enable_limb_cue). It fires on beige walls,
        wood and any skin-toned surface, which produces the stack of false "potential human" boxes.
        """
        fh, fw = frame.shape[:2]
        frame_area = float(fh * fw)
        if frame_area <= 0:
            return []
        ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
        mask = cv2.inRange(ycrcb, np.array([50, 138, 80]), np.array([245, 173, 125]))
        kernel = np.ones((5, 5), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        raw_boxes: list[list[float]] = []
        raw_scores: list[float] = []
        for cnt in contours:
            area = cv2.contourArea(cnt)
            frac = area / frame_area
            if frac < 0.02 or frac > 0.55:
                continue
            x, y, w, h = cv2.boundingRect(cnt)
            aspect = w / float(max(1, h))
            if aspect > 3.5 or aspect < 0.25:
                continue
            conf = min(0.85, max(0.46, 0.45 + frac * 1.8))
            if conf >= threshold:
                raw_boxes.append([float(x), float(y), float(w), float(h)])
                raw_scores.append(round(conf, 3))

        if not raw_boxes:
            return []

        idx = cv2.dnn.NMSBoxes(raw_boxes, raw_scores, threshold, 0.35)
        boxes: list[DetectionBox] = []
        for i in np.array(idx).flatten()[:3]:
            x, y, w, h = raw_boxes[int(i)]
            boxes.append(
                DetectionBox(
                    x1=int(x),
                    y1=int(y),
                    x2=int(x + w),
                    y2=int(y + h),
                    confidence=raw_scores[int(i)],
                    label="potential_human",
                    detector_backend="opencv_hog+limb",
                )
            )
        return boxes

    def _detect_hog(self, frame: np.ndarray, threshold: float) -> list[DetectionBox]:
        boxes: list[DetectionBox] = []
        if self._hog is not None:
            rects, weights = self._hog.detectMultiScale(frame, winStride=(8, 8), padding=(8, 8), scale=1.05)
            for (x, y, w, h), weight in zip(rects, weights):
                conf = float(1.0 / (1.0 + np.exp(-float(weight))))
                if conf >= threshold:
                    boxes.append(
                        DetectionBox(
                            x1=int(x),
                            y1=int(y),
                            x2=int(x + w),
                            y2=int(y + h),
                            confidence=round(conf, 3),
                            detector_backend="opencv_hog",
                        )
                    )
        if not boxes and bool(self._cfg.get("enable_limb_cue", False)):
            boxes.extend(self._detect_skin_limb(frame, threshold))
        return boxes

    # ------------------------------------------------------------------ main entry
    def process_frame(
        self,
        frame: np.ndarray,
        is_simulated: bool,
        camera_id: str = "default",
    ) -> Optional[tuple[list[DetectionBox], float]]:
        """
        Runs person detection if the frame-rate cap allows for the given camera.
        Returns (boxes_in_original_frame_coords, latency_ms) or None if skipped by the FPS cap.
        """
        now = time.time()
        max_fps = max(1.0, float(self._cfg.get("max_fps", 10)))
        last_t = self._last_run_by_cam.get(camera_id, 0.0)
        if (now - last_t) < (1.0 / max_fps):
            return None

        t0 = time.perf_counter()
        self._last_run_by_cam[camera_id] = now

        threshold = float(self._cfg.get("confidence_threshold", 0.45))
        backend_pref = str(self._cfg.get("backend", "auto"))

        use_onnx = backend_pref == "onnx" or (backend_pref == "auto" and self._onnx_session is not None)

        if use_onnx:
            if self._onnx_session is not None:
                scaled = self._detect_onnx(frame, threshold)
                self.active_backend = ONNX_BACKEND
            else:
                # backend explicitly set to onnx but the model is missing: report NOTHING rather than
                # silently falling back to a detector that produces false positives.
                scaled = []
                self.active_backend = "onnx_unavailable"
        else:
            orig_h, orig_w = frame.shape[:2]
            in_w = int(self._cfg.get("fallback_width", 320))
            in_h = int(self._cfg.get("fallback_height", 240))
            resized = cv2.resize(frame, (in_w, in_h))
            sx = orig_w / float(in_w)
            sy = orig_h / float(in_h)

            if is_simulated and backend_pref in ("auto", "simulator"):
                raw_boxes = self._detect_sim_mannequin(resized, threshold)
                self.active_backend = "sim_silhouette"
            else:
                raw_boxes = self._detect_hog(resized, threshold)
                self.active_backend = raw_boxes[0].detector_backend if raw_boxes else "opencv_hog"

            scaled = [
                DetectionBox(
                    x1=int(b.x1 * sx),
                    y1=int(b.y1 * sy),
                    x2=int(b.x2 * sx),
                    y2=int(b.y2 * sy),
                    confidence=b.confidence,
                    label=b.label,
                    detector_backend=b.detector_backend,
                )
                for b in raw_boxes
            ]

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self.last_latency_ms = latency_ms

        self._infer_timestamps.append(now)
        self._infer_timestamps = [t for t in self._infer_timestamps if t >= now - 2.0]
        if len(self._infer_timestamps) >= 2:
            span = self._infer_timestamps[-1] - self._infer_timestamps[0]
            if span > 0:
                self.measured_fps = round((len(self._infer_timestamps) - 1) / span, 1)

        return scaled, latency_ms
