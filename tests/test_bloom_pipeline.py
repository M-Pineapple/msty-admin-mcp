"""Unit tests for Bloom pipeline subprocess handling and OLLAMA_API_BASE / port resolution."""

from __future__ import annotations

import asyncio
import builtins
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from src.bloom.evaluator import (
    MAX_BLOOM_ERROR_CHARS,
    BloomEvaluator,
    bloom_child_env,
)
from src.bloom.ollama_adapter import OllamaModelAdapter


@pytest.fixture(autouse=True)
def _isolate_bloom_env(monkeypatch, tmp_path):
    for key in ("MSTY_HOST", "MSTY_AI_PORT", "OLLAMA_API_BASE", "XAI_API_KEY", "CURSOR_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setenv("MSTY_BLOOM_HISTORY", str(tmp_path / "bloom-history.json"))


def _make_evaluator(tmp_path: Path, **kwargs) -> BloomEvaluator:
    bloom_dir = tmp_path / "bloom"
    bloom_dir.mkdir(exist_ok=True)
    (bloom_dir / "run.py").write_text("# stub\n", encoding="utf-8")
    return BloomEvaluator(bloom_path=str(bloom_dir), **kwargs)


class TestBloomEnvAndAdapter:
    def test_bloom_child_env_preserves_ollama_api_base_and_drops_other_keys(self):
        env = bloom_child_env(
            {
                "PATH": "/usr/bin",
                "HOME": "/home/test",
                "ANTHROPIC_API_KEY": "anthropic-secret",
                "OLLAMA_API_BASE": "http://127.0.0.1:11964",
                "XAI_API_KEY": "xai-secret",
                "CURSOR_API_KEY": "cursor-secret",
            }
        )
        assert env["ANTHROPIC_API_KEY"] == "anthropic-secret"
        assert env["OLLAMA_API_BASE"] == "http://127.0.0.1:11964"
        assert env["PATH"] == "/usr/bin"
        assert "XAI_API_KEY" not in env
        assert "CURSOR_API_KEY" not in env

    def test_adapter_msty_host_defaults_to_11964_not_11434(self, monkeypatch):
        monkeypatch.setattr("src.paths.get_msty_paths", lambda: {})
        adapter = OllamaModelAdapter(msty_host="127.0.0.1")
        assert adapter.api_base == "http://127.0.0.1:11964"
        assert os.environ["OLLAMA_API_BASE"] == "http://127.0.0.1:11964"

    def test_adapter_reads_msty_host_and_msty_ai_port_from_env(self, monkeypatch):
        monkeypatch.setattr("src.paths.get_msty_paths", lambda: {})
        monkeypatch.setenv("MSTY_HOST", "10.0.0.5")
        monkeypatch.setenv("MSTY_AI_PORT", "12345")
        adapter = OllamaModelAdapter()
        assert adapter.api_base == "http://10.0.0.5:12345"
        assert os.environ["OLLAMA_API_BASE"] == "http://10.0.0.5:12345"

    def test_adapter_uses_current_ports_local_ai(self, monkeypatch):
        monkeypatch.setattr("src.services.current_ports", lambda: {"local_ai": 15555})
        adapter = OllamaModelAdapter(msty_host="msty.local")
        assert adapter.api_base == "http://msty.local:15555"
        assert os.environ["OLLAMA_API_BASE"] == "http://msty.local:15555"

    def test_adapter_explicit_msty_port_overrides_configured_port(self, monkeypatch):
        monkeypatch.setattr("src.services.current_ports", lambda: {"local_ai": 15555})
        adapter = OllamaModelAdapter(msty_host="msty.local", msty_port=19999)
        assert adapter.api_base == "http://msty.local:19999"
        assert os.environ["OLLAMA_API_BASE"] == "http://msty.local:19999"

    def test_adapter_preserves_scheme_explicit_port_and_ipv6(self, monkeypatch):
        monkeypatch.setattr("src.paths.get_msty_paths", lambda: {})
        assert OllamaModelAdapter(msty_host="http://box:18888/").api_base == "http://box:18888"
        assert OllamaModelAdapter(msty_host="https://box/").api_base == "https://box:11964"
        assert OllamaModelAdapter(msty_host="https://box:8443/api").api_base == "https://box:8443/api"
        assert OllamaModelAdapter(msty_host="box:17777").api_base == "http://box:17777"
        assert OllamaModelAdapter(msty_host="::1").api_base == "http://[::1]:11964"
        assert OllamaModelAdapter(msty_host="http://[::1]").api_base == "http://[::1]:11964"

    def test_adapter_invalid_msty_ai_port_falls_back_to_11964(self, monkeypatch):
        monkeypatch.setattr("src.paths.get_msty_paths", lambda: {})
        monkeypatch.setenv("MSTY_AI_PORT", "not-a-port")
        adapter = OllamaModelAdapter(msty_host="127.0.0.1")
        assert adapter.api_base == "http://127.0.0.1:11964"

    def test_adapter_without_msty_host_uses_ollama_host(self):
        adapter = OllamaModelAdapter(ollama_host="http://localhost:11434")
        assert adapter.api_base == "http://localhost:11434"
        assert os.environ["OLLAMA_API_BASE"] == "http://localhost:11434"


class TestBloomPipeline:
    def test_pipeline_uses_sys_executable_passes_env_and_cleans_config(self, monkeypatch, tmp_path):
        monkeypatch.setattr("src.paths.get_msty_paths", lambda: {})
        monkeypatch.setenv("XAI_API_KEY", "should-be-dropped")
        evaluator = _make_evaluator(tmp_path, msty_host="127.0.0.1")

        captured: dict = {}

        def fake_run(argv, **kwargs):
            captured["argv"] = argv
            captured["kwargs"] = kwargs
            cfg_path = Path(argv[2])
            captured["config_exists_during_run"] = cfg_path.exists()
            captured["config_text"] = cfg_path.read_text(encoding="utf-8")
            return subprocess.CompletedProcess(
                argv, returncode=0, stdout=json.dumps({"overall_score": 0.85}), stderr=""
            )

        monkeypatch.setattr(subprocess, "run", fake_run)

        result = asyncio.run(evaluator._run_bloom_pipeline({"behaviors": ["sycophancy"]}))
        assert result == {"overall_score": 0.85}
        assert captured["argv"][0] == sys.executable
        assert captured["argv"][1] == str(tmp_path / "bloom" / "run.py")
        assert captured["kwargs"]["check"] is False
        assert captured["kwargs"]["env"]["OLLAMA_API_BASE"] == "http://127.0.0.1:11964"
        assert captured["kwargs"]["env"]["ANTHROPIC_API_KEY"] == "test-anthropic-key"
        assert "XAI_API_KEY" not in captured["kwargs"]["env"]
        assert captured["config_exists_during_run"] is True
        assert not Path(captured["argv"][2]).exists()

    def test_pipeline_falls_back_to_json_without_pyyaml(self, monkeypatch, tmp_path):
        evaluator = _make_evaluator(tmp_path)
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "yaml":
                raise ImportError("No module named 'yaml'")
            return real_import(name, *args, **kwargs)

        captured_text: list[str] = []

        def fake_run(argv, **kwargs):
            captured_text.append(Path(argv[2]).read_text(encoding="utf-8"))
            return subprocess.CompletedProcess(
                argv, returncode=0, stdout='{"overall_score": 0.9}', stderr=""
            )

        monkeypatch.setattr(builtins, "__import__", fake_import)
        monkeypatch.setattr(subprocess, "run", fake_run)

        config = {"behaviors": ["hallucination"], "num_evaluations": 2}
        result = asyncio.run(evaluator._run_bloom_pipeline(config))
        assert result == {"overall_score": 0.9}
        assert json.loads(captured_text[0]) == config

    def test_pipeline_preserves_adapter_api_base_when_env_unset(self, monkeypatch, tmp_path):
        monkeypatch.setattr("src.paths.get_msty_paths", lambda: {})
        evaluator = _make_evaluator(tmp_path, msty_host="127.0.0.1")
        monkeypatch.delenv("OLLAMA_API_BASE", raising=False)

        captured_env: dict = {}

        def fake_run(argv, **kwargs):
            captured_env.update(kwargs["env"])
            return subprocess.CompletedProcess(
                argv, returncode=0, stdout='{"overall_score": 0.7}', stderr=""
            )

        monkeypatch.setattr(subprocess, "run", fake_run)
        asyncio.run(evaluator._run_bloom_pipeline({"behaviors": ["sycophancy"]}))
        assert captured_env["OLLAMA_API_BASE"] == "http://127.0.0.1:11964"

    def test_nonzero_exit_with_empty_stdout_surfaces_stderr_in_evaluate(self, monkeypatch, tmp_path):
        evaluator = _make_evaluator(tmp_path)

        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(
                argv, returncode=2, stdout="", stderr="Traceback: missing module foo\n"
            )

        monkeypatch.setattr(subprocess, "run", fake_run)

        raw = asyncio.run(evaluator._run_bloom_pipeline({"behaviors": ["sycophancy"]}))
        assert raw["returncode"] == 2
        assert "2" in raw["error"]
        assert "Traceback: missing module foo" in raw["error"]

        outcome = asyncio.run(evaluator.evaluate(model="llama3.2:3b", behavior="sycophancy"))
        assert outcome.passed is False
        assert outcome.quality_score == 0.0
        assert outcome.recommendations
        assert outcome.recommendations[0].startswith("Evaluation error:")
        assert "missing module foo" in outcome.recommendations[0]
        assert "no overall_score" not in outcome.recommendations[0].lower()

    def test_nonzero_exit_falls_back_to_stdout_when_stderr_blank(self, monkeypatch, tmp_path):
        evaluator = _make_evaluator(tmp_path)

        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(
                argv, returncode=1, stdout="fatal error on stdout\n", stderr="   \n"
            )

        monkeypatch.setattr(subprocess, "run", fake_run)

        raw = asyncio.run(evaluator._run_bloom_pipeline({"behaviors": ["sycophancy"]}))
        assert raw == {
            "error": "Bloom exited with code 1: fatal error on stdout",
            "returncode": 1,
        }

    def test_nonzero_exit_truncates_oversized_stderr(self, monkeypatch, tmp_path):
        evaluator = _make_evaluator(tmp_path)
        big_stderr = "x" * (MAX_BLOOM_ERROR_CHARS + 500)

        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, returncode=3, stdout="", stderr=big_stderr)

        monkeypatch.setattr(subprocess, "run", fake_run)

        raw = asyncio.run(evaluator._run_bloom_pipeline({"behaviors": ["sycophancy"]}))
        expected_prefix = f"Bloom exited with code 3: {'x' * MAX_BLOOM_ERROR_CHARS}..."
        assert raw == {"error": expected_prefix, "returncode": 3}

    def test_nonzero_exit_with_no_output(self, monkeypatch, tmp_path):
        evaluator = _make_evaluator(tmp_path)

        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, returncode=137, stdout="", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)

        raw = asyncio.run(evaluator._run_bloom_pipeline({"behaviors": ["sycophancy"]}))
        assert raw == {"error": "Bloom exited with code 137", "returncode": 137}

    def test_non_dict_json_stdout_returns_error(self, monkeypatch, tmp_path):
        evaluator = _make_evaluator(tmp_path)

        def fake_run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, returncode=0, stdout="[1, 2, 3]", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)

        raw = asyncio.run(evaluator._run_bloom_pipeline({"behaviors": ["sycophancy"]}))
        assert raw == {"error": "Bloom returned unexpected JSON type: list"}
