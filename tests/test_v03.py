import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from jarvis.agent import chat
from jarvis.host import files, shell
from jarvis.host.executor import HostContext, execute_tool


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr(files, "PROJECT_ROOT", project)
    monkeypatch.setattr(shell, "PROJECT_ROOT", project)
    monkeypatch.setattr(files, "workspace_roots", lambda: [other, project])
    return project


def test_listing_is_one_level_and_prioritizes_project(root: Path) -> None:
    (root / "docs").mkdir()
    (root / "docs" / "inner.md").touch()
    (root / ".env").touch()
    (root / "a.txt").touch()
    assert files.list_directory(".") == ["a.txt", "docs/"]
    assert len(files.list_directory(".", 1)) == 1
    assert execute_tool("list_dir", {}, HostContext()).message == "a.txt\ndocs/"


@pytest.mark.parametrize("path", [
    "../escape.txt", ".env", ".env.json", "my.SeCrEt.yaml", "Credentials.md", "run.exe",
    "doc.txt:extra.txt", "file.bat", "file.txt.", "unknown/f.txt",
])
def test_reject_write(root: Path, path: str) -> None:
    with pytest.raises(ValueError):
        files.write_text_file(path, "data", mode="replace")
    assert not (root.parent / "escape.txt").exists()


def test_outside_and_hardlink(root: Path) -> None:
    outside = root.parent / "outside.txt"
    outside.write_text("private")
    linked = root / "link.txt"
    linked.hardlink_to(outside)
    for path in (outside, linked):
        with pytest.raises(ValueError):
            files.write_text_file(str(path), "changed", mode="append")
    assert outside.read_text() == "private"


def test_utf8_budget_and_unique_change(root: Path) -> None:
    files.write_text_file("a.toml", "один\r\n", mode="replace")
    files.write_text_file("a.toml", "два два", mode="append")
    for old in ["", "три", "два"]:
        with pytest.raises(ValueError):
            files.replace_in_file("a.toml", old, "три")
    files.replace_in_file("a.toml", "один", "три")
    assert (root / "a.toml").read_bytes() == "три\nдва два".encode()
    with pytest.raises(ValueError):
        files.write_text_file("a.toml", "я" * 32001, mode="replace")
    assert files.read_text_file("a.toml") == "три\nдва два"


def test_confirm_before_write(root: Path) -> None:
    args = {"path": "sample.md", "content": "abc"}
    target = root / "sample.md"
    assert not execute_tool("write_text_file", args, HostContext()).ok
    confirm = Mock(return_value=False)
    host = HostContext(confirm=confirm)
    assert not execute_tool("write_text_file", args, host).ok
    assert not target.exists()
    assert confirm.call_args.args[0] == "Write file"
    assert str(target) in confirm.call_args.args[1]
    confirm.return_value = True
    assert execute_tool("write_text_file", args, host).ok
    assert execute_tool("append_text_file", args, host).ok
    assert target.read_text() == "abcabc"
    assert execute_tool("replace_in_file", {
        "path": "sample.md", "old_text": "abcabc", "new_text": "done",
    }, host).ok
    assert target.read_text() == "done"
    assert confirm.call_count == 4


def test_existing_encoding_and_overlapping_matches(root: Path) -> None:
    target = root / "report.txt"
    raw = "Звіт".encode("cp1251")
    target.write_bytes(raw)
    with pytest.raises(ValueError):
        files.write_text_file("report.txt", "далі", mode="append")
    assert target.read_bytes() == raw
    target.write_text("aaa")
    with pytest.raises(ValueError):
        files.replace_in_file("report.txt", "aa", "b")
    assert target.read_text() == "aaa"


def test_workdir_outside_root(root: Path) -> None:
    with patch.object(shell.subprocess, "run") as run, pytest.raises(ValueError):
        shell.run_workspace_command(str(root.parent), ["git", "status"])
    run.assert_not_called()


def test_write_requires_explicit_approval(root: Path) -> None:
    confirm = Mock(return_value=True)
    with patch.object(shell, "coding_settings", return_value={"write_requires_confirm": False}):
        outcome = execute_tool("append_text_file", {"path": "a.txt", "content": "a"}, HostContext(confirm))
    assert not outcome.ok and not (root / "a.txt").exists()
    confirm.assert_not_called()


def test_file_changed_during_confirm(root: Path) -> None:
    target = root / "file.txt"
    target.write_text("before")

    def confirm(title: str, message: str) -> bool:
        target.write_text("other author")
        return True

    result = execute_tool("write_text_file", {"path": "file.txt", "content": "new"}, HostContext(confirm))
    assert not result.ok
    assert target.read_text() == "other author"


@pytest.mark.parametrize("argv", [
    ["git", "push"], ["git", "reset", "--hard"], ["git", "branch", "-D", "main"],
    ["git", "diff", "--output=file"], ["git", "status", "|"], ["git", "status;"],
    ["py", "-m", "pip", "install", "pkg"], ["py", "-c", "print(1)"],
    ["pytest", "-p", "plugin"], ["pytest", "../outside"], ["npm", "install"],
    ["npx", "something"], ["node", "-e", "x"], ["cargo", "run"], ["powershell"], [],
])
def test_command_denied(root: Path, argv: list[str]) -> None:
    with patch.object(shell.subprocess, "run") as run, pytest.raises(ValueError):
        shell.run_workspace_command(".", argv)
    run.assert_not_called()


def test_status_and_output_limit(root: Path) -> None:
    response = subprocess.CompletedProcess(["git", "status"], 1, "ї" * 100, "stderr")
    with patch.object(shell.subprocess, "run", return_value=response) as run:
        result = shell.run_workspace_command(".", ["GIT", "status"], 7, 32)
    assert result.code == 1 and len(result.output.encode()) <= 32
    assert result.output.endswith("stderr")
    assert run.call_args.args[0] == ["git", "status"]
    options = run.call_args.kwargs
    assert options["cwd"] == root and options["timeout"] == 7 and options["shell"] is False


def test_project_test_preset_and_timeout(root: Path) -> None:
    (root / "tests").mkdir()
    with (
        patch.object(shell, "coding_settings", return_value={"command_timeout_sec": 8}),
        patch.object(shell.subprocess, "run", side_effect=subprocess.TimeoutExpired("pytest", 8)) as run,
    ):
        result = execute_tool("run_project_tests", {}, HostContext())
    assert not result.ok and "8" in result.message
    assert run.call_args.args[0] == ["py", "-3.13", "-m", "pytest", "tests", "-q"]
    assert run.call_args.kwargs["cwd"] == root


def test_disabled_shell(root: Path) -> None:
    with (
        patch.object(shell, "coding_settings", return_value={"shell_enabled": False}),
        patch.object(shell.subprocess, "run") as run,
    ):
        for name, args in [("run_project_tests", {}), ("run_workspace_command", {"argv": ["git", "status"]})]:
            result = execute_tool(name, args, HostContext())
            assert not result.ok and "вимкнено" in result.message
        run.assert_not_called()


def test_read_and_mixed_turn(root: Path) -> None:
    (root / "file.md").write_text("fixture")
    read = {"function": {"name": "read_file", "arguments": {"path": "file.md"}}}
    tests = {"function": {"name": "run_project_tests", "arguments": {}}}
    agent = chat.ConversationAgent(HostContext())
    with (
        patch.object(shell, "run_project_tests", return_value=shell.CommandResult(1, "one failed")),
        patch.object(chat, "_ollama_chat", side_effect=[
            {"tool_calls": [read]}, {"tool_calls": [read, tests]}, {"content": "Один тест не пройшов."},
        ]) as model,
    ):
        assert agent.handle_user_text("Прочитай файл").local_only
        assert model.call_count == 1
        result = agent.handle_user_text("Прочитай і запусти тести")
        assert not result.local_only and result.reply == "Один тест не пройшов."
        messages = model.call_args.args[0]
        assert messages[-2]["content"] == "fixture"
        assert messages[-1]["content"] == "Код виходу: 1\none failed"


def test_failed_followup_does_not_speak_logs(root: Path) -> None:
    call = {"function": {"name": "run_project_tests", "arguments": {}}}
    with (
        patch.object(shell, "run_project_tests", return_value=shell.CommandResult(1, "private log")),
        patch.object(chat, "_ollama_chat", side_effect=[{"tool_calls": [call]}, TimeoutError]),
    ):
        assert chat.ConversationAgent(HostContext()).handle_user_text("тести").reply == "Код виходу: 1"


def test_read_with_explicit_explanation(root: Path) -> None:
    (root / "file.md").write_text("example")
    call = {"function": {"name": "read_file", "arguments": {"path": "file.md", "explain": True}}}
    with patch.object(chat, "_ollama_chat", side_effect=[
        {"tool_calls": [call]}, {"content": "Пояснення"},
    ]) as model:
        result = chat.ConversationAgent(HostContext()).handle_user_text("Поясни file.md")
    assert not result.local_only and result.reply == "Пояснення"
    assert model.call_args.args[0][-1]["content"] == "example"
