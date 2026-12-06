# SENTINEL-SAR Responder Console (`Software/`)

Decision-support console, ONNX vision pipeline, and ESP32/Pi scripts for the SENTINEL-SAR prototype rover.

> **Prototype — concept stage — decision support only.**
> The robot proposes candidates; the human operator decides. No sensor trigger or fusion score ever auto-confirms a survivor.

---

## Directory Layout

```
Software/
├── hardware.yaml                 # Hardware, camera URI, ESP32 serial port & sensor flags
├── protocol.md                   # Framed CRC-16-CCITT ESP32 serial protocol specification
├── sentinel_detect_test.py       # Standalone ONNX YOLO person-detection test script
├── config/
│   ├── settings.default.yaml     # Runtime, ONNX detection, fusion, safety & storage config
│   └── test_bench_seed.json      # Seed scenarios for Test Bench
├── models/
│   ├── yolo26n.onnx              # Default lightweight YOLO ONNX model
│   └── yolo26s.onnx              # Higher-accuracy YOLO ONNX model
├── backend/
│   ├── requirements.txt
│   ├── pytest.ini
│   ├── app/
│   │   ├── main.py               # FastAPI console backend + static UI + WebSocket + REST
│   │   ├── agent_main.py         # Lightweight Raspberry Pi robot_agent for Split Mode
│   │   ├── config.py             # Settings & hardware.yaml loader/validator
│   │   ├── models.py             # Pydantic data contracts
│   │   ├── database.py           # SQLite store (events, missions, candidates, test bench, maps)
│   │   ├── adapters/             # Simulator, SerialESP32, optional ROS 2 bridge, RemoteAgent
│   │   ├── safety/supervisor.py  # Degraded ladder, link/hb/cmd timeouts, single-controller lock
│   │   ├── vision/               # Camera manager, ONNX detector, N-of-M tracker, fusion
│   │   ├── sensors/optional.py   # Optional sensors (thermal, acoustic, radar, CO2, IMU, etc.)
│   │   └── services/             # Console orchestration engine + Test Bench exports
│   └── tests/                    # Pytest unit tests (15 tests)
├── frontend/                     # React + TypeScript + Tailwind (offline bundled fonts)
└── scripts/
    ├── demo_simulator.py         # Full E2E simulator demonstration script
    ├── pi_camera_streamer.py     # Raspberry Pi Flask MJPEG camera streamer (port 8080)
    ├── esp32_sentinel_firmware/  # On-rover ESP32 firmware (.ino)
    └── esp32_ground_nrf_bridge/  # Ground-station ESP32 nRF24L01 bridge firmware (.ino)
```

---

## Quick Setup (Offline-Capable)

### 1. Backend Environment (Python 3.11+)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
```

### 2. Frontend Static Build
```powershell
cd frontend
npm install
npm run build
cd ..
```
Once built into `frontend/dist/`, FastAPI serves the entire UI offline with **no internet or CDN calls**.

---

## Deployment Modes

### Mode A: All-in-One (Simulator or Direct Serial ESP32)
```powershell
# From Software/
$env:SENTINEL_DEPLOYMENT_MODE="all_in_one"
$env:SENTINEL_ADAPTER="simulator"   # simulator | serial_esp32 | ros2
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
```
Open `http://localhost:8000`.

> When using `serial_esp32` and a live Raspberry Pi camera stream, update `platform.motor_controller.serial_port` and `cameras[0].source_uri` in `hardware.yaml`, and run `scripts/pi_camera_streamer.py` on the Raspberry Pi.

### Mode B: Split Deployment (Raspberry Pi Robot Agent + Laptop Base Station)

**1. On the Raspberry Pi (`robot_agent`):**
```bash
export SENTINEL_DEPLOYMENT_MODE=split
export SENTINEL_SPLIT_ROLE=robot_agent
export SENTINEL_ADAPTER=serial_esp32        # or simulator for bench testing
export SENTINEL_DETECTION_LOCATION=onboard  # onboard | base_station
python3 -m uvicorn app.agent_main:app --app-dir backend --host 0.0.0.0 --port 8001
```

**2. On the Laptop (`base_station`):**
```powershell
$env:SENTINEL_DEPLOYMENT_MODE="split"
$env:SENTINEL_SPLIT_ROLE="base_station"
$env:SENTINEL_AGENT_URL="http://192.168.4.1:8001"
$env:SENTINEL_DETECTION_LOCATION="base_station" # or onboard
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
```
Open `http://localhost:8000`.

---

## Running Tests & Tools

### Unit Tests
```powershell
.\.venv\Scripts\python.exe -m pytest backend
```

### Standalone YOLO ONNX Test
```powershell
.\.venv\Scripts\python.exe sentinel_detect_test.py --source 0 --model models/yolo26n.onnx
```

### Full Simulator E2E Demo
```powershell
.\.venv\Scripts\python.exe scripts\demo_simulator.py
```
