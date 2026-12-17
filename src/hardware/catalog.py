"""Approximate Q4 GGUF sizes for hardware-aware model recommendations.

Sizes are on-disk estimates for a typical Q4_K_M GGUF, not a guarantee of
runtime memory. Apple Silicon unified memory and discrete VRAM still need
headroom for context and the OS.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

# q4_gb is an approximate Q4_K_M GGUF on-disk size.
CATALOG: List[Dict[str, Any]] = [
    {
        "id": "llama3.2:1b",
        "q4_gb": 0.8,
        "params": "1B",
        "use_cases": ["general", "chat", "summarise"],
    },
    {
        "id": "llama3.2:3b",
        "q4_gb": 2.0,
        "params": "3B",
        "use_cases": ["general", "chat", "summarise"],
    },
    {
        "id": "phi3:mini",
        "q4_gb": 2.2,
        "params": "3.8B",
        "use_cases": ["general", "chat"],
    },
    {
        "id": "qwen2.5-coder:3b",
        "q4_gb": 2.0,
        "params": "3B",
        "use_cases": ["coding"],
    },
    {
        "id": "mistral:7b",
        "q4_gb": 4.4,
        "params": "7B",
        "use_cases": ["general", "chat", "summarise"],
    },
    {
        "id": "llama3.1:8b",
        "q4_gb": 4.9,
        "params": "8B",
        "use_cases": ["general", "chat", "summarise"],
    },
    {
        "id": "qwen2.5:7b",
        "q4_gb": 4.7,
        "params": "7B",
        "use_cases": ["general", "coding", "chat"],
    },
    {
        "id": "qwen2.5-coder:7b",
        "q4_gb": 4.7,
        "params": "7B",
        "use_cases": ["coding"],
    },
    {
        "id": "deepseek-coder:6.7b",
        "q4_gb": 4.1,
        "params": "6.7B",
        "use_cases": ["coding"],
    },
    {
        "id": "gemma2:9b",
        "q4_gb": 5.5,
        "params": "9B",
        "use_cases": ["general", "chat"],
    },
    {
        "id": "qwen2.5:14b",
        "q4_gb": 9.0,
        "params": "14B",
        "use_cases": ["general", "coding", "research"],
    },
    {
        "id": "qwen2.5:32b",
        "q4_gb": 20.0,
        "params": "32B",
        "use_cases": ["research", "coding"],
    },
    {
        "id": "llama3.1:70b",
        "q4_gb": 40.0,
        "params": "70B",
        "use_cases": ["research"],
    },
]

_PARAM_RE = re.compile(r"(?P<n>\d+(?:\.\d+)?)[bB]\b")

# Rough Q4 GB from a parameter count in the model name, when the id is not in CATALOG.
_PARAM_TO_Q4 = (
    (70.0, 40.0),
    (32.0, 20.0),
    (14.0, 9.0),
    (13.0, 8.0),
    (9.0, 5.5),
    (8.0, 4.9),
    (7.0, 4.5),
    (3.0, 2.0),
    (1.0, 0.8),
)


# Quantisation weight multipliers relative to Q4_K_M on-disk/resident size.
_MLX_TIERS = (
    ("8-bit MLX", "mlx", 1.75),
    ("6-bit MLX", "mlx", 1.35),
    ("4-bit MLX", "mlx", 0.95),
)
_GGUF_TIERS = (
    ("Q8_0", "gguf", 1.80),
    ("Q6_K", "gguf", 1.38),
    ("Q4_K_M", "gguf", 1.00),
)

# Conservative FP16 GQA KV-cache GB per 1024 context tokens by parameter scale.
_KV_GB_PER_1K = (
    (4.0, 0.06),
    (9.0, 0.12),
    (16.0, 0.20),
    (35.0, 0.32),
    (float("inf"), 0.50),
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def static_memory_budget_gb(profile: Dict[str, Any]) -> float:
    """Theoretical safe load from total capacity alone.

    Apple unified memory: about 60% of total RAM.
    Discrete VRAM: about 85% of reported VRAM.
    Other systems: about 50% of system RAM.
    """
    raw_ram = profile.get("ram_gb")
    ram = float(raw_ram) if _is_number(raw_ram) else 0.0
    vram = profile.get("vram_gb")
    unified = bool(profile.get("unified_memory"))
    if unified and ram > 0:
        return round(ram * 0.60, 1)
    if _is_number(vram) and vram > 0:
        return round(float(vram) * 0.85, 1)
    if ram > 0:
        return round(ram * 0.50, 1)
    return 0.0


def live_memory_budget_gb(profile: Dict[str, Any]) -> float:
    """Safe model memory budget factoring live available headroom and pressure.

    Discrete VRAM is independent of host RAM and uses the static VRAM budget.
    When live ``available_ram_gb`` is absent (for example static fixtures), this
    falls back to ``static_memory_budget_gb(profile)``.
    """
    static_budget = static_memory_budget_gb(profile)
    unified = bool(profile.get("unified_memory"))
    vram = profile.get("vram_gb")
    if not unified and _is_number(vram) and vram > 0:
        return static_budget

    avail = profile.get("available_ram_gb")
    if not _is_number(avail):
        return static_budget
    if avail <= 0:
        return 0.0

    pressure = str(profile.get("memory_pressure") or "unknown").lower()
    if pressure == "critical":
        factor = 0.55
    elif pressure == "warn":
        factor = 0.70
    else:
        factor = 0.80 if unified else 0.75

    live_cap = round(float(avail) * factor, 1)
    if static_budget > 0:
        return round(min(static_budget, live_cap), 1)
    return live_cap


def memory_budget_gb(profile: Dict[str, Any]) -> float:
    """Safe load for a Q4 model, clamped to live available headroom when known."""
    return live_memory_budget_gb(profile)


def estimate_params_b(model_id: str) -> Optional[float]:
    """Return an approximate parameter count in billions for a model id."""
    lowered = (model_id or "").strip().lower()
    for entry in CATALOG:
        if entry["id"] == lowered or entry["id"].split(":")[0] == lowered:
            match = _PARAM_RE.search(str(entry.get("params") or ""))
            if match:
                return float(match.group("n"))
    match = _PARAM_RE.search(lowered)
    if match:
        return float(match.group("n"))
    q4 = estimate_q4_gb(model_id)
    if q4 is not None:
        return round(q4 / 0.6, 1)
    return None


def estimate_kv_cache_gb(params_b: Optional[float], context_tokens: int) -> float:
    """Estimate FP16 KV-cache footprint in GB for a GQA model at context_tokens."""
    scale = float(params_b) if params_b and params_b > 0 else 7.0
    rate = 0.50
    for ceiling, per_1k in _KV_GB_PER_1K:
        if scale <= ceiling:
            rate = per_1k
            break
    return round(rate * (max(context_tokens, 0) / 1024.0), 2)


def advise_quantisation(
    model_id: str,
    budget_gb: float,
    profile: Dict[str, Any],
) -> Dict[str, Any]:
    """Recommend MLX or GGUF quantisation tier plus estimated KV-cache footprint."""
    q4_gb = estimate_q4_gb(model_id) or 2.0
    params_b = estimate_params_b(model_id)
    if params_b is None:
        params_b = round(q4_gb / 0.6, 1)
    kv_4k = estimate_kv_cache_gb(params_b, 4096)
    kv_8k = estimate_kv_cache_gb(params_b, 8192)
    kv_16k = estimate_kv_cache_gb(params_b, 16384)
    kv_32k = estimate_kv_cache_gb(params_b, 32768)

    apple_silicon = bool(profile.get("apple_silicon") or profile.get("unified_memory"))
    primary_tiers = _MLX_TIERS if apple_silicon else _GGUF_TIERS
    secondary_tiers = _GGUF_TIERS if apple_silicon else ()

    evaluated: List[Dict[str, Any]] = []
    for tier_name, fmt, mult in (*primary_tiers, *secondary_tiers):
        weights = round(q4_gb * mult, 1)
        exact_total_8k = weights + kv_8k
        evaluated.append(
            {
                "tier": tier_name,
                "format": fmt,
                "weights_gb": weights,
                "total_8k_gb": round(exact_total_8k, 1),
                "fits": exact_total_8k <= budget_gb,
            }
        )

    primary_eval = evaluated[: len(primary_tiers)]
    chosen = next((t for t in primary_eval if t["fits"]), primary_eval[-1])
    weights_gb = float(chosen["weights_gb"])
    headroom_after_8k = round(budget_gb - (weights_gb + kv_8k), 1)

    if weights_gb + kv_32k <= budget_gb:
        safe_max_context = "32k"
    elif weights_gb + kv_16k <= budget_gb:
        safe_max_context = "16k"
    elif weights_gb + kv_8k <= budget_gb:
        safe_max_context = "8k"
    elif weights_gb + kv_4k <= budget_gb:
        safe_max_context = "4k"
    else:
        safe_max_context = "4k (tight)"

    pressure = str(profile.get("memory_pressure") or "unknown").lower()
    is_discrete = (
        not bool(profile.get("unified_memory"))
        and _is_number(profile.get("vram_gb"))
        and float(profile["vram_gb"]) > 0
    )
    budget_label = (
        "VRAM budget"
        if is_discrete
        else ("live budget" if _is_number(profile.get("available_ram_gb")) else "memory budget")
    )
    if chosen["fits"]:
        note = (
            f"Use {chosen['tier']} (~{weights_gb:.1f} GB weights + ~{kv_8k:.2f} GB "
            f"KV cache at 8K context = ~{chosen['total_8k_gb']:.1f} GB total; "
            f"safe up to {safe_max_context} context within {budget_gb:.1f} GB {budget_label})."
        )
    elif safe_max_context == "4k":
        note = (
            f"Headroom is tight ({budget_gb:.1f} GB {budget_label}): {chosen['tier']} "
            f"needs ~{chosen['total_8k_gb']:.1f} GB at 8K context, but fits at 4K context "
            f"(~{round(weights_gb + kv_4k, 1):.1f} GB). Cap context to 4K or close memory-heavy apps."
        )
    else:
        note = (
            f"Headroom is tight ({budget_gb:.1f} GB {budget_label}): {chosen['tier']} "
            f"needs ~{chosen['total_8k_gb']:.1f} GB at 8K context (and ~{round(weights_gb + kv_4k, 1):.1f} GB "
            f"even at 4K). Close memory-heavy apps or pick a smaller model to avoid swap thrashing."
        )
    if apple_silicon and pressure in {"warn", "critical"}:
        note += f" Unified memory pressure is currently {pressure}."

    return {
        "recommended_format": chosen["format"],
        "recommended_tier": chosen["tier"],
        "estimated_weights_gb": weights_gb,
        "kv_cache_gb": {"4k": kv_4k, "8k": kv_8k, "16k": kv_16k, "32k": kv_32k},
        "total_footprint_8k_gb": chosen["total_8k_gb"],
        "headroom_after_8k_gb": headroom_after_8k,
        "safe_max_context": safe_max_context,
        "fits_with_8k_kv": bool(chosen["fits"]),
        "tiers": evaluated,
        "note": note,
    }


def estimate_q4_gb(model_id: str) -> Optional[float]:
    """Return a Q4 size estimate for a model id, or None if unknown."""
    lowered = (model_id or "").strip().lower()
    for entry in CATALOG:
        if entry["id"] == lowered or entry["id"].split(":")[0] == lowered:
            return float(entry["q4_gb"])
    match = _PARAM_RE.search(lowered)
    if not match:
        return None
    params = float(match.group("n"))
    for threshold, size in _PARAM_TO_Q4:
        if params >= threshold:
            return size
    return 0.8


def fits(model_id: str, budget_gb: float) -> Optional[bool]:
    size = estimate_q4_gb(model_id)
    if size is None:
        return None
    return size <= budget_gb


def recommend(
    profile: Dict[str, Any],
    use_case: str = "general",
    insights_models: Optional[Sequence[Dict[str, Any]]] = None,
    limit: int = 4,
) -> Dict[str, Any]:
    """Pick catalog models that fit the memory budget, boosted by recent use."""
    static_budget = static_memory_budget_gb(profile)
    budget = live_memory_budget_gb(profile)
    headroom_constrained = (
        profile.get("available_ram_gb") is not None and budget < static_budget
    )
    pressure = str(profile.get("memory_pressure") or "unknown")
    use = (use_case or "general").strip().lower()
    candidates = [dict(entry) for entry in CATALOG if entry["q4_gb"] <= budget]
    if not candidates:
        smallest = min(CATALOG, key=lambda e: e["q4_gb"])
        quant = advise_quantisation(smallest["id"], budget, profile)
        reason = (
            f"The memory budget is {budget:.1f} GB, which is tight even for a Q4 "
            f"{smallest['params']} model ({smallest['q4_gb']} GB). "
            f"{smallest['id']} is the smallest catalog entry."
        )
        if headroom_constrained:
            reason += (
                f" Live available headroom ({profile.get('available_ram_gb')} GB, "
                f"pressure: {pressure}) reduced the budget from {static_budget:.1f} GB."
            )
        return {
            "recommendation": smallest["id"],
            "fits": smallest["q4_gb"] <= budget,
            "budget_gb": budget,
            "static_budget_gb": static_budget,
            "live_budget_gb": budget,
            "headroom_constrained": headroom_constrained,
            "memory_pressure": pressure,
            "q4_gb": smallest["q4_gb"],
            "quantisation": quant,
            "alternatives": [],
            "reason": reason,
            "source": "hardware-catalog",
            "use_case": use,
            "candidates": [],
        }

    preferred = [c for c in candidates if use in c["use_cases"]]
    rest = [c for c in candidates if c not in preferred]
    ordered = preferred + rest

    used_fit: Optional[Dict[str, Any]] = None
    used_too_big: Optional[str] = None
    for item in insights_models or []:
        model_id = str(item.get("model_id") or item.get("id") or "").strip()
        if not model_id:
            continue
        size = estimate_q4_gb(model_id)
        if size is None:
            continue
        if size <= budget:
            used_fit = {
                "id": model_id,
                "q4_gb": size,
                "calls": item.get("calls"),
                "avg_tokens_per_sec": item.get("avg_tokens_per_sec"),
            }
            break
        if used_too_big is None:
            used_too_big = model_id

    pick = dict(ordered[0])
    source = "hardware-catalog"
    if used_fit:
        pick = {
            "id": used_fit["id"],
            "q4_gb": used_fit["q4_gb"],
            "params": used_fit["id"],
            "use_cases": [use],
        }
        source = "insights+hardware"
        # Keep the catalog head as an alternative if it differs.
        if ordered and ordered[0]["id"] != used_fit["id"]:
            ordered = [c for c in ordered if c["id"] != used_fit["id"]]

    alternatives = [c["id"] for c in ordered[:limit] if c["id"] != pick["id"]][: max(limit - 1, 0)]
    memory_kind = "unified memory" if profile.get("unified_memory") else "system memory"
    if profile.get("vram_gb") and not profile.get("unified_memory"):
        memory_kind = "discrete VRAM"

    quant = advise_quantisation(pick["id"], budget, profile)
    reason_parts = [
        (
            f"A Q4 model should stay within about {budget:.1f} GB "
            f"({memory_kind} budget on this machine)."
        )
    ]
    if headroom_constrained:
        reason_parts.append(
            f"Live headroom ({profile.get('available_ram_gb')} GB available, "
            f"pressure: {pressure}) reduced the budget from {static_budget:.1f} GB "
            f"to avoid swap thrashing."
        )
    if used_fit:
        reason_parts.append(
            f"{used_fit['id']} is your most used recent model that still fits "
            f"(about {used_fit['q4_gb']} GB Q4)."
        )
    else:
        reason_parts.append(
            f"{pick['id']} is the best catalog match for use case '{use}' "
            f"(about {pick['q4_gb']} GB Q4)."
        )
    if used_too_big and not used_fit:
        reason_parts.append(
            f"{used_too_big} shows up in recent use but is larger than the budget, so it was skipped."
        )
    reason_parts.append(quant["note"])

    return {
        "recommendation": pick["id"],
        "fits": True,
        "budget_gb": budget,
        "static_budget_gb": static_budget,
        "live_budget_gb": budget,
        "headroom_constrained": headroom_constrained,
        "memory_pressure": pressure,
        "q4_gb": pick.get("q4_gb"),
        "quantisation": quant,
        "alternatives": alternatives,
        "reason": " ".join(reason_parts),
        "source": source,
        "use_case": use,
        "candidates": [
            {"id": c["id"], "q4_gb": c["q4_gb"], "params": c["params"]}
            for c in ordered[:limit]
        ],
    }
