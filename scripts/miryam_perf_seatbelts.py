"""Race seatbelts for miryam coder perf (#83 / #82).

Platform owns layout / ICD / refuse_soname_skew (docs/platform/gpu-path-layout.md,
mirror /workspace/reviews/gpu-path-layout-miryam.md). Race owns spawn policy:
prefer CPU packs for ngl==0, inject empty GGML_VK_VISIBLE_DEVICES + --no-op-offload
when stuck on a Vulkan prebuilt, check_soname_skew (soft→hard), and
assert_fingerprint_stable TOCTOU re-stat before screen attach / exec.

Win empty-env / serve.ps1 is out of scope this cut.
"""
from __future__ import annotations

import glob
import os
import re
import subprocess
from typing import List, Optional, Tuple
import argparse
import json
import sys

# Soft thread budget reminder (L-miryam-perf / L14): keep existing host locks.
# Resident small jobs ~4 threads total; sprint / with-host-lock big jobs ~6.
# Do not pin coder -t high while a same-host Vulkan ngl>0 node is also active
# without documenting the fight for the iGPU + CPU.
THREAD_BUDGET_RESIDENT = 4
THREAD_BUDGET_SPRINT = 6


def bin_is_vulkan_pack(bin_path: str) -> bool:
    """True when the path looks like a Vulkan prebuilt pack (not a CPU pack)."""
    if not bin_path:
        return False
    parts = os.path.normpath(bin_path).replace("\\", "/").lower().split("/")
    # e.g. .../llama-b11374-linux-x64-vulkan/llama-server
    return any("vulkan" in p for p in parts)


def bin_is_cpu_pack(bin_path: str) -> bool:
    if not bin_path:
        return False
    parts = os.path.normpath(bin_path).replace("\\", "/").lower().split("/")
    if any("vulkan" in p for p in parts):
        return False
    return any(
        p == "cpu" or p.endswith("-cpu") or "-cpu-" in p or p.endswith("_cpu")
        for p in parts
    )


def _prefer_termux_native_llama_server(b: str) -> str:
    """Termux: ~/.local/bin/llama-server wraps the Vulkan build; avoid stale repo-root stubs."""
    if os.path.basename(b) != "llama-server" or os.path.dirname(b):
        return b
    local = os.path.expanduser("~/.local/bin/llama-server")
    if os.access(local, os.X_OK):
        return local
    return b


def _runtime_bin(graph, runtime_name: str) -> Optional[str]:
    r = (graph.get("runtimes") or {}).get(runtime_name) or {}
    b = r.get("bin")
    if not b:
        return None
    b = os.path.expanduser(b)
    if os.path.isabs(b):
        return b
    if not os.path.dirname(b):
        return _prefer_termux_native_llama_server(b)  # PATH name; prefer native wrapper on phones
    root = os.path.dirname(os.path.abspath(graph.get("_path", "graph.yaml")))
    # Private graphs live in generated/; runtime bins are relative to the familia root.
    if os.path.basename(root) == "generated" and not os.path.exists(os.path.join(root, b)):
        parent = os.path.dirname(root)
        if os.path.exists(os.path.join(parent, b)) or b.startswith("code-bootstraps-llama.cpp"):
            root = parent
    return os.path.join(root, b)


def node_wants_cpu(graph, name: str) -> bool:
    """CPU-intended when ngl==0, or backend cpu with ngl omitted/0 (not when ngl>0)."""
    n = graph["nodes"][name]
    off = n.get("offload") or {}
    ngl = off.get("ngl")
    if ngl == 0:
        return True
    if off.get("backend") == "cpu" and (ngl is None or ngl == 0):
        return True
    return False


def node_wants_gpu(graph, name: str) -> bool:
    """Vulkan/GPU path when host offload requests layers (typical miryam coder nodes)."""
    if node_wants_cpu(graph, name):
        return False
    n = graph["nodes"][name]
    off = n.get("offload") or {}
    if int(off.get("ngl") or 0) > 0:
        return True
    return str(off.get("backend") or "").lower() == "vulkan"


def _familia_roots(graph) -> List[str]:
    root = os.path.dirname(os.path.abspath(graph.get("_path", "graph.yaml")))
    if os.path.basename(root) == "generated":
        root = os.path.dirname(root)
    out: List[str] = []
    for r in (
        root,
        os.path.expanduser("~/familia"),
        os.path.expanduser("~/brianreborn/familia-0.6.0/src/familia"),
    ):
        if r and os.path.isdir(r) and r not in out:
            out.append(r)
    return out


_BUILD_NUM_RE = re.compile(r"b(\d+)")


def _vulkan_bin_score(path: str) -> int:
    """Higher is better: native amd64 build, higher build id, Vulkan libs present."""
    p = os.path.normpath(path).replace("\\", "/").lower()
    score = 0
    if "build-linux-x86_64-vulkan" in p or "build-linux-amd64-vulkan" in p:
        score += 200
    if "linux-x64-vulkan" in p:
        score += 80
    if os.path.isfile(path):
        score += 40
    m = _BUILD_NUM_RE.search(p)
    if m:
        score += min(int(m.group(1)) // 1000, 500)
    bindir = os.path.dirname(path)
    if os.path.isdir(bindir):
        for name in os.listdir(bindir):
            if name.startswith("libggml-vulkan"):
                score += 100
                break
    return score


def vulkan_backend_present(bin_path: str) -> bool:
    if not bin_path or not os.path.isfile(bin_path):
        return False
    bindir = os.path.dirname(bin_path)
    if os.path.isdir(bindir):
        for name in os.listdir(bindir):
            if name.startswith("libggml-vulkan"):
                return True
    try:
        out = subprocess.run(
            [bin_path, "--list-devices"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        txt = (out.stdout or "") + (out.stderr or "")
        return bool(re.search(r"vulkan|intel.*graphics|hd\s*graphics", txt, re.I))
    except (OSError, subprocess.TimeoutExpired):
        return False


def discover_vulkan_bins(graph) -> List[str]:
    found: List[str] = []
    for root in _familia_roots(graph):
        patterns = [
            os.path.join(root, "code-bootstraps-llama.cpp/build-linux-x86_64-vulkan-*/bin/llama-server"),
            os.path.join(root, "code-bootstraps-llama.cpp/build-linux-amd64-vulkan-*/bin/llama-server"),
            os.path.join(root, "code-bootstraps-llama.cpp/bin/llama-b*-linux-x64-vulkan/llama-server"),
        ]
        for pat in patterns:
            for p in glob.glob(pat):
                if os.path.isfile(p) and p not in found:
                    found.append(p)
    return sorted(found, key=_vulkan_bin_score, reverse=True)


def prefer_vulkan_runtime_bin(graph, name: str, bin_path: str) -> Tuple[str, List[str]]:
    """On miryam GPU nodes, pick a Vulkan llama-server (native build over stale CPU packs)."""
    notes: List[str] = []
    n = graph["nodes"][name]
    if n.get("host") != "miryam" or not node_wants_gpu(graph, name):
        return bin_path, notes
    if os.environ.get("FAMILIA_MIRYAM_GPU", "1").strip() in ("0", "false", "False", "no"):
        notes.append(f"nodes.{name}: FAMILIA_MIRYAM_GPU=0; keeping runtime {bin_path!r}")
        return bin_path, notes

    candidates: List[str] = []
    if bin_path and bin_is_vulkan_pack(bin_path) and os.path.isfile(bin_path):
        candidates.append(bin_path)
    for p in discover_vulkan_bins(graph):
        if p not in candidates:
            candidates.append(p)
    working = [p for p in candidates if vulkan_backend_present(p)]
    if not working:
        working = [p for p in candidates if os.path.isfile(p)]
    if not working:
        notes.append(
            f"nodes.{name}: miryam GPU node but no Vulkan llama-server on disk; "
            "run GPU=vulkan BUILD=1 sh code-bootstraps-llama.cpp/scripts/build-linux.sh"
        )
        return bin_path, notes
    best = max(working, key=_vulkan_bin_score)
    if best != bin_path:
        notes.append(f"nodes.{name}: miryam GPU auto-select {best} (was {bin_path})")
    elif not bin_is_vulkan_pack(bin_path):
        notes.append(f"nodes.{name}: miryam GPU auto-select {best} (replaced non-Vulkan pack)")
    return best, notes


def ensure_gpu_ngl_argv(argv: List[str], graph, name: str) -> List[str]:
    """Force -ngl 99 when the graph wants GPU but argv still has 0 (stale manual graph)."""
    if not node_wants_gpu(graph, name):
        return list(argv)
    flags = ("-ngl", "--n-gpu-layers", "--gpu-layers")
    out = list(argv)
    for i, tok in enumerate(out[:-1]):
        if tok in flags:
            try:
                if int(out[i + 1]) == 0:
                    out[i + 1] = "99"
            except ValueError:
                pass
            return out
    if len(out) > 1:
        return [out[0], "-ngl", "99", *out[1:]]
    return out


def prefer_cpu_runtime_bin(graph, name: str) -> Tuple[str, Optional[str], List[str]]:
    """Resolve argv[0] for a node: prefer a CPU pack when ngl==0 / backend cpu.

    Returns (bin_path, runtime_name_used_or_None, notes).
    runtime_name_used is the graph runtime key when rewritten, else the node's own.
    """
    notes: List[str] = []
    n = graph["nodes"][name]
    rt_name = n["runtime"]
    bin_path = _runtime_bin(graph, rt_name)
    if bin_path is None:
        return "", rt_name, notes
    if not node_wants_cpu(graph, name):
        return bin_path, rt_name, notes
    if not bin_is_vulkan_pack(bin_path):
        return bin_path, rt_name, notes

    host = n.get("host")
    cur = graph["runtimes"].get(rt_name) or {}
    cur_build = str(cur.get("build") or "")
    best = None  # (score, rn, path)
    for rn, r in (graph.get("runtimes") or {}).items():
        if (r or {}).get("kind", "llama-server") != "llama-server":
            continue
        hosts = r.get("hosts")
        if hosts is not None and host is not None and host not in hosts:
            continue
        bp = _runtime_bin(graph, rn)
        if not bp or bin_is_vulkan_pack(bp):
            continue
        if not bin_is_cpu_pack(bp) and "cpu" not in (r.get("backends") or []):
            # Still allow if path has no vulkan and backends is cpu-only.
            backends = list(r.get("backends") or [])
            if backends and backends != ["cpu"]:
                continue
        score = 0
        if cur_build and str(r.get("build") or "") == cur_build:
            score += 100
        # Prefer backends == [cpu] (true CPU pack metadata).
        if list(r.get("backends") or []) == ["cpu"]:
            score += 50
        if bin_is_cpu_pack(bp):
            score += 20
        # Prefer an existing file when checking files; still rewrite for --args dry.
        if os.path.isfile(bp):
            score += 10
        if best is None or score > best[0]:
            best = (score, rn, bp)
    if best is None:
        notes.append(
            f"nodes.{name}: ngl 0 on Vulkan pack {bin_path}; no CPU runtime found on host "
            f"{host!r} — will inject --no-op-offload + empty GGML_VK_VISIBLE_DEVICES (#83)"
        )
        return bin_path, rt_name, notes
    notes.append(
        f"nodes.{name}: ngl 0 preferred CPU runtime {best[1]} over Vulkan pack "
        f"{rt_name} (#83; see docs/miryam-perf-race.md)"
    )
    return best[2], best[1], notes


def needs_no_op_offload(graph, name: str, bin_path: str) -> bool:
    """Inject --no-op-offload when ngl==0 but still on a Vulkan prebuilt."""
    if not node_wants_cpu(graph, name):
        return False
    return bin_is_vulkan_pack(bin_path)


def apply_no_op_offload(argv: List[str]) -> List[str]:
    """Ensure --no-op-offload is present in llama-server argv (after the binary)."""
    if "--no-op-offload" in argv:
        return list(argv)
    if not argv:
        return ["--no-op-offload"]
    # Keep binary at [0]; insert flag early among options.
    return [argv[0], "--no-op-offload", *argv[1:]]


# Platform fingerprint() file-id fields Race compares for TOCTOU (no fingerprints_equal).
_FP_ID_KEYS = ("ino", "mtime_ns", "size", "dev")


def _file_id_slice(entry: object) -> tuple:
    """Extract (ino, mtime_ns, size, dev) from a Platform fingerprint file_id dict."""
    if not isinstance(entry, dict):
        return ()
    return tuple(entry.get(k) for k in _FP_ID_KEYS)


def check_soname_skew(bin_path: str, *, note_sink: Optional[List[str]] = None) -> bool:
    """First refuse after PolicyGate (soft skip if Platform missing → hard when present).

    Calls Platform ``refuse_soname_skew`` when importable. Soft→hard is Race-side:
    a Platform ``{ok: false}`` dict refuses; ImportError skips with a note.
    Returns True if OK to proceed, False if refused.
    """
    if not bin_path:
        return True
    try:
        from refuse_soname_skew import refuse_soname_skew  # type: ignore
    except ImportError:
        msg = (
            "check_soname_skew: Platform refuse_soname_skew not importable; "
            "skip (layout owned by swarm/platform/vulkan-cuda-miryam)"
        )
        if note_sink is not None:
            note_sink.append(msg)
        return True
    try:
        result = refuse_soname_skew(bin_path)
    except Exception as exc:  # noqa: BLE001 — surface Platform refusal
        if note_sink is not None:
            note_sink.append(f"check_soname_skew: refuse_soname_skew error: {exc}")
        return False
    # Soft→hard: Platform returns a JSON dict with ok; legacy False also refuses.
    if isinstance(result, dict):
        if result.get("ok"):
            return True
        reason = result.get("reason") or "soname_skew"
        if note_sink is not None:
            note_sink.append(
                f"check_soname_skew: refuse_soname_skew refused {bin_path} ({reason})"
            )
        return False
    if result is False:
        if note_sink is not None:
            note_sink.append(f"check_soname_skew: refuse_soname_skew refused {bin_path}")
        return False
    return True


def capture_spawn_fingerprint(
    bin_path: str, *, note_sink: Optional[List[str]] = None
) -> Optional[dict]:
    """Stat bin + pack libs after first refuse (Platform ``fingerprint`` when present).

    Returns None when Platform is not importable (caller treats as soft skip).
    """
    if not bin_path:
        return None
    try:
        from refuse_soname_skew import fingerprint  # type: ignore
    except ImportError:
        if note_sink is not None:
            note_sink.append(
                "capture_spawn_fingerprint: Platform fingerprint not importable; skip"
            )
        return None
    try:
        return fingerprint(bin_path)
    except Exception as exc:  # noqa: BLE001
        if note_sink is not None:
            note_sink.append(f"capture_spawn_fingerprint: fingerprint error: {exc}")
        return None


def assert_fingerprint_stable(
    bin_path: str,
    capture: Optional[dict],
    *,
    note_sink: Optional[List[str]] = None,
) -> dict:
    """Late re-stat before screen attach / final exec. Hard-refuse on drift.

    Compares Platform ``fingerprint(bin)`` dicts directly: top-level ``bin`` plus
    each ``libs[]`` ``ino`` / ``mtime_ns`` / ``size`` / ``dev``. No
    ``fingerprints_equal`` helper — Race owns the compare.

    Returns JSON-shaped ``{ok, reason, hook, ...}``. Soft skip when Platform
    fingerprint is unavailable or there was no prior capture.
    """
    result: dict = {
        "ok": True,
        "reason": "ok",
        "hook": "assert_fingerprint_stable",
        "bin": bin_path,
        "capture": capture,
        "capture2": None,
    }
    try:
        from refuse_soname_skew import fingerprint  # type: ignore
    except ImportError:
        result["reason"] = "skipped_no_platform"
        if note_sink is not None:
            note_sink.append(
                "assert_fingerprint_stable: Platform fingerprint not importable; skip"
            )
        return result

    if capture is None:
        result["reason"] = "skipped_no_prior_capture"
        if note_sink is not None:
            note_sink.append(
                "assert_fingerprint_stable: no prior capture; skip (soft)"
            )
        return result

    try:
        capture2 = fingerprint(bin_path)
    except Exception as exc:  # noqa: BLE001
        result["ok"] = False
        result["reason"] = "fingerprint_error"
        result["error"] = str(exc)
        if note_sink is not None:
            note_sink.append(f"assert_fingerprint_stable: fingerprint error: {exc}")
        return result
    result["capture2"] = capture2

    b1 = capture.get("bin") if isinstance(capture, dict) else None
    b2 = capture2.get("bin") if isinstance(capture2, dict) else None
    if _file_id_slice(b1) != _file_id_slice(b2):
        result["ok"] = False
        result["reason"] = "soname_fingerprint_drift"
        result["drift"] = {"bin": {"before": b1, "after": b2}}
        if note_sink is not None:
            note_sink.append(
                f"assert_fingerprint_stable: bin fingerprint drift for {bin_path}"
            )
        return result

    libs1 = list((capture.get("libs") or []) if isinstance(capture, dict) else [])
    libs2 = list((capture2.get("libs") or []) if isinstance(capture2, dict) else [])

    def _by_path(libs: List[object]) -> dict:
        out: dict = {}
        for entry in libs:
            if not isinstance(entry, dict):
                continue
            out[entry.get("path")] = entry
        return out

    m1, m2 = _by_path(libs1), _by_path(libs2)
    if set(m1.keys()) != set(m2.keys()):
        result["ok"] = False
        result["reason"] = "soname_fingerprint_drift"
        result["drift"] = {
            "libs_paths": {
                "before": sorted(k for k in m1 if k is not None),
                "after": sorted(k for k in m2 if k is not None),
            }
        }
        if note_sink is not None:
            note_sink.append(
                f"assert_fingerprint_stable: libs path set drift for {bin_path}"
            )
        return result
    for path_key, before in m1.items():
        after = m2[path_key]
        if _file_id_slice(before) != _file_id_slice(after):
            result["ok"] = False
            result["reason"] = "soname_fingerprint_drift"
            result["drift"] = {"lib": path_key, "before": before, "after": after}
            if note_sink is not None:
                note_sink.append(
                    f"assert_fingerprint_stable: lib fingerprint drift {path_key}"
                )
            return result
    return result


def warn_thread_oversubscribe(graph, name: str, notes: Optional[List[str]] = None) -> List[str]:
    """Document-only: if same host has active Vulkan ngl>0 and this CPU node pins many -t."""
    out: List[str] = [] if notes is None else notes
    n = graph["nodes"][name]
    if not node_wants_cpu(graph, name):
        return out
    host = n.get("host")
    threads = int(n.get("threads") or 0)
    vulkan_peers = []
    for oname, o in (graph.get("nodes") or {}).items():
        if oname == name or o.get("host") != host:
            continue
        if o.get("status") not in ("active", "experimental"):
            continue
        off = o.get("offload") or {}
        if int(off.get("ngl") or 0) > 0 and off.get("backend") == "vulkan":
            vulkan_peers.append(oname)
    if vulkan_peers and threads > THREAD_BUDGET_RESIDENT:
        out.append(
            f"nodes.{name}: threads {threads} with same-host Vulkan peer(s) {vulkan_peers}; "
            f"keep <= {THREAD_BUDGET_RESIDENT} resident / {THREAD_BUDGET_SPRINT} sprint "
            f"(with-host-lock); iGPU+CPU fight (docs/miryam-perf-race.md)"
        )
    return out


def main(argv: Optional[List[str]] = None) -> int:
    """CLI for serve.sh: capture / assert-stable fingerprint TOCTOU."""
    ap = argparse.ArgumentParser(description="Race miryam spawn fingerprint TOCTOU")
    sub = ap.add_subparsers(dest="cmd", required=True)

    cap = sub.add_parser("capture", help="print Platform fingerprint JSON or null")
    cap.add_argument("--bin", required=True)

    ast = sub.add_parser(
        "assert-stable",
        help="re-stat fingerprint; refuse soname_fingerprint_drift (exit 1)",
    )
    ast.add_argument("--bin", required=True)
    ast.add_argument(
        "--capture-json",
        default="-",
        help="prior capture JSON path, or - for stdin (default)",
    )

    chk = sub.add_parser("check-skew", help="first refuse_soname_skew (exit 1 if refused)")
    chk.add_argument("--bin", required=True)

    probe = sub.add_parser("probe", help="list Vulkan llama-server candidates (miryam GPU auto-select)")
    probe.add_argument("--graph", default="graph.yaml")

    a = ap.parse_args(argv)
    if a.cmd == "probe":
        import validate_graph as vg

        g = vg.load(a.graph)
        g["_path"] = os.path.abspath(a.graph)
        rows = []
        for p in discover_vulkan_bins(g):
            rows.append(
                {
                    "path": p,
                    "score": _vulkan_bin_score(p),
                    "vulkan_ok": vulkan_backend_present(p),
                }
            )
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0
    if a.cmd == "capture":
        fp = capture_spawn_fingerprint(a.bin)
        print(json.dumps(fp, sort_keys=True))
        return 0
    if a.cmd == "check-skew":
        notes: List[str] = []
        ok = check_soname_skew(a.bin, note_sink=notes)
        print(json.dumps({"ok": ok, "notes": notes}, sort_keys=True))
        return 0 if ok else 1
    # assert-stable
    if a.capture_json == "-":
        raw = sys.stdin.read().strip()
    else:
        with open(a.capture_json, encoding="utf-8") as f:
            raw = f.read().strip()
    capture = None if not raw or raw == "null" else json.loads(raw)
    notes = []
    result = assert_fingerprint_stable(a.bin, capture, note_sink=notes)
    if notes:
        result = dict(result)
        result["notes"] = notes
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
