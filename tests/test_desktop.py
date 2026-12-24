import json
import threading
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from jarvis import desktop
from jarvis.agent import chat
from jarvis.audio.streaming import Segmenter
from jarvis.host import files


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


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch) -> desktop.Desktop:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("JARVIS_SESSION", json.dumps({"muted": True, "voice": False, "wake": True}))
    monkeypatch.setattr(desktop, "emit", Mock())
    monkeypatch.setattr(desktop, "Silero", Mock(return_value=lambda _: 1.0))
    monkeypatch.setattr(desktop, "recognize", Mock(return_value="атас привіт"))
    monkeypatch.setattr(desktop, "save_training_sample", Mock())
    monkeypatch.setattr(chat, "_ollama_chat", Mock(return_value={"content": "Вітаю"}))
    worker = desktop.Desktop()
    worker.tts = Mock()
    worker.listen()
    return worker


@pytest.mark.parametrize("key,enabled", [(" ", False), ("private-test-key", True)])
def test_settings_report_cloud_fallback_without_key(
    monkeypatch: pytest.MonkeyPatch, key: str, enabled: bool
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", key)
    events = Mock()
    monkeypatch.setattr(desktop, "emit", events)
    desktop.Desktop()
    assert events.call_args.kwargs["cloudFallback"] is enabled
    assert "private-test-key" not in str(events.call_args_list)


def finish_turn(worker: desktop.Desktop) -> None:
    done = worker.queue.get(timeout=5)
    assert done == {"kind": "done"}
    worker.handle(done)
    assert not worker.busy


def test_session_restores_switches_and_applies_only_changed_options(panel: desktop.Desktop) -> None:
    assert not panel.voice and panel.wake
    panel.handle({"kind": "options", "device": "USB"})
    assert not panel.voice and panel.wake and panel.device == "USB"
    assert call("options", device="USB") in desktop.emit.call_args_list
    panel.handle({"kind": "options", "wake": False})
    panel.handle({"kind": "options", "voice": True})
    assert panel.voice and not panel.wake and panel.device == "USB"
    assert panel.muted and panel.segment is None


def test_text_while_muted_is_silent_and_uses_same_agent(panel: desktop.Desktop) -> None:
    panel.voice = True
    panel.options["save_training"] = True
    panel.handle({"kind": "text", "text": "  Hello!\nЯк справи?  "})
    finish_turn(panel)
    desktop.emit.assert_has_calls([
        call("user", text="Hello!\nЯк справи?", typed=True),
        call("state", state="thinking"),
        call("assistant", text="Вітаю"),
        call("state", state="muted", epoch=panel.epoch),
    ])
    assert panel.muted and panel.segment is None
    desktop.Silero.assert_not_called()
    desktop.recognize.assert_not_called()
    desktop.save_training_sample.assert_not_called()
    panel.tts.speak.assert_not_called()

    panel.handle({"kind": "mute"})
    panel.turn(bytes(1024))
    finish_turn(panel)
    messages = chat._ollama_chat.call_args.args[0]
    assert [m["content"] for m in messages[1:]] == ["Hello!\nЯк справи?", "Вітаю", "привіт"]
    panel.tts.speak.assert_called_once()


@pytest.mark.parametrize("text", [None, 123, " \t\n", "a" * (desktop.MAX_TEXT_LENGTH + 1)])
def test_invalid_text_does_not_start_turn(panel: desktop.Desktop, text: object) -> None:
    panel.handle({"kind": "text", "text": text})
    assert desktop.emit.call_args.args == ("error",)
    assert not panel.busy and panel.queue.empty()
    chat._ollama_chat.assert_not_called()


def test_reset_clears_model_context_search_and_partial_audio(panel: desktop.Desktop) -> None:
    panel.handle({"kind": "mute"})
    panel.handle({"kind": "text", "text": "Перше"})
    finish_turn(panel)
    assert panel.segment
    panel.segment.push(bytes(1024))
    epoch = panel.epoch
    panel.agent._host.found_files.append(Path("first.txt"))
    panel.handle({"kind": "reset"})
    assert call("cleared") in desktop.emit.call_args_list
    assert not panel.agent._host.found_files
    assert panel.epoch != epoch and panel.segment and not panel.segment.frames
    panel.handle({"kind": "audio", "epoch": epoch, "pcm": "invalid"})
    panel.handle({"kind": "text", "text": "Нова розмова"})
    finish_turn(panel)
    messages = chat._ollama_chat.call_args.args[0]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[-1]["content"] == "Нова розмова"


def test_cancel_busy_text_ignores_late_response_and_allows_retry(panel: desktop.Desktop) -> None:
    started, resume = threading.Event(), threading.Event()

    def slow(*args: object) -> dict[str, str]:
        started.set()
        resume.wait(5)
        return {"content": "Запізніла відповідь"}

    chat._ollama_chat.side_effect = slow
    try:
        panel.handle({"kind": "text", "text": "Перший"})
        assert started.wait(5)
        for message in ({"kind": "text", "text": "Другий"}, {"kind": "reset"}):
            panel.handle(message)
            assert desktop.emit.call_args.args == ("error",)
        panel.handle({"kind": "cancel"})
        assert panel.cancel.is_set() and panel.busy and panel.muted
    finally:
        resume.set()
    finish_turn(panel)
    chat._ollama_chat.assert_called_once()
    assert not panel.agent._history
    assert call("assistant", text="Запізніла відповідь") not in desktop.emit.call_args_list
    chat._ollama_chat.side_effect = None
    panel.handle({"kind": "text", "text": "Ще раз"})
    finish_turn(panel)
    assert panel.muted and call("assistant", text="Вітаю") in desktop.emit.call_args_list


def test_microphone_on_keeps_a_typed_request(panel: desktop.Desktop) -> None:
    started, resume = threading.Event(), threading.Event()

    def slow(*args: object) -> dict[str, str]:
        started.set()
        resume.wait(5)
        return {"content": "Готово"}

    chat._ollama_chat.side_effect = slow
    try:
        panel.handle({"kind": "text", "text": "Питання"})
        assert started.wait(5)
        panel.handle({"kind": "mute"})
        assert not panel.muted and panel.busy and not panel.cancel.is_set()
        assert panel.segment is None
    finally:
        resume.set()
    finish_turn(panel)
    assert call("assistant", text="Готово") in desktop.emit.call_args_list
    assert panel.segment is not None


@pytest.mark.parametrize("approve", [False, True])
def test_typed_file_changes_still_require_confirmation(
    panel: desktop.Desktop, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, approve: bool
) -> None:
    target = tmp_path / "test.txt"
    monkeypatch.setattr(files, "workspace_roots", lambda: [tmp_path])
    requested = threading.Event()

    def capture_dialog(kind: str, **data: object) -> None:
        if kind == "confirm":
            assert str(target) in data["text"]
            requested.set()

    desktop.emit.side_effect = capture_dialog
    chat._ollama_chat.side_effect = [
        {"tool_calls": [{"function": {
            "name": "write_text_file", "arguments": {"path": str(target), "content": "тест"},
        }}]},
        {"content": "Готово" if approve else "Скасовано"},
    ]
    panel.handle({"kind": "text", "text": "Запиши тест у test.txt"})
    try:
        assert requested.wait(5)
        assert panel.pending and not target.exists()
    finally:
        panel.handle({"kind": "answer", "id": panel.pending, "yes": approve})
    finish_turn(panel)
    assert not panel.pending and panel.muted
    if approve:
        assert target.read_text(encoding="utf-8") == "тест"
    else:
        assert not target.exists()


def test_check_never_listens_or_sends_text(panel: desktop.Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop.sys, "argv", ["jarvis.desktop", "--check"])
    worker = desktop.Desktop()
    worker.handle({"kind": "mute"})
    worker.handle({"kind": "text", "text": "test"})
    worker.handle({"kind": "reset"})
    assert worker.muted and not worker.busy and worker.segment is None
    assert call("cleared") in desktop.emit.call_args_list
    chat._ollama_chat.assert_not_called()
    desktop.Silero.assert_not_called()
