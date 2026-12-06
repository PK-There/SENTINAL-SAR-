# SENTINEL-SAR Responder Console (`Software/`)

Decision-support console, ONNX vision pipeline, simultaneous autonomous navigation module, ESP32 firmware, and Raspberry Pi 3B+ bridge.

> **Prototype — concept stage — decision support only.**
> The robot proposes candidates; the human operator decides. No sensor trigger or fusion score ever auto-confirms a survivor.

---

## Key Modules

- `esp32_rover/esp32_rover.ino` — Rover ESP32 DevKit V1 firmware (HC-SR04 ×3, MQ2, MPU6050, DHT11, NEO-6M GPS, FlySky iBUS, L298N ×3, Servos ×4).
- `pi_bridge/pi_rover_node.py` — Raspberry Pi 3B+ node (PiCam MJPEG stream on `:8080/stream` + ESP32 USB-Serial to Wi-Fi TCP bridge on `:8002`).
- `backend/app/autonomy/navigator.py` — Separate autonomous driving module running simultaneously in `SUPERVISED_AUTONOMY` mode at any configured `Autonomy Level (0–100%)`.
- `backend/app/adapters/serial_esp32.py` — Framed CRC-16-CCITT adapter supporting both direct USB (`COM3`, `/dev/ttyUSB0`) and Pi Wi-Fi bridge (`socket://<pi-ip>:8002`).
- `frontend/` — React + TypeScript + Tailwind console with **MANUAL / AUTONOMOUS Shifter**, **Autonomy Level (0–100%)** slider, and live IMU/GPS/MQ2/DHT11/Ultrasonic telemetry.

---

## Quick Setup & Run

```powershell
# 1. Backend venv (from Software/)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt

# 2. Frontend static build
cd frontend
npm install
npm run build
cd ..

# 3. Run Simulator Mode
$env:SENTINEL_DEPLOYMENT_MODE="all_in_one"
$env:SENTINEL_ADAPTER="simulator"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
```

For live hardware, flash `esp32_rover/esp32_rover.ino`, run `pi_bridge/pi_rover_node.py` on the Raspberry Pi 3B+, update `hardware.yaml`, and launch with `$env:SENTINEL_ADAPTER="serial_esp32"`.

---

## Tests
```powershell
.\.venv\Scripts\python.exe -m pytest backend
```
