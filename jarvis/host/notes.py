import json
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import TypedDict
from uuid import UUID, uuid4

from jarvis.paths import PROJECT_ROOT

NOTES_DIR = PROJECT_ROOT / "data" / "notes"


class Note(TypedDict):
    id: str
    title: str
    body: str


def _storage() -> Path:
    for folder in (NOTES_DIR.parent, NOTES_DIR):
        if folder.is_symlink() or folder.is_junction():
            raise ValueError("Сховище нотаток не може бути посиланням.")
    return NOTES_DIR


def save_note(title: str, body: str) -> Note:
    title = " ".join(title.split())
    if not title or len(title) > 160 or not body.strip() or len(body) > 32_000:
        raise ValueError("Потрібні назва до 160 та текст до 32 000 символів.")
    folder = _storage()
    folder.mkdir(parents=True, exist_ok=True)
    note = Note(id=uuid4().hex, title=title, body=body)
    path = folder / (note["id"] + ".json")
    with path.open("x", encoding="utf-8") as handle:
        json.dump(note, handle, ensure_ascii=False)
    return note


def _notes() -> Iterator[Note]:
    paths = sorted(_storage().glob("*.json"), key=lambda p: p.lstat().st_mtime_ns, reverse=True)
    for path in paths:
        try:
            if UUID(path.stem).hex != path.stem or path.is_symlink() or not path.is_file():
                continue
            info = path.stat()
            if info.st_nlink != 1 or info.st_size > 200_000:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("id") != path.stem:
                continue
            if isinstance(data.get("title"), str) and isinstance(data.get("body"), str):
                yield Note(id=path.stem, title=data["title"], body=data["body"])
        except (ValueError, OSError):
            continue


def list_notes(limit: int = 10) -> list[Note]:
    if type(limit) is not int or limit < 1:
        raise ValueError("Ліміт нотаток має бути додатним.")
    return list(islice(_notes(), min(limit, 50)))


def read_note(title_or_id: str) -> Note:
    key = " ".join(title_or_id.split()).casefold()
    matches: list[Note] = []
    for note in _notes():
        if note["id"] == key:
            return note
        if note["title"].casefold() == key:
            matches.append(note)
    if len(matches) > 1:
        raise ValueError("Знайдено кілька нотаток. Уточніть ID зі списку.")
    if not matches:
        raise ValueError("Нотатку не знайдено.")
    return matches[0]
