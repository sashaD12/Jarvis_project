from unittest.mock import Mock

import pytest

from jarvis import desktop
from jarvis.audio.streaming import Segmenter


def test_segments_with_preroll_and_short_noise() -> None:
    quiet = bytes(1024)
    speech = b"\x01\x01" * 512
    vad = Segmenter(lambda frame: float(frame == speech), 0.32, 0.25, 5)
    for frame in [speech] + [quiet] * 100:
        assert vad.push(frame) is None
    for frame in [speech] * 8 + [quiet] * 9:
        assert vad.push(frame) is None
    assert vad.push(quiet) == quiet * 16 + speech * 8 + quiet * 10


def test_quiet_ending_and_mid_sentence_pause() -> None:
    quiet, strong, soft = bytes(1024), bytes([1]) * 1024, bytes([2]) * 1024
    scores = {quiet: 0.0, strong: 0.9, soft: 0.4}
    vad = Segmenter(scores.__getitem__, 1.0, 0.18, 20)
    phrase = [strong] * 6 + [soft] * 9 + [quiet] * 24 + [strong] * 6
    for frame in phrase + [quiet] * 31:
        assert vad.push(frame) is None
    assert vad.push(quiet) == b"".join(phrase) + quiet * 32


def test_long_phrase_bounded() -> None:
    vad = Segmenter(lambda frame: 1.0, 1, 0.25, 1)
    for _ in range(31):
        assert vad.push(bytes(1024)) is None
    assert vad.push(bytes(1024)) == bytes(32 * 1024)


def test_privacy_discards_previous_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "Silero", lambda: lambda _: 1.0)
    monkeypatch.setattr(desktop, "emit", Mock())
    worker = desktop.Desktop()
    worker.listen()
    epoch = worker.epoch
    old = worker.cancel
    worker.handle({"kind": "mute"})
    assert old.is_set() and worker.segment is None
    worker.handle({"kind": "mute"})
    assert not worker.cancel.is_set()
    worker.handle({"kind": "audio", "epoch": epoch, "pcm": "invalid"})
    assert worker.segment and not worker.segment.frames


def test_stale_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "emit", Mock())
    worker = desktop.Desktop()
    worker.pending = "current"
    worker.handle({"kind": "answer", "id": "old", "yes": True})
    assert not worker.answer.is_set()
    worker.handle({"kind": "answer", "id": "current", "yes": False})
    assert worker.answer.is_set() and not worker.accepted


def test_wake_word_before_save(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop, "emit", Mock())
    monkeypatch.setattr(desktop, "recognize", Mock(return_value="атасний звук"))
    save = Mock()
    monkeypatch.setattr(desktop, "save_training_sample", save)
    worker = desktop.Desktop()
    worker.wake = True
    worker.words = ["атас"]
    worker.options["save_training"] = True
    worker.agent.handle_user_text = Mock()
    worker.turn(bytes(1024))
    save.assert_not_called()
    worker.agent.handle_user_text.assert_not_called()
