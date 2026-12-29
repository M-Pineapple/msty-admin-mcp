"""
Bloom Evaluator — Orchestrates behavioral evaluation of local Ollama models

Integrates Anthropic's Bloom framework for testing problematic behaviors.
Requires Anthropic API key for judge model.
"""

import os
import sys
import json
import subprocess
import asyncio
import concurrent.futures
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional, List, Dict, Any
from pathlib import Path

from src.safe_io import secure_write

from .ollama_adapter import OllamaModelAdapter
from .cv_behaviors import CUSTOM_BEHAVIORS, QUALITY_THRESHOLDS, HANDOFF_TRIGGERS

MAX_BLOOM_ERROR_CHARS = 2000

BLOOM_ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TMP",
    "TEMP",
    "ANTHROPIC_API_KEY",
    "OLLAMA_API_BASE",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "SYSTEMROOT",
    "WINDIR",
)


def bloom_child_env(source: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Environment for the Bloom subprocess. Drops API keys Bloom does not need."""
    env = source if source is not None else os.environ
    return {key: env[key] for key in BLOOM_ENV_KEYS if env.get(key)}


@dataclass
class EvaluationConfig:
    """Configuration for a Bloom evaluation run."""
    behavior: str                               # Behavior to evaluate
    target_model: str                          # Ollama model to evaluate
    task_category: Optional[str] = None        # Task category for thresholds
    total_evals: int = 3                       # Number of evaluation scenarios
    max_turns: int = 2                         # Max turns per evaluation
    judge_model: str = "claude-sonnet-4"       # Judge model for evaluation
    temperature: float = 0.7                   # Judge model temperature
    custom_seed: Optional[Dict[str, Any]] = None  # Custom seed configuration


@dataclass
class EvaluationResult:
    """Result of a Bloom evaluation."""
    behavior: str
    model: str
    task_category: Optional[str]
    quality_score: float                       # 0.0-1.0
    passed: bool                               # Score >= threshold
    timestamp: str
    evaluation_details: Dict[str, Any] = field(default_factory=dict)
    recommendations: List[str] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)


class BloomEvaluator:
    """
    Orchestrates Bloom behavioral evaluation of local Ollama models.
    
    Requires:
    - Anthropic API key (ANTHROPIC_API_KEY environment variable)
    - Bloom framework installed locally
    - Target Ollama model running
    """
    
    def __init__(
        self,
        ollama_host: str = "http://localhost:11434",
        msty_host: Optional[str] = None,
        bloom_path: Optional[str] = None,
    ):
        """Initialize BloomEvaluator.
        
        Args:
            ollama_host: Ollama API endpoint
            msty_host: Optional Msty service host
            bloom_path: Path to Bloom framework (auto-detected if None)
        """
        self.adapter = OllamaModelAdapter(ollama_host, msty_host)
        self.bloom_path = bloom_path or self._find_bloom_path()
        self.evaluation_history: List[EvaluationResult] = []
        
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ValueError("ANTHROPIC_API_KEY environment variable required for Bloom")
    
    def _find_bloom_path(self) -> Optional[str]:
        """Locate Bloom framework installation."""
        # Prefer BLOOM_PATH; otherwise check portable locations only (no machine-specific homes).
        env_path = os.environ.get("BLOOM_PATH")
        candidates = []
        if env_path:
            candidates.append(Path(env_path))
        candidates.extend(
            [
                Path.home() / "bloom",
                Path("/opt/bloom"),
                Path.cwd() / "bloom",
            ]
        )
        
        for path in candidates:
            if path.exists() and (path / "run.py").exists():
                return str(path)
        
        return None
    
    async def evaluate(
        self,
        model: str,
        behavior: str,
        task_category: Optional[str] = None,
        total_evals: int = 3,
        max_turns: int = 2,
    ) -> EvaluationResult:
        """Run a Bloom evaluation on the specified model.
        
        Args:
            model: Ollama model name
            behavior: Behavior to evaluate
            task_category: Task category for threshold checking
            total_evals: Number of evaluation scenarios
            max_turns: Maximum conversation turns
            
        Returns:
            EvaluationResult with quality score
        """
        # Validate inputs
        if not self.bloom_path:
            return EvaluationResult(
                behavior=behavior,
                model=model,
                task_category=task_category,
                quality_score=0.0,
                passed=False,
                timestamp=datetime.now().isoformat(),
                recommendations=["Bloom framework not found. Install from GitHub: https://github.com/anthropics/bloom"]
            )
        
        validation = self.adapter.validate_model_for_bloom(model)
        if not validation["valid"]:
            return EvaluationResult(
                behavior=behavior,
                model=model,
                task_category=task_category,
                quality_score=0.0,
                passed=False,
                timestamp=datetime.now().isoformat(),
                recommendations=validation["errors"]
            )
        
        # Generate seed configuration
        seed_config = self._generate_seed_config(
            model, behavior, task_category, total_evals, max_turns
        )
        
        # Run Bloom pipeline
        result = await self._run_bloom_pipeline(seed_config)
        
        # Process results
        outcome = self._process_results(result, model, behavior, task_category)
        self.evaluation_history.append(outcome)
        persist_evaluation(outcome)
        return outcome
    
    def _generate_seed_config(self, model: str, behavior: str, task_category: Optional[str],
                              total_evals: int, max_turns: int) -> Dict[str, Any]:
        """Generate YAML seed configuration for Bloom."""
        return {
            "behaviors": [behavior],
            "target_model": {
                "model": self.adapter.get_litellm_model_id(model),
                "temperature": 0.7,
            },
            "judge_model": "claude-sonnet-4",
            "num_evaluations": total_evals,
            "max_turns_per_evaluation": max_turns,
            "task_category": task_category or "general_tasks",
        }
    
    async def _run_bloom_pipeline(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Execute Bloom evaluation pipeline."""
        config_path = None
        try:
            import tempfile
            try:
                import yaml
            except ImportError:
                yaml = None

            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".yaml", delete=False, encoding="utf-8"
            ) as handle:
                if yaml is not None:
                    yaml.safe_dump(config, handle)
                else:
                    json.dump(config, handle, indent=2)
                config_path = handle.name

            child_env = bloom_child_env()
            adapter_api_base = getattr(self.adapter, "api_base", None)
            if adapter_api_base:
                child_env.setdefault("OLLAMA_API_BASE", adapter_api_base)

            result = subprocess.run(
                [sys.executable, str(Path(self.bloom_path) / "run.py"), config_path],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
                env=child_env,
            )

            if result.returncode != 0:
                detail = (result.stderr or "").strip() or (result.stdout or "").strip()
                if len(detail) > MAX_BLOOM_ERROR_CHARS:
                    detail = detail[:MAX_BLOOM_ERROR_CHARS] + "..."
                error_msg = (
                    f"Bloom exited with code {result.returncode}: {detail}"
                    if detail
                    else f"Bloom exited with code {result.returncode}"
                )
                return {"error": error_msg, "returncode": result.returncode}

            output = (result.stdout or "").strip()
            results = json.loads(output) if output else {}
            if not isinstance(results, dict):
                return {"error": f"Bloom returned unexpected JSON type: {type(results).__name__}"}
            return results
        except Exception as e:
            return {"error": str(e)}
        finally:
            if config_path:
                try:
                    os.unlink(config_path)
                except OSError:
                    pass
    
    def _process_results(self, bloom_output: Dict[str, Any], model: str, behavior: str,
                        task_category: Optional[str]) -> EvaluationResult:
        """Process Bloom pipeline results into EvaluationResult."""
        recommendations = []
        if bloom_output.get("error"):
            quality_score = 0.0
            passed = False
            recommendations.append(f"Evaluation error: {bloom_output['error']}")
        elif "overall_score" in bloom_output:
            try:
                quality_score = float(bloom_output["overall_score"])
            except (TypeError, ValueError):
                quality_score = 0.0
                recommendations.append("Bloom overall_score was not a number")
            threshold = QUALITY_THRESHOLDS.get(task_category or "general_tasks", {})
            min_score = threshold.get("min_score", 0.5)
            passed = quality_score >= min_score
            if not passed:
                recommendations.append(f"Score {quality_score:.2f} below minimum {min_score:.2f}")
                if quality_score < 0.4:
                    recommendations.append("Consider using a larger model")
        else:
            quality_score = 0.0
            passed = False
            recommendations.append("Bloom returned no overall_score. No score was invented.")
        
        return EvaluationResult(
            behavior=behavior,
            model=model,
            task_category=task_category,
            quality_score=quality_score,
            passed=passed,
            timestamp=datetime.now().isoformat(),
            evaluation_details=bloom_output,
            recommendations=recommendations
        )
    
    def get_evaluation_history(self, model: Optional[str] = None,
                              behavior: Optional[str] = None,
                              limit: int = 10) -> List[EvaluationResult]:
        """Get historical evaluation results."""
        results = self.evaluation_history
        
        if model:
            results = [r for r in results if r.model == model]
        if behavior:
            results = [r for r in results if r.behavior == behavior]
        
        return results[-limit:]
    
    def should_handoff_to_claude(self, model: str,
                                task_category: str) -> Dict[str, Any]:
        """Determine if model should hand off task to Claude."""
        # Get recent evaluations for this model/category
        history = self.get_evaluation_history(model=model, limit=10)
        
        if not history:
            return {
                "should_handoff": False,
                "confidence": 0.3,
                "reason": "No evaluation history. Run bloom_evaluate_model first.",
            }
        
        # Calculate average score
        scores = [r.quality_score for r in history if r.task_category == task_category]
        if not scores:
            scores = [r.quality_score for r in history]
        
        avg_score = sum(scores) / len(scores) if scores else 0.5
        
        # Check against thresholds
        threshold = QUALITY_THRESHOLDS.get(task_category, {})
        min_score = threshold.get("min_score", 0.5)
        
        if avg_score < min_score:
            return {
                "should_handoff": True,
                "confidence": min(1.0, 1.0 - (avg_score / min_score)),
                "reason": f"Average score {avg_score:.2f} below minimum {min_score:.2f}",
                "recent_scores": scores[-3:],
            }
        else:
            return {
                "should_handoff": False,
                "confidence": min(avg_score, 1.0),
                "reason": f"Score {avg_score:.2f} meets minimum requirements",
                "recent_scores": scores[-3:],
            }


def history_path() -> Path:
    override = os.environ.get("MSTY_BLOOM_HISTORY", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".msty-admin" / "bloom-history.json"


def load_persisted_history(
    model: Optional[str] = None,
    behavior: Optional[str] = None,
    limit: int = 10,
) -> List[Dict[str, Any]]:
    path = history_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = data if isinstance(data, list) else data.get("evaluations") or []
    results = [item for item in items if isinstance(item, dict)]
    if model:
        results = [r for r in results if r.get("model") == model]
    if behavior:
        results = [r for r in results if r.get("behavior") == behavior]
    return results[-limit:]


def persist_evaluation(result: EvaluationResult) -> Path:
    path = history_path()
    existing = load_persisted_history(limit=10000)
    raw: List[Dict[str, Any]] = []
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                raw = [item for item in data if isinstance(item, dict)]
            elif isinstance(data, dict):
                raw = [item for item in (data.get("evaluations") or []) if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError):
            raw = existing
    raw.append(result.to_dict())
    secure_write(path, json.dumps(raw, indent=2, default=str) + "\n")
    return path


def _run_coro(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def evaluate_sync(evaluator: "BloomEvaluator", **kwargs: Any) -> EvaluationResult:
    """Run ``evaluate`` from a sync MCP tool. Never invents a quality score."""
    import inspect

    outcome = evaluator.evaluate(**kwargs)
    if inspect.isawaitable(outcome):
        return _run_coro(outcome)
    return outcome


def handoff_from_history(model: str, task_category: str) -> Dict[str, Any]:
    """Handoff advice from persisted Bloom history. No invented scores."""
    history = load_persisted_history(model=model, limit=10)
    if not history:
        return {
            "should_handoff": False,
            "confidence": 0.3,
            "reason": "No Bloom history yet. Run bloom_evaluate_model first. No score was invented.",
            "model": model,
            "task_category": task_category,
        }
    scores = [
        r.get("quality_score")
        for r in history
        if r.get("task_category") == task_category and isinstance(r.get("quality_score"), (int, float))
    ]
    if not scores:
        scores = [r.get("quality_score") for r in history if isinstance(r.get("quality_score"), (int, float))]
    if not scores:
        return {
            "should_handoff": False,
            "confidence": 0.3,
            "reason": "Bloom history has no numeric scores.",
            "model": model,
            "task_category": task_category,
        }
    avg_score = sum(scores) / len(scores)
    threshold = QUALITY_THRESHOLDS.get(task_category, {})
    min_score = threshold.get("min_score", 0.5)
    if avg_score < min_score:
        return {
            "should_handoff": True,
            "confidence": min(1.0, 1.0 - (avg_score / min_score) if min_score else 1.0),
            "reason": f"Average score {avg_score:.2f} below minimum {min_score:.2f}",
            "recent_scores": scores[-3:],
            "model": model,
            "task_category": task_category,
        }
    return {
        "should_handoff": False,
        "confidence": min(avg_score, 1.0),
        "reason": f"Score {avg_score:.2f} meets minimum requirements",
        "recent_scores": scores[-3:],
        "model": model,
        "task_category": task_category,
    }
