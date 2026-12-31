#!/usr/bin/env python3
"""Process-tree CPU accounting for hybrid CPU+GPU benches.

FreeBSD `ps` TIME is the portable source on angel. CPU-seconds per generated
token is the offload metric: a CPU+GPU config can win by freeing CPU even when
median tok/s is close to the CPU-only baseline.
"""
from __future__ import annotations

import os
import subprocess
import time
from typing import Optional

PS_BIN = "/bin/ps"
_STAT_CPU_PATHS = ("/proc/stat", "/compat/linux/proc/stat")


def nproc() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return int(os.cpu_count() or 1)


def read_cpu_ticks() -> Optional[tuple[int, int]]:
    """Return (total_jiffies, idle_jiffies) for the aggregate cpu line, or None."""
    for path in _STAT_CPU_PATHS:
        try:
            with open(path, encoding="ascii", errors="ignore") as f:
                for line in f:
                    if line.startswith("cpu "):
                        vals = [int(x) for x in line.split()[1:] if x.isdigit()]
                        if len(vals) < 4:
                            return None
                        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                        return sum(vals), idle
        except OSError:
            continue
    return None


def host_nonidle_pct(stat0: Optional[tuple[int, int]], stat1: Optional[tuple[int, int]]) -> Optional[float]:
    """Fraction of host CPU not idle between two /proc/stat samples."""
    if not stat0 or not stat1:
        return None
    dt = stat1[0] - stat0[0]
    di = stat1[1] - stat0[1]
    if dt <= 0:
        return None
    return 100.0 * (dt - di) / dt


def load_avg() -> tuple[Optional[float], Optional[float]]:
    try:
        la = os.getloadavg()
        return round(la[0], 2), round(la[1], 2)
    except (AttributeError, OSError):
        return None, None


def cpu_pct_idle_equiv(cpu_pct: Optional[float], host_busy_pct: Optional[float]) -> Optional[float]:
    """Raise tree cpu_pct toward an idle-host equivalent when other work stole wall time.

    Process-tree CPU-s/tok is unchanged; only utilization % is normalized. Outside load
    (Grok, agents, SSH) stretches wall time without adding llama CPU time, so raw cpu_pct
    understates demand. Divide by the idle fraction of the host during the span.
    """
    if cpu_pct is None:
        return None
    busy = float(host_busy_pct or 0.0)
    idle_frac = max(0.05, 1.0 - busy / 100.0)
    return round(cpu_pct / idle_frac, 1)


def host_contended(
    *,
    load_1m: Optional[float] = None,
    host_nonidle_pct: Optional[float] = None,
    cpus: Optional[int] = None,
) -> bool:
    cpus = cpus or nproc()
    if load_1m is not None and load_1m > max(1.0, cpus * 0.5):
        return True
    if host_nonidle_pct is not None and host_nonidle_pct > 40.0:
        return True
    return False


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
        self.stat0: Optional[tuple[int, int]] = None
        self.wall_s = 0.0
        self.cpu_s = 0.0
        self.host_nonidle_pct: Optional[float] = None
        self.load_1m: Optional[float] = None
        self.load_5m: Optional[float] = None

    def __enter__(self) -> "CpuSpan":
        self.t0 = time.time()
        self.cpu0 = tree_cpu_seconds(self.root_pid) if self.root_pid else 0.0
        self.stat0 = read_cpu_ticks()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.wall_s = max(time.time() - self.t0, 1e-6)
        cpu1 = tree_cpu_seconds(self.root_pid) if self.root_pid else 0.0
        self.cpu_s = max(cpu1 - self.cpu0, 0.0)
        stat1 = read_cpu_ticks()
        self.host_nonidle_pct = host_nonidle_pct(self.stat0, stat1)
        self.load_1m, self.load_5m = load_avg()

    def metrics(self, predicted_n=None) -> dict:
        n = float(predicted_n) if predicted_n else 0.0
        cpu_pct = 100.0 * self.cpu_s / self.wall_s if self.wall_s else None
        per_tok = (self.cpu_s / n) if n else None
        cpus = nproc()
        adj = cpu_pct_idle_equiv(cpu_pct, self.host_nonidle_pct)
        return {
            "cpu_s": round(self.cpu_s, 3),
            "cpu_pct": round(cpu_pct, 1) if cpu_pct is not None else None,
            "cpu_pct_adj": adj,
            "cpu_s_per_tok": round(per_tok, 4) if per_tok is not None else None,
            "host_nonidle_pct": round(self.host_nonidle_pct, 1) if self.host_nonidle_pct is not None else None,
            "load_1m": self.load_1m,
            "load_5m": self.load_5m,
            "nproc": cpus,
            "host_contended": host_contended(
                load_1m=self.load_1m,
                host_nonidle_pct=self.host_nonidle_pct,
                cpus=cpus,
            ),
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
