import audioop
import logging
from collections import deque
from contextlib import ExitStack
from collections.abc import Callable

import pyaudio

from jarvis.bootstrap import install_legacy_host

install_legacy_host()

from config_loader import get_whisper_settings, load_settings
from microphone_capture import (
    CHUNK,
    RATE,
    contains_stop_word,
    strip_stop_words,
    transcribe_audio,
    words_to_numbers,
)
from text_normalizer import basic_cleanup

StopCheckFn = Callable[[], bool]


def capture_conversational_utterance(
    should_stop: StopCheckFn | None = None,
) -> str:
    settings = load_settings()
    assistant = settings.get("assistant")
    if not isinstance(assistant, dict):
        assistant = {}
    silence_sec = max(0.2, float(assistant.get("silence_sec", 2.4)))
    rms_threshold = min(32767, max(1, int(assistant.get("speech_rms_threshold", 700))))
    stop_words = settings.get("stop_words", ["шухер", "стоп"])
    save_training = bool(settings.get("save_training_data", False))
    whisper_cfg = get_whisper_settings()
    max_record_sec = float(whisper_cfg.get("max_record_sec", 25))
    language = whisper_cfg.get("language")

    frames: list[bytes] = []
    preroll: deque[bytes] = deque(maxlen=3)
    silent_samples = 0
    with ExitStack() as cleanup:
        p = pyaudio.PyAudio()
        cleanup.callback(p.terminate)
        stream = p.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=RATE,
            input=True,
            frames_per_buffer=CHUNK,
        )
        cleanup.callback(stream.close)
        while not frames or len(frames) * CHUNK < max_record_sec * RATE:
            if should_stop is not None and should_stop():
                return ""
            data = stream.read(CHUNK, exception_on_overflow=False)
            if not data:
                raise RuntimeError("Мікрофон не повертає даних")
            if audioop.rms(data, 2) >= rms_threshold:
                if not frames:
                    frames.extend(preroll)
                silent_samples = 0
            elif not frames:
                preroll.append(data)
                continue
            else:
                silent_samples += len(data) // 2
            frames.append(data)
            if silent_samples >= silence_sec * RATE:
                break

    if should_stop is not None and should_stop():
        return ""
    audio_bytes = b"".join(frames)
    text = transcribe_audio(audio_bytes, language, whisper_cfg)
    if not text or (should_stop is not None and should_stop()):
        return ""
    text = words_to_numbers(text).strip()
    text = basic_cleanup(text)

    if assistant.get("use_wake_normalizer"):
        from text_normalizer import normalize_recognized_text

        wake_word = str(settings.get("wake_word", "атас"))
        aliases = settings.get("wake_word_aliases", [])
        if not isinstance(aliases, list):
            aliases = []
        text = normalize_recognized_text(text, wake_word, aliases)

    if assistant.get("use_neural_refine"):
        try:
            from neural_parser import neural_refine_text

            text = neural_refine_text(text)
        except Exception:
            logging.exception("Помилка уточнення тексту")

    if contains_stop_word(text, stop_words):
        text = strip_stop_words(text, stop_words)

    if save_training and text:
        from microphone_capture import save_audio_and_transcription

        save_audio_and_transcription(audio_bytes, text)

    return text.strip()