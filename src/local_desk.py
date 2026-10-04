"""Local desk worker actions.

Version one can ask Cursor, read and write inside the frontier workspace,
and search Brave, Memory, and GitHub. Delete and move refuse unless the
operator's own Msty turn names the path and says yes. A tool argument is
not that turn.

Writes refuse unless the workspace git branch is a scratch branch
(`feat/`, `fix/`, `scratch/`, or `wip/`). `main`, `master`, and `canonical`
are refused.

Push, merge, mail, trading, and live database writes are not tools here.
When they are added later, each one must refuse unless the operator's own
turn names the action and says yes.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

from src.frontier import frontier_workspace

_SCRATCH = re.compile(r"^(feat|fix|scratch|wip)/[\w.-]+$")
_PROTECTED = {"main", "master", "trunk", "canonical", "head"}
_GITHUB_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_READ_LIMIT = 100_000


def operator_turn_text(content: str) -> str:
    """Plain text of one stored Msty user message."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return content or ""
    if isinstance(data, str):
        return data
    if isinstance(data, list):
        parts = []
        for block in data:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "\n".join(parts)
    return content or ""


def invoking_chat_id() -> Optional[str]:
    """The Msty chat that called this tool.

    A stdio MCP tools/call carries the model's arguments and no chat id.
    Msty's stored calls have been question-only. Until the client sends the
    chat id, this stays unknown and delete/move stay refused.
    """
    return None


def read_operator_turn(chat_split_id: Optional[str], database_path: Optional[Path] = None) -> str:
    """The latest user row in one chat. An unscoped newest-row read is not consent."""
    if not chat_split_id:
        raise PermissionError("Refused. This process cannot see which chat invoked the tool.")
    from src.db import connect

    conn = connect(readonly=True, database_path=str(database_path) if database_path else None)
    try:
        conn.row_factory = None
        row = conn.execute(
            """
            SELECT content FROM conversationTextMessages
            WHERE role = 'user' AND chatSplitId = ?
            ORDER BY createdAt DESC
            LIMIT 1
            """,
            (chat_split_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise PermissionError("Refused. No operator turn was found for this chat.")
    text = operator_turn_text(row[0] or "")
    if not text.strip():
        raise PermissionError("Refused. The operator turn was empty.")
    return text


def workspace_branch(root: Path) -> str:
    proc = subprocess.run(
        ["git", "symbolic-ref", "--short", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or "").lower()
        if "not a git repository" in detail:
            raise PermissionError("Refused. The workspace is not a git checkout.")
        raise PermissionError("Refused. Detached HEAD is not a scratch branch.")
    branch = proc.stdout.strip()
    if not branch or branch == "HEAD":
        raise PermissionError("Refused. Detached HEAD is not a scratch branch.")
    lowered = branch.lower()
    if lowered in _PROTECTED or lowered.startswith("canonical/") or lowered.endswith("/canonical"):
        raise PermissionError(f"Refused. Writing on {branch} is not allowed.")
    if _SCRATCH.match(branch) is None:
        raise PermissionError(f"Refused. {branch} is not a scratch branch.")
    return branch


_YES = re.compile(r"\byes\b", re.IGNORECASE)


def require_yes(operator_turn: str, *paths: str) -> None:
    """Refuse unless the operator's own turn names every path and says yes."""
    text = operator_turn or ""
    if _YES.search(text) is None:
        raise PermissionError("Refused. The operator turn must say yes.")
    for path in paths:
        if not path or path not in text:
            raise PermissionError(f"Refused. The operator turn must name the path {path}.")


def inside_workspace(path: str, root: Optional[Path] = None) -> Path:
    base = (root or frontier_workspace()).resolve()
    raw = Path(path)
    candidate = raw.resolve() if raw.is_absolute() else (base / raw).resolve()
    if candidate == base:
        raise PermissionError("Refused. That path is the workspace root.")
    if not candidate.is_relative_to(base):
        raise PermissionError("Refused. That path is outside the workspace.")
    return candidate


def read_file(path: str, root: Optional[Path] = None) -> str:
    target = inside_workspace(path, root)
    if not target.is_file():
        raise FileNotFoundError(f"Not a file: {path}")
    data = target.read_text(encoding="utf-8", errors="replace")
    if len(data) > _READ_LIMIT:
        return data[:_READ_LIMIT] + "\n… truncated"
    return data


def write_file(path: str, content: str, root: Optional[Path] = None) -> str:
    base = (root or frontier_workspace()).resolve()
    workspace_branch(base)
    target = inside_workspace(path, base)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.parent.resolve().is_relative_to(base):
        raise PermissionError("Refused. That path is outside the workspace.")
    target.write_text(content, encoding="utf-8")
    return f"Wrote {target.name} ({len(content)} characters)."


def delete_file(path: str, root: Optional[Path] = None, database_path: Optional[Path] = None) -> str:
    base = (root or frontier_workspace()).resolve()
    workspace_branch(base)
    chat_id = invoking_chat_id()
    require_yes(read_operator_turn(chat_id, database_path), path)
    target = inside_workspace(path, root)
    if not target.is_file():
        raise FileNotFoundError(f"Not a file: {path}")
    target.unlink()
    return f"Deleted {path}."


def move_file(
    source: str,
    destination: str,
    root: Optional[Path] = None,
    database_path: Optional[Path] = None,
) -> str:
    base = (root or frontier_workspace()).resolve()
    workspace_branch(base)
    chat_id = invoking_chat_id()
    require_yes(read_operator_turn(chat_id, database_path), source, destination)
    src = inside_workspace(source, root)
    dest = inside_workspace(destination, root)
    if not src.is_file():
        raise FileNotFoundError(f"Not a file: {source}")
    if dest.exists():
        raise FileExistsError(f"Refused. Destination already exists: {destination}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)
    return f"Moved {source} to {destination}."


def brave_search(query: str, count: int = 5) -> str:
    key = os.environ.get("BRAVE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("BRAVE_API_KEY is not set on this server.")
    count = max(1, min(int(count), 8))
    url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode(
        {"q": query, "count": count}
    )
    request = urllib.request.Request(
        url,
        headers={"X-Subscription-Token": key, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    results = ((payload.get("web") or {}).get("results") or [])[:count]
    lines = []
    for item in results:
        title = item.get("title") or ""
        link = item.get("url") or ""
        snippet = item.get("description") or ""
        lines.append(f"{title}\n{link}\n{snippet}")
    return "\n\n".join(lines) if lines else "No results."


def github_read(
    kind: str,
    owner: str,
    repo: str,
    path: str = "",
    number: int = 0,
    ref: str = "",
) -> str:
    """Read a file or an issue. Push, merge, and any write are refused."""
    action = (kind or "").strip().lower()
    if action not in {"file", "issue"}:
        raise PermissionError("Refused. GitHub write, push, and merge are not available.")
    if _GITHUB_NAME.match(owner) is None or _GITHUB_NAME.match(repo) is None:
        raise ValueError("Refused. Owner and repo must be plain names.")
    token = (
        os.environ.get("GITHUB_PERSONAL_ACCESS_TOKEN", "").strip()
        or os.environ.get("GITHUB_TOKEN", "").strip()
    )
    if not token:
        raise RuntimeError("GITHUB_PERSONAL_ACCESS_TOKEN is not set on this server.")
    if action == "file":
        if not path or path.startswith("/") or ".." in Path(path).parts:
            raise ValueError("Refused. Path must stay inside the repository.")
        url = f"https://api.github.com/repos/{owner}/{repo}/contents/{path}"
        if ref:
            url += "?" + urllib.parse.urlencode({"ref": ref})
    else:
        if number < 1:
            raise ValueError("Refused. Issue number is required.")
        url = f"https://api.github.com/repos/{owner}/{repo}/issues/{number}"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "msty-local-desk",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if action == "issue":
        title = payload.get("title") or ""
        body = payload.get("body") or ""
        return f"{title}\n\n{body}"[:_READ_LIMIT]
    content = payload.get("content")
    encoding = payload.get("encoding")
    if encoding == "base64" and isinstance(content, str):
        import base64

        text = base64.b64decode(content).decode("utf-8", errors="replace")
        return text[:_READ_LIMIT]
    return json.dumps(payload)[:_READ_LIMIT]


def memory_search(query: str, limit: int = 5) -> str:
    binary = os.environ.get("MSTY_MEMORY_COMMAND", "").strip()
    if not binary:
        raise RuntimeError("MSTY_MEMORY_COMMAND is not set on this server.")
    limit = max(1, min(int(limit), 8))
    return _mcp_tool_call(
        binary,
        "memory_search",
        {"query": query, "limit": limit},
    )


def _mcp_tool_call(binary: str, tool: str, arguments: dict) -> str:
    proc = subprocess.Popen(
        [binary],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _rpc(proc, 1, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "msty-local-desk", "version": "0"},
        })
        assert proc.stdin is not None
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()
        result = _rpc(proc, 2, "tools/call", {"name": tool, "arguments": arguments})
    finally:
        proc.kill()
        proc.wait(timeout=5)
    content = ((result.get("result") or {}).get("content") or [])
    texts = [block.get("text", "") for block in content if isinstance(block, dict)]
    return "\n".join(part for part in texts if part).strip() or json.dumps(result)[:_READ_LIMIT]


def _rpc(proc: subprocess.Popen, msg_id: int, method: str, params: dict) -> dict:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps({
        "jsonrpc": "2.0",
        "id": msg_id,
        "method": method,
        "params": params,
    }) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError(f"{method} returned no response")
    return json.loads(line)
