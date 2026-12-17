"""Hardware detection for local-model sizing.

macOS uses sysctl and system_profiler. Linux and Windows fall back to psutil
and, where present, nvidia-smi.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Sequence

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore

_APPLE_CHIP_RE = re.compile(r"\b(M[1-9]\s?(?:Pro|Max|Ultra|Extreme)?)\b", re.IGNORECASE)
_KNOWN_BINS = {
    "sysctl": ("/usr/sbin/sysctl", "/sbin/sysctl"),
    "system_profiler": ("/usr/sbin/system_profiler",),
    "vm_stat": ("/usr/bin/vm_stat",),
    "memory_pressure": ("/usr/bin/memory_pressure",),
    "nvidia-smi": ("/usr/bin/nvidia-smi", "/usr/local/bin/nvidia-smi"),
}
_VM_STAT_PAGE_SIZE_RE = re.compile(r"page size of (\d+) bytes", re.IGNORECASE)
_VM_STAT_LINE_RE = re.compile(r'^\s*"?([^:"]+?)"?\s*:\s*(\d+)')
_VM_STAT_KNOWN_KEYS = frozenset(
    {
        "pages free",
        "pages active",
        "pages inactive",
        "pages speculative",
        "pages wired down",
        "pages purgeable",
        "pages occupied by compressor",
    }
)
_SWAP_USED_RE = re.compile(r"used\s*=\s*(\d+(?:[.,]\d+)?)\s*([KMGTP])", re.IGNORECASE)
_MEM_PRESSURE_FREE_RE = re.compile(
    r"System-wide memory free percentage:\s*(\d+)%", re.IGNORECASE
)


def _binary(name: str) -> str:
    for candidate in _KNOWN_BINS.get(name, ()):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    found = shutil.which(name)
    if found:
        return found
    return name


def _run(argv: Sequence[str], timeout: float = 8.0) -> str:
    env = dict(os.environ)
    env["LC_NUMERIC"] = "C"
    try:
        completed = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def _sysctl(name: str) -> str:
    return _run([_binary("sysctl"), "-n", name])


def _int_or_none(value: str) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _bytes_to_gb(raw: Any) -> Optional[float]:
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    if number > 10_000:
        return round(number / (1024 ** 3), 1)
    return round(number, 1)


def _apple_generation(chip: str) -> Optional[str]:
    match = _APPLE_CHIP_RE.search(chip or "")
    if not match:
        return None
    token = re.sub(r"\s+", " ", match.group(1).strip())
    return token[0].upper() + token[1:]


def _parse_profiler_json(raw: str) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _default_page_size() -> int:
    try:
        size = int(os.sysconf("SC_PAGESIZE"))
        if size > 0:
            return size
    except (AttributeError, OSError, ValueError):
        pass
    return 4096


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parse_vm_stat(raw: str) -> Dict[str, float]:
    """Parse macOS `vm_stat` output into GB counters.

    Only emits counters whose backing keys were actually present in `vm_stat` so
    partial or non-standard output cannot zero out valid `psutil` measurements.
    """
    if not raw:
        return {}
    page_size = _default_page_size()
    size_match = _VM_STAT_PAGE_SIZE_RE.search(raw)
    if size_match:
        parsed_size = int(size_match.group(1))
        if parsed_size > 0:
            page_size = parsed_size

    pages: Dict[str, int] = {}
    for line in raw.splitlines():
        match = _VM_STAT_LINE_RE.match(line)
        if match:
            pages[match.group(1).strip().lower()] = int(match.group(2))

    if not any(k in pages for k in _VM_STAT_KNOWN_KEYS):
        return {}

    def _pages_gb(*keys: str) -> float:
        total_pages = sum(pages.get(k, 0) for k in keys)
        return round((total_pages * page_size) / (1024 ** 3), 1)

    result: Dict[str, float] = {}
    if "pages free" in pages or "pages speculative" in pages:
        result["free_gb"] = _pages_gb("pages free", "pages speculative")
    if "pages inactive" in pages:
        result["inactive_gb"] = _pages_gb("pages inactive")
    if "pages purgeable" in pages:
        result["purgeable_gb"] = _pages_gb("pages purgeable")
    if "pages wired down" in pages:
        result["wired_gb"] = _pages_gb("pages wired down")
    if "pages occupied by compressor" in pages:
        result["compressed_gb"] = _pages_gb("pages occupied by compressor")
    # Match psutil._psosx.virtual_memory() available calculation (free + inactive
    # + speculative) without double-counting XNU purgeable pages.
    if "pages free" in pages or "pages inactive" in pages:
        result["reclaimable_gb"] = _pages_gb("pages free", "pages speculative", "pages inactive")
    return result


def _parse_swap_usage(raw: str) -> Optional[float]:
    """Parse macOS `sysctl -n vm.swapusage` used swap in GB (locale-safe)."""
    if not raw:
        return None
    match = _SWAP_USED_RE.search(raw)
    if not match:
        return None
    try:
        amount = float(match.group(1).replace(",", "."))
    except ValueError:
        return None
    unit = match.group(2).upper()
    multipliers = {
        "K": 1.0 / (1024.0 * 1024.0),
        "M": 1.0 / 1024.0,
        "G": 1.0,
        "T": 1024.0,
        "P": 1024.0 * 1024.0,
    }
    return round(amount * multipliers.get(unit, 1.0), 1)


def _parse_memory_pressure_free_percent(raw: str) -> Optional[int]:
    """Parse macOS `memory_pressure -Q` free percentage."""
    if not raw:
        return None
    match = _MEM_PRESSURE_FREE_RE.search(raw)
    if not match:
        return None
    return max(0, min(100, int(match.group(1))))


def _classify_memory_pressure(
    ram_gb: Optional[float],
    available_ram_gb: Optional[float],
    swap_used_gb: Optional[float] = None,
    free_percent: Optional[int] = None,
    compressed_ram_gb: Optional[float] = None,
) -> str:
    """Classify live memory pressure as normal, warn, critical, or unknown."""
    if available_ram_gb is not None and available_ram_gb <= 0:
        return "critical"
    if available_ram_gb is None and free_percent is None:
        return "unknown"

    avail_ratio: Optional[float] = None
    if ram_gb is not None and ram_gb > 0 and available_ram_gb is not None:
        avail_ratio = available_ram_gb / ram_gb

    if free_percent is not None and free_percent <= 15:
        return "critical"
    if avail_ratio is not None and avail_ratio < 0.15:
        return "critical"
    if (
        swap_used_gb is not None
        and swap_used_gb >= 4.0
        and avail_ratio is not None
        and avail_ratio < 0.25
    ):
        return "critical"

    if free_percent is not None and free_percent <= 30:
        return "warn"
    if avail_ratio is not None and avail_ratio < 0.30:
        return "warn"
    if swap_used_gb is not None and swap_used_gb >= 1.0:
        return "warn"
    if (
        ram_gb is not None
        and ram_gb > 0
        and compressed_ram_gb is not None
        and (compressed_ram_gb / ram_gb) >= 0.35
    ):
        return "warn"
    if avail_ratio is None and free_percent is None:
        return "unknown"
    return "normal"


def _detect_live_memory_macos(ram_gb: Optional[float]) -> Dict[str, Any]:
    """Inspect live macOS memory headroom, wired/compressed pages, swap, and pressure."""
    available_ram_gb: Optional[float] = None
    used_ram_gb: Optional[float] = None
    wired_ram_gb: Optional[float] = None
    compressed_ram_gb: Optional[float] = None
    swap_used_gb: Optional[float] = None
    sources: List[str] = []

    if psutil is not None:
        try:
            vm = psutil.virtual_memory()
        except Exception:
            vm = None
        if vm is not None:
            raw_avail = getattr(vm, "available", None)
            if _is_number(raw_avail) and raw_avail >= 0:
                available_ram_gb = round(float(raw_avail) / (1024 ** 3), 1)
            raw_used = getattr(vm, "used", None)
            if _is_number(raw_used) and raw_used >= 0:
                used_ram_gb = round(float(raw_used) / (1024 ** 3), 1)
            raw_wired = getattr(vm, "wired", None)
            if _is_number(raw_wired) and raw_wired >= 0:
                wired_ram_gb = round(float(raw_wired) / (1024 ** 3), 1)
            if any(x is not None for x in (available_ram_gb, used_ram_gb, wired_ram_gb)):
                sources.append("psutil")

    vm_stat = _parse_vm_stat(_run([_binary("vm_stat")], timeout=4.0))
    if vm_stat:
        sources.append("vm_stat")
        if "wired_gb" in vm_stat:
            wired_ram_gb = vm_stat["wired_gb"]
        if "compressed_gb" in vm_stat:
            compressed_ram_gb = vm_stat["compressed_gb"]
        if available_ram_gb is None and "reclaimable_gb" in vm_stat:
            available_ram_gb = vm_stat["reclaimable_gb"]
            if ram_gb is not None and used_ram_gb is None:
                used_ram_gb = round(max(0.0, ram_gb - available_ram_gb), 1)

    swap_used_gb = _parse_swap_usage(_sysctl("vm.swapusage"))
    if swap_used_gb is None and psutil is not None:
        try:
            raw_swap = getattr(psutil.swap_memory(), "used", None)
            if _is_number(raw_swap) and raw_swap >= 0:
                swap_used_gb = round(float(raw_swap) / (1024 ** 3), 1)
        except Exception:
            swap_used_gb = None

    free_percent = _parse_memory_pressure_free_percent(
        _run([_binary("memory_pressure"), "-Q"], timeout=3.0)
    )
    if free_percent is not None:
        sources.append("memory_pressure")

    pressure = _classify_memory_pressure(
        ram_gb=ram_gb,
        available_ram_gb=available_ram_gb,
        swap_used_gb=swap_used_gb,
        free_percent=free_percent,
        compressed_ram_gb=compressed_ram_gb,
    )
    return {
        "available_ram_gb": available_ram_gb,
        "used_ram_gb": used_ram_gb,
        "wired_ram_gb": wired_ram_gb,
        "compressed_ram_gb": compressed_ram_gb,
        "swap_used_gb": swap_used_gb,
        "memory_pressure": pressure,
        "memory_pressure_free_percent": free_percent,
        "_sources": sources,
    }


def _detect_live_memory_psutil(ram_gb: Optional[float]) -> Dict[str, Any]:
    """Inspect live memory headroom via psutil on Linux/Windows."""
    available_ram_gb: Optional[float] = None
    used_ram_gb: Optional[float] = None
    swap_used_gb: Optional[float] = None
    if psutil is not None:
        try:
            vm = psutil.virtual_memory()
        except Exception:
            vm = None
        if vm is not None:
            raw_avail = getattr(vm, "available", None)
            if _is_number(raw_avail) and raw_avail >= 0:
                available_ram_gb = round(float(raw_avail) / (1024 ** 3), 1)
            raw_used = getattr(vm, "used", None)
            if _is_number(raw_used) and raw_used >= 0:
                used_ram_gb = round(float(raw_used) / (1024 ** 3), 1)
        try:
            raw_swap = getattr(psutil.swap_memory(), "used", None)
            if _is_number(raw_swap) and raw_swap >= 0:
                swap_used_gb = round(float(raw_swap) / (1024 ** 3), 1)
        except Exception:
            pass

    pressure = _classify_memory_pressure(
        ram_gb=ram_gb,
        available_ram_gb=available_ram_gb,
        swap_used_gb=swap_used_gb,
    )
    return {
        "available_ram_gb": available_ram_gb,
        "used_ram_gb": used_ram_gb,
        "wired_ram_gb": None,
        "compressed_ram_gb": None,
        "swap_used_gb": swap_used_gb,
        "memory_pressure": pressure,
        "memory_pressure_free_percent": None,
    }


def _detect_macos() -> Dict[str, Any]:
    mem_bytes = _int_or_none(_sysctl("hw.memsize"))
    physical = _int_or_none(_sysctl("hw.physicalcpu"))
    logical = _int_or_none(_sysctl("hw.logicalcpu"))
    brand = _sysctl("machdep.cpu.brand_string")
    model = _sysctl("hw.model")
    profiler = _binary("system_profiler")
    hardware = _parse_profiler_json(_run([profiler, "SPHardwareDataType", "-json"]))
    displays = _parse_profiler_json(_run([profiler, "SPDisplaysDataType", "-json"]))

    hw_items = hardware.get("SPHardwareDataType") or []
    hw0 = hw_items[0] if hw_items and isinstance(hw_items[0], dict) else {}
    chip = str(hw0.get("chip_type") or hw0.get("cpu_type") or brand or "").strip()
    machine_name = str(hw0.get("machine_name") or hw0.get("machine_model") or model or "").strip()
    if not physical:
        cores = str(hw0.get("number_processors") or hw0.get("packages") or "")
        physical = _int_or_none(cores.split()[0]) if cores else None

    gpu = "unknown"
    vram_gb: Optional[float] = None
    disp_items = displays.get("SPDisplaysDataType") or []
    if disp_items and isinstance(disp_items[0], dict):
        gpu = str(disp_items[0].get("sppci_model") or disp_items[0].get("_name") or gpu)
        vram_raw = disp_items[0].get("spdisplays_vram") or disp_items[0].get("spdisplays_vram_shared")
        if isinstance(vram_raw, str):
            num = re.search(r"([\d.]+)", vram_raw)
            if num:
                amount = float(num.group(1))
                vram_gb = amount * 1024 if "MB" in vram_raw.upper() and amount > 16 else amount

    ram_gb = _bytes_to_gb(mem_bytes) if mem_bytes else None
    if ram_gb is None and psutil is not None:
        ram_gb = round(psutil.virtual_memory().total / (1024 ** 3), 1)

    arch = platform.machine()
    apple_silicon = arch in {"arm64", "aarch64"} or "Apple" in chip
    generation = _apple_generation(chip)
    unified = bool(apple_silicon)
    live = _detect_live_memory_macos(ram_gb)
    sources = ["sysctl", "system_profiler"]
    for extra in live.pop("_sources", []):
        if extra not in sources:
            sources.append(extra)

    return {
        "platform": "Darwin",
        "arch": arch,
        "chip": chip or brand or arch,
        "apple_silicon": apple_silicon,
        "apple_generation": generation,
        "cpu_cores_physical": physical or (psutil.cpu_count(logical=False) if psutil else None),
        "cpu_cores_logical": logical or (psutil.cpu_count(logical=True) if psutil else None),
        "ram_gb": ram_gb,
        "unified_memory": unified,
        "gpu": gpu if gpu != "unknown" else (chip or "Apple GPU" if apple_silicon else "unknown"),
        "vram_gb": None if unified else vram_gb,
        "machine": machine_name or model,
        "source": sources,
        **live,
    }


def _nvidia_vram_gb() -> Optional[float]:
    smi = _binary("nvidia-smi")
    raw = _run([smi, "--query-gpu=memory.total", "--format=csv,noheader,nounits"])
    if not raw:
        return None
    first = raw.splitlines()[0].strip()
    try:
        return round(float(first) / 1024.0, 1)
    except ValueError:
        return None


def _detect_psutil(system: str) -> Dict[str, Any]:
    ram_gb = None
    physical = None
    logical = None
    if psutil is not None:
        ram_gb = round(psutil.virtual_memory().total / (1024 ** 3), 1)
        physical = psutil.cpu_count(logical=False)
        logical = psutil.cpu_count(logical=True)
    vram = _nvidia_vram_gb()
    live = _detect_live_memory_psutil(ram_gb)
    return {
        "platform": system,
        "arch": platform.machine(),
        "chip": platform.processor() or platform.machine(),
        "apple_silicon": False,
        "apple_generation": None,
        "cpu_cores_physical": physical,
        "cpu_cores_logical": logical,
        "ram_gb": ram_gb,
        "unified_memory": False,
        "gpu": "NVIDIA" if vram else "unknown",
        "vram_gb": vram,
        "machine": platform.node(),
        "source": ["psutil"] + (["nvidia-smi"] if vram else []),
        **live,
    }


def detect_hardware(profile_runner=None) -> Dict[str, Any]:
    """Return a hardware profile dict. ``profile_runner`` is for tests."""
    del profile_runner
    system = platform.system()
    if system == "Darwin":
        profile = _detect_macos()
    else:
        profile = _detect_psutil(system)
    profile["memory_kind"] = (
        "unified" if profile.get("unified_memory") else ("discrete" if profile.get("vram_gb") else "system")
    )
    return profile


def get_hardware_profile() -> Dict[str, Any]:
    """Public helper used by the MCP tool and recommend_model."""
    return detect_hardware()
