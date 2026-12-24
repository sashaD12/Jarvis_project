import re
import time
import unicodedata
import wave
from pathlib import Path

from jarvis.paths import PROJECT_ROOT

TRAINING_DIR = PROJECT_ROOT / "training_data"


def basic_cleanup(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def _one_typo(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    return a[i + 1:] == b[i + 1:] or a[i + 1:] == b[i:] or a[i:] == b[i + 1:]


def _skip_name(text: str, words: list[str]) -> str | None:
    for word in sorted(words, key=len, reverse=True):
        if word and text.casefold().startswith(word.casefold()):
            tail = text[len(word):]
            if not tail or not tail[0].isalnum():
                return tail.lstrip(" ,.!?—-:…")
    # Whisper often misses one letter of a name, as in Жарвис or Джервис. Short words stay exact.
    first = re.match(r"\w+", text)
    if first and any(len(w) >= 6 and _one_typo(first[0].casefold(), w.casefold()) for w in words):
        return text[first.end():].lstrip(" ,.!?—-:…")
    return None


def after_wake_word(text: str, words: list[str]) -> str:
    """Return the request after the name. On noise Whisper may only repeat the names it was given."""
    request = ""
    rest = _skip_name(text, words)
    while rest:
        request = rest
        rest = _skip_name(rest, words)
    return request if rest is None else ""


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
