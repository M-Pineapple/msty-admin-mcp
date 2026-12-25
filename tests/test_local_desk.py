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


def test_unknown_chat_does_not_use_the_newest_row(tmp_path: Path):
    _git(tmp_path, "feat/desk-test")
    (tmp_path / "gone.txt").write_text("x", encoding="utf-8")
    database = _seven_chats(tmp_path)
    with pytest.raises(PermissionError, match="cannot see which chat"):
        delete_file("gone.txt", tmp_path, database)
    assert (tmp_path / "gone.txt").exists()


def test_consent_is_scoped_to_the_invoking_chat(tmp_path: Path, monkeypatch):
    _git(tmp_path, "feat/desk-test")
    (tmp_path / "gone.txt").write_text("x", encoding="utf-8")
    database = _seven_chats(tmp_path)
    monkeypatch.setattr("src.local_desk.invoking_chat_id", lambda: "chat-1")
    with pytest.raises(PermissionError):
        delete_file("gone.txt", tmp_path, database)
    assert (tmp_path / "gone.txt").exists()
    monkeypatch.setattr("src.local_desk.invoking_chat_id", lambda: "chat-7")
    assert delete_file("gone.txt", tmp_path, database).startswith("Deleted")


def test_delete_on_main_refuses_even_when_this_chat_says_yes(tmp_path: Path, monkeypatch):
    _git(tmp_path, "main")
    (tmp_path / "gone.txt").write_text("x", encoding="utf-8")
    database = _seven_chats(tmp_path)
    monkeypatch.setattr("src.local_desk.invoking_chat_id", lambda: "chat-7")
    with pytest.raises(PermissionError, match="not allowed"):
        delete_file("gone.txt", tmp_path, database)
    assert (tmp_path / "gone.txt").exists()


def test_move_on_canonical_refuses(tmp_path: Path, monkeypatch):
    _git(tmp_path, "canonical")
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    database = _seven_chats(tmp_path, turn="yes move a.txt to b.txt")
    monkeypatch.setattr("src.local_desk.invoking_chat_id", lambda: "chat-7")
    with pytest.raises(PermissionError, match="not allowed"):
        move_file("a.txt", "b.txt", tmp_path, database)
    assert (tmp_path / "a.txt").exists()


def _seven_chats(tmp_path: Path, turn: str = "yes delete gone.txt") -> Path:
    database = tmp_path / "studio.db"
    conn = __import__("sqlite3").connect(database)
    conn.execute(
        """
        CREATE TABLE conversationTextMessages (
            id text, content text, role text, chatSplitId text, createdAt text
        )
        """
    )
    for number in range(1, 8):
        text = "hello from this chat" if number < 7 else turn
        conn.execute(
            "INSERT INTO conversationTextMessages VALUES (?, ?, 'user', ?, ?)",
            (
                f"m{number}",
                __import__("json").dumps([{"type": "text", "text": text}]),
                f"chat-{number}",
                f"2026-10-0{number} 12:00:00",
            ),
        )
    conn.commit()
    conn.close()
    return database


def test_yes_must_be_a_word():
    with pytest.raises(PermissionError):
        require_yes("yesterday delete notes.txt", "notes.txt")


def test_github_write_actions_are_refused(monkeypatch):
    monkeypatch.setenv("GITHUB_PERSONAL_ACCESS_TOKEN", "test-token")
    with pytest.raises(PermissionError):
        github_read("push", "octocat", "hello")
    with pytest.raises(PermissionError):
        github_read("merge", "octocat", "hello")
