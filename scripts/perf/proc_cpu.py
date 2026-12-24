#!/usr/bin/env python3
"""Process-tree CPU accounting for hybrid CPU+GPU benches.

FreeBSD `ps` TIME is the portable source on angel. CPU-seconds per generated
token is the offload metric: a CPU+GPU config can win by freeing CPU even when
median tok/s is close to the CPU-only baseline.
"""
from __future__ import annotations

import subprocess
import time
from typing import Optional

PS_BIN = "/bin/ps"


def parse_ps_time(text: str) -> float:
    """Parse FreeBSD/Linux ps TIME (`[[dd-]hh:]mm:ss[.ss]`) into seconds."""
    raw = (text or "").strip()
    if not raw:
        return 0.0
    days = 0
    if "-" in raw:
        day_s, raw = raw.split("-", 1)
        days = int(day_s)
    parts = raw.split(":")
    if not parts or any(p == "" for p in parts):
        raise ValueError(f"bad ps TIME {text!r}")
    nums = [float(p) for p in parts]
    if len(nums) == 1:
        sec = nums[0]
    elif len(nums) == 2:
        sec = nums[0] * 60.0 + nums[1]
    elif len(nums) == 3:
        sec = nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]
    else:
        raise ValueError(f"bad ps TIME {text!r}")
    return days * 86400.0 + sec


def _ps_rows() -> list[tuple[int, int, float]]:
    out = subprocess.check_output(
        [PS_BIN, "-ax", "-o", "pid=", "-o", "ppid=", "-o", "time="],
        text=True,
    )
    rows = []
    for line in out.splitlines():
        bits = line.split()
        if len(bits) < 3:
            continue
        try:
            rows.append((int(bits[0]), int(bits[1]), parse_ps_time(bits[2])))
        except ValueError:
            continue
    return rows


def tree_cpu_seconds(root_pid: int) -> float:
    """Sum CPU TIME of root_pid and every descendant."""
    if not root_pid:
        return 0.0
    rows = _ps_rows()
    children: dict[int, list[int]] = {}
    cpu = {}
    for pid, ppid, cput in rows:
        cpu[pid] = cput
        children.setdefault(ppid, []).append(pid)
    total = 0.0
    stack = [int(root_pid)]
    seen = set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        total += cpu.get(pid, 0.0)
        stack.extend(children.get(pid, ()))
    return total


def listen_pid(port: int) -> Optional[int]:
    """Best-effort PID listening on TCP port (FreeBSD sockstat)."""
    try:
        out = subprocess.check_output(
            ["sockstat", "-4", "-l", "-p", str(int(port))],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    for line in out.splitlines()[1:]:
        bits = line.split()
        if len(bits) >= 3 and bits[2].isdigit():
            return int(bits[2])
    return None


class CpuSpan:
    """Measure process-tree CPU seconds across a request."""

    def __init__(self, root_pid: Optional[int]):
        self.root_pid = int(root_pid) if root_pid else 0
        self.t0 = 0.0
        self.cpu0 = 0.0
        self.wall_s = 0.0
        self.cpu_s = 0.0

    def __enter__(self) -> "CpuSpan":
        self.t0 = time.time()
        self.cpu0 = tree_cpu_seconds(self.root_pid) if self.root_pid else 0.0
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.wall_s = max(time.time() - self.t0, 1e-6)
        cpu1 = tree_cpu_seconds(self.root_pid) if self.root_pid else 0.0
        self.cpu_s = max(cpu1 - self.cpu0, 0.0)

    def metrics(self, predicted_n=None) -> dict:
        n = float(predicted_n) if predicted_n else 0.0
        cpu_pct = 100.0 * self.cpu_s / self.wall_s if self.wall_s else None
        per_tok = (self.cpu_s / n) if n else None
        return {
            "cpu_s": round(self.cpu_s, 3),
            "cpu_pct": round(cpu_pct, 1) if cpu_pct is not None else None,
            "cpu_s_per_tok": round(per_tok, 4) if per_tok is not None else None,
        }


def attach_cpu(row: dict, span: CpuSpan) -> dict:
    row.update(span.metrics(row.get("predicted_n")))
    return row


def score_hybrid(
    baseline: dict,
    candidate: dict,
    *,
    tps_floor: float = 0.95,
    cpu_drop: float = 0.05,
    tps_noise: float = 0.03,
) -> dict:
    """Classify a CPU+GPU result against a CPU-only (or prior hybrid) baseline.

    Latency win: median gen tok/s up by more than noise.
    CPU-offload win: CPU-seconds per generated token down by `cpu_drop`,
    pass rate not worse, and tok/s at least `tps_floor` of baseline.
    """
    base_tps = baseline.get("median_gen_tps")
    cand_tps = candidate.get("median_gen_tps")
    base_cpu = baseline.get("median_cpu_s_per_tok")
    cand_cpu = candidate.get("median_cpu_s_per_tok")
    base_pass = baseline.get("pass")
    cand_pass = candidate.get("pass")
    pass_ok = True
    if base_pass is not None and cand_pass is not None:
        pass_ok = cand_pass >= base_pass

    latency_win = bool(
        pass_ok and base_tps and cand_tps and cand_tps > base_tps * (1.0 + tps_noise)
    )
    cpu_win = bool(
        pass_ok
        and base_cpu
        and cand_cpu
        and cand_cpu <= base_cpu * (1.0 - cpu_drop)
        and base_tps
        and cand_tps
        and cand_tps >= base_tps * tps_floor
    )
    if latency_win and cpu_win:
        label = "both"
    elif latency_win:
        label = "latency"
    elif cpu_win:
        label = "cpu"
    else:
        label = "neither"
    return {
        "pass_ok": pass_ok,
        "latency_win": latency_win,
        "cpu_win": cpu_win,
        "hybrid_win": latency_win or cpu_win,
        "win": label,
    }
