from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from jarvis.audio import capture, transcribe, whisper_model
from jarvis.audio.text_util import after_wake_word, basic_cleanup, strip_stop_words


def test_mixed_transcript_survives_cleanup() -> None:
    phrase = "Знайди три відео про C++ і .NET, ещё 中文, नमस्ते, café та 日本語!"
    with patch.object(capture, "transcribe_conversational_audio", return_value=phrase):
        result = capture.recognize(b"", {"stop_words": ["стоп"], "save_training": False}, {})
    assert result == phrase
    assert basic_cleanup("  cafe\u0301   мій  ") == "café мій"
    assert strip_stop_words("Стоп!", ["стоп"]) == ""
    assert strip_stop_words("автостоп", ["стоп"]) == "автостоп"


def test_single_request_with_two_languages() -> None:
    model = Mock()
    model.transcribe.side_effect = [
        ([SimpleNamespace(text="Відкрий пошук")], None),
        ([SimpleNamespace(text="best hiking trails")], None),
    ]
    chunks = [{"start": 0, "end": 32000}, {"start": 36000, "end": 68000}]
    with (
        patch.object(transcribe, "get_whisper_model", return_value=(model, {})),
        patch("faster_whisper.vad.get_speech_timestamps", return_value=chunks),
    ):
        result = transcribe.transcribe_conversational_audio(bytes(136000), None, {})
    assert result == "Відкрий пошук best hiking trails"
    assert model.transcribe.call_count == 2
    for call in model.transcribe.call_args_list:
        assert call.kwargs["language"] == transcribe._TOKENIZER_SEED_FOR_PER_SEGMENT_DETECTION
        assert call.kwargs["multilingual"] is True
        assert call.kwargs["task"] == "transcribe"
        assert call.kwargs["initial_prompt"] is None
        assert call.kwargs["vad_filter"] is False


def test_wake_word_tolerates_one_letter() -> None:
    words = ["джарвис", "джарвіс", "jarvis"]
    for text in ("Джарвис, время", "Жарвис время", "Джервис: время", "JARVIS, время"):
        assert after_wake_word(text, words) == "время"
    for text in ("Сервис работает", "Джарвисный тест", "Travis time", "Ну, Джарвис, время", "Джарвис", ""):
        assert after_wake_word(text, words) == ""
    # On noise Whisper may only repeat the names from its hint.
    for text in ("Джарвис, Джарвіс, Jarvis", "Джарвис. Джарвис."):
        assert after_wake_word(text, words) == ""
    assert after_wake_word("Джарвис, Джарвис, время", words) == "время"
    assert after_wake_word("Джарвис, кто такой Джарвис?", words) == "кто такой Джарвис?"
    # A short name has too many neighbours for approximate matching.
    assert after_wake_word("Атос, привет", ["атас"]) == ""


@pytest.mark.parametrize("ready,fails,expected", [
    (False, False, ["cpu"]), (True, False, ["cuda"]), (True, True, ["cuda", "cpu"]),
])
def test_auto_device_falls_back_to_cpu(ready: bool, fails: bool, expected: list[str]) -> None:
    used = []

    def load(size: str, *, device: str, **kwargs: object) -> Mock:
        used.append((device, kwargs["compute_type"]))
        model = Mock()
        model.transcribe.return_value = ([], None)
        if fails and device == "cuda":
            model.transcribe.side_effect = RuntimeError("out of memory")
        return model

    config = {"model_size": "small", "compute_type": "int8"}
    with patch.object(whisper_model, "_cuda_ready", return_value=ready):
        assert whisper_model._load_auto(load, config, 8)
    assert used == [(name, "float16" if name == "cuda" else "int8") for name in expected]


def test_short_insertions_stay_in_context() -> None:
    chunks = [
        {"start": 0, "end": 6000},
        {"start": 8000, "end": 24000},
        {"start": 26000, "end": 30000},
    ]
    assert transcribe._speech_ranges(chunks) == [(0, 30000)]
    assert transcribe._speech_ranges([
        {"start": 0, "end": 20000}, {"start": 24000, "end": 48000}
    ]) == [(0, 48000)]


def test_fixed_language_overrides_multilingual_mode() -> None:
    model = Mock()
    model.transcribe.return_value = ([SimpleNamespace(text="Bonjour !")], None)
    with patch.object(transcribe, "get_whisper_model", return_value=(model, {})):
        text = transcribe.transcribe_conversational_audio(bytes(32000), "fr", {"multilingual": True})
    assert text == "Bonjour !"
    assert model.transcribe.call_args.kwargs["language"] == "fr"
    assert model.transcribe.call_args.kwargs["multilingual"] is False


def test_second_vad_can_only_fall_back_on_confirmed_speech() -> None:
    model = Mock()
    model.transcribe.return_value = ([SimpleNamespace(text="Привіт")], None)
    with (
        patch.object(transcribe, "get_whisper_model", return_value=(model, {})),
        patch("faster_whisper.vad.get_speech_timestamps", return_value=[]),
    ):
        audio = bytes(48000)
        assert transcribe.transcribe_conversational_audio(audio, None, {}) == ""
        model.transcribe.assert_not_called()
        cfg = {"stream_vad_confirmed": True}
        assert transcribe.transcribe_conversational_audio(audio, None, cfg) == "Привіт"
        assert model.transcribe.call_args.args[0].size == 24000
