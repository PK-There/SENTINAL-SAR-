from __future__ import annotations

import copy
import os
import threading
from pathlib import Path
from typing import Any

import yaml

# Resolve repository root (Software/)
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS_PATH = REPO_ROOT / "config" / "settings.default.yaml"
LOCAL_SETTINGS_PATH = REPO_ROOT / "config" / "settings.local.yaml"
HARDWARE_PATH = REPO_ROOT / "hardware.yaml"

VALID_COMPONENT_STATUSES = {"Selected", "Provisional", "Experimental", "TBD"}

_config_lock = threading.RLock()


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


def resolve_repo_path(path_str: str) -> Path:
    p = Path(path_str)
    if p.is_absolute():
        return p
    return REPO_ROOT / p


def load_settings() -> dict[str, Any]:
    with _config_lock:
        with open(DEFAULT_SETTINGS_PATH, "r", encoding="utf-8") as f:
            base = yaml.safe_load(f) or {}
        if LOCAL_SETTINGS_PATH.exists():
            with open(LOCAL_SETTINGS_PATH, "r", encoding="utf-8") as f:
                local = yaml.safe_load(f) or {}
            base = _deep_merge(base, local)

        # Environment overrides for deployment scripts / split mode
        if os.environ.get("SENTINEL_DEPLOYMENT_MODE"):
            base.setdefault("deployment", {})["mode"] = os.environ["SENTINEL_DEPLOYMENT_MODE"]
        if os.environ.get("SENTINEL_SPLIT_ROLE"):
            base.setdefault("deployment", {})["split_role"] = os.environ["SENTINEL_SPLIT_ROLE"]
        if os.environ.get("SENTINEL_ADAPTER"):
            base.setdefault("adapter", {})["type"] = os.environ["SENTINEL_ADAPTER"]
        if os.environ.get("SENTINEL_DETECTION_LOCATION"):
            base.setdefault("detection", {})["location"] = os.environ["SENTINEL_DETECTION_LOCATION"]
        if os.environ.get("SENTINEL_AGENT_URL"):
            base.setdefault("deployment", {})["robot_agent_url"] = os.environ["SENTINEL_AGENT_URL"]
        if os.environ.get("SENTINEL_DB_PATH"):
            base.setdefault("storage", {})["db_path"] = os.environ["SENTINEL_DB_PATH"]
        return base


def save_settings(new_settings: dict[str, Any]) -> dict[str, Any]:
    with _config_lock:
        LOCAL_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOCAL_SETTINGS_PATH, "w", encoding="utf-8") as f:
            yaml.safe_dump(new_settings, f, sort_keys=False)
        return load_settings()


def validate_hardware_dict(hw: dict[str, Any]) -> None:
    if not isinstance(hw, dict):
        raise ValueError("hardware.yaml root must be a mapping")
    sensors = hw.get("sensors", {})
    if not isinstance(sensors, dict):
        raise ValueError("'sensors' must be a mapping")
    for name, cfg in sensors.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"Sensor '{name}' config must be a mapping")
        if "enabled" not in cfg or not isinstance(cfg["enabled"], bool):
            raise ValueError(f"Sensor '{name}' must define boolean 'enabled'")
        status = cfg.get("status")
        if status not in VALID_COMPONENT_STATUSES:
            raise ValueError(
                f"Sensor '{name}' status '{status}' invalid; expected one of {sorted(VALID_COMPONENT_STATUSES)}"
            )
    cameras = hw.get("cameras", [])
    if not isinstance(cameras, list) or len(cameras) > 3:
        raise ValueError("'cameras' must be a list of at most 3 entries")
    for cam in cameras:
        if not isinstance(cam, dict):
            raise ValueError("Each camera entry must be a mapping")
        if "enabled" not in cam or not isinstance(cam["enabled"], bool):
            raise ValueError(f"Camera '{cam.get('id', '?')}' must define boolean 'enabled'")
        if cam.get("status") not in VALID_COMPONENT_STATUSES:
            raise ValueError(f"Camera '{cam.get('id', '?')}' has invalid status '{cam.get('status')}'")


def load_hardware() -> dict[str, Any]:
    with _config_lock:
        with open(HARDWARE_PATH, "r", encoding="utf-8") as f:
            hw = yaml.safe_load(f) or {}
        validate_hardware_dict(hw)
        return hw


def load_hardware_raw() -> str:
    with _config_lock:
        return HARDWARE_PATH.read_text(encoding="utf-8")


def save_hardware_raw(raw_yaml: str) -> dict[str, Any]:
    with _config_lock:
        parsed = yaml.safe_load(raw_yaml)
        validate_hardware_dict(parsed)
        HARDWARE_PATH.write_text(raw_yaml, encoding="utf-8")
        return parsed


def save_hardware_dict(hw: dict[str, Any]) -> dict[str, Any]:
    with _config_lock:
        validate_hardware_dict(hw)
        raw = yaml.safe_dump(hw, sort_keys=False)
        HARDWARE_PATH.write_text(raw, encoding="utf-8")
        return hw
