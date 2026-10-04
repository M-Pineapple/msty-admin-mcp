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


def test_write_and_read_round_trip(tmp_path: Path):
    write_file("notes/hello.txt", "hello", tmp_path)
    assert read_file("notes/hello.txt", tmp_path) == "hello"


def test_delete_requires_named_path_and_yes(tmp_path: Path):
    write_file("gone.txt", "x", tmp_path)
    with pytest.raises(PermissionError):
        delete_file("gone.txt", "delete gone.txt", tmp_path)
    with pytest.raises(PermissionError):
        delete_file("gone.txt", "yes delete the file", tmp_path)
    assert delete_file("gone.txt", "yes, delete gone.txt", tmp_path).startswith("Deleted")
    assert not (tmp_path / "gone.txt").exists()


def test_move_requires_both_paths_and_yes(tmp_path: Path):
    write_file("a.txt", "x", tmp_path)
    with pytest.raises(PermissionError):
        move_file("a.txt", "b.txt", "yes move a.txt", tmp_path)
    assert move_file("a.txt", "b.txt", "yes move a.txt to b.txt", tmp_path).startswith("Moved")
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
