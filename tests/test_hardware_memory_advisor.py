"""Platform-agnostic tests for live memory pressure and MLX/GGUF quantisation advice."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src import hardware as hw
from src.hardware.catalog import (
    advise_quantisation,
    estimate_kv_cache_gb,
    live_memory_budget_gb,
    memory_budget_gb,
    recommend,
    static_memory_budget_gb,
)
from src.server import recommend_model

SAMPLE_VM_STAT_16KB = """\
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     65536.
Pages active:                                  262144.
Pages inactive:                                196608.
Pages speculative:                               8192.
Pages wired down:                              196608.
Pages purgeable:                                 4096.
Pages occupied by compressor:                  131072.
"""


class TestMacOSMemoryParsers:
    def test_parse_vm_stat_16kb_apple_silicon_pages(self):
        parsed = hw._parse_vm_stat(SAMPLE_VM_STAT_16KB)
        # 65536 + 8192 = 73728 pages * 16384 = 1.125 GiB -> 1.1
        assert parsed["free_gb"] == 1.1
        # 196608 * 16384 = 3.0 GiB
        assert parsed["inactive_gb"] == 3.0
        assert parsed["wired_gb"] == 3.0
        # 131072 * 16384 = 2.0 GiB
        assert parsed["compressed_gb"] == 2.0
        # (65536 + 8192 + 196608) * 16384 = 4.125 GiB -> 4.1 (no double-counting purgeable)
        assert parsed["reclaimable_gb"] == 4.1

    def test_parse_vm_stat_4kb_intel_and_partial_output(self):
        intel_vm = (
            "Mach Virtual Memory Statistics: (page size of 4096 bytes)\n"
            "Pages free: 262144.\n"
            "Pages inactive: 262144.\n"
        )
        parsed = hw._parse_vm_stat(intel_vm)
        assert parsed["free_gb"] == 1.0
        assert parsed["inactive_gb"] == 1.0
        assert parsed["reclaimable_gb"] == 2.0
        assert "wired_gb" not in parsed
        assert "compressed_gb" not in parsed
        assert hw._parse_vm_stat("unrelated header: 123\n") == {}

    def test_parse_swap_usage_units_locales_and_malformed(self):
        assert (
            hw._parse_swap_usage(
                "total = 11264.00M  used = 9812.06M  free = 1451.94M  (encrypted)"
            )
            == 9.6
        )
        # Non-English macOS locale (fr_FR / de_DE comma decimals)
        assert (
            hw._parse_swap_usage(
                "total = 10240,00M  used = 8811,12M  free = 1428,88M  (encrypted)"
            )
            == 8.6
        )
        assert hw._parse_swap_usage("total = 4.00G  used = 1.50G  free = 2.50G") == 1.5
        assert hw._parse_swap_usage("used = 1.2.3M") is None
        assert hw._parse_swap_usage("used = .M") is None
        assert hw._parse_swap_usage("") is None

    def test_parse_memory_pressure_free_percent(self):
        sample = (
            "The system has 17179869184 (1048576 pages with a page size of 16384).\n"
            "System-wide memory free percentage: 43%\n"
        )
        assert hw._parse_memory_pressure_free_percent(sample) == 43
        assert hw._parse_memory_pressure_free_percent("unexpected output") is None

    def test_classify_memory_pressure_levels(self):
        assert hw._classify_memory_pressure(36.0, 24.0, swap_used_gb=0.0, free_percent=65) == "normal"
        assert hw._classify_memory_pressure(16.0, 4.0, swap_used_gb=2.0, free_percent=40) == "warn"
        assert hw._classify_memory_pressure(16.0, 3.2, swap_used_gb=8.0, free_percent=40) == "critical"
        assert hw._classify_memory_pressure(16.0, 8.0, swap_used_gb=0.0, free_percent=12) == "critical"
        assert hw._classify_memory_pressure(16.0, 1.5, swap_used_gb=0.0) == "critical"
        assert hw._classify_memory_pressure(None, 0.0, swap_used_gb=0.0) == "critical"
        assert hw._classify_memory_pressure(0.0, 0.0, swap_used_gb=0.0) == "critical"
        assert hw._classify_memory_pressure(None, 8.0, swap_used_gb=0.0) == "unknown"
        assert hw._classify_memory_pressure(16.0, None, swap_used_gb=None) == "unknown"


class TestMockedLiveDetection:
    def test_detect_live_memory_macos_with_mocked_binaries_and_psutil(self, monkeypatch):
        fake_psutil = SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=36 * (1024 ** 3),
                available=18 * (1024 ** 3),
                used=14 * (1024 ** 3),
                wired=5 * (1024 ** 3),
            ),
            swap_memory=lambda: SimpleNamespace(used=0),
        )
        monkeypatch.setattr(hw, "psutil", fake_psutil)
        monkeypatch.setattr(
            hw,
            "_run",
            lambda argv, timeout=8.0: (
                SAMPLE_VM_STAT_16KB
                if "vm_stat" in argv[0]
                else (
                    "System-wide memory free percentage: 58%"
                    if "memory_pressure" in argv[0]
                    else ""
                )
            ),
        )
        monkeypatch.setattr(
            hw,
            "_sysctl",
            lambda name: (
                "total = 2048.00M  used = 256.00M  free = 1792.00M"
                if name == "vm.swapusage"
                else ""
            ),
        )
        live = hw._detect_live_memory_macos(36.0)
        assert live["available_ram_gb"] == 18.0
        assert live["wired_ram_gb"] == 3.0
        assert live["compressed_ram_gb"] == 2.0
        assert live["swap_used_gb"] == 0.2
        assert live["memory_pressure_free_percent"] == 58
        assert live["memory_pressure"] == "normal"

    def test_detect_live_memory_macos_falls_back_to_vm_stat_without_psutil(self, monkeypatch):
        monkeypatch.setattr(hw, "psutil", None)
        monkeypatch.setattr(
            hw,
            "_run",
            lambda argv, timeout=8.0: SAMPLE_VM_STAT_16KB if "vm_stat" in argv[0] else "",
        )
        monkeypatch.setattr(hw, "_sysctl", lambda _name: "")
        live = hw._detect_live_memory_macos(16.0)
        assert live["available_ram_gb"] == 4.1
        assert live["used_ram_gb"] == 11.9
        assert live["wired_ram_gb"] == 3.0
        assert live["compressed_ram_gb"] == 2.0
        assert live["memory_pressure"] == "warn"

    def test_partial_vm_stat_preserves_psutil_wired_gb(self, monkeypatch):
        fake_psutil = SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=36 * (1024 ** 3),
                available=20 * (1024 ** 3),
                used=16 * (1024 ** 3),
                wired=5 * (1024 ** 3),
            ),
            swap_memory=lambda: SimpleNamespace(used=0),
        )
        monkeypatch.setattr(hw, "psutil", fake_psutil)
        monkeypatch.setattr(
            hw,
            "_run",
            lambda argv, timeout=8.0: (
                "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 65536.\n"
                if "vm_stat" in argv[0]
                else ""
            ),
        )
        monkeypatch.setattr(hw, "_sysctl", lambda _name: "")
        live = hw._detect_live_memory_macos(36.0)
        assert live["wired_ram_gb"] == 5.0
        assert live["compressed_ram_gb"] is None

    def test_detect_live_memory_psutil_linux_fallback(self, monkeypatch):
        fake_psutil = SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=32 * (1024 ** 3),
                available=20 * (1024 ** 3),
                used=12 * (1024 ** 3),
            ),
            swap_memory=lambda: SimpleNamespace(used=0),
        )
        monkeypatch.setattr(hw, "psutil", fake_psutil)
        live = hw._detect_live_memory_psutil(32.0)
        assert live["available_ram_gb"] == 20.0
        assert live["wired_ram_gb"] is None
        assert live["compressed_ram_gb"] is None
        assert live["memory_pressure"] == "normal"


class TestHeadroomBudgetAndQuantisationAdvisor:
    def test_static_profile_without_live_ram_preserves_legacy_budget(self):
        profile = {"ram_gb": 36.0, "unified_memory": True}
        assert static_memory_budget_gb(profile) == 21.6
        assert live_memory_budget_gb(profile) == 21.6
        assert memory_budget_gb(profile) == 21.6

    def test_live_memory_pressure_clamps_unified_budget_to_prevent_swap(self):
        stressed_mac = {
            "chip": "Apple M3 Pro",
            "ram_gb": 36.0,
            "available_ram_gb": 6.0,
            "wired_ram_gb": 8.0,
            "compressed_ram_gb": 14.0,
            "swap_used_gb": 6.5,
            "memory_pressure": "critical",
            "unified_memory": True,
            "apple_silicon": True,
        }
        # Static would be 21.6 GB; critical live cap is 6.0 * 0.55 = 3.3 GB.
        assert static_memory_budget_gb(stressed_mac) == 21.6
        assert live_memory_budget_gb(stressed_mac) == 3.3
        rec = recommend(stressed_mac, use_case="coding")
        assert rec["headroom_constrained"] is True
        assert rec["budget_gb"] == 3.3
        assert rec["q4_gb"] <= 3.3
        assert rec["quantisation"]["recommended_format"] == "mlx"
        assert "swap thrashing" in rec["reason"] or "Live headroom" in rec["reason"]

    def test_discrete_gpu_ignores_host_ram_clamp(self):
        linux_gpu = {
            "ram_gb": 32.0,
            "available_ram_gb": 4.0,
            "memory_pressure": "critical",
            "vram_gb": 16.0,
            "unified_memory": False,
            "apple_silicon": False,
        }
        assert live_memory_budget_gb(linux_gpu) == 13.6
        quant = advise_quantisation("qwen2.5:7b", 13.6, linux_gpu)
        assert quant["recommended_format"] == "gguf"
        assert quant["recommended_tier"] == "Q8_0"
        assert quant["fits_with_8k_kv"] is True
        assert all(t["format"] == "gguf" for t in quant["tiers"])

    def test_apple_silicon_quantisation_selects_highest_safe_mlx_tier_and_kv_cache(self):
        healthy_mac = {
            "chip": "Apple M4 Max",
            "ram_gb": 64.0,
            "available_ram_gb": 48.0,
            "memory_pressure": "normal",
            "unified_memory": True,
            "apple_silicon": True,
        }
        # 7B model (~4.7 GB Q4): 8-bit MLX ~8.2 GB + 0.96 GB 8K KV = ~9.2 GB fits 38.4 GB easily
        quant_high = advise_quantisation("qwen2.5:7b", 38.4, healthy_mac)
        assert quant_high["recommended_tier"] == "8-bit MLX"
        assert quant_high["safe_max_context"] == "32k"
        assert quant_high["kv_cache_gb"]["8k"] == estimate_kv_cache_gb(7.0, 8192)
        assert any(t["format"] == "gguf" for t in quant_high["tiers"])

        # Tighter budget (6.5 GB) for 7B model -> falls down to 4-bit MLX (~4.5 GB + 0.96 GB KV = ~5.5 GB)
        quant_mid = advise_quantisation("qwen2.5:7b", 6.5, healthy_mac)
        assert quant_mid["recommended_tier"] == "4-bit MLX"
        assert quant_mid["fits_with_8k_kv"] is True

    def test_recommend_model_tool_surfaces_live_memory_fields_and_quantisation(self, monkeypatch):
        profile = {
            "chip": "Apple M2 Pro",
            "ram_gb": 16.0,
            "available_ram_gb": 9.0,
            "wired_ram_gb": 3.1,
            "compressed_ram_gb": 1.8,
            "swap_used_gb": 0.4,
            "memory_pressure": "normal",
            "unified_memory": True,
            "apple_silicon": True,
            "apple_generation": "M2 Pro",
            "memory_kind": "unified",
        }
        monkeypatch.setattr("src.server._hardware_profile", lambda: profile)
        monkeypatch.setattr("src.analytics.get_insights_usage", lambda timeframe="30d": {"models": []})
        data = json.loads(recommend_model("coding"))
        assert data["hardware"]["available_ram_gb"] == 9.0
        assert data["hardware"]["wired_ram_gb"] == 3.1
        assert data["hardware"]["compressed_ram_gb"] == 1.8
        assert data["hardware"]["swap_used_gb"] == 0.4
        assert data["hardware"]["memory_pressure"] == "normal"
        assert data["quantisation"]["recommended_format"] == "mlx"
        assert set(data["quantisation"]["kv_cache_gb"].keys()) == {"4k", "8k", "16k", "32k"}

    def test_quantisation_fits_and_safe_max_context_stay_consistent_at_boundaries(self):
        apple = {"ram_gb": 16.0, "unified_memory": True, "apple_silicon": True}
        # llama3.2:3b: 4-bit MLX weights = 1.9, kv_8k = 0.48 -> exact total = 2.38
        q = advise_quantisation("llama3.2:3b", 2.38, apple)
        assert q["fits_with_8k_kv"] is True
        assert q["safe_max_context"] == "8k"

        q_under = advise_quantisation("llama3.2:3b", 2.37, apple)
        assert q_under["fits_with_8k_kv"] is False
        assert q_under["safe_max_context"] == "4k"

    def test_insights_model_downgraded_when_live_headroom_constrained(self):
        stressed = {
            "chip": "Apple M3 Pro",
            "ram_gb": 36.0,
            "available_ram_gb": 6.0,
            "memory_pressure": "critical",
            "unified_memory": True,
            "apple_silicon": True,
        }
        # 14B (~9.0 GB) fits static 21.6 GB, but exceeds live 3.3 GB budget.
        rec = recommend(
            stressed,
            use_case="coding",
            insights_models=[{"model_id": "qwen2.5:14b", "calls": 50}],
        )
        assert rec["recommendation"] != "qwen2.5:14b"
        assert rec["q4_gb"] <= 3.3
        assert "qwen2.5:14b" in rec["reason"]
