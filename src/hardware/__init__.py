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
_SWAP_USED_RE = re.compile(r"used\s*=\s*([\d.]+)\s*([KMGTP])", re.IGNORECASE)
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
    try:
        completed = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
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


def _parse_vm_stat(raw: str) -> Dict[str, float]:
    """Parse macOS `vm_stat` output into GB counters."""
    if not raw:
        return {}
    page_size = 4096
    size_match = _VM_STAT_PAGE_SIZE_RE.search(raw)
    if size_match:
        page_size = int(size_match.group(1))

    pages: Dict[str, int] = {}
    for line in raw.splitlines():
        match = _VM_STAT_LINE_RE.match(line)
        if match:
            pages[match.group(1).strip().lower()] = int(match.group(2))

    if not pages:
        return {}

    def _pages_gb(*keys: str) -> float:
        total_pages = sum(pages.get(k, 0) for k in keys)
        return round((total_pages * page_size) / (1024 ** 3), 1)

    free_gb = _pages_gb("pages free", "pages speculative")
    inactive_gb = _pages_gb("pages inactive")
    purgeable_gb = _pages_gb("pages purgeable")
    wired_gb = _pages_gb("pages wired down")
    compressed_gb = _pages_gb("pages occupied by compressor")
    reclaimable_gb = round(
        (
            sum(
                pages.get(k, 0)
                for k in (
                    "pages free",
                    "pages speculative",
                    "pages inactive",
                    "pages purgeable",
                )
            )
            * page_size
        )
        / (1024 ** 3),
        1,
    )
    return {
        "free_gb": free_gb,
        "inactive_gb": inactive_gb,
        "purgeable_gb": purgeable_gb,
        "wired_gb": wired_gb,
        "compressed_gb": compressed_gb,
        "reclaimable_gb": reclaimable_gb,
    }


def _parse_swap_usage(raw: str) -> Optional[float]:
    """Parse macOS `sysctl -n vm.swapusage` used swap in GB."""
    if not raw:
        return None
    match = _SWAP_USED_RE.search(raw)
    if not match:
        return None
    amount = float(match.group(1))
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
    if available_ram_gb is None and free_percent is None:
        return "unknown"

    avail_ratio: Optional[float] = None
    if ram_gb and ram_gb > 0 and available_ram_gb is not None:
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
        ram_gb
        and ram_gb > 0
        and compressed_ram_gb is not None
        and (compressed_ram_gb / ram_gb) >= 0.35
    ):
        return "warn"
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
            available_ram_gb = round(float(vm.available) / (1024 ** 3), 1)
            used_ram_gb = round(float(vm.used) / (1024 ** 3), 1)
            raw_wired = getattr(vm, "wired", None)
            if isinstance(raw_wired, (int, float)) and raw_wired >= 0:
                wired_ram_gb = round(float(raw_wired) / (1024 ** 3), 1)
            sources.append("psutil")
        except Exception:
            pass

    vm_stat = _parse_vm_stat(_run([_binary("vm_stat")], timeout=4.0))
    if vm_stat:
        sources.append("vm_stat")
        wired_ram_gb = vm_stat.get("wired_gb", wired_ram_gb)
        compressed_ram_gb = vm_stat.get("compressed_gb")
        if available_ram_gb is None:
            available_ram_gb = vm_stat.get("reclaimable_gb")
            if ram_gb is not None and available_ram_gb is not None:
                used_ram_gb = round(max(0.0, ram_gb - available_ram_gb), 1)

    swap_used_gb = _parse_swap_usage(_sysctl("vm.swapusage"))
    if swap_used_gb is None and psutil is not None:
        try:
            swap_used_gb = round(float(psutil.swap_memory().used) / (1024 ** 3), 1)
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
            available_ram_gb = round(float(vm.available) / (1024 ** 3), 1)
            used_ram_gb = round(float(vm.used) / (1024 ** 3), 1)
        except Exception:
            pass
        try:
            swap_used_gb = round(float(psutil.swap_memory().used) / (1024 ** 3), 1)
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
