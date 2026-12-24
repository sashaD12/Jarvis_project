import ctypes
import logging
import os
import shutil
from importlib.util import find_spec
from pathlib import Path
from threading import Lock
from typing import Any

import numpy as np

from jarvis.config.loader import get_whisper_settings

log = logging.getLogger("jarvis.whisper")

_model = None
_model_key: tuple[str, str, str, int] | None = None
_model_lock = Lock()


def pcm16_to_float32(audio_bytes: bytes) -> np.ndarray:
    audio = np.frombuffer(audio_bytes, dtype=np.int16).astype(np.float32)
    return audio / 32768.0


def _cuda_ready() -> bool:
    """Load CUDA 12 BLAS up front. CTranslate2 only reports a missing copy while decoding."""
    try:
        import ctranslate2

        if not ctranslate2.get_cuda_device_count():
            return False
    except Exception:
        return False
    if os.name != "nt":
        return True
    folders = [Path()]
    nvidia = find_spec("nvidia")
    if nvidia:
        folders += [Path(root, "cublas", "bin") for root in nvidia.submodule_search_locations or []]
    ollama = shutil.which("ollama")
    if ollama:
        folders.append(Path(ollama).parent / "lib" / "ollama" / "cuda_v12")
    for folder in folders:
        try:
            for name in ("cublasLt64_12.dll", "cublas64_12.dll"):
                ctypes.WinDLL(str(folder / name))
            return True
        except OSError:
            continue
    return False


def _load_auto(model_class: Any, cfg: dict[str, Any], threads: int) -> object:
    if _cuda_ready():
        try:
            model = model_class(cfg["model_size"], device="cuda", compute_type="float16")
            # The first decode compiles GPU kernels and shows whether the card is usable.
            segments, _info = model.transcribe(np.zeros(16000, dtype=np.float32), language="en")
            list(segments)
            log.info("Whisper працює на відеокарті")
            return model
        except Exception as error:
            log.warning("Whisper не запустився на відеокарті (%s)", type(error).__name__)
    log.info("Whisper працює на процесорі")
    return model_class(
        cfg["model_size"], device="cpu", compute_type=cfg["compute_type"], cpu_threads=threads
    )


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

    if key[1] == "auto":
        _model = _load_auto(WhisperModel, cfg, key[3])
    else:
        _model = WhisperModel(
            cfg["model_size"],
            device=cfg["device"],
            compute_type=cfg["compute_type"],
            cpu_threads=key[3],
        )
    _model_key = key
    return _model, cfg
