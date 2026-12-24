from threading import Lock
from typing import Any

import numpy as np

from jarvis.config.loader import get_whisper_settings

_model = None
_model_key: tuple[str, str, str, int] | None = None
_model_lock = Lock()


def pcm16_to_float32(audio_bytes: bytes) -> np.ndarray:
    audio = np.frombuffer(audio_bytes, dtype=np.int16).astype(np.float32)
    return audio / 32768.0


def get_whisper_model() -> tuple[object, dict[str, Any]]:
    with _model_lock:
        return _load_model()


def _load_model() -> tuple[object, dict[str, Any]]:
    global _model, _model_key
    try:
        from faster_whisper import WhisperModel
    except ImportError as error:
        raise ImportError(
            "Пакет faster-whisper не встановлено. Виконайте: pip install faster-whisper"
        ) from error

    cfg = get_whisper_settings()
    key = (
        str(cfg["model_size"]),
        str(cfg["device"]),
        str(cfg["compute_type"]),
        int(cfg.get("cpu_threads", 0)),
    )
    if _model is not None and _model_key == key:
        return _model, cfg

    _model = WhisperModel(
        cfg["model_size"],
        device=cfg["device"],
        compute_type=cfg["compute_type"],
        cpu_threads=key[3],
    )
    _model_key = key
    return _model, cfg
