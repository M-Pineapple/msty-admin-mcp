"""Local desk worker MCP process.

Exposes the version-one desk tools only. The frontier process stays
``ask_frontier`` alone. This process is not the admin server.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from src.frontier import ask_cursor_agent
from src import local_desk
from src.version import __version__ as SERVER_VERSION


def _show(exc: Exception) -> str:
    text = str(exc)
    if text.startswith("Refused."):
        return text
    return f"Refused. {text}"


mcp = FastMCP("msty-local-desk", f"v{SERVER_VERSION}")
mcp._mcp_server.version = SERVER_VERSION

WORKER_TOOLS = (
    "ask_frontier",
    "read_file",
    "write_file",
    "delete_file",
    "move_file",
    "brave_search",
    "memory_search",
    "github_read",
)


@mcp.tool()
def ask_frontier(question: str) -> str:
    """Answer a hard question. Call once, then stop."""
    try:
        return ask_cursor_agent(question).answer
    except Exception as exc:
        return f"Frontier handoff failed: {exc}"


@mcp.tool()
def read_file(path: str) -> str:
    """Read a text file inside the workspace."""
    try:
        return local_desk.read_file(path)
    except Exception as exc:
        return _show(exc)


@mcp.tool()
def write_file(path: str, content: str) -> str:
    """Write a text file inside the workspace. Refuses on main or canonical."""
    try:
        return local_desk.write_file(path, content)
    except Exception as exc:
        return _show(exc)


@mcp.tool()
def delete_file(path: str) -> str:
    """Delete one file. Refuses unless this chat's own turn names the path and says yes."""
    try:
        return local_desk.delete_file(path)
    except Exception as exc:
        return _show(exc)


@mcp.tool()
def move_file(source: str, destination: str) -> str:
    """Move one file. Refuses unless this chat's own turn names both paths and says yes."""
    try:
        return local_desk.move_file(source, destination)
    except Exception as exc:
        return _show(exc)


@mcp.tool()
def brave_search(query: str, count: int = 5) -> str:
    """Search the web with Brave. Read only."""
    try:
        return local_desk.brave_search(query, count)
    except Exception as exc:
        return f"Search failed: {exc}"


@mcp.tool()
def memory_search(query: str, limit: int = 5) -> str:
    """Search the Memory Service. Read only."""
    try:
        return local_desk.memory_search(query, limit)
    except Exception as exc:
        return f"Search failed: {exc}"


@mcp.tool()
def github_read(kind: str, owner: str, repo: str, path: str = "", number: int = 0, ref: str = "") -> str:
    """Read a GitHub file or issue. Push and merge are refused."""
    try:
        return local_desk.github_read(kind, owner, repo, path, number, ref)
    except Exception as exc:
        return _show(exc)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
