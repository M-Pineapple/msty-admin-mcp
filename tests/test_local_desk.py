"""Version-one local desk worker. No live network calls."""

from pathlib import Path

import pytest

from src.local_desk import (
    delete_file,
    github_read,
    inside_workspace,
    move_file,
    read_file,
    require_yes,
    write_file,
)
from src.local_desk_main import WORKER_TOOLS


def test_worker_tool_list_is_version_one_only():
    assert WORKER_TOOLS == (
        "ask_frontier",
        "read_file",
        "write_file",
        "delete_file",
        "move_file",
        "brave_search",
        "memory_search",
        "github_read",
    )
    blocked = {"push", "merge", "send_mail", "trade", "write_database"}
    assert blocked.isdisjoint(WORKER_TOOLS)


def test_frontier_process_stays_one_tool():
    text = Path("src/frontier_main.py").read_text(encoding="utf-8")
    assert text.count("@mcp.tool()") == 1
    assert "def ask_frontier" in text
    assert "def read_file" not in text
    assert "def github_read" not in text


def test_path_cannot_escape_workspace(tmp_path: Path):
    with pytest.raises(PermissionError):
        inside_workspace("../outside.txt", tmp_path)
    with pytest.raises(PermissionError):
        inside_workspace(str(tmp_path), tmp_path)


def _git(tmp_path: Path, branch: str) -> None:
    subprocess_run = __import__("subprocess").run
    subprocess_run(["git", "init", "-b", branch], cwd=tmp_path, check=True, capture_output=True)


def test_write_refuses_main_and_canonical(tmp_path: Path):
    _git(tmp_path, "main")
    with pytest.raises(PermissionError, match="not allowed"):
        write_file("notes/hello.txt", "hello", tmp_path)
    canon = tmp_path / "canon"
    canon.mkdir()
    _git(canon, "canonical")
    with pytest.raises(PermissionError, match="not allowed"):
        write_file("notes/hello.txt", "hello", canon)


def test_write_and_read_round_trip(tmp_path: Path):
    _git(tmp_path, "feat/desk-test")
    write_file("notes/hello.txt", "hello", tmp_path)
    assert read_file("notes/hello.txt", tmp_path) == "hello"


def test_delete_uses_operator_turn_not_a_model_argument(tmp_path: Path):
    _git(tmp_path, "feat/desk-test")
    write_file("gone.txt", "x", tmp_path)
    with pytest.raises(PermissionError):
        delete_file("gone.txt", tmp_path, turn="delete gone.txt")
    with pytest.raises(PermissionError):
        delete_file("gone.txt", tmp_path, turn="yes delete the file")
    assert "user_message" not in Path("src/local_desk_main.py").read_text(encoding="utf-8")
    assert delete_file("gone.txt", tmp_path, turn="yes, delete gone.txt").startswith("Deleted")
    assert not (tmp_path / "gone.txt").exists()


def test_move_uses_operator_turn(tmp_path: Path):
    _git(tmp_path, "feat/desk-test")
    write_file("a.txt", "x", tmp_path)
    with pytest.raises(PermissionError):
        move_file("a.txt", "b.txt", tmp_path, turn="yes move a.txt")
    assert move_file("a.txt", "b.txt", tmp_path, turn="yes move a.txt to b.txt").startswith("Moved")
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "x"


def test_yes_must_be_a_word():
    with pytest.raises(PermissionError):
        require_yes("yesterday delete notes.txt", "notes.txt")


def test_github_write_actions_are_refused(monkeypatch):
    monkeypatch.setenv("GITHUB_PERSONAL_ACCESS_TOKEN", "test-token")
    with pytest.raises(PermissionError):
        github_read("push", "octocat", "hello")
    with pytest.raises(PermissionError):
        github_read("merge", "octocat", "hello")
