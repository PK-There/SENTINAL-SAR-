"""
SENTINEL-SAR — Raspberry Pi 3B+ Rover Bridge Node
=================================================
Runs on the Raspberry Pi 3B+ onboard the rover:
  1. Streams Pi Camera over HTTP MJPEG on port 8080: http://<pi-ip>:8080/stream
  2. Bridges ESP32 USB Serial (/dev/ttyUSB0 or /dev/ttyACM0 @ 115200) over Wi-Fi
     on TCP port 8002 so the Laptop Console can connect directly via:
     serial_port: "socket://<pi-ip>:8002" (in Software/hardware.yaml)

Usage on Raspberry Pi:
  pip3 install pyserial flask opencv-python
  python3 pi_rover_node.py --serial /dev/ttyUSB0 --baud 115200 --cam-port 8080 --bridge-port 8002
"""

from __future__ import annotations

import argparse
import io
import socket
import threading
import time
from typing import Optional

from flask import Flask, Response

# Optional PiCamera2 / OpenCV camera imports
try:
    from picamera2 import Picamera2  # type: ignore

    HAS_PICAM2 = True
except ImportError:
    HAS_PICAM2 = False

try:
    import cv2  # type: ignore

    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

try:
    import serial  # type: ignore
except ImportError:
    serial = None


app = Flask(__name__)
_camera_mode = "none"
_picam2 = None
_cv_cap = None


def init_camera() -> None:
    global _camera_mode, _picam2, _cv_cap
    if HAS_PICAM2:
        try:
            _picam2 = Picamera2()
            cfg = _picam2.create_video_configuration(main={"size": (640, 480), "format": "RGB888"})
            _picam2.configure(cfg)
            _picam2.start()
            _camera_mode = "picam2"
            print("[PiCam] Initialized Picamera2 (640x480)")
            return
        except Exception as exc:
            print(f"[PiCam] Picamera2 init failed ({exc}), trying OpenCV...")
    if HAS_CV2:
        _cv_cap = cv2.VideoCapture(0)
        _cv_cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        _cv_cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        if _cv_cap.isOpened():
            _camera_mode = "cv2"
            print("[PiCam] Initialized OpenCV VideoCapture(0) (640x480)")
            return
    print("[PiCam] WARNING: No camera available; /stream will return 503.")


def generate_frames():
    while True:
        if _camera_mode == "picam2" and _picam2 is not None:
            stream = io.BytesIO()
            _picam2.capture_file(stream, format="jpeg")
            frame_bytes = stream.getvalue()
            yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame_bytes + b"\r\n")
            time.sleep(0.04)
        elif _camera_mode == "cv2" and _cv_cap is not None:
            ok, frame = _cv_cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            ok_jpg, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if not ok_jpg:
                continue
            yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n")
            time.sleep(0.03)
        else:
            time.sleep(0.5)


@app.route("/")
def index():
    return (
        "<h3>SENTINEL-SAR Raspberry Pi 3B+ Node</h3>"
        "<p>Camera MJPEG Stream: <a href='/stream'>/stream</a></p>"
    )


@app.route("/stream")
def stream():
    if _camera_mode == "none":
        return Response("No camera detected on Raspberry Pi", status=503)
    return Response(generate_frames(), mimetype="multipart/x-mixed-replace; boundary=frame")


class SerialTcpBridge:
    """Bidirectional USB-Serial <-> TCP socket bridge for ESP32 <-> Laptop over Wi-Fi."""

    def __init__(self, serial_port: str, baud: int, tcp_port: int):
        self.serial_port = serial_port
        self.baud = baud
        self.tcp_port = tcp_port
        self._ser: Optional[object] = None
        self._client: Optional[socket.socket] = None
        self._lock = threading.Lock()
        self._running = True

    def _open_serial(self) -> None:
        if serial is None:
            return
        while self._running and self._ser is None:
            try:
                self._ser = serial.Serial(self.serial_port, baudrate=self.baud, timeout=0.02)
                print(f"[Bridge] Connected to ESP32 on {self.serial_port} @ {self.baud}")
            except Exception:
                time.sleep(2.0)

    def _serial_to_tcp_loop(self) -> None:
        while self._running:
            if self._ser is None:
                self._open_serial()
                time.sleep(0.2)
                continue
            try:
                waiting = getattr(self._ser, "in_waiting", 0)
                if waiting > 0:
                    data = self._ser.read(waiting)
                    with self._lock:
                        if self._client is not None:
                            try:
                                self._client.sendall(data)
                            except Exception:
                                self._client.close()
                                self._client = None
                else:
                    time.sleep(0.005)
            except Exception:
                print("[Bridge] USB serial disconnected; retrying...")
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None

    def start(self) -> None:
        if serial is None:
            print("[Bridge] WARNING: pyserial not installed; ESP32 USB bridge disabled.")
            return
        threading.Thread(target=self._serial_to_tcp_loop, daemon=True).start()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", self.tcp_port))
        srv.listen(1)
        print(f"[Bridge] Listening for Laptop connection on tcp://0.0.0.0:{self.tcp_port}")

        while self._running:
            conn, addr = srv.accept()
            print(f"[Bridge] Laptop connected from {addr[0]}:{addr[1]}")
            with self._lock:
                if self._client is not None:
                    try:
                        self._client.close()
                    except Exception:
                        pass
                self._client = conn
            try:
                while self._running:
                    data = conn.recv(1024)
                    if not data:
                        break
                    if self._ser is not None:
                        self._ser.write(data)
            except Exception:
                pass
            finally:
                with self._lock:
                    if self._client is conn:
                        self._client = None
                conn.close()
                print(f"[Bridge] Laptop disconnected ({addr[0]})")


def main() -> None:
    parser = argparse.ArgumentParser(description="SENTINEL-SAR Raspberry Pi 3B+ Bridge Node")
    parser.add_argument("--serial", default="/dev/ttyUSB0", help="ESP32 USB serial device")
    parser.add_argument("--baud", type=int, default=115200, help="ESP32 serial baud rate")
    parser.add_argument("--cam-port", type=int, default=8080, help="MJPEG camera HTTP port")
    parser.add_argument("--bridge-port", type=int, default=8002, help="TCP-to-Serial bridge port")
    args = parser.parse_args()

    init_camera()
    bridge = SerialTcpBridge(args.serial, args.baud, args.bridge_port)
    threading.Thread(target=bridge.start, daemon=True).start()

    print(f"[PiNode] Camera stream: http://0.0.0.0:{args.cam_port}/stream")
    print(f"[PiNode] Serial bridge: socket://<pi-ip>:{args.bridge_port}")
    app.run(host="0.0.0.0", port=args.cam_port, threaded=True)


if __name__ == "__main__":
    main()
