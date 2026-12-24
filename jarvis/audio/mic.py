from typing import Any

import pyaudio

from jarvis.audio.constants import CHUNK, RATE


def list_input_devices() -> list[dict[str, Any]]:
    p = pyaudio.PyAudio()
    items: list[dict[str, Any]] = []
    try:
        for index in range(p.get_device_count()):
            info = p.get_device_info_by_index(index)
            if int(info.get("maxInputChannels", 0)) < 1:
                continue
            items.append(
                {
                    "index": index,
                    "name": str(info.get("name", "")),
                    "default_sample_rate": float(info.get("defaultSampleRate", 0)),
                }
            )
    finally:
        p.terminate()
    return items


def resolve_input_device_index(preferred: int | None) -> int | None:
    if preferred is not None and preferred >= 0:
        return preferred
    p = pyaudio.PyAudio()
    try:
        info = p.get_default_input_device_info()
        return int(info["index"])
    except OSError:
        return None
    finally:
        p.terminate()


def open_input_stream(device_index: int | None) -> tuple[pyaudio.PyAudio, Any]:
    p = pyaudio.PyAudio()
    kwargs: dict[str, Any] = {
        "format": pyaudio.paInt16,
        "channels": 1,
        "rate": RATE,
        "input": True,
        "frames_per_buffer": CHUNK,
    }
    if device_index is not None:
        kwargs["input_device_index"] = device_index
    try:
        stream = p.open(**kwargs)
    except OSError as error:
        p.terminate()
        raise RuntimeError(f"Не вдалося відкрити мікрофон (device={device_index}): {error}") from error
    return p, stream