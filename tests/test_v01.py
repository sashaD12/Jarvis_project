from unittest.mock import Mock, patch

import pytest

from jarvis.agent import chat
from jarvis.audio import capture
from jarvis.host.executor import HostContext, execute_tool


def test_shutdown_requires_explicit_confirmation() -> None:
    with patch("jarvis.host.executor.subprocess.run") as run:
        assert not execute_tool("shutdown_pc", {}, HostContext()).ok
        assert not execute_tool("shutdown_pc", {}, HostContext(lambda *_: False)).ok
        host = HostContext(lambda *_: True)
        for delay in (True, 0, -1, "bad", None):
            assert not execute_tool("shutdown_pc", {"delay_sec": delay}, host).ok
        run.assert_not_called()
        run.side_effect = OSError
        assert not execute_tool("shutdown_pc", {}, host).ok
        run.assert_called_once_with(["shutdown.exe", "/s", "/t", "60"], check=True, timeout=10)


@pytest.mark.parametrize("url", ["file:///C:/example", "javascript:void(0)", "https://", "http://x:bad"])
def test_invalid_url(url: str) -> None:
    with patch("jarvis.host.executor.run_action") as action:
        assert not execute_tool("open_url", {"url": url}, HostContext()).ok
        action.assert_not_called()


@pytest.mark.parametrize("cloud", [False, True])
def test_tool_followup(cloud: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    local, remote = Mock(), Mock()
    monkeypatch.setattr(chat, "_ollama_chat", local)
    monkeypatch.setattr(chat, "_openai_chat", remote)
    monkeypatch.setattr(chat, "_cloud_config", lambda: {"model": "test"})
    agent = chat.ConversationAgent(HostContext())
    provider = remote if cloud else local
    if cloud:
        local.side_effect = ConnectionError
    call = {"id": "c1", "type": "function", "function": {
        "name": "get_time", "arguments": "{}" if cloud else {}
    }}
    provider.side_effect = [{"role": "assistant", "tool_calls": [call]}, TimeoutError, {"content": "ok"}]
    result = agent.handle_user_text("час")
    assert result.reply == result.tool_messages[0]
    messages, tools = provider.call_args.args[:2]
    assert not tools
    assert messages[-2]["tool_calls"] == [call]
    key, value = ("tool_call_id", "c1") if cloud else ("tool_name", "get_time")
    assert messages[-1] == {"role": "tool", key: value, "content": result.reply}
    agent.handle_user_text("далі")
    assert [m["role"] for m in provider.call_args.args[0]] == ["system", "user", "assistant", "user"]


def test_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    device, transcribe = Mock(), Mock(return_value=None)
    stream = device.open.return_value
    monkeypatch.setattr(
        capture,
        "_assistant_options",
        lambda: {
            "silence_sec": 0.2,
            "speech_rms_threshold": 1,
            "auto_calibrate": False,
            "device_index": None,
            "min_speech_sec": 0.01,
            "stop_words": [],
            "save_training": False,
            "settings": {},
        },
    )
    monkeypatch.setattr(capture, "resolve_input_device_index", lambda _v: 0)
    monkeypatch.setattr(capture, "open_input_stream", lambda _d: (device, stream))
    monkeypatch.setattr(capture, "get_whisper_settings", lambda: {"language": None})
    monkeypatch.setattr(capture, "transcribe_conversational_audio", transcribe)
    monkeypatch.setattr(capture, "_effective_rms_threshold", lambda *_args: 1)
    quiet = bytes(2 * capture.CHUNK)
    loud = b"\x00\x10" * capture.CHUNK
    stream.read.side_effect = [quiet] * 300 + [loud, quiet, quiet]
    assert capture.capture_conversational_utterance() == ""
    transcribe.assert_called_once_with(quiet * 4 + loud + quiet * 2, None, {"language": None})
    stream.read.side_effect = [loud]
    assert capture.capture_conversational_utterance(Mock(side_effect=[False, True])) == ""
    assert transcribe.call_count == 1
    assert stream.close.call_count == device.terminate.call_count == 2
