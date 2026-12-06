from __future__ import annotations

from typing import Any


class OptionalSensorsManager:
    """
    Formats and enforces safety disclaimers & feature flags for optional sensors
    defined in hardware.yaml. UI panels render only enabled sensors.
    """

    SENSOR_META = {
        "thermal": {
            "title": "FLIR Lepton 3.5 (160x120)",
            "disclaimer": "Does not see through walls",
        },
        "acoustic": {
            "title": "4-Mic Acoustic Array",
            "disclaimer": "Speech/tapping detector with motor-noise gating",
        },
        "radar": {
            "title": "60 GHz Radar",
            "disclaimer": "Experimental - no through-wall claims",
        },
        "co2": {
            "title": "SCD41 CO2 Sensor",
            "disclaimer": "Optional - context only, not a human detector",
        },
        "imu": {
            "title": "IMU",
            "disclaimer": "Pose fusion with wheel encoders",
        },
        "lidar": {
            "title": "2D LiDAR",
            "disclaimer": "Range obstacle layer & optional SLAM",
        },
        "gps": {
            "title": "GNSS / GPS",
            "disclaimer": "Outdoor reference only (no indoor GPS localisation)",
        },
    }

    def build_panels(self, hardware_cfg: dict[str, Any], cues: dict[str, Any]) -> list[dict[str, Any]]:
        sensors_cfg = hardware_cfg.get("sensors", {})
        panels: list[dict[str, Any]] = []
        for key, cfg in sensors_cfg.items():
            if not cfg.get("enabled", False):
                continue
            meta = self.SENSOR_META.get(key, {"title": cfg.get("name", key), "disclaimer": cfg.get("label", "")})
            cue_data = cues.get(key)
            panels.append(
                {
                    "key": key,
                    "title": meta["title"],
                    "status": cfg.get("status", "TBD"),
                    "disclaimer": cfg.get("label") or meta["disclaimer"],
                    "health": cue_data.get("health", "Not connected") if isinstance(cue_data, dict) else "Not connected",
                    "data": cue_data if isinstance(cue_data, dict) else {"note": "Not measured"},
                }
            )
        return panels
