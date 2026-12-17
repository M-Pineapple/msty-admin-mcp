"""Packaging guards: a fresh install must be able to start the server."""
import importlib
import importlib.metadata as md
import sys

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib  # type: ignore

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_mcp_sdk_is_1x():
    major = int(md.version("mcp").split(".")[0])
    assert major == 1, f"mcp {md.version('mcp')} installed; this server needs mcp>=1,<2"


def test_fastmcp_importable():
    from mcp.server.fastmcp import FastMCP  # noqa: F401


def test_dependency_pin_excludes_mcp_2():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    mcp = [d for d in deps if d.replace(" ", "").startswith("mcp")]
    assert mcp and "<2" in mcp[0].replace(" ", ""), f"mcp must be pinned below 2: {mcp}"


def test_entry_points_resolve():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    for name, target in scripts.items():
        module, func = target.split(":")
        assert callable(getattr(importlib.import_module(module), func)), name


def test_versions_agree():
    import src
    from src.server import SERVER_VERSION
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert src.__version__ == SERVER_VERSION == project


def _floor(spec: str) -> tuple:
    import re as _re
    m = _re.search(r">=\s*([0-9.]+)", spec)
    return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)


def test_dependency_floors_exclude_known_vulnerable_versions():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    deps = data["dependencies"] + [d for ds in data.get("optional-dependencies", {}).values() for d in ds]
    mcp = [d for d in deps if d.replace(" ", "").startswith("mcp>")]
    star = [d for d in deps if d.replace(" ", "").startswith("starlette")]
    assert mcp and _floor(mcp[0]) >= (1, 30, 0), mcp
    assert all(_floor(s) >= (1, 3, 1) for s in star), star
    req = (ROOT / "requirements.txt").read_text()
    for line in req.splitlines():
        if line.replace(" ", "").startswith("mcp>"):
            assert _floor(line) >= (1, 30, 0), line


def test_readme_has_no_third_party_badge_host():
    assert "mseep" not in (ROOT / "README.md").read_text().lower()


def test_tool_count_matches_server_decorators():
    import asyncio

    from src.server import TOOL_COUNT, mcp

    text = (ROOT / "src" / "server.py").read_text(encoding="utf-8")
    assert text.count("@mcp.tool(") == TOOL_COUNT
    tools = asyncio.run(mcp.list_tools())
    assert len(tools) == TOOL_COUNT == 54


def test_glama_json_lists_maintainer():
    import json

    data = json.loads((ROOT / "glama.json").read_text(encoding="utf-8"))
    assert data["maintainers"] == ["M-Pineapple"]
    assert data["$schema"] == "https://glama.ai/mcp/schemas/server.json"


def test_dockerfile_is_slim_python_312():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "python:3.12-slim" in text
    assert 'CMD ["msty-admin-mcp"]' in text
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for name in (".scratch", ".venv", "dist", ".pytest_cache"):
        assert name in dockerignore


def test_publish_workflow_uses_oidc_and_pinned_actions():
    import re

    wf = (ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8")
    non_comment_lines = [line for line in wf.splitlines() if not line.lstrip().startswith("#")]
    code_only = "\n".join(non_comment_lines)
    before_jobs, after_jobs = code_only.split("\njobs:\n", 1)
    assert "id-token: write" not in before_jobs, "id-token: write must be isolated to publish jobs, not workflow-wide"
    assert "contents: read" in before_jobs
    build_job = after_jobs.split("\n  publish-pypi:\n", 1)[0]
    assert "id-token: write" not in build_job, "build-and-test job must not hold id-token: write"
    assert "id-token: write" in after_jobs
    uses_lines = [line.strip() for line in non_comment_lines if line.strip().startswith("uses:")]
    assert uses_lines, "publish.yml must pin GitHub Actions"
    for line in uses_lines:
        assert re.search(r"@[0-9a-f]{40}\b", line), f"Unpinned action in publish.yml: {line}"
    assert "pypa/gh-action-pypi-publish@" in code_only
    assert "mcp-publisher login github-oidc" in code_only


def test_readme_github_install_matches_package_version():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"M-Pineapple/msty-admin-mcp@v{version}" in readme
