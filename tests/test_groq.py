import json
from unittest.mock import Mock, patch

import pytest
import requests

from jarvis import desktop, net
from jarvis.agent import chat
from jarvis.host import executor
from jarvis.remote.ollama import model_service


@pytest.fixture(autouse=True)
def use_groq(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated")


def test_groq_startup_skips_ollama() -> None:
    response = Mock()
    response.json.return_value = {"data": [{"id": chat.GROQ_DEFAULT_MODEL}]}
    with (
        patch.object(net, "get", return_value=response) as get,
        patch("jarvis.remote.ollama.local_model") as local,
        model_service(),
    ):
        local.assert_not_called()
        assert get.call_args.args[0] == "https://api.groq.com/openai/v1/models"
        assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer test-only"
        assert not get.call_args.kwargs["allow_redirects"]


def test_groq_panel_omits_secrets() -> None:
    with patch.object(desktop, "emit") as emit:
        desktop.Desktop()
    assert emit.call_args.kwargs["model"] == chat.GROQ_DEFAULT_MODEL
    assert emit.call_args.kwargs["provider"] == "groq"
    assert not emit.call_args.kwargs["cloudFallback"]
    assert "test-only" not in str(emit.call_args_list)


def test_groq_tools_and_history() -> None:
    agent = chat.ConversationAgent(executor.HostContext(), headset=True)
    response = Mock()
    response.json.side_effect = [
        {"choices": [{"message": {"role": "assistant", "tool_calls": [{
            "id": "t1", "type": "function", "function": {"name": "get_time", "arguments": "{}"},
        }]}}]},
        {"choices": [{"message": {"role": "assistant", "content": "Восемь"}}]},
        {"choices": [{"message": {"role": "assistant", "content": "Да"}}]},
    ]
    with (
        patch.object(net, "post", return_value=response) as post,
        patch.object(chat, "_ollama_chat") as local,
    ):
        assert agent.handle_user_text("Время?").reply == "Восемь"
        first, second = post.call_args_list
        assert first.args[0] == "https://api.groq.com/openai/v1/chat/completions"
        assert first.kwargs["headers"]["Authorization"] == "Bearer test-only"
        assert first.kwargs["allow_redirects"] is False
        payload = first.kwargs["json"]
        assert payload["include_reasoning"] is False
        assert {t["function"]["name"] for t in payload["tools"]} == chat.HEADSET_TOOLS
        assert second.kwargs["json"]["messages"][-1]["tool_call_id"] == "t1"
        assert agent.handle_user_text("Точно?").reply == "Да"
        assert post.call_args.kwargs["json"]["messages"][-2]["content"] == "Восемь"
        local.assert_not_called()


@pytest.mark.parametrize("status,expected", [(401, "GROQ_API_KEY"), (429, "ліміт"), (500, "недоступний")])
def test_groq_errors_stay_private(status: int, expected: str) -> None:
    response = requests.Response()
    response.status_code = status
    error = requests.HTTPError("test-only", response=response)
    with patch.object(net, "post", side_effect=error) as post:
        result = chat.ConversationAgent(executor.HostContext()).handle_user_text("test")
        assert result.error and result.local_only
        assert expected in result.reply and "test-only" not in result.reply
        post.assert_called_once()


def reply(status: int = 200, **message: object) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    body = {"choices": [{"message": message}]} if status == 200 else {"error": message}
    response._content = json.dumps(body).encode()
    return response


def tool(name: str, call_id: str) -> dict[str, object]:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": "{}"}}


def test_groq_retries_an_invalid_tool_call_once() -> None:
    bad = reply(400, code="tool_use_failed", failed_generation="private")
    with patch.object(net, "post", side_effect=[bad, reply(content="OK")]):
        assert chat.ConversationAgent(executor.HostContext()).handle_user_text("test").reply == "OK"
    with patch.object(net, "post", side_effect=[bad, bad]) as post:
        result = chat.ConversationAgent(executor.HostContext()).handle_user_text("test")
        assert result.error and "некоректну дію" in result.reply and "private" not in result.reply
        assert post.call_count == 2
    with patch.object(net, "post", side_effect=[reply(400, code="other")]) as post:
        assert "GROQ_MODEL" in chat.ConversationAgent(executor.HostContext()).handle_user_text("test").reply
        post.assert_called_once()


@pytest.mark.parametrize("headset", [True, False])
def test_second_tool_round_is_headset_only(headset: bool) -> None:
    replies = [
        reply(tool_calls=[tool("get_time", "t1")]),
        reply(tool_calls=[tool("get_weather", "t2")], content=""),
        reply(content="Восемь, ясно"),
    ]
    outcomes = [executor.ToolOutcome("20:00", True), executor.ToolOutcome("ясно", True)]
    with (
        patch.object(net, "post", side_effect=replies) as post,
        patch.object(chat, "execute_tool", side_effect=outcomes) as execute,
    ):
        result = chat.ConversationAgent(executor.HostContext(), headset=headset).handle_user_text("Время и погода?")
    bodies = [call.kwargs["json"] for call in post.call_args_list]
    if headset:
        assert result.reply == "Восемь, ясно" and execute.call_count == 2
        assert ["tools" in body for body in bodies] == [True, True, False]
        assert [m.get("tool_call_id") for m in bodies[-1]["messages"]][-3:] == ["t1", None, "t2"]
    else:
        assert ["tools" in body for body in bodies] == [True, False]
        execute.assert_called_once()


def test_failed_second_round_keeps_first_result() -> None:
    with (
        patch.object(net, "post", side_effect=[
            reply(tool_calls=[tool("get_time", "t1")]), reply(tool_calls=[tool("get_weather", "t2")]), reply(500),
        ]),
        patch.object(chat, "execute_tool", side_effect=[
            executor.ToolOutcome("20:00", True), executor.ToolOutcome("ясно", True),
        ]),
    ):
        result = chat.ConversationAgent(executor.HostContext(), headset=True).handle_user_text("Время и погода?")
    assert result.reply == "20:00; ясно"


def test_missing_groq_key_never_uses_unrelated_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY")
    with patch.object(net, "post") as post:
        result = chat.ConversationAgent(executor.HostContext()).handle_user_text("test")
        assert result.error and "GROQ_API_KEY" in result.reply
        post.assert_not_called()
