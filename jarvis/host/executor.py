import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from jarvis.config.loader import load_commands, load_settings
from jarvis.host.actions import run_action
from jarvis.host.programs import launch_program

ConfirmFn = Callable[[str, str], bool]


@dataclass
class ToolOutcome:
    message: str
    ok: bool


@dataclass
class HostContext:
    confirm: ConfirmFn | None = None


def _settings_context() -> dict[str, object]:
    return {"settings": load_settings()}


def execute_tool(name: str, arguments: dict[str, object], host: HostContext) -> ToolOutcome:
    ctx: dict[str, object] = _settings_context()

    if name == "get_time":
        result = run_action("show_time", {}, ctx)
        return ToolOutcome(result.message, result.ok)

    if name == "get_weather":
        result = run_action("weather", {}, ctx)
        return ToolOutcome(result.message, result.ok)

    if name == "open_url":
        url = str(arguments.get("url") or "").strip()
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError
            if parsed.port == 0 or "\\" in url or any(char.isspace() for char in url):
                raise ValueError
        except ValueError:
            return ToolOutcome("Некоректна вебадреса.", False)
        result = run_action("open_url", {"url": url}, ctx)
        return ToolOutcome(result.message, result.ok)

    if name == "youtube_search":
        query = str(arguments.get("query") or "").strip()
        song_ctx = dict(ctx)
        if query:
            song_ctx["song"] = query
        result = run_action("youtube_search", {}, song_ctx)
        return ToolOutcome(result.message, result.ok)

    if name == "open_program":
        program = str(arguments.get("name") or "").strip()
        if not program:
            return ToolOutcome("Не вказано назву програми", False)
        commands = load_commands()
        programs_raw = commands.get("programs", {})
        programs: dict[str, str] = {}
        if isinstance(programs_raw, dict):
            for key, value in programs_raw.items():
                programs[str(key).lower()] = str(value)
        ok, message = launch_program(program, programs)
        return ToolOutcome(message, ok)

    if name == "shutdown_pc":
        delay = arguments.get("delay_sec", 60)
        if type(delay) is not int or not 1 <= delay <= 315360000:
            return ToolOutcome("Некоректна затримка вимкнення.", False)
        if host.confirm is None or host.confirm(
            "Shutdown", f"Вимкнути комп'ютер через {delay} сек?"
        ) is not True:
            return ToolOutcome("Вимкнення скасовано", False)
        try:
            subprocess.run(["shutdown.exe", "/s", "/t", str(delay)], check=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as error:
            return ToolOutcome(f"Помилка вимкнення: {error}", False)
        return ToolOutcome(f"Вимкнення через {delay} сек (скасувати: shutdown /a)", True)

    return ToolOutcome(f"Невідомий інструмент: {name}", ok=False)


def tool_definitions() -> list[dict[str, object]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "get_time",
                "description": "Поточний локальний час на комп'ютері.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_weather",
                "description": "Поточна погода для міста з налаштувань (Open-Meteo).",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "open_url",
                "description": "Відкрити URL у браузері.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Повний https URL"},
                    },
                    "required": ["url"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "youtube_search",
                "description": "Пошук відео/музики на YouTube. Без query — відкриває головну YouTube.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Пошуковий запит"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "open_program",
                "description": "Запустити програму або гру на Windows за назвою.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Назва як у мовленні"},
                    },
                    "required": ["name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "shutdown_pc",
                "description": "Запланувати вимкнення ПК. Потрібне підтвердження користувача.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "delay_sec": {
                            "type": "integer",
                            "description": "Затримка в секундах",
                        },
                    },
                },
            },
        },
    ]


def parse_tool_arguments(raw: object) -> dict[str, object]:
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raise ValueError("Очікую об'єкт аргументів")
    return raw