# SENTINEL-SAR

Decision-support console, vision pipeline, and rover firmware for a compact, remotely operated, progressively semi-autonomous **Search-and-Rescue (SAR)** prototype rover.

> **Prototype — concept stage — decision support only.**
> The robot proposes survivor candidates; the human operator decides. No sensor trigger or fusion score ever auto-confirms a survivor.

---

## Repository Structure

```
SENTINAL-SAR-/
├── .gitignore
├── README.md
└── Software/
    ├── hardware.yaml                 # Hardware, camera URI, ESP32 serial port & sensor flags
    ├── protocol.md                   # Framed CRC-16-CCITT ESP32 serial protocol specification
    ├── sentinel_detect_test.py       # Standalone ONNX YOLO person-detection test script
    ├── config/
    │   ├── settings.default.yaml     # Runtime, ONNX detection, fusion, safety & storage config
    │   └── test_bench_seed.json      # Seed data for the Test Bench evaluation view
    ├── models/
    │   ├── yolo26n.onnx              # Default lightweight YOLO ONNX model (person class)
    │   └── yolo26s.onnx              # Higher-accuracy YOLO ONNX model
    ├── backend/
    │   ├── requirements.txt
    │   ├── pytest.ini
    │   ├── app/
    │   │   ├── main.py               # FastAPI console backend + static UI + WebSocket + REST
    │   │   ├── agent_main.py         # Lightweight Raspberry Pi robot_agent for Split Mode
    │   │   ├── config.py             # Settings & hardware.yaml loader/validator
    │   │   ├── models.py             # Pydantic data contracts
    │   │   ├── database.py           # SQLite store (events, missions, candidates, test bench)
    │   │   ├── adapters/             # Simulator, SerialESP32, optional ROS 2 bridge, RemoteAgent
    │   │   ├── safety/supervisor.py  # Degraded ladder, link/hb/cmd timeouts, controller lock
    │   │   ├── vision/               # Camera manager, ONNX YOLO detector, N-of-M tracker, fusion
    │   │   ├── sensors/optional.py   # Optional sensors (thermal, acoustic, radar, CO2, IMU, etc.)
    │   │   └── services/             # Console engine & Test Bench metrics/CSV/PNG exports
    │   └── tests/                    # Pytest unit tests
    ├── frontend/                     # React + TypeScript + Tailwind console UI
    └── scripts/
        ├── demo_simulator.py         # End-to-end simulator demonstration script
        ├── pi_camera_streamer.py     # Raspberry Pi MJPEG HTTP camera server (port 8080)
        ├── esp32_sentinel_firmware/  # On-rover ESP32 motor + telemetry + sensor firmware
        └── esp32_ground_nrf_bridge/  # Ground-station ESP32 nRF24L01 serial bridge firmware
```

---

## Prerequisites

- **Python 3.11+**
- **Node.js 18+ & npm** (to build the React frontend)
- **Arduino IDE / PlatformIO** (only when flashing the ESP32 `.ino` sketches)

---

## First-Time Setup

All software commands below run from inside the `Software/` directory:

```powershell
cd Software
```

### 1. Python Backend Environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
```

**Linux / macOS / Raspberry Pi:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
```

### 2. Build the Frontend Static UI

```powershell
cd frontend
npm install
npm run build
cd ..
```

Once built into `Software/frontend/dist/`, FastAPI serves the entire console UI offline with no internet or CDN dependencies.

---

## How to Run

### Option 1: Simulator Mode (No Hardware Required)

Runs the full console backend, simulated rover, simulated camera, ONNX/silhouette detection, and web UI in one process:

```powershell
# From Software/
$env:SENTINEL_DEPLOYMENT_MODE="all_in_one"
$env:SENTINEL_ADAPTER="simulator"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000` in your browser.

---

### Option 2: Live Rover Hardware (ESP32 + Raspberry Pi Camera + Laptop Console)

#### Step A — Flash ESP32 Firmware
- **On-rover ESP32:** Flash `Software/scripts/esp32_sentinel_firmware/esp32_sentinel_firmware.ino`
- **Ground-station bridge (if using nRF24L01 wireless link):** Flash `Software/scripts/esp32_ground_nrf_bridge/esp32_ground_nrf_bridge.ino`

#### Step B — Start Raspberry Pi Camera Streamer
On the Raspberry Pi (requires `picamera2` or `opencv-python`, plus `flask`):
```bash
python3 pi_camera_streamer.py
```
This serves an MJPEG stream at `http://<pi-ip>:8080/stream`.

#### Step C — Update `Software/hardware.yaml`
Set your actual ESP32 COM/serial port and Pi camera URL:
- `platform.motor_controller.serial_port` (e.g. `"COM3"` on Windows or `"/dev/ttyUSB0"` on Linux)
- `cameras[0].source_uri` (e.g. `"http://<pi-ip>:8080/stream"`)

#### Step D — Launch the Console with `serial_esp32`
```powershell
# From Software/
$env:SENTINEL_DEPLOYMENT_MODE="all_in_one"
$env:SENTINEL_ADAPTER="serial_esp32"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000` in your browser.

---

### Option 3: Split Deployment (Raspberry Pi Robot Agent + Laptop Base Station)

Recommended when offloading YOLO ONNX inference, SQLite logging, and dashboard rendering to a laptop over local Wi-Fi.

**1. On the Raspberry Pi (`robot_agent`):**
```bash
export SENTINEL_DEPLOYMENT_MODE=split
export SENTINEL_SPLIT_ROLE=robot_agent
export SENTINEL_ADAPTER=serial_esp32          # or simulator for bench testing
export SENTINEL_DETECTION_LOCATION=onboard    # onboard | base_station
python3 -m uvicorn app.agent_main:app --app-dir backend --host 0.0.0.0 --port 8001
```

**2. On the Laptop (`base_station`):**
```powershell
$env:SENTINEL_DEPLOYMENT_MODE="split"
$env:SENTINEL_SPLIT_ROLE="base_station"
$env:SENTINEL_AGENT_URL="http://<pi-ip>:8001"
$env:SENTINEL_DETECTION_LOCATION="base_station"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000` on the laptop or a tablet on the same network.

---

### Option 4: Standalone Camera + YOLO ONNX Detection Test

To test person detection directly against a webcam, video file, or Pi stream without starting the full console:

```powershell
# From Software/
.\.venv\Scripts\python.exe sentinel_detect_test.py --source 0 --model models/yolo26n.onnx
# Or against the Pi stream:
.\.venv\Scripts\python.exe sentinel_detect_test.py --source http://<pi-ip>:8080/stream --model models/yolo26s.onnx
```

---

## Testing & Verification

### Run Backend Unit Tests
```powershell
# From Software/
.\.venv\Scripts\python.exe -m pytest backend
```

### Run End-to-End Simulator Demo
Starts a mission, explores the simulated arena, detects a mannequin, verifies temporal N-of-M candidate creation, confirms as operator, tests link-loss safe stop, and exports JSON/CSV/Test-Bench reports:

```powershell
# From Software/
.\.venv\Scripts\python.exe scripts\demo_simulator.py
```

---

## Frontend Development Mode (Optional)

If you want hot-reload while editing `Software/frontend/src/`:
```powershell
# Terminal 1: start FastAPI backend on port 8000
# Terminal 2 (from Software/frontend/):
npm run dev
```
