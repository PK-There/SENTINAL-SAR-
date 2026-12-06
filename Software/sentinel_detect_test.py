"""
SENTINEL-SAR: laptop-side person detection test (single PiCam stream).

Reads a video stream from the Pi, runs a YOLO ONNX model on the CPU,
keeps only class 0 (person), tracks people with a small IoU tracker and
marks a person as a CANDIDATE only after it is seen in several frames.

Usage:
  python sentinel_detect_test.py --source tcp://PI_IP:8888 --model models/yolo26s.onnx
  python sentinel_detect_test.py --source 0                      (laptop webcam, no Pi needed)
  python sentinel_detect_test.py --source test.mp4 --every 2     (video file, detect every 2nd frame)

Install:  pip install onnxruntime opencv-python numpy
Export:   python -c "from ultralytics import YOLO; YOLO('yolo26s.pt').export(format='onnx', imgsz=640)"
"""
import argparse
import threading
import time

import cv2
import numpy as np
import onnxruntime as ort


# ---------------------------------------------------------------- frame reader
class LatestFrameReader:
    """Reads the stream in a thread and keeps only the newest frame (no lag build-up)."""

    def __init__(self, source):
        self.source = int(source) if str(source).isdigit() else source
        self.cap = cv2.VideoCapture(self.source)
        try:
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        self.lock = threading.Lock()
        self.frame = None
        self.ok = self.cap.isOpened()
        self.running = True
        self.is_file = isinstance(self.source, str) and not self.source.startswith(
            ("tcp://", "udp://", "rtsp://", "http://", "https://")
        )
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        is_net = isinstance(self.source, str) and self.source.startswith(
            ("tcp://", "udp://", "rtsp://", "http://", "https://")
        )
        failures = 0
        while self.running:
            if not self.cap.isOpened():
                if not is_net:
                    self.ok = False
                    break
                time.sleep(1.0)
                self.cap = cv2.VideoCapture(self.source)
                try:
                    self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                continue
            ok, frame = self.cap.read()
            if not ok:
                failures += 1
                if is_net and failures >= 5:
                    self.cap.release()
                    failures = 0
                    time.sleep(0.5)
                    continue
                if not is_net:
                    self.ok = False
                    break
                time.sleep(0.05)
                continue
            failures = 0
            self.ok = True
            with self.lock:
                self.frame = frame
            if self.is_file:  # play files at roughly real time
                time.sleep(1 / 30)

    def read(self):
        with self.lock:
            f, self.frame = self.frame, None
        return f

    def stop(self):
        self.running = False
        self.cap.release()


# ---------------------------------------------------------------- detector
class PersonDetector:
    def __init__(self, model_path, size=640, conf=0.35, iou=0.5, threads=8):
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(model_path, so, providers=["CPUExecutionProvider"])
        self.inp = self.sess.get_inputs()[0].name
        self.size, self.conf, self.iou = size, conf, iou

    def _letterbox(self, img):
        h, w = img.shape[:2]
        r = min(self.size / h, self.size / w)
        nh, nw = int(round(h * r)), int(round(w * r))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((self.size, self.size, 3), 114, np.uint8)
        top, left = (self.size - nh) // 2, (self.size - nw) // 2
        canvas[top:top + nh, left:left + nw] = resized
        return canvas, r, left, top

    def detect(self, frame):
        """Returns list of (x1, y1, x2, y2, score) in original-frame pixels."""
        h0, w0 = frame.shape[:2]
        img, r, left, top = self._letterbox(frame)
        blob = img[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        out = self.sess.run(None, {self.inp: np.ascontiguousarray(blob)})[0]
        if out.ndim == 3:
            out = np.squeeze(out, 0)  # [84, 8400] or [N, 6]

        boxes, scores = [], []
        if out.shape[0] < out.shape[1] and out.shape[0] > 6:
            # Standard YOLO head: [4 + classes, anchors] -> needs NMS
            pred = out.T
            cls0 = pred[:, 4]  # class 0 = person
            keep = cls0 >= self.conf
            pred, cls0 = pred[keep], cls0[keep]
            for (cx, cy, w, h), s in zip(pred[:, :4], cls0):
                boxes.append([cx - w / 2, cy - h / 2, w, h])
                scores.append(float(s))
            idx = cv2.dnn.NMSBoxes(boxes, scores, self.conf, self.iou) if boxes else []
            sel = [boxes[i] for i in np.array(idx).flatten()] if len(boxes) else []
            sel_s = [scores[i] for i in np.array(idx).flatten()] if len(boxes) else []
            xyxy = [[x, y, x + w, y + h] for x, y, w, h in sel]
        else:
            # End-to-end export (post-NMS): [N, 6] = x1, y1, x2, y2, conf, cls
            m = (out[:, 4] >= self.conf) & (out[:, 5] == 0)
            xyxy = out[m, :4].tolist()
            sel_s = out[m, 4].tolist()

        dets = []
        for (x1, y1, x2, y2), s in zip(xyxy, sel_s):
            x1, x2 = (x1 - left) / r, (x2 - left) / r
            y1, y2 = (y1 - top) / r, (y2 - top) / r
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w0 - 1, x2), min(h0 - 1, y2)
            if x2 > x1 and y2 > y1:
                dets.append((x1, y1, x2, y2, float(s)))
        return dets


# ---------------------------------------------------------------- tiny tracker
def iou(a, b):
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


class Tracker:
    """Greedy IoU tracker. A track becomes a CANDIDATE after `confirm_hits` matches."""

    def __init__(self, confirm_hits=5, max_miss=10, match_iou=0.3):
        self.tracks, self.next_id = [], 1
        self.confirm_hits, self.max_miss, self.match_iou = confirm_hits, max_miss, match_iou

    def update(self, dets):
        for t in self.tracks:
            t["updated"] = False
        for d in sorted(dets, key=lambda d: -d[4]):
            best, best_iou = None, self.match_iou
            for t in self.tracks:
                if t["updated"]:
                    continue
                v = iou(t["box"], d)
                if v > best_iou:
                    best, best_iou = t, v
            if best is None:
                self.tracks.append({"id": self.next_id, "box": d[:4], "score": d[4],
                                    "hits": 1, "miss": 0, "updated": True})
                self.next_id += 1
            else:
                best.update(box=d[:4], score=d[4], hits=best["hits"] + 1, miss=0, updated=True)
        for t in self.tracks:
            if not t["updated"]:
                t["miss"] += 1
        self.tracks = [t for t in self.tracks if t["miss"] <= self.max_miss]
        return self.tracks

    def is_candidate(self, t):
        return t["hits"] >= self.confirm_hits


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="tcp://PI_IP:8888 | rtsp://... | 0 | file.mp4")
    ap.add_argument("--model", default="models/yolo26s.onnx")
    ap.add_argument("--size", type=int, default=640)
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--iou", type=float, default=0.5)
    ap.add_argument("--every", type=int, default=1, help="run detection on every Nth frame")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--confirm", type=int, default=5, help="frames needed to flag a candidate")
    args = ap.parse_args()

    det = PersonDetector(args.model, args.size, args.conf, iou=args.iou, threads=args.threads)
    tracker = Tracker(confirm_hits=args.confirm)
    reader = LatestFrameReader(args.source)
    if not reader.ok:
        raise SystemExit(f"Could not open source: {args.source}")

    n, infer_ms, fps_t0, fps_n, fps = 0, [], time.time(), 0, 0.0
    tracks = []
    print("Running. Press q in the video window to quit.")
    while True:
        frame = reader.read()
        if frame is None:
            if not reader.ok:
                print("Stream ended or lost.")
                break
            time.sleep(0.005)
            continue

        n += 1
        if n % args.every == 0:
            t0 = time.time()
            dets = det.detect(frame)
            infer_ms.append((time.time() - t0) * 1000)
            tracks = tracker.update(dets)

        for t in tracks:
            if t["miss"] > 0:
                continue
            x1, y1, x2, y2 = map(int, t["box"])
            cand = tracker.is_candidate(t)
            color = (0, 0, 255) if cand else (0, 200, 255)
            label = f"{'CANDIDATE' if cand else 'person'} #{t['id']} {t['score']:.2f}"
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            cv2.putText(frame, label, (x1, max(15, y1 - 6)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)

        fps_n += 1
        if time.time() - fps_t0 >= 1.0:
            fps, fps_n, fps_t0 = fps_n / (time.time() - fps_t0), 0, time.time()
        avg = sum(infer_ms[-30:]) / max(1, len(infer_ms[-30:]))
        cv2.putText(frame, f"FPS {fps:.1f} | infer {avg:.0f} ms", (10, 22),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        cv2.imshow("SENTINEL-SAR detection test", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    reader.stop()
    cv2.destroyAllWindows()
    if infer_ms:
        a = np.array(infer_ms)
        print(f"Frames inferred: {len(a)} | mean {a.mean():.0f} ms | p95 {np.percentile(a, 95):.0f} ms "
              f"| max {a.max():.0f} ms")


if __name__ == "__main__":
    main()
