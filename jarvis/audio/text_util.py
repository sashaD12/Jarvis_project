import re
import time
import unicodedata
import wave
from pathlib import Path

from jarvis.paths import PROJECT_ROOT

TRAINING_DIR = PROJECT_ROOT / "training_data"


def basic_cleanup(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def strip_stop_words(text: str, stop_words: list[str]) -> str:
    result = text
    for word in stop_words:
        if isinstance(word, str) and word:
            result = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", " ", result, flags=re.IGNORECASE)
    return " ".join(result.split()) if any(char.isalnum() for char in result) else ""


def save_training_sample(audio_bytes: bytes, transcription: str) -> None:
    TRAINING_DIR.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time())
    audio_path = TRAINING_DIR / f"audio_{stamp}.wav"
    with wave.open(str(audio_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(audio_bytes)
    text_path = TRAINING_DIR / f"transcription_{stamp}.txt"
    text_path.write_text(transcription, encoding="utf-8")
