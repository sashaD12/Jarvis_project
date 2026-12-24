import re
import time
import wave
from pathlib import Path

from jarvis.paths import PROJECT_ROOT

TRAINING_DIR = PROJECT_ROOT / "training_data"


def basic_cleanup(text: str) -> str:
    normalized = text.lower().strip()
    normalized = normalized.replace("ё", "е")
    normalized = re.sub(r"[^\w\sа-яіїєґ']+", " ", normalized, flags=re.UNICODE)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def contains_stop_word(text: str, stop_words: list[str]) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in stop_words)


def strip_stop_words(text: str, stop_words: list[str]) -> str:
    result = text
    for word in stop_words:
        result = re.sub(re.escape(word), " ", result, flags=re.IGNORECASE)
    return " ".join(result.split()).strip()


def words_to_numbers(text: str) -> str:
    number_map = {
        "нуль": 0, "один": 1, "два": 2, "три": 3, "чотири": 4,
        "п'ять": 5, "шість": 6, "сім": 7, "вісім": 8, "дев'ять": 9,
        "десять": 10,
    }
    for word, value in number_map.items():
        text = re.sub(rf"\b{word}\b", str(value), text, flags=re.IGNORECASE)
    return text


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