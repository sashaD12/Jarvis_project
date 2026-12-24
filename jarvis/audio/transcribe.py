import re
import numpy as np

from jarvis.audio.constants import RATE
from jarvis.audio.whisper_model import get_whisper_model, pcm16_to_float32

_HALLUCINATION_PATTERNS = re.compile(
    r"(субтитр|subtitles|thank you for watching|дякую за перегляд|"
    r"продовження наступить|to be continued|♪|🎵)",
    re.IGNORECASE,
)

_MIN_AUDIO_BYTES = int(16000 * 2 * 0.35)
_MIN_LANGUAGE_SAMPLES = int(1.5 * RATE)
_TOKENIZER_SEED_FOR_PER_SEGMENT_DETECTION = "en"


def is_probable_hallucination(text: str, audio_byte_count: int) -> bool:
    cleaned = text.strip()
    if not cleaned:
        return True
    if audio_byte_count < _MIN_AUDIO_BYTES and len(cleaned) > 48:
        return True
    if _HALLUCINATION_PATTERNS.fullmatch(cleaned.strip(" .!?…")):
        return True
    return False


def _speech_ranges(chunks: list[dict[str, int]]) -> list[tuple[int, int]]:
    if not chunks:
        return []
    spans: list[tuple[int, int]] = []
    start = chunks[0]["start"]
    end = chunks[-1]["end"]
    for previous, current in zip(chunks, chunks[1:]):
        if min(previous["end"] - start, end - current["start"]) >= _MIN_LANGUAGE_SAMPLES:
            spans.append((start, previous["end"]))
            start = current["start"]
    spans.append((start, end))
    return spans


def _speech_parts(audio: np.ndarray, multilingual: bool) -> list[np.ndarray]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    if not multilingual:
        return [audio]
    options = VadOptions(min_silence_duration_ms=550, speech_pad_ms=240, threshold=0.45)
    chunks = get_speech_timestamps(audio, options)
    return [audio[start:end] for start, end in _speech_ranges(chunks)]


def transcribe_conversational_audio(
    audio_bytes: bytes,
    language: str | None,
    whisper_cfg: dict[str, object],
) -> str:
    if len(audio_bytes) < _MIN_AUDIO_BYTES:
        return ""
    model, _cfg = get_whisper_model()
    audio = pcm16_to_float32(audio_bytes)
    if audio.size == 0:
        return ""
    beam_size = int(str(whisper_cfg.get("beam_size", 5)))
    initial_prompt = str(whisper_cfg.get("initial_prompt") or "")
    hotwords = str(whisper_cfg.get("hotwords") or "")
    multilingual = language is None and bool(whisper_cfg.get("multilingual", True))
    parts: list[str] = []
    speech = _speech_parts(audio, multilingual)
    if not speech and whisper_cfg.get("stream_vad_confirmed"):
        speech = [audio]
    for part in speech:
        segments, _info = model.transcribe(
            part,
            language=_TOKENIZER_SEED_FOR_PER_SEGMENT_DETECTION if multilingual else language,
            multilingual=multilingual,
            task="transcribe",
            vad_filter=not multilingual,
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
            hotwords=hotwords or None,
            temperature=0.0,
            compression_ratio_threshold=2.2,
            log_prob_threshold=-0.8,
            no_speech_threshold=0.65,
        )
        for segment in segments:
            text = (segment.text or "").strip()
            if not is_probable_hallucination(text, part.size * 2):
                parts.append(text)
    return " ".join(parts)


def warmup_whisper() -> None:
    get_whisper_model()
