import codecs
import os
import stat
import subprocess
from collections import deque
from pathlib import Path
from typing import Literal

from jarvis.config.loader import load_settings
from jarvis.paths import PROJECT_ROOT

TEXT_TYPES = {".txt", ".md", ".json", ".py", ".log", ".yaml", ".yml", ".toml", ".ini"}
MAX_BYTES = 64_000
DEFAULT_ROOTS = [".", "%USERPROFILE%/Desktop", "%USERPROFILE%/Documents"]
SKIP = {
    "windows", "program files", "program files (x86)", "programdata", "appdata",
    "system volume information", "$recycle.bin", "node_modules", "__pycache__",
    "target", "venv", "training_data",
}


def workspace_roots() -> list[Path]:
    assistant = load_settings().get("assistant", {})
    if not isinstance(assistant, dict):
        raise ValueError("Перевірте налаштування асистента.")
    entries = assistant.get("workspace_roots", DEFAULT_ROOTS)
    if not isinstance(entries, list):
        raise ValueError("Перевірте assistant.workspace_roots.")
    roots: list[Path] = []
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip():
            continue
        expanded = os.path.expandvars(entry.strip())
        if expanded == "PROJECT_ROOT":
            expanded = str(PROJECT_ROOT)
        if "%USERPROFILE%" in expanded:
            continue
        path = Path(expanded).expanduser()
        if path.drive.startswith("\\\\") or (path.anchor and not path.is_absolute()):
            continue
        try:
            configured = PROJECT_ROOT / path
            if any(p.is_symlink() or p.is_junction() for p in (configured, *configured.parents)):
                continue
            root = configured.resolve(strict=True)
            if root.is_relative_to(Path(os.environ.get("SystemRoot", "C:/Windows"))):
                continue
            if root.is_dir() and root not in roots and root.name.casefold() not in SKIP:
                roots.append(root)
        except OSError:
            continue
    if not roots:
        raise ValueError("Немає доступних робочих папок.")
    return roots


def _permitted(name: str) -> bool:
    return (
        not name.startswith(".") and name.casefold() not in SKIP
        and not name.endswith((" ", ".")) and ":" not in name
        and not (os.name == "nt" and os.path.isreserved(name))
    )


def _ordinary(info: os.stat_result) -> bool:
    flags = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_SYSTEM
    return not getattr(info, "st_file_attributes", 0) & flags and not stat.S_ISLNK(info.st_mode)


def resolve_path(path: str) -> Path:
    requested = Path(path)
    if not path.strip() or ".." in requested.parts or requested.drive.startswith("\\\\"):
        raise ValueError("Недозволений шлях.")
    if requested.anchor and not requested.is_absolute():
        raise ValueError("Потрібен відносний або повний локальний шлях.")
    matches: set[Path] = set()
    roots = workspace_roots()
    if requested == Path("."):
        return PROJECT_ROOT if PROJECT_ROOT in roots else roots[0]
    for root in roots:
        candidate = root / requested
        if not candidate.is_relative_to(root):
            continue
        current = root
        for part in candidate.relative_to(root).parts:
            if not _permitted(part):
                break
            current /= part
            try:
                if not _ordinary(current.lstat()):
                    break
            except OSError:
                break
        else:
            resolved = current.resolve(strict=True)
            if resolved.is_relative_to(root) and all(
                _permitted(part) for part in resolved.relative_to(root).parts
            ):
                if root == PROJECT_ROOT:
                    return resolved
                matches.add(resolved)
    if not matches:
        raise ValueError("Шлях недоступний або за межами дозволених папок.")
    if len(matches) > 1:
        raise ValueError("Є декілька збігів. Укажіть повний шлях.")
    return matches.pop()


def search_files(query: str, max_results: int = 10, root: str | None = None) -> list[Path]:
    needle = query.strip().casefold()
    if not needle or type(max_results) is not int or max_results < 1:
        raise ValueError("Укажіть частину назви та додатний ліміт.")
    roots = workspace_roots()
    if root:
        roots = [
            p for p in roots if root.casefold() in {p.name.casefold(), str(p).casefold()}
            or (p == PROJECT_ROOT and root.casefold() in {".", "project_root"})
        ]
        if len(roots) != 1:
            raise ValueError("Укажіть одну дозволену робочу папку.")
    pending = deque((p, 0) for p in roots)
    results: list[Path] = []
    visited: set[Path] = set()
    budget = 20_000
    while pending:
        folder, depth = pending.popleft()
        if folder in visited:
            continue
        visited.add(folder)
        try:
            with os.scandir(folder) as entries:
                for item in entries:
                    budget -= 1
                    if budget < 0:
                        return results
                    if not _permitted(item.name):
                        continue
                    try:
                        info = item.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not _ordinary(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if depth < 6:
                            pending.append((Path(item.path), depth + 1))
                    elif stat.S_ISREG(info.st_mode) and needle in item.name.casefold():
                        results.append(Path(item.path))
                        if len(results) >= min(max_results, 50):
                            return results
        except OSError:
            continue
    return results


def open_path(path: str, *, folder: bool | None = None) -> Path:
    target = resolve_path(path)
    if target.is_dir() and folder is not False:
        os.startfile(str(target))
    elif target.is_file() and folder is not True:
        if target.suffix.lower() in {".txt", ".md", ".log", ".json"}:
            os.startfile(str(target))
        else:
            subprocess.Popen(["explorer.exe", "/select,", str(target)])
    else:
        raise ValueError("Перевірте, чи це файл або папка.")
    return target


def list_directory(path: str = ".", max_entries: int = 50) -> list[str]:
    if type(max_entries) is not int or max_entries < 1:
        raise ValueError("Ліміт записів має бути додатним.")
    folder = resolve_path(path)
    if not folder.is_dir():
        raise ValueError("Очікую шлях до папки.")
    entries: list[str] = []
    with os.scandir(folder) as items:
        for item in items:
            if not _permitted(item.name):
                continue
            try:
                info = item.stat(follow_symlinks=False)
            except OSError:
                continue
            if not _ordinary(info):
                continue
            if stat.S_ISDIR(info.st_mode):
                entries.append(item.name + "/")
            elif stat.S_ISREG(info.st_mode):
                entries.append(item.name)
            if len(entries) >= min(max_entries, 100):
                break
    return sorted(entries, key=str.casefold)


def _check_text_name(target: Path) -> None:
    name = target.name.casefold()
    if not _permitted(name) or any(token in name for token in (".env", "secret", "credential")):
        raise ValueError("Доступ до конфіденційного файлу заборонено.")
    if target.suffix.lower() not in TEXT_TYPES:
        raise ValueError("Недозволене розширення текстового файлу.")


def read_text_file(path: str, max_bytes: int = MAX_BYTES) -> str:
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_BYTES:
        raise ValueError("Ліміт читання має бути від 1 до 64 000 байтів.")
    target = resolve_path(path)
    _check_text_name(target)
    if not target.is_file():
        raise ValueError("Очікую звичайний текстовий файл.")
    with target.open("rb") as handle:
        info = os.fstat(handle.fileno())
        if info.st_nlink > 1:
            raise ValueError("Читання жорстких посилань заборонено.")
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Файл перевищує ліміт {max_bytes} байтів.")
    if b"\0" in data:
        raise ValueError("Файл містить двійкові дані.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1251")


def edit_target(path: str) -> Path:
    requested = Path(path)
    _check_text_name(requested)
    try:
        target = resolve_path(path)
    except ValueError:
        parent = resolve_path(str(requested.parent))
        target = parent / requested.name
        if not parent.is_dir() or os.path.lexists(target):
            raise
        return target
    _check_text_name(target)
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not _ordinary(info):
        raise ValueError("Запис дозволено лише у звичайний файл без посилань.")
    return target


def write_text_file(path: str, content: str, *, mode: Literal["replace", "append"]) -> None:
    if mode not in {"replace", "append"} or "\0" in content:
        raise ValueError("Неприпустимий режим або вміст файлу.")
    data = content.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("Запис перевищує 64 000 байтів.")
    target = edit_target(path)
    if not target.exists():
        with target.open("xb") as handle:
            handle.write(data)
        return
    with target.open("r+b") as handle:
        info = os.fstat(handle.fileno())
        if info.st_nlink != 1 or not os.path.samestat(info, resolve_path(str(target)).stat()):
            raise ValueError("Ціль запису змінилася.")
        if mode == "append":
            try:
                decoder = codecs.getincrementaldecoder("utf-8")()
                while block := handle.read(MAX_BYTES):
                    if b"\0" in block:
                        raise ValueError("Файл містить двійкові дані.")
                    decoder.decode(block)
                decoder.decode(b"", final=True)
            except UnicodeDecodeError as error:
                raise ValueError("Перед дописуванням збережіть файл у UTF-8.") from error
        handle.write(data)
        if mode == "replace":
            handle.truncate()


def replace_in_file(path: str, old_text: str, new_text: str) -> None:
    target = edit_target(path)
    text = read_text_file(str(target))
    start = text.find(old_text)
    if not old_text or start < 0 or text.find(old_text, start + 1) >= 0:
        raise ValueError("Фрагмент має траплятися у файлі рівно один раз.")
    write_text_file(str(target), text.replace(old_text, new_text, 1), mode="replace")
