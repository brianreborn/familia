"""CPU-time parsing and hybrid win classification for CPU+GPU benches."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "perf"))

import proc_cpu  # noqa: E402


def test_parse_ps_time_formats():
    assert proc_cpu.parse_ps_time("0:00.04") == 0.04
    assert proc_cpu.parse_ps_time("1:12.52") == 72.52
    assert proc_cpu.parse_ps_time("4:20") == 260.0
    assert proc_cpu.parse_ps_time("03:39:30") == 3 * 3600 + 39 * 60 + 30
    assert proc_cpu.parse_ps_time("1-02:03:04") == 86400 + 2 * 3600 + 3 * 60 + 4


def test_tree_cpu_seconds_sees_busy_child():
    cpu0 = proc_cpu.tree_cpu_seconds(os.getpid())
    t_end = time.time() + 0.25
    x = 0
    while time.time() < t_end:
        x += 1
    cpu1 = proc_cpu.tree_cpu_seconds(os.getpid())
    assert x > 0
    assert cpu1 >= cpu0


def test_cpu_offload_counts_as_hybrid_win():
    base = {"pass": 5, "median_gen_tps": 14.05, "median_cpu_s_per_tok": 0.280}
    cand = {"pass": 5, "median_gen_tps": 14.10, "median_cpu_s_per_tok": 0.210}
    score = proc_cpu.score_hybrid(base, cand)
    assert score["cpu_win"] is True
    assert score["hybrid_win"] is True
    assert score["win"] == "cpu"


def test_latency_collapse_is_not_a_cpu_win():
    base = {"pass": 5, "median_gen_tps": 14.05, "median_cpu_s_per_tok": 0.280}
    cand = {"pass": 5, "median_gen_tps": 6.22, "median_cpu_s_per_tok": 0.200}
    score = proc_cpu.score_hybrid(base, cand)
    assert score["cpu_win"] is False
    assert score["hybrid_win"] is False
    assert score["win"] == "neither"


def test_latency_win_without_cpu_drop():
    base = {"pass": 5, "median_gen_tps": 14.05, "median_cpu_s_per_tok": 0.280}
    cand = {"pass": 5, "median_gen_tps": 16.53, "median_cpu_s_per_tok": 0.275}
    score = proc_cpu.score_hybrid(base, cand)
    assert score["latency_win"] is True
    assert score["cpu_win"] is False
    assert score["win"] == "latency"


def test_host_nonidle_pct_from_stat_ticks():
    s0 = (10000, 8000)
    s1 = (11000, 8400)
    assert proc_cpu.host_nonidle_pct(s0, s1) == 60.0


def test_cpu_pct_idle_equiv_scales_with_outside_load():
    assert proc_cpu.cpu_pct_idle_equiv(100.0, 50.0) == 200.0
    assert proc_cpu.cpu_pct_idle_equiv(80.0, 0.0) == 80.0


def test_host_contended_threshold():
    assert proc_cpu.host_contended(load_1m=5.0, host_nonidle_pct=10.0, cpus=4)
    assert not proc_cpu.host_contended(load_1m=1.0, host_nonidle_pct=10.0, cpus=4)
    assert proc_cpu.host_contended(load_1m=1.0, host_nonidle_pct=55.0, cpus=4)
