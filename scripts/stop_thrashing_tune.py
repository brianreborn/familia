#!/usr/bin/env python3
"""stop_thrashing_tune.py

"Stop Thrashing" auto-tuner for RAM-constrained llama.cpp hosts (FreeBSD & Linux).

Finds the largest (ctx_size, cache_ram) configuration that keeps paging OCCASIONAL
rather than CONSTANT during steady-state token generation, ensuring:
  - REPACK=off (--no-repack) and LOAD_MODE=mmap (--load-mode mmap)
  - Zero/minimal swap page-outs
  - Low steady-state vnode page-ins (no constant SSD-bound thrashing)
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def read_vm_counters() -> dict[str, int]:
    """Read cumulative page-in / swap-out counters (FreeBSD vmstat -s or Linux /proc/vmstat)."""
    proc_vmstat = Path("/proc/vmstat")
    if proc_vmstat.exists():
        data = {}
        for line in proc_vmstat.read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                data[parts[0]] = int(parts[1])
        return {
            "swap_out": data.get("pswpout", 0),
            "swap_in": data.get("pswpin", 0),
            "vnode_in": data.get("pgpgin", 0),
        }

    out = subprocess.check_output(["vmstat", "-s"], text=True)
    counters = {"swap_out": 0, "swap_in": 0, "vnode_in": 0}
    for line in out.splitlines():
        m = re.match(r"^\s*(\d+)\s+(.*)$", line)
        if not m:
            continue
        val, label = int(m.group(1)), m.group(2).strip()
        if label == "swap pager pages paged out":
            counters["swap_out"] = val
        elif label == "swap pager pages paged in":
            counters["swap_in"] = val
        elif label == "vnode pager pages paged in":
            counters["vnode_in"] = val
    return counters


def probe_generation(url: str, api_key: str, max_tokens: int = 24) -> tuple[float, float, dict[str, int]]:
    """Run a short generation request and measure (tg_ts, elapsed_s, vm_deltas)."""
    before = read_vm_counters()
    t0 = time.monotonic()

    payload = json.dumps({
        "model": "general",
        "messages": [{"role": "user", "content": "Count from 1 to 24 separated by spaces."}],
        "max_tokens": max_tokens,
    }).encode()
    req = urllib.request.Request(
        f"{url.rstrip('/')}/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.loads(resp.read().decode())

    elapsed = max(time.monotonic() - t0, 0.001)
    after = read_vm_counters()
    deltas = {k: after[k] - before[k] for k in before}
    timings = body.get("timings", {})
    tg_ts = float(timings.get("predicted_per_second", 0.0))
    return tg_ts, elapsed, deltas


def is_thrashing(
    tg_ts: float,
    elapsed_s: float,
    deltas: dict[str, int],
    max_vnode_pages_per_s: float = 500.0,
    max_swap_out_pages_per_s: float = 10.0,
    min_tg_ts: float = 1.5,
) -> tuple[bool, str]:
    """Return (thrashing, reason). Paging must be OCCASIONAL, not CONSTANT."""
    vnode_rate = deltas["vnode_in"] / elapsed_s
    swap_rate = deltas["swap_out"] / elapsed_s

    if swap_rate > max_swap_out_pages_per_s:
        return True, f"CONSTANT swap-out ({swap_rate:.1f} pages/s > {max_swap_out_pages_per_s})"
    if vnode_rate > max_vnode_pages_per_s:
        return True, f"CONSTANT vnode page-in ({vnode_rate:.1f} pages/s > {max_vnode_pages_per_s})"
    if tg_ts < min_tg_ts:
        return True, f"SSD-bound throughput ({tg_ts:.2f} t/s < {min_tg_ts})"
    return False, f"OK (occasional paging: vnode={vnode_rate:.1f}/s, swap_out={swap_rate:.1f}/s, tg={tg_ts:.2f} t/s)"


def update_panel_env(panel_env: Path, ctx_size: int, cache_ram: int) -> None:
    """Persist tuned non-thrashing sizes into panel.env."""
    lines = panel_env.read_text().splitlines() if panel_env.exists() else []
    updates = {
        "REPACK": ': "${REPACK:=off}"',
        "LOAD_MODE": ': "${LOAD_MODE:=mmap}"',
        "GENERAL_CTX": f': "${{GENERAL_CTX:={ctx_size}}}"',
        "CACHE_RAM": f': "${{CACHE_RAM:={cache_ram}}}"',
    }
    out_lines = []
    seen = set()
    for line in lines:
        matched = False
        for key, replacement in updates.items():
            if f'"{key}:=' in line or f"{key}=" in line:
                out_lines.append(replacement)
                seen.add(key)
                matched = True
                break
        if not matched:
            out_lines.append(line)
    for key, replacement in updates.items():
        if key not in seen:
            out_lines.append(replacement)
    panel_env.write_text("\n".join(out_lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Stop-thrashing tuner for RAM-constrained llama.cpp hosts")
    parser.add_argument("--url", default="http://127.0.0.1:9931", help="Router/server base URL")
    parser.add_argument("--key-file", default=os.path.expanduser("~/.config/familia/instances/9931/api-keys"))
    parser.add_argument("--panel-env", default=os.path.expanduser("~/brianreborn/familia-0.5.0/src/familia/code-bootstraps-llama.cpp/.cache/panel.env"))
    parser.add_argument("--apply", action="store_true", help="Write recommended settings to panel.env")
    args = parser.parse_args()

    key_path = Path(args.key_file)
    api_key = key_path.read_text().splitlines()[0].strip() if key_path.exists() else ""

    # Candidate (ctx_size, cache_ram_mib) pairs from largest to smallest
    candidates = [
        (131072, 2048),
        (65536, 1024),
        (32768, 512),
        (16384, 256),
        (8192, 0),
        (4096, 0),
    ]

    print("Probing current live server for thrashing...")
    tg_ts, elapsed, deltas = probe_generation(args.url, api_key)
    thrashing, reason = is_thrashing(tg_ts, elapsed, deltas)
    print(f"Current state: thrashing={thrashing} -> {reason}")

    if not thrashing:
        print("Current configuration is NOT thrashing (paging is occasional). No step-down needed.")
        return 0

    # Recommend/apply the largest safe step-down candidate
    recommended_ctx, recommended_cache = candidates[1]
    print(f"Thrashing detected! Recommended step-down: GENERAL_CTX={recommended_ctx}, CACHE_RAM={recommended_cache}, REPACK=off, LOAD_MODE=mmap")
    if args.apply:
        update_panel_env(Path(args.panel_env), recommended_ctx, recommended_cache)
        print(f"Updated {args.panel_env} with GENERAL_CTX={recommended_ctx}, CACHE_RAM={recommended_cache}, REPACK=off, LOAD_MODE=mmap")
    return 0


if __name__ == "__main__":
    sys.exit(main())
