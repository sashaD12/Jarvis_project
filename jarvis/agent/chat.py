import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypedDict

import requests

from jarvis.bootstrap import install_legacy_host
from jarvis.host.executor import (
    HostContext,
    ToolOutcome,
    execute_tool,
    parse_tool_arguments,
    tool_definitions,
)

install_legacy_host()

from config_loader import load_settings

SYSTEM_PROMPT = (
    "Ти Jarvis — голосовий помічник Windows. Відповідай коротко українською, розмовно. "
    "Якщо користувач просить дію на ПК — викликай відповідний інструмент. "
    "Якщо це звичайна розмова — відповідай без інструментів. "
    "Після виконання інструмента поясни результат однією-двома фразами."
)


@dataclass
class TurnResult:
    reply: str
    tool_messages: list[str] = field(default_factory=list)


class LLMConfig(TypedDict):
    base_url: str
    model: str
    timeout: float
    temperature: float
    history_turns: int


def _llm_config() -> LLMConfig:
    settings = load_settings()
    llm = settings.get("llm")
    if not isinstance(llm, dict):
        llm = {}
    base_url = str(
        os.environ.get("LLM_BASE_URL") or llm.get("base_url") or "http://127.0.0.1:11434"
    ).rstrip("/")
    model = str(os.environ.get("LLM_MODEL") or llm.get("model") or "qwen2.5:7b")
    timeout = float(llm.get("timeout_sec", 90))
    temperature = float(llm.get("temperature", 0.3))
    assistant = settings.get("assistant")
    history_turns = int(assistant.get("history_turns", 8)) if isinstance(assistant, dict) else 8
    return {
        "base_url": base_url,
        "model": model,
        "timeout": timeout,
        "temperature": temperature,
        "history_turns": history_turns,
    }


def _cloud_config() -> dict[str, str] | None:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        return None
    base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    return {"api_key": key, "base_url": base, "model": model}


def _ollama_chat(
    messages: list[dict[str, object]],
    tools: list[dict[str, object]],
    cfg: LLMConfig,
) -> dict[str, object]:
    url = f"{cfg['base_url']}/api/chat"
    payload: dict[str, object] = {
        "model": cfg["model"],
        "messages": messages,
        "stream": False,
        "options": {"temperature": cfg["temperature"]},
    }
    if tools:
        payload["tools"] = tools
    resp = requests.post(url, json=payload, timeout=cfg["timeout"])
    resp.raise_for_status()
    data = resp.json()
    message = data.get("message")
    if not isinstance(message, dict):
        raise RuntimeError("Ollama: порожня відповідь")
    return message


def _openai_chat(
    messages: list[dict[str, object]],
    tools: list[dict[str, object]],
    cloud: dict[str, str],
    temperature: float,
    timeout: float,
) -> dict[str, object]:
    url = f"{cloud['base_url']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cloud['api_key']}",
        "Content-Type": "application/json",
    }
    payload: dict[str, object] = {
        "model": cloud["model"],
        "messages": messages,
        "temperature": temperature,
    }
    if tools:
        payload["tools"] = tools
    resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("Cloud LLM: немає choices")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise RuntimeError("Cloud LLM: порожнє message")
    return message


def _run_tools(
    raw_calls: object, host: HostContext, cloud: bool, cancelled: Callable[[], bool]
) -> tuple[list[dict[str, object]], list[str]]:
    if not isinstance(raw_calls, list):
        raise ValueError
    tool_msgs: list[dict[str, object]] = []
    summaries: list[str] = []
    for call in raw_calls:
        if cancelled():
            break
        fn = call.get("function") if isinstance(call, dict) else None
        if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
            summaries.append("Некоректний виклик інструмента.")
            continue
        name = fn["name"]
        msg: dict[str, object] = {"role": "tool"}
        if cloud:
            if not call.get("id"):
                summaries.append("Відсутній ідентифікатор інструмента.")
                continue
            msg["tool_call_id"] = call["id"]
        else:
            msg["tool_name"] = name
        try:
            args = parse_tool_arguments(fn.get("arguments"))
            outcome = execute_tool(name, args, host)
        except Exception as error:
            outcome = ToolOutcome(f"Помилка {name}: {error}", False)
        summaries.append(outcome.message)
        msg["content"] = outcome.message
        tool_msgs.append(msg)
    return tool_msgs, summaries


class ConversationAgent:
    def __init__(self, host: HostContext) -> None:
        self._host = host
        self._history: list[dict[str, object]] = []
        self._tools = tool_definitions()

    def reset(self) -> None:
        self._history.clear()

    def handle_user_text(self, text: str, cancelled: Callable[[], bool] = lambda: False) -> TurnResult:
        cfg = _llm_config()
        user_line = text.strip()
        if not user_line:
            return TurnResult("Не почув фразу. Спробуй ще раз.")

        user: dict[str, object] = {"role": "user", "content": user_line}
        limit = max(0, cfg["history_turns"]) * 2
        self._history = self._history[-limit:] if limit else []
        messages: list[dict[str, object]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *self._history,
            user,
        ]

        cloud = None
        try:
            assistant = _ollama_chat(messages, self._tools, cfg)
        except Exception as ollama_error:
            if cancelled():
                return TurnResult("")
            cloud = _cloud_config()
            if cloud is None:
                return TurnResult(
                    f"Локальна модель недоступна ({ollama_error}). Запусти Ollama або додай OPENAI_API_KEY."
                )
            try:
                assistant = _openai_chat(
                    messages,
                    self._tools,
                    cloud,
                    cfg["temperature"],
                    cfg["timeout"],
                )
            except Exception as cloud_error:
                return TurnResult(
                    f"Не вдалося звернутися до LLM: {ollama_error}; хмара: {cloud_error}"
                )

        tool_calls = assistant.get("tool_calls")
        tool_summaries: list[str] = []
        if tool_calls:
            try:
                results, tool_summaries = _run_tools(tool_calls, self._host, cloud is not None, cancelled)
                if cancelled():
                    return TurnResult("")
                if len(results) != len(tool_summaries):
                    raise ValueError
                followup = [*messages, assistant, *results]
                if cloud is None:
                    assistant = _ollama_chat(followup, [], cfg)
                else:
                    assistant = _openai_chat(
                        followup, [], cloud, cfg["temperature"], cfg["timeout"]
                    )
            except Exception:
                assistant = {"content": "; ".join(tool_summaries) or "Некоректний виклик інструмента."}

        reply = str(assistant.get("content") or "").strip()
        if not reply and tool_summaries:
            reply = "; ".join(tool_summaries)
        if not reply:
            reply = "Гаразд."

        if cancelled():
            return TurnResult("")
        self._history.append(user)
        self._history.append({"role": "assistant", "content": reply})
        return TurnResult(reply, tool_summaries)