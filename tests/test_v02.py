import ctypes as ct
import json
import os
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from jarvis.agent import chat
from jarvis.host import clipboard, files, notes
from jarvis.host.executor import LOCAL_TOOLS, HostContext, execute_tool, tool_definitions


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "Work"
    root.mkdir()
    settings = {"assistant": {"workspace_roots": [str(root)]}}
    monkeypatch.setattr(files, "load_settings", lambda: settings)
    monkeypatch.setattr(notes, "NOTES_DIR", root / "data" / "notes")
    return root


def test_search_and_read(workspace: Path) -> None:
    folder = workspace / "docs"
    folder.mkdir()
    target = folder / "Звіт.TXT"
    target.write_bytes("Вітаю".encode("cp1251"))
    (workspace / ".git").mkdir()
    (workspace / ".git" / "Звіт.txt").touch()
    host = HostContext()
    result = execute_tool("search_files", {"query": "звіт", "root": "work"}, host)
    assert result.ok and result.message == str(target)
    assert execute_tool("read_file", {"path": "Звіт.TXT"}, host).message == "Вітаю"
    assert files.read_text_file("docs/Звіт.TXT") == "Вітаю"
    assert execute_tool("read_file", {"path": result.message}, HostContext()).message == "Вітаю"
    target.write_text("Привіт", encoding="utf-8-sig")
    assert files.read_text_file(str(target)) == "Привіт"
    with pytest.raises(ValueError):
        files.read_text_file(str(target), 4)


def test_outside_and_unsafe_paths(workspace: Path) -> None:
    outside = workspace.parent / "outside.txt"
    outside.write_text("private")
    (workspace / "app.exe").touch()
    (workspace / "large.md").write_bytes(b"x" * 64001)
    (workspace / ".hidden.txt").touch()
    for path in (
        str(outside), "../outside.txt", "app.exe", "large.md", ".hidden.txt",
        "app.exe:stream.txt", r"\\host\share\x.txt", "C:outside.txt", "NUL.txt",
    ):
        assert not execute_tool("read_file", {"path": path}, HostContext()).ok
    with patch.object(os, "startfile", create=True) as start:
        assert not execute_tool("open_file", {"path": str(outside)}, HostContext()).ok
        start.assert_not_called()


def test_links(workspace: Path) -> None:
    outside = workspace.parent / "other.txt"
    outside.write_text("private")
    linked = workspace / "linked.txt"
    linked.hardlink_to(outside)
    with pytest.raises(ValueError):
        files.read_text_file(str(linked))
    try:
        (workspace / "escape").symlink_to(workspace.parent, target_is_directory=True)
    except OSError:
        with patch.object(files, "_ordinary", return_value=False):
            with pytest.raises(ValueError):
                files.resolve_path(str(linked))
    else:
        with pytest.raises(ValueError):
            files.resolve_path("escape/other.txt")
        assert not files.search_files("other.txt")


def test_bounded_search_and_ambiguous_relative_names(workspace: Path) -> None:
    folder = workspace
    for _ in range(8):
        (folder / "item.txt").touch()
        folder = folder / "sub"
        folder.mkdir()
    assert len(files.search_files("item", 2)) == 2
    assert len(files.search_files("item")) == 7
    with patch.object(files, "workspace_roots", return_value=[workspace, workspace / "sub"]):
        with pytest.raises(ValueError):
            files.resolve_path("item.txt")
    with pytest.raises(ValueError):
        files.search_files("item", root="unknown")


def test_explorer_does_not_run_scripts(workspace: Path) -> None:
    script = workspace / "example.py"
    script.touch()
    with patch.object(os, "startfile", create=True) as start, patch.object(files.subprocess, "Popen") as popen:
        assert execute_tool("open_folder", {"path": "."}, HostContext()).ok
        start.assert_called_once_with(str(workspace))
        assert execute_tool("open_file", {"path": str(script)}, HostContext()).ok
        popen.assert_called_once_with(["explorer.exe", "/select,", str(script)])
        assert not execute_tool("open_folder", {"path": str(script)}, HostContext()).ok


def test_notes_are_local_and_never_overwritten(workspace: Path) -> None:
    assert not notes.list_notes()
    first = notes.save_note("../../CON", "Перший запис")
    assert notes.read_note("../../con") == first
    second = notes.save_note("../../CON", "Другий запис")
    assert notes.read_note(first["id"]) == first
    assert notes.read_note(second["id"]) == second
    assert len(notes.list_notes(1)) == 1
    assert len(list(notes.NOTES_DIR.glob("*.json"))) == 2
    with pytest.raises(ValueError):
        notes.read_note("../../CON")
    assert not execute_tool("save_note", {"title": "x", "body": ""}, HostContext()).ok
    assert execute_tool("save_note", {"title": "Ідеї", "body": "Книги"}, HostContext()).ok
    assert "Ідеї" in execute_tool("list_notes", {}, HostContext()).message
    assert execute_tool("read_note", {"title_or_id": "Ідеї"}, HostContext()).message == "Книги"


def test_clipboard_utf16_and_ownership() -> None:
    user, kernel = Mock(), Mock()
    buffer = ct.create_string_buffer(256)
    kernel.GlobalAlloc.return_value = 42
    kernel.GlobalLock.return_value = ct.addressof(buffer)
    kernel.GlobalSize.return_value = ct.sizeof(buffer)
    user.GetClipboardData.return_value = 42
    with patch.object(clipboard, "_api", return_value=(user, kernel)):
        text = "Привіт 🌍"
        assert execute_tool("set_clipboard", {"text": text}, HostContext()).ok
        assert execute_tool("get_clipboard", {}, HostContext()).message == text
        user.SetClipboardData.assert_called_once_with(13, 42)
        kernel.GlobalFree.assert_not_called()
        assert user.CloseClipboard.call_count == 2
        user.SetClipboardData.return_value = 0
        assert not execute_tool("set_clipboard", {"text": "test"}, HostContext()).ok
        kernel.GlobalFree.assert_called_once_with(42)
        assert not execute_tool("set_clipboard", {"text": "x" * 16001}, HostContext()).ok


def test_local_content_stays_out_of_model_and_history(workspace: Path) -> None:
    (workspace / "example.md").write_text("secret text")
    agent = chat.ConversationAgent(HostContext())
    call = {"function": {"name": "read_file", "arguments": {"path": "example.md"}}}
    with patch.object(chat, "_ollama_chat", return_value={"tool_calls": [call]}) as local:
        result = agent.handle_user_text("Прочитай example.md")
        assert result.local_only and result.reply == "secret text"
        local.assert_called_once()
        assert not agent._history


def test_local_tool_schemas() -> None:
    definitions = json.loads(json.dumps(tool_definitions()))
    names = [item["function"]["name"] for item in definitions]
    assert len(set(names)) == len(names) == 21
    assert set(LOCAL_TOOLS).issubset(names)
    assert not execute_tool("search_files", {"query": "a", "max_results": True}, HostContext()).ok
