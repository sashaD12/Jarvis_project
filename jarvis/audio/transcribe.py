import re
from typing import Any

from jarvis.audio.whisper_model import get_whisper_model, pcm16_to_float32

_HALLUCINATION_PATTERNS = re.compile(
    r"(субтитр|subtitles|thank you for watching|дякую за перегляд|"
    r"продовження наступить|to be continued|♪|🎵)",
    re.IGNORECASE,
)

_MIN_AUDIO_BYTES = int(16000 * 2 * 0.35)


def is_probable_hallucination(text: str, audio_byte_count: int) -> bool:
    cleaned = text.strip()
    if not cleaned:
        return True
    if audio_byte_count < _MIN_AUDIO_BYTES and len(cleaned) > 48:
        return True
    if _HALLUCINATION_PATTERNS.search(cleaned):
        return True
    return False


def transcribe_conversational_audio(
    audio_bytes: bytes,
    language: str | None,
    whisper_cfg: dict[str, Any],
) -> str:
    if len(audio_bytes) < _MIN_AUDIO_BYTES:
        return ""
    model, _cfg = get_whisper_model()
    audio = pcm16_to_float32(audio_bytes)
    if audio.size == 0:
        return ""
    beam_size = int(whisper_cfg.get("beam_size", 5))
    initial_prompt = str(whisper_cfg.get("initial_prompt") or "")
    segments, _info = model.transcribe(
        audio,
        language=language,
        task="transcribe",
        vad_filter=True,
        vad_parameters={
            "min_silence_duration_ms": 400,
            "speech_pad_ms": 200,
            "threshold": 0.45,
        },
        beam_size=beam_size,
        best_of=beam_size,
        patience=1.0,
        condition_on_previous_text=False,
        initial_prompt=initial_prompt or None,
        temperature=0.0,
        compression_ratio_threshold=2.2,
        log_prob_threshold=-0.8,
        no_speech_threshold=0.65,
    )
    parts = [segment.text.strip() for segment in segments if segment.text and segment.text.strip()]
    text = " ".join(parts).strip()
    if is_probable_hallucination(text, len(audio_bytes)):
        return ""
    return text


def warmup_whisper() -> None:
    get_whisper_model()