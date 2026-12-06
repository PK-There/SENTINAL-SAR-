import io
import time
from flask import Flask, Response

# Try importing Picamera2 (modern Raspberry Pi OS Bookworm / Bullseye)
try:
    from picamera2 import Picamera2
    HAS_PICAM2 = True
except ImportError:
    HAS_PICAM2 = False

# Fallback: OpenCV VideoCapture
try:
    import cv2
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

app = Flask(__name__)

if HAS_PICAM2:
    picam2 = Picamera2()
    config = picam2.create_video_configuration(main={"size": (640, 480), "format": "RGB888"})
    picam2.configure(config)
    picam2.start()

    def generate_frames():
        while True:
            # Capture frame as JPEG
            stream = io.BytesIO()
            picam2.capture_file(stream, format="jpeg")
            frame_bytes = stream.getvalue()
            yield (b"--frame\r\n"
                   b"Content-Type: image/jpeg\r\n\r\n" + frame_bytes + b"\r\n")
            time.sleep(0.04)  # ~25 fps max

elif HAS_CV2:
    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

    def generate_frames():
        while True:
            success, frame = cap.read()
            if not success:
                time.sleep(0.05)
                continue
            ret, buffer = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if not ret:
                continue
            yield (b"--frame\r\n"
                   b"Content-Type: image/jpeg\r\n\r\n" + buffer.tobytes() + b"\r\n")

else:
    def generate_frames():
        raise RuntimeError("Neither picam2 nor cv2 is available on the Raspberry Pi.")

@app.route("/stream")
def stream():
    return Response(generate_frames(), mimetype="multipart/x-mixed-replace; boundary=frame")

@app.route("/")
def index():
    return '<h3>SENTINEL-SAR Pi Camera Stream Active</h3><p>Stream URL: <a href="/stream">/stream</a></p>'

if __name__ == "__main__":
    print("Starting SENTINEL-SAR Pi Camera Stream on http://0.0.0.0:8080/stream ...")
    app.run(host="0.0.0.0", port=8080, threaded=True)
