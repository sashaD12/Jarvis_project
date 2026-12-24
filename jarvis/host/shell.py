import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from jarvis.config.loader import load_settings
from jarvis.host.files import resolve_path
from jarvis.paths import PROJECT_ROOT

GIT_OPTIONS = {
    "status": {"-s", "-b", "--short", "--branch", "--porcelain", "--porcelain=v1", "--porcelain=v2"},
    "diff": {"--stat", "--shortstat", "--name-only", "--name-status", "--check", "--cached", "--staged", "HEAD"},
    "log": {"--oneline", "--stat", "--graph", "--decorate", "--all", "HEAD"},
    "branch": {"--list", "-a", "--all", "-r", "--remotes", "--show-current", "-v", "-vv"},
    "rev-parse": {"HEAD", "--short", "--abbrev-ref", "--show-toplevel", "--is-inside-work-tree"},
    "show": {"HEAD", "--stat", "--oneline", "--name-only", "--summary"},
}
BLOCKED = "Команда або її аргументи не дозволені."


@dataclass(frozen=True)
class CommandResult:
    code: int
    output: str


def coding_settings() -> dict[str, object]:
    assistant = load_settings().get("assistant", {})
    config = assistant.get("coding", {}) if isinstance(assistant, dict) else None
    if not isinstance(config, dict):
        raise ValueError("Перевірте assistant.coding.")
    return config


def _validate_paths(folder: Path, args: list[str], flags: set[str]) -> None:
    for value in args:
        if value in flags:
            continue
        path = Path(value)
        if value.startswith(("-", "@")) or path.anchor or ".." in path.parts:
            raise ValueError(BLOCKED)
        target = resolve_path(str(folder / path))
        if not target.is_relative_to(folder) or not (target.is_dir() or target.suffix == ".py"):
            raise ValueError(BLOCKED)


def _command(folder: Path, argv: list[str]) -> list[str]:
    if not isinstance(argv, list) or not 1 <= len(argv) <= 32 or any(
        not isinstance(arg, str) or not arg.strip() or len(arg) > 512
        or re.search(r"[&;|<>$%\x60\x00-\x1f]", arg) for arg in argv
    ):
        raise ValueError(BLOCKED)
    program, args = argv[0].casefold(), argv[1:]
    if program == "git" and args:
        sub = args[0].casefold()
        if sub not in GIT_OPTIONS:
            raise ValueError(BLOCKED)
        if sub == "log" and args[1:2] == ["-n"] and len(args) >= 3:
            if not re.fullmatch(r"[1-9]\d?", args[2]):
                raise ValueError(BLOCKED)
            args = [sub, "-n" + args[2], *args[3:]]
        for arg in args[1:]:
            if arg not in GIT_OPTIONS[sub] and not (
                sub == "log" and re.fullmatch(r"-n[1-9]\d?|--max-count=[1-9]\d?", arg)
            ):
                raise ValueError(BLOCKED)
        return ["git", sub, *args[1:]]

    if program == "pytest":
        program, args = "py", ["-3.13", "-m", "pytest", *args]
    if program in {"py", "python"}:
        prefix = ["py", "-3.13"] if program == "py" else [sys.executable]
        if program == "py" and args[:1] == ["-3.13"]:
            args = args[1:]
        if args[:2] == ["-m", "pytest"]:
            _validate_paths(folder, args[2:], {"-q", "-v", "-vv", "-x", "--disable-warnings", "--tb=short"})
        elif args[:2] == ["-m", "compileall"]:
            _validate_paths(folder, args[2:], {"-q", "-f", "-l"})
            if all(arg.startswith("-") for arg in args[2:]):
                args = [*args, "."]
        elif args != ["-m", "pip", "list"]:
            raise ValueError(BLOCKED)
        return [*prefix, *args]

    if program == "cargo" and args == ["--version"]:
        return ["cargo", "--version"]
    if program == "cargo" and args and args[0] in {"test", "check"}:
        command = ["cargo", args[0]]
        flags = args[1:]
        if len(flags) >= 2 and flags[0] == "--manifest-path":
            manifest = resolve_path(str(folder / flags[1]))
            if manifest.name != "Cargo.toml" or not manifest.is_relative_to(folder) or not manifest.is_file():
                raise ValueError(BLOCKED)
            command.extend(["--manifest-path", str(manifest)])
            flags = flags[2:]
        if all(arg in {"-q", "--quiet", "--locked", "--offline"} for arg in flags):
            return [*command, *flags]
    if program in {"npm", "npx", "node"}:
        if args in (["--version"], ["-v"]) or (program == "npm" and args == ["test"]):
            if os.name == "nt" and program != "node":
                node = shutil.which("node.exe")
                if not node:
                    raise ValueError("Node.js не знайдено.")
                cli = Path(node).parent / "node_modules" / "npm" / "bin" / f"{program}-cli.js"
                if not cli.is_file():
                    raise ValueError("Не знайдено npm CLI.")
                return [node, str(cli), *args]
            return [program, *args]
        if program == "node" and len(args) == 2 and args[0] == "--check":
            script = resolve_path(str(folder / args[1]))
            if script.is_relative_to(folder) and script.suffix in {".js", ".mjs", ".cjs"} and script.is_file():
                return ["node", "--check", str(script)]
    raise ValueError(BLOCKED)


def run_workspace_command(
    workdir: str,
    argv: list[str],
    timeout_sec: int | None = None,
    max_output_bytes: int | None = None,
) -> CommandResult:
    config = coding_settings()
    if config.get("shell_enabled", True) is not True:
        raise ValueError("Запуск команд вимкнено в assistant.coding.shell_enabled.")
    timeout = config.get("command_timeout_sec", 120) if timeout_sec is None else timeout_sec
    limit = config.get("max_output_bytes", 16000) if max_output_bytes is None else max_output_bytes
    if type(timeout) is not int or not 1 <= timeout <= 600 or type(limit) is not int or not 1 <= limit <= 64000:
        raise ValueError("Невірні обмеження часу або розміру виводу.")
    folder = resolve_path(workdir)
    if not folder.is_dir():
        raise ValueError("Робочий шлях має бути папкою.")
    command = _command(folder, argv)
    env = os.environ.copy()
    env.pop("OPENAI_API_KEY", None)
    env.pop("GROQ_API_KEY", None)
    env.pop("LLM_PROVIDER", None)
    env.update(PYTHONUTF8="1", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    if command[0] == "cargo" and not shutil.which("cargo"):
        cargo = PROJECT_ROOT / ".build" / "cargo"
        if (cargo / "bin" / "cargo.exe").is_file():
            command[0] = str(cargo / "bin" / "cargo.exe")
            env.update(CARGO_HOME=str(cargo), RUSTUP_HOME=str(cargo.parent / "rustup"))
    try:
        result = subprocess.run(
            command, cwd=folder, capture_output=True, text=True, timeout=timeout, shell=False,
            stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", env=env,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"Перевищено час очікування команди ({timeout} с).") from error
    except FileNotFoundError as error:
        raise ValueError("Не знайдено програму для запуску команди.") from error
    output = "\n".join(s for s in (result.stdout, result.stderr) if s).strip()
    data = output.encode("utf-8")
    if len(data) > limit:
        marker = "\n…\n".encode("utf-8")
        if limit < len(marker) + 8:
            output = data[:limit].decode("utf-8", errors="ignore")
        else:
            half = (limit - len(marker)) // 2
            output = (data[:half] + marker + data[-half:]).decode("utf-8", errors="ignore")
    return CommandResult(result.returncode, output)


def run_project_tests() -> CommandResult:
    return run_workspace_command(str(PROJECT_ROOT), ["py", "-3.13", "-m", "pytest", "tests", "-q"])
