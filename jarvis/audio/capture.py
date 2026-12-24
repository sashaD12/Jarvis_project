import audioop
import threading
from concurrent.futures import Future
from time import monotonic
from collections import deque
from collections.abc import Callable
from contextlib import ExitStack

from jarvis.audio.constants import CHUNK, RATE
from jarvis.audio.mic import open_input_stream, resolve_input_device_index
from jarvis.audio.text_util import (
    basic_cleanup,
    save_training_sample,
    strip_stop_words,
)
from jarvis.audio.transcribe import transcribe_conversational_audio, warmup_whisper
from jarvis.config.loader import get_whisper_settings, load_settings

__all__ = [
    "capture_conversational_utterance",
    "calibrate_microphone",
    "reset_calibration",
    "warmup_whisper",
]

StopCheckFn = Callable[[], bool]

_calibrated_rms: int | None = None


def reset_calibration() -> None:
    global _calibrated_rms
    _calibrated_rms = None


def _assistant_options() -> dict[str, object]:
    settings = load_settings()
    assistant = settings.get("assistant")
    if not isinstance(assistant, dict):
        assistant = {}
    preferred_device = assistant.get("input_device_index")
    device_index: int | None
    if preferred_device is None:
        device_index = None
    else:
        device_index = int(preferred_device)
    return {
        "silence_sec": max(0.5, float(assistant.get("silence_sec", 2.6))),
        "speech_rms_threshold": int(assistant.get("speech_rms_threshold", 550)),
        "auto_calibrate": bool(assistant.get("auto_calibrate_threshold", True)),
        "device_index": device_index,
        "min_speech_sec": max(0.2, float(assistant.get("min_speech_sec", 0.4))),
        "stop_words": settings.get("stop_words", ["шухер", "стоп"]),
        "save_training": bool(settings.get("save_training_data", False)),
        "settings": settings,
    }


def calibrate_microphone(device_index: int | None, seconds: float = 1.2) -> int:
    global _calibrated_rms
    samples: list[int] = []
    with ExitStack() as cleanup:
        p, stream = open_input_stream(device_index)
        cleanup.callback(p.terminate)
        cleanup.callback(stream.close)
        target_chunks = max(1, int(seconds * RATE / CHUNK))
        for _ in range(target_chunks):
            data = stream.read(CHUNK, exception_on_overflow=False)
            samples.append(audioop.rms(data, 2))
    if not samples:
        _calibrated_rms = 550
        return _calibrated_rms
    ordered = sorted(samples)
    baseline = ordered[len(ordered) // 2]
    computed = int(baseline * 3.5 + 120)
    _calibrated_rms = min(3500, max(320, computed))
    return _calibrated_rms


def _effective_rms_threshold(configured: int, auto_calibrate: bool, device_index: int | None) -> int:
    global _calibrated_rms
    if auto_calibrate:
        if _calibrated_rms is None:
            calibrate_microphone(device_index)
        if _calibrated_rms is not None:
            return max(configured, _calibrated_rms)
    return configured


def capture_conversational_utterance(
    should_stop: StopCheckFn | None = None,
) -> str:
    opts = _assistant_options()
    silence_sec = float(opts["silence_sec"])
    device_index = resolve_input_device_index(
        opts["device_index"] if isinstance(opts["device_index"], int) else None
    )
    rms_threshold = _effective_rms_threshold(
        int(opts["speech_rms_threshold"]),
        bool(opts["auto_calibrate"]),
        device_index,
    )
    min_speech_samples = int(float(opts["min_speech_sec"]) * RATE)
    whisper_cfg = get_whisper_settings()
    max_record_sec = float(whisper_cfg.get("max_record_sec", 25))

    frames: list[bytes] = []
    preroll: deque[bytes] = deque(maxlen=4)
    silent_samples = 0
    speech_samples = 0

    with ExitStack() as cleanup:
        p, stream = open_input_stream(device_index)
        cleanup.callback(p.terminate)
        cleanup.callback(stream.close)
        while not frames or len(frames) * CHUNK < max_record_sec * RATE:
            if should_stop is not None and should_stop():
                return ""
            data = stream.read(CHUNK, exception_on_overflow=False)
            if not data:
                raise RuntimeError("Мікрофон не повертає даних")
            level = audioop.rms(data, 2)
            if level >= rms_threshold:
                if not frames:
                    frames.extend(preroll)
                silent_samples = 0
                speech_samples += len(data) // 2
            elif not frames:
                preroll.append(data)
                continue
            else:
                silent_samples += len(data) // 2
            frames.append(data)
            if silent_samples >= int(silence_sec * RATE):
                break

    if should_stop is not None and should_stop():
        return ""
    if speech_samples < min_speech_samples:
        return ""

    return recognize(b"".join(frames), opts, whisper_cfg, should_stop)


_decode_slot = threading.Lock()


def _decode(
    audio: bytes, language: str | None, config: dict[str, object], stop: StopCheckFn | None
) -> str:
    limit = min(300.0, max(0.1, float(str(config.get("max_decode_sec", 30)))))
    result: Future[str] = Future()
    if not _decode_slot.acquire(blocking=False):
        raise TimeoutError("Whisper ще обробляє попередню фразу. Якщо це триває, перезапустіть Jarvis.")

    def run() -> None:
        try:
            text = transcribe_conversational_audio(audio, language, config)
        except Exception as error:
            result.set_exception(error)
        else:
            result.set_result(text)
        finally:
            _decode_slot.release()

    thread = threading.Thread(target=run, daemon=True)
    try:
        thread.start()
    except RuntimeError:
        _decode_slot.release()
        raise
    deadline = monotonic() + limit
    while thread.is_alive():
        if stop and stop():
            return ""
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Whisper не відповідає. Фразу скасовано. Повторіть або перезапустіть Jarvis.")
        thread.join(min(remaining, 0.1))
    return result.result()


def recognize(
    audio_bytes: bytes,
    opts: dict[str, object],
    whisper_cfg: dict[str, object],
    should_stop: StopCheckFn | None = None,
) -> str:
    stop_words = opts["stop_words"]
    if not isinstance(stop_words, list):
        stop_words = ["шухер", "стоп"]
    language = str(whisper_cfg.get("language") or "").strip() or None
    text = _decode(audio_bytes, language, whisper_cfg, should_stop)
    if not text or (should_stop is not None and should_stop()):
        return ""
    text = strip_stop_words(basic_cleanup(text), stop_words)

    if opts["save_training"] and text and not (should_stop and should_stop()):
        save_training_sample(audio_bytes, text)

    return text.strip()
