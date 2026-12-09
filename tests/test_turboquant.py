import os
import subprocess
import sys

import pytest

from src import config, turboquant
from src.turboquant import BYTES_PER_VALUE, PROFILES, _kv_bytes

STATS = {
    "total_duration": 2_000_000_000,
    "load_duration": 100_000_000,
    "prompt_eval_count": 100,
    "prompt_eval_duration": 500_000_000,
    "eval_count": 50,
    "eval_duration": 1_000_000_000,
}


def saving_vs_fp16(kind: str) -> float:
    return round((1 - BYTES_PER_VALUE[kind] / BYTES_PER_VALUE["f16"]) * 100, 1)


class TestFormula:
    def test_matches_a_hand_calculation(self):
        # 1000 tokens x 2 (K and V) x 2048 (head_dim x kv_heads) x 48 layers x 2 bytes
        assert _kv_bytes(1000, 2.0) == 393_216_000

    def test_model_shape_is_configurable(self, monkeypatch):
        monkeypatch.setattr(config, "KV_LAYERS", 24)
        assert _kv_bytes(1000, 2.0) == 393_216_000 // 2

    def test_block_formats_include_their_scale_overhead(self):
        # ggml stores one fp16 scale per 32 values: q8_0 = 34 B, q4_0 = 18 B per block.
        assert BYTES_PER_VALUE["q8_0"] == 34 / 32
        assert BYTES_PER_VALUE["q4_0"] == 18 / 32
        assert BYTES_PER_VALUE["tq35"] == 3.5 / 8

    def test_real_savings_are_not_the_round_numbers_the_docs_used_to_claim(self):
        # Previously documented as -50% / -75% / -73%.
        assert saving_vs_fp16("q8_0") == 46.9
        assert saving_vs_fp16("q4_0") == 71.9
        assert saving_vs_fp16("tq35") == 78.1


class TestProfiles:
    @pytest.mark.parametrize(
        ("mode", "options"),
        [
            ("off", {}),
            ("standard", {"num_ctx": 4096, "num_batch": 256}),
            ("aggressive", {"num_ctx": 4096, "num_batch": 512}),
        ],
    )
    def test_options_per_profile(self, mode, options):
        turboquant.set_config(True, mode)
        assert turboquant.get_options() == options

    def test_options_are_a_copy(self):
        turboquant.set_config(True, "standard")
        turboquant.get_options()["num_ctx"] = 1
        assert PROFILES["standard"]["num_ctx"] == 4096

    def test_disabling_forces_the_off_profile(self):
        assert turboquant.set_config(False, "aggressive") == {"enabled": False, "mode": "off"}
        assert turboquant.get_options() == {}

    def test_unknown_profile_is_rejected_not_silently_turned_off(self):
        with pytest.raises(ValueError):
            turboquant.set_config(True, "bogus")


class TestRecord:
    def test_default_cache_type_claims_no_savings(self):
        """Profiles change num_ctx/num_batch only, so with an f16 server the saving is 0%."""
        record = turboquant.record_metric(STATS, "aggressive")
        assert record["kv_cache_type"] == "f16"
        assert record["memory_reduction"] == 0.0
        assert record["kv_bytes"] == record["kv_bytes_fp16"]

    @pytest.mark.parametrize("mode", list(PROFILES))
    def test_profile_does_not_change_the_estimate(self, mode):
        assert turboquant.record_metric(STATS, mode)["kv_bytes"] == _kv_bytes(150, 2.0)

    @pytest.mark.parametrize(("cache_type", "expected"), [("q8_0", 46.9), ("q4_0", 71.9)])
    def test_declared_server_cache_type_drives_the_estimate(
        self, monkeypatch, cache_type, expected
    ):
        monkeypatch.setattr(config, "KV_CACHE_TYPE", cache_type)
        assert turboquant.record_metric(STATS, "off")["memory_reduction"] == expected

    def test_what_if_covers_every_precision_in_descending_size(self):
        whatif = turboquant.record_metric(STATS, "off")["whatif_kv_bytes"]
        assert list(whatif) == ["f16", "q8_0", "q4_0", "tq35"]
        assert whatif["f16"] > whatif["q8_0"] > whatif["q4_0"] > whatif["tq35"]

    def test_timing_fields(self):
        record = turboquant.record_metric(STATS, "off")
        assert record["total_tokens"] == 150
        assert record["tokens_per_sec"] == 50.0  # 50 tokens in 1 s of decoding
        assert (record["total_ms"], record["load_ms"], record["prompt_eval_ms"]) == (
            2000.0,
            100.0,
            500.0,
        )

    def test_missing_timings_do_not_divide_by_zero(self):
        record = turboquant.record_metric({}, "off")
        assert record["tokens_per_sec"] == 0.0
        assert record["memory_reduction"] == 0.0

    def test_history_is_a_bounded_ring_buffer(self):
        for _ in range(60):
            turboquant.record_metric(STATS, "off")
        assert len(turboquant.get_metrics()) == 50

    def test_summary_groups_by_profile(self):
        turboquant.record_metric(STATS, "off")
        turboquant.record_metric(STATS, "off")
        turboquant.record_metric(STATS, "standard")
        summary = turboquant.get_summary()
        assert summary["off"]["count"] == 2
        assert summary["standard"]["count"] == 1
        assert summary["aggressive"] is None
        assert summary["off"]["avg_tokens_per_sec"] == 50.0


def test_an_unknown_kv_cache_type_fails_fast_at_startup():
    result = subprocess.run(
        [sys.executable, "-c", "import src.turboquant"],
        env={**os.environ, "KV_CACHE_TYPE": "bogus"},
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "KV_CACHE_TYPE must be one of" in result.stderr


def test_snapshot_returns_the_name_and_the_options_of_one_profile():
    turboquant.set_config(True, "aggressive")
    assert turboquant.snapshot() == ("aggressive", {"num_ctx": 4096, "num_batch": 512})

    turboquant.set_config(False, "aggressive")  # disabling falls back to "off"
    assert turboquant.snapshot() == ("off", {})


def test_snapshot_cannot_be_modified_into_the_profile_table():
    turboquant.set_config(True, "standard")
    turboquant.snapshot()[1]["num_ctx"] = 1
    assert turboquant.PROFILES["standard"]["num_ctx"] == 4096
