import asyncio
import json
import logging
import threading
import wave
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from jarvis import desktop
from jarvis.agent import chat
from jarvis.audio import capture, tts
from jarvis.audio.streaming import Segmenter, rms_score
from jarvis.host import executor


def test_session_before_listening(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = {"muted": True, "device": "USB", "silence": 1.5}
    monkeypatch.setenv("JARVIS_SESSION", json.dumps(settings))
    with patch.object(desktop, "emit") as emit:
        worker = desktop.Desktop()
        assert not emit.call_args.kwargs["check"]
        worker.listen()
        assert worker.muted and worker.segment is None
        assert worker.device == "USB" and worker.silence == 1.5


def test_mic_reconnect_discards_partial_phrase() -> None:
    with patch.object(desktop, "emit"), patch.object(desktop, "Silero", return_value=lambda _: 1):
        worker = desktop.Desktop()
        worker.listen()
        assert worker.segment
        worker.segment.push(bytes(1024))
        worker.handle({"kind": "mic_reset", "epoch": worker.epoch})
        assert not worker.segment.frames and not worker.segment.voiced


def test_silence_and_cleanup() -> None:
    folder = Path(__file__).parent / "fixtures" / "stt"
    expected = json.loads((folder / "expected.json").read_text(encoding="utf8"))
    with wave.open(str(folder / "silence.wav")) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
        pcm = wav.readframes(wav.getnframes())
    vad = Segmenter(rms_score(550), 0.4, 0.2, 5)
    for i in range(0, len(pcm), 1024):
        assert vad.push(pcm[i:i + 1024]) is None
    assert not vad.frames
    opts = {"stop_words": ["стоп"], "save_training": False}
    with patch.object(capture, "transcribe_conversational_audio", side_effect=["...", " Привіт   world стоп"]):
        assert capture.recognize(pcm, opts, {}) == expected["silence.wav"]
        assert capture.recognize(pcm, opts, {}) == "Привіт world"


def test_decode_timeout_discards_late_result() -> None:
    release = threading.Event()

    def slow(*args: object) -> str:
        release.wait(3)
        return "late"

    opts = {"stop_words": [], "save_training": True}
    with patch.object(capture, "transcribe_conversational_audio", side_effect=slow) as decode, patch.object(
        capture, "save_training_sample"
    ) as save:
        try:
            with pytest.raises(TimeoutError, match="скасовано"):
                capture.recognize(b"audio", opts, {"max_decode_sec": 0.1})
            with pytest.raises(TimeoutError, match="попередню"):
                capture.recognize(b"next", opts, {})
        finally:
            release.set()
        assert capture._decode_slot.acquire(timeout=2)
        capture._decode_slot.release()
        decode.assert_called_once()
        save.assert_not_called()


def test_post_playback_gate() -> None:
    synth = tts.SpeechSynthesizer()
    channel = Mock()
    channel.get_queue.return_value = None
    channel.get_busy.return_value = False
    delays: list[float] = []
    sleep = asyncio.sleep

    async def delay(seconds: float) -> None:
        if seconds > 0.01:
            channel.stop.assert_called_once()
            delays.append(seconds)
        await sleep(0)

    async def produce(text: str, audio: asyncio.Queue[bytes]) -> None:
        audio.put_nowait(bytes(512))

    with (
        patch.object(tts.pygame.mixer, "Channel", return_value=channel),
        patch.object(tts.pygame.mixer, "Sound"),
        patch.object(synth, "_synthesize", side_effect=produce),
        patch.object(tts, "load_settings", return_value={"assistant": {"post_tts_mute_ms": 410}}),
        patch.object(asyncio, "sleep", new=delay),
    ):
        asyncio.run(synth._play("test"))
    assert delays == [0.41]


def response(data: dict[str, object]) -> Mock:
    result = Mock()
    result.json.return_value = data
    return result


def test_ollama_recovers_without_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    agent = chat.ConversationAgent(executor.HostContext())
    with patch.object(chat.requests, "post", side_effect=[
        ConnectionError("private"), response({}), response({"message": {"content": "OK"}})
    ]) as post:
        for _ in range(2):
            result = agent.handle_user_text("test")
            assert result.error and result.local_only and "ollama serve" in result.reply
            assert "private" not in result.reply
        assert agent.handle_user_text("retry").reply == "OK"
        assert len(post.call_args.kwargs["json"]["messages"]) == 2


@pytest.mark.parametrize("choices", [[], [{}], [{"message": {"content": "ok"}}]])
def test_cloud_contract(choices: list[dict[str, object]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    agent = chat.ConversationAgent(executor.HostContext())
    with patch.object(chat.requests, "post", side_effect=[
        ConnectionError(), response({"choices": choices})
    ]) as post:
        result = agent.handle_user_text("test")
        assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer mock"
        assert result.error == (result.reply != "ok")
        assert result.error == (choices != [{"message": {"content": "ok"}}])


@pytest.mark.parametrize("name,args", [
    ("get_weather", {}), ("open_url", {"url": "https://example.org"}),
    ("youtube_search", {"query": "test"}), ("open_program", {"name": "Editor"}),
    ("shutdown_pc", {"delay_sec": 10}),
])
def test_host_dispatch(name: str, args: dict[str, object]) -> None:
    with (
        patch.object(executor, "run_action", return_value=executor.ToolOutcome("ok", True)) as run,
        patch.object(executor, "launch_program", return_value=(True, "ok")) as launch,
        patch.object(executor.subprocess, "run") as shutdown,
    ):
        host = executor.HostContext(confirm=lambda title, message: True)
        assert executor.execute_tool(name, args, host).ok
        if name == "shutdown_pc":
            shutdown.assert_called_once_with(["shutdown.exe", "/s", "/t", "10"], check=True, timeout=10)
        elif name == "open_program":
            assert launch.call_args.args[0] == "Editor"
        elif name == "youtube_search":
            assert run.call_args.args[2]["song"] == "test"
        else:
            run.assert_called_once()


def test_revalidate_after_confirm(tmp_path: Path) -> None:
    with patch.object(executor.files, "edit_target", side_effect=[
        tmp_path / "a.txt", tmp_path / "b.txt"
    ]), patch.object(executor.files, "write_text_file") as write:
        result = executor.execute_tool(
            "write_text_file", {"path": "a.txt", "content": "new"},
            executor.HostContext(confirm=lambda title, message: True),
        )
        assert not result.ok and "змінився" in result.message
        write.assert_not_called()


def test_log_omits_payloads(tmp_path: Path) -> None:
    logger = logging.Logger("test")
    with (
        patch.object(desktop, "_log", logger),
        patch.object(desktop, "_output", StringIO()),
        patch.object(desktop, "PROJECT_ROOT", tmp_path),
    ):
        desktop.enable_log()
        try:
            desktop.emit("state", state="speaking")
            desktop.emit("assistant", text="private")
            desktop.emit("error", text="private")
        finally:
            logger.handlers[0].close()
    content = (tmp_path / "data/logs/jarvis.log").read_text(encoding="utf8")
    assert "speaking" in content and "private" not in content


def test_malformed_tool_calls_never_execute() -> None:
    host = executor.HostContext()
    calls = [None, {"function": {"name": "open_program", "arguments": {}}}]
    with patch.object(chat, "execute_tool") as execute:
        messages, errors, local, _ = chat._run_tools(calls, host, True, lambda: False)
        assert len(errors) == 2 and not messages and not local
        execute.assert_not_called()


def test_cancel_after_connection_failure_skips_cloud() -> None:
    agent = chat.ConversationAgent(executor.HostContext())
    with patch.object(chat.requests, "post", side_effect=ConnectionError()) as post:
        assert agent.handle_user_text("test", lambda: True).reply == ""
        post.assert_called_once()
