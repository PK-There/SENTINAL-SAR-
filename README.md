# SENTINEL-SAR

Decision-support console, vision pipeline, autonomous navigation module, and rover firmware for a compact, remotely operated, progressively semi-autonomous **Search-and-Rescue (SAR)** prototype rover.

> **Prototype — concept stage — decision support only.**
> The robot proposes survivor candidates; the human operator decides. No sensor trigger or fusion score ever auto-confirms a survivor.

---

## Data Flow & Working Process

**One-line summary:**
`Sensors & FlySky Receiver → ESP32 (Main Controller) → Raspberry Pi 3B+ (USB Serial + PiCam) → Laptop/PC (Wi-Fi + YOLO + OpenCV + Dashboard) → Commands back to ESP32 → L298N ×3 & Servos ×4`

### 1. Components Sending Data to ESP32
| Component | Data Sent to ESP32 | ESP32 GPIO |
| :--- | :--- | :--- |
| **HC-SR04 ×3** | Front, Left, Right distance measurements | Front: TRIG `13` / ECHO `34` · Left: TRIG `14` / ECHO `35` · Right: TRIG `23` / ECHO `36` |
| **MQ2** | Gas / smoke analog readings | AO `GPIO39` |
| **MPU6050** | Acceleration, gyro, roll/pitch/yaw orientation | I²C SDA `GPIO21`, SCL `GPIO22` |
| **DHT11** | Temperature (°C) and humidity (%) | DATA `GPIO4` |
| **NEO-6M GPS** | Latitude, longitude, altitude, satellites | TX → UART2 RX `GPIO33` |
| **FlySky FS-iA10B** | Manual joystick / RC override commands | iBUS → UART1 RX `GPIO19` |
| **nRF24L01** *(optional)* | Wireless data/commands if used | SCK `12`, MOSI `2`, MISO `15`, CE `1`*, CSN `0` |

> *\*Note: `GPIO1` is UART0 TX (USB serial/upload). Keep `ENABLE_NRF24 = 0` in `esp32_rover.ino` when using USB Serial to the Raspberry Pi.*

### 2. Components Controlled by ESP32
| Component | Control Signal | ESP32 GPIO |
| :--- | :--- | :--- |
| **L298N ×3** *(parallel)* | Motor direction signals for 6 DC motors | IN1 `25`, IN2 `26`, IN3 `27`, IN4 `32` |
| **Servo Motors ×4** | Steering / position PWM signals | FL `16`, FR `17`, RL `18`, RR `5` |

### 3. Step-by-Step Working Process
1. **ESP32** continuously reads HC-SR04 ×3 (sequentially triggered), MQ2, MPU6050, DHT11, NEO-6M GPS, and FlySky iBUS.
2. **ESP32** sends framed CRC-16-CCITT JSON telemetry over **USB Serial (115200 baud)** to the **Raspberry Pi 3B+** (and handles FlySky RC override locally).
3. **Raspberry Pi 3B+** (`Software/pi_bridge/pi_rover_node.py`) forwards ESP32 USB serial data over **Wi-Fi** (TCP bridge on port `8002`) and streams live **Pi Camera** MJPEG video (`http://<pi-ip>:8080/stream`).
4. **Laptop / PC** runs the **SENTINEL-SAR Console** (`Software/backend`), displays all live sensors + map + video, and runs **YOLO ONNX + OpenCV** person detection.
5. **Manual ↔ Autonomous Shifter**:
   - **MANUAL (`TELEOPERATION`)**: Operator drives via dashboard joystick/WASD (with deadman switch) or FlySky RC.
   - **AUTONOMOUS (`SUPERVISED_AUTONOMY`)**: The separate **`Software/backend/app/autonomy/navigator.py`** module runs simultaneously in the main loop at any **Autonomy Level (0–100%)**, using HC-SR04 distances, MPU6050/pose, and YOLO detection boxes to navigate and pause on potential human detections.
6. Drive/stop commands travel back from the Laptop → Raspberry Pi → ESP32 → L298N ×3 & Servos ×4.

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
    ├── esp32_rover/
    │   └── esp32_rover.ino           # Dedicated ESP32 DevKit V1 firmware (all sensors + L298N + servos)
    ├── pi_bridge/
    │   └── pi_rover_node.py          # Dedicated Raspberry Pi 3B+ node (USB-Serial Wi-Fi bridge + PiCam stream)
    ├── config/
    │   ├── settings.default.yaml     # Runtime, ONNX detection, autonomy, fusion & safety config
    │   └── test_bench_seed.json      # Seed data for Test Bench evaluation view
    ├── models/
    │   ├── yolo26n.onnx              # Default lightweight YOLO ONNX model
    │   └── yolo26s.onnx              # Higher-accuracy YOLO ONNX model
    ├── backend/
    │   ├── requirements.txt
    │   ├── pytest.ini
    │   ├── app/
    │   │   ├── main.py               # FastAPI console backend + static UI + WebSocket + REST
    │   │   ├── agent_main.py         # Optional split-mode robot_agent
    │   │   ├── autonomy/             # Separate simultaneous autonomous driving module (navigator.py)
    │   │   ├── adapters/             # Simulator, SerialESP32 (USB or socket://), ROS 2, RemoteAgent
    │   │   ├── safety/supervisor.py  # Degraded ladder, link/hb/cmd timeouts, controller lock
    │   │   ├── vision/               # Camera manager, ONNX YOLO detector, N-of-M tracker, fusion
    │   │   ├── sensors/optional.py   # Optional sensors
    │   │   └── services/             # Console orchestration engine + Test Bench exports
    │   └── tests/                    # Pytest unit tests
    ├── frontend/                     # React + TypeScript + Tailwind console UI
    └── scripts/                      # Simulator demo & legacy reference scripts
```

---

## First-Time Setup (Laptop / PC)

```powershell
cd Software
```

### 1. Python Backend Environment (Python 3.11+)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
```

### 2. Build Frontend Static UI (Node.js 18+)
```powershell
cd frontend
npm install
npm run build
cd ..
```

---

## How to Run

### Mode A: Simulator Mode (No Hardware Needed)
```powershell
# From Software/
$env:SENTINEL_DEPLOYMENT_MODE="all_in_one"
$env:SENTINEL_ADAPTER="simulator"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
```
Open `http://localhost:8000`. Use the **Drive Shifter (MANUAL / AUTONOMOUS)** and **Autonomy Level (0–100%)** slider in the Control Panel.

---

### Mode B: Live Rover (ESP32 + Raspberry Pi 3B+ + Laptop)

1. **Flash ESP32:** Open `Software/esp32_rover/esp32_rover.ino` in Arduino IDE and flash to ESP32 DevKit V1.
2. **Run Raspberry Pi 3B+ Node:** Connect ESP32 to Pi via USB, then on the Pi run:
   ```bash
   pip3 install pyserial flask opencv-python
   python3 Software/pi_bridge/pi_rover_node.py --serial /dev/ttyUSB0 --baud 115200 --cam-port 8080 --bridge-port 8002
   ```
3. **Configure `Software/hardware.yaml` on Laptop:**
   - `platform.motor_controller.serial_port`: `"socket://<pi-ip>:8002"` (via Pi Wi-Fi bridge) or `"COM3"` (if ESP32 is plugged directly into Laptop USB).
   - `cameras[0].source_uri`: `"http://<pi-ip>:8080/stream"`
4. **Launch Laptop Console:**
   ```powershell
   # From Software/
   $env:SENTINEL_DEPLOYMENT_MODE="all_in_one"
   $env:SENTINEL_ADAPTER="serial_esp32"
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
   ```
   Open `http://localhost:8000`.

---

## Testing & Verification

```powershell
# Unit tests (from Software/)
.\.venv\Scripts\python.exe -m pytest backend

# Standalone YOLO ONNX camera test
.\.venv\Scripts\python.exe sentinel_detect_test.py --source 0 --model models/yolo26n.onnx

# End-to-end simulator demo script
.\.venv\Scripts\python.exe scripts\demo_simulator.py
```
