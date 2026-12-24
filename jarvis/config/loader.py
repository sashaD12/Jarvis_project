import json
import os
from pathlib import Path
from typing import Any

from jarvis.paths import CONFIG_DIR

SETTINGS_PATH = CONFIG_DIR / "settings.json"
COMMANDS_PATH = CONFIG_DIR / "commands.json"


class ConfigError(Exception):
    pass


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ConfigError(f"{path} повинен містити JSON-об'єкт")
    return data


def load_settings() -> dict[str, Any]:
    if not SETTINGS_PATH.is_file():
        raise ConfigError(f"Немає файлу {SETTINGS_PATH}")
    return _read_json(SETTINGS_PATH)


def load_commands() -> dict[str, Any]:
    if not COMMANDS_PATH.is_file():
        raise ConfigError(f"Немає файлу {COMMANDS_PATH}")
    return _read_json(COMMANDS_PATH)


def get_whisper_settings() -> dict[str, Any]:
    settings = load_settings()
    whisper = settings.get("whisper")
    if not isinstance(whisper, dict):
        raise ConfigError("settings.json: whisper обов'язковий")
    result = dict(whisper)
    env_model = os.environ.get("WHISPER_MODEL_SIZE", "").strip()
    env_device = os.environ.get("WHISPER_DEVICE", "").strip()
    compute = os.environ.get("WHISPER_COMPUTE_TYPE", "").strip()
    if env_model:
        result["model_size"] = env_model
    if env_device:
        result["device"] = env_device
    if compute:
        result["compute_type"] = compute
    language = result.get("language")
    if language is not None and str(language).strip() == "":
        result["language"] = None
    return result