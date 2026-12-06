"""
SENTINEL-SAR Full Simulator End-to-End Demo Script

Demonstrates the complete prototype workflow offline using FastAPI TestClient:
  start mission -> explore -> detect -> candidate appears ->
  operator confirms -> link-loss fault -> safe stop -> export report
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from fastapi.testclient import TestClient
from app.main import app


def main() -> None:
    out_dir = REPO_ROOT / "data" / "demo_exports"
    out_dir.mkdir(parents=True, exist_ok=True)

    print("1. Booting SENTINEL-SAR console in Simulator mode...")
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        print("   Health:", health)
        assert health["simulated"] is True

        # 2. Start mission
        mission = client.post(
            "/api/missions/start",
            json={"name": "Demo-SAR-Run", "run_category": "teleop_baseline", "notes": "Automated E2E demo"},
        ).json()
        mission_id = mission["id"]
        print(f"2. Mission started: {mission_id} (simulated={mission['simulated']})")

        # 3. Acquire control lock & explore toward doorway/mannequin (Mannequin A is at x=5.3, y=4.5)
        lock_res = client.post("/api/control/lock", json={"client_id": "demo-op", "action": "acquire"}).json()
        assert lock_res["acquired"] is True
        print("3. Control lock acquired; driving forward with deadman held...")

        candidate = None
        for step in range(45):
            client.post(
                "/api/control/drive",
                json={"client_id": "demo-op", "linear": 0.9, "angular": 0.0, "deadman_held": True},
            )
            time.sleep(0.12)
            state = client.get("/api/state").json()
            if state["candidates"]:
                candidate = state["candidates"][0]
                print(
                    f"4. Candidate detected at step {step}: {candidate['id']} "
                    f"state={candidate['state']} conf={candidate['confidence']} "
                    f"est=({candidate['x']}, {candidate['y']}) +/-{candidate['uncertainty_m']}m"
                )
                break

        # Release deadman (zero command)
        client.post(
            "/api/control/drive",
            json={"client_id": "demo-op", "linear": 0.0, "angular": 0.0, "deadman_held": False},
        )
        assert candidate is not None, "Expected simulated mannequin candidate to be detected"

        # 5. Operator confirms candidate
        confirmed = client.post(
            f"/api/candidates/{candidate['id']}/action",
            json={"action": "confirm", "note": "Visual mannequin confirmed in demo", "operator": "demo-op"},
        ).json()
        print(f"5. Operator decision applied: {confirmed['id']} -> {confirmed['state']} ({confirmed['operator_action']})")
        assert confirmed["state"] == "OPERATOR_CONFIRMED"

        # 6. Inject Wi-Fi link-loss fault -> verify safe stop
        client.post("/api/simulator/fault", json={"fault_type": "wifi_loss", "active": True})
        time.sleep(0.25)
        fault_state = client.get("/api/state").json()
        print(
            f"6. Link-loss injected: degraded_level={fault_state['safety']['degraded_level']} "
            f"link_loss_banner={fault_state['safety']['link_loss_banner']} "
            f"stop_ms={fault_state['safety']['last_link_loss_stop_ms']}"
        )
        assert fault_state["safety"]["degraded_level"] == "SAFE_STOP"
        assert fault_state["safety"]["link_loss_banner"] is True

        # Clear fault & operator-clear ladder
        client.post("/api/simulator/fault", json={"fault_type": "clear_all", "active": False})
        time.sleep(0.2)
        clear_res = client.post("/api/control/clear-ladder").json()
        print("   Ladder cleared:", clear_res["ok"], clear_res["message"])

        # 7. Stop mission & export report
        stopped = client.post("/api/missions/stop").json()
        print(f"7. Mission stopped: {stopped['id']} area_covered={stopped['area_covered_m2']} m^2")

        json_report = client.get(f"/api/missions/{mission_id}/export.json").content
        csv_report = client.get(f"/api/missions/{mission_id}/export.csv").content
        tb_csv = client.get("/api/test-bench/export.csv").content
        tb_png = client.get("/api/test-bench/export.png").content

        (out_dir / f"{mission_id}.json").write_bytes(json_report)
        (out_dir / f"{mission_id}_events.csv").write_bytes(csv_report)
        (out_dir / "test_bench.csv").write_bytes(tb_csv)
        (out_dir / "test_bench.png").write_bytes(tb_png)

        parsed = json.loads(json_report)
        print(
            f"8. Exported reports to {out_dir}: "
            f"events={len(parsed['events'])}, candidates={len(parsed['candidates'])}, "
            f"trail_pts={len(parsed['trail'])}"
        )


if __name__ == "__main__":
    main()
