import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from jarvis.config.loader import load_commands, load_settings
from jarvis.host import clipboard, files, notes, shell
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
    found_files: list[Path] = field(default_factory=list)


LOCAL_TOOLS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "search_files": (
        "Знайти файли за частиною назви. Без назви папки передавай лише query.",
        ("query",), ("root", "max_results"),
    ),
    "open_file": ("Відкрити документ або показати файл у Провіднику.", ("path",), ()),
    "open_folder": ("Відкрити папку в Провіднику.", ("path",), ()),
    "read_file": (
        "Прочитати текст до 64 000 байтів. explain=true лише на прохання пояснити вміст.",
        ("path",), ("explain",),
    ),
    "list_dir": ("Показати один рівень папки. Корінь проєкту — крапка.", (), ("path", "max_entries")),
    "save_note": ("Зберегти нову локальну нотатку дослівно.", ("title", "body"), ()),
    "list_notes": ("Показати назви та ID останніх нотаток.", (), ("limit",)),
    "read_note": ("Прочитати нотатку за назвою або ID.", ("title_or_id",), ()),
    "get_clipboard": ("Показати текст буфера обміну.", (), ()),
    "set_clipboard": ("Скопіювати вказаний текст до буфера обміну.", ("text",), ()),
}
READ_LOCAL_TOOLS = frozenset(LOCAL_TOOLS) - {"save_note", "set_clipboard"}
WRITE_MODES = {"write_text_file": "replace", "append_text_file": "append", "replace_in_file": "replace_once"}
CODING_TOOLS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "write_text_file": ("Записати текст у файл за відносним або повним шляхом. Застосунок запитає дозвіл.", ("path", "content"), ()),
    "append_text_file": ("Додати дослівний текст у кінець файлу.", ("path", "content"), ()),
    "replace_in_file": (
        "Замінити old_text на new_text у файлі, якщо збіг єдиний.",
        ("path", "old_text", "new_text"), (),
    ),
    "run_workspace_command": (
        "Запустити дозволену команду, наприклад git status. argv — масив слів, workdir — папка.",
        ("argv",), ("workdir",),
    ),
    "run_project_tests": ("Запустити pytest для всього проєкту Jarvis.", (), ()),
}
HOST_TOOLS = {**LOCAL_TOOLS, **CODING_TOOLS}


def _local_definition(name: str) -> dict[str, object]:
    description, required, optional = HOST_TOOLS[name]
    properties: dict[str, dict[str, object]] = {
        key: {"type": "integer", "minimum": 1, "maximum": 50}
        if key in {"limit", "max_results"} else {"type": "string"}
        for key in (*required, *optional)
    }
    if name == "list_dir":
        properties["max_entries"] = {"type": "integer", "minimum": 1, "maximum": 100}
    if name == "read_file":
        properties["explain"] = {"type": "boolean"}
    if name == "run_workspace_command":
        properties["argv"] = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 32}
    if name == "search_files":
        properties["root"] = {
            "type": "string",
            "description": "Optional workspace name, e.g. Desktop or Documents. Omit by default. Never guess a drive.",
        }
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object", "properties": properties,
                "required": list(required), "additionalProperties": False,
            },
        },
    }


def _arguments(name: str, args: dict[str, object]) -> dict[str, str]:
    _, required, optional = HOST_TOOLS[name]
    if set(args).difference(required, optional):
        raise ValueError("Невідомий параметр інструмента.")
    values: dict[str, str] = {}
    for key in required:
        if key == "argv":
            continue
        value = args.get(key)
        if not isinstance(value, str) or (not value.strip() and key not in {"content", "new_text", "old_text"}):
            raise ValueError(f"Укажіть текстове значення {key}.")
        values[key] = value
    return values


CONFIRM_ACTIONS = {"shutdown_pc": "Shutdown", **dict.fromkeys(WRITE_MODES, "Write file")}
CONFIRM_TIMEOUT_SEC = 120


def _coding_result(name: str, args: dict[str, object], host: HostContext) -> ToolOutcome:
    values = _arguments(name, args)
    if name in WRITE_MODES:
        if host.confirm is None:
            return ToolOutcome("Запис потребує підтвердження у вікні Jarvis. Текстовий режим лише для читання файлів.", False)
        if shell.coding_settings().get("write_requires_confirm", True) is not True:
            return ToolOutcome("Запис без підтвердження не підтримується. Увімкніть write_requires_confirm.", False)
        target = files.edit_target(values["path"])
        path = str(target)
        before = target.stat() if target.exists() else None
        mode = WRITE_MODES[name]
        preview = values.get("content", values.get("new_text", ""))
        if len(preview.encode("utf-8")) > files.MAX_BYTES:
            return ToolOutcome("Запис перевищує 64 000 байтів.", False)
        label = {"replace": "Перезаписати", "append": "Дописати", "replace_once": "Замінити фрагмент"}[mode]
        if before is None:
            if name == "replace_in_file":
                return ToolOutcome("Файл для заміни не знайдено.", False)
            label = "Створити"
        sample = preview[:180] + ("…" if len(preview) > 180 else "")
        message = f"{label} ({mode})?\n{path}\nНовий текст: {sample!r}"
        if host.confirm(CONFIRM_ACTIONS[name], message) is not True:
            return ToolOutcome("Запис скасовано.", False)
        current = files.edit_target(path)
        after = current.stat() if current.exists() else None
        if current != target or before != after or (before and after and before.st_mtime_ns != after.st_mtime_ns):
            return ToolOutcome("Файл змінився під час підтвердження. Запис скасовано.", False)
        if name == "replace_in_file":
            files.replace_in_file(path, values["old_text"], values["new_text"])
        else:
            files.write_text_file(path, values["content"], mode="append" if mode == "append" else "replace")
        return ToolOutcome(f"Файл записано ({mode}): {path}", True)

    if name == "run_project_tests":
        result = shell.run_project_tests()
    else:
        argv = args.get("argv")
        workdir = args.get("workdir", ".")
        if not isinstance(argv, list) or not isinstance(workdir, str):
            return ToolOutcome("Очікую масив argv та шлях до робочої папки.", False)
        result = shell.run_workspace_command(workdir, argv)
    return ToolOutcome(f"Код виходу: {result.code}\n{result.output}".strip(), result.code == 0)


def _local_result(name: str, args: dict[str, object], host: HostContext) -> str:
    values = _arguments(name, args)
    if name == "list_dir":
        path = args.get("path", ".")
        limit = args.get("max_entries", 50)
        if not isinstance(path, str) or type(limit) is not int:
            raise ValueError("Перевірте шлях та ліміт записів.")
        return "\n".join(files.list_directory(path, limit)) or "Папка порожня."

    if name == "search_files":
        host.found_files.clear()
        root = args.get("root")
        if root is not None and not isinstance(root, str):
            raise ValueError("Невірна назва папки.")
        limit = args.get("max_results", 10)
        if type(limit) is not int:
            raise ValueError("Потрібен цілий ліміт пошуку.")
        host.found_files = files.search_files(values["query"], limit, root)
        return "\n".join(map(str, host.found_files)) or "Файлів не знайдено в межах пошуку."
    if name in {"read_file", "open_file"}:
        requested = Path(values["path"])
        if not requested.anchor and requested.parts and ".." not in requested.parts:
            found = [
                p for p in host.found_files if Path(*p.parts[-len(requested.parts):]) == requested
            ]
            if len(found) == 1:
                values["path"] = str(found[0])
    if name in {"open_file", "open_folder"}:
        target = files.open_path(values["path"], folder=name == "open_folder")
        return f"Відкрито у Windows: {target}"
    if name == "read_file":
        return files.read_text_file(values["path"]) or "Файл порожній."
    if name == "save_note":
        note = notes.save_note(values["title"], values["body"])
        return "Збережено нотатку «{}» ({})".format(note["title"], note["id"])
    if name == "list_notes":
        limit = args.get("limit", 10)
        if type(limit) is not int:
            raise ValueError("Потрібен цілий ліміт нотаток.")
        return "\n".join(
            "{} ({})".format(item["title"], item["id"]) for item in notes.list_notes(limit)
        ) or "Нотаток поки немає."
    if name == "read_note":
        return notes.read_note(values["title_or_id"])["body"]
    if name == "get_clipboard":
        return clipboard.get_clipboard_text() or "Буфер порожній."
    if name == "set_clipboard":
        clipboard.set_clipboard_text(values["text"])
        return "Текст скопійовано."
    raise ValueError("Невідомий інструмент.")


def _settings_context() -> dict[str, object]:
    return {"settings": load_settings()}


def execute_tool(name: str, arguments: dict[str, object], host: HostContext) -> ToolOutcome:
    if name in HOST_TOOLS:
        try:
            if name in CODING_TOOLS:
                return _coding_result(name, arguments, host)
            return ToolOutcome(_local_result(name, arguments, host), True)
        except UnicodeError:
            return ToolOutcome("Не вдалося прочитати кодування тексту.", False)
        except (OSError, json.JSONDecodeError):
            return ToolOutcome("Не вдалося виконати дію. Перевірте доступ і налаштування.", False)
        except ValueError as error:
            return ToolOutcome(str(error), False)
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
            CONFIRM_ACTIONS[name], f"Вимкнути комп'ютер через {delay} сек?"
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
        *(_local_definition(name) for name in HOST_TOOLS),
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
