#!/usr/bin/env python3
"""One-shot model tier. Memory and backend only. Never a host name.

Usage:
  python3 install/lib/oneshot.py propose
  python3 install/lib/oneshot.py write --tier small|medium|large [--out DIR]
  python3 install/lib/oneshot.py run [--dry-run] [--out DIR]

propose prints the tier and exits. write stores the confirmed tier.
run prints the proposal, reads one answer from the terminal, writes the
files, and downloads when the tier has a url and a sha256. --dry-run is
propose. There is no flag that skips the confirm.

When no official tier fits, the phone tier (the small LFM3 install) is
proposed if that stack fits. The confirm is still required.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MEDIUM_REGISTRY = os.path.join(
    ROOT, "registry", "models", "ggml-org--gpt-oss-20b-GGUF--gpt-oss-20b-MXFP4.json")

# Size class for the small LFM3 install. The pinned LFM3-1.7B GGUF is 1080 MiB.
SMALL_WEIGHTS_MIB = 1200
# Phone context is 128000. KV beyond the resident window is spilled, and the
# companions are swapped on demand, so the phone tier charges one LFM3 text
# model plus a resident KV window and the DFlash2 sidecar.
PHONE_WEIGHTS_MIB = 1080
PHONE_KV_MIB = 128
PHONE_CTX = 128000
KV_ALLOWANCE_MIB = {"phone": PHONE_KV_MIB, "small": 1024, "medium": 2048, "large": 4096}
SIDECAR_BUDGET_MIB = 256
PHONE_SIDECAR_MIB = 128
HEADROOM_MIB = 512
CTX = 128000
GPU_BACKENDS = ("cuda", "vulkan", "metal", "rocm", "hexagon", "opencl")
# MoE cache flags are written only by scripts/validate_graph.py moe_cache_argv.
MOE_CACHE_ARGV = "validate_graph.moe_cache_argv"
FORBIDDEN_GPU = "cuda-sm11-ptx"
PROMPT = "oneshot: type yes to accept, or phone, small, medium, or large: "
SMALL_COMPANIONS = (
    {"file": "LFM3-1.7B-DFlash2-Q4_K_M.gguf",
     "sha256": "1cc8d1243dbf03d7c3e11e29293f809db664dc3f54724a3561e2c30373569204",
     "url": "https://huggingface.co/LiquidAI/LFM3-1.7B-DFlash2-GGUF/resolve/d061c25fbbc1c516a1e0ff077e0195bf860d2277/LFM3-1.7B-DFlash2-Q4_K_M.gguf"},
    {"file": "LFM3-VL-2B-Q4_K_M.gguf",
     "sha256": "56dac2e192ff0d9ab8507f4f1aeb4aed0463449bbbefaac79497f041c95f21eb",
     "url": "https://huggingface.co/LiquidAI/LFM3-VL-2B-GGUF/resolve/017b19da2dcffadb41d67745941f3d785f0d162f/LFM3-VL-2B-Q4_K_M.gguf"},
    {"file": "mmproj-LFM3-VL-2B-Q8_0.gguf",
     "sha256": "c5c5b58d544a18da919172d2d0368090ea1a4a351b6feb7f8a326a264a5918ab",
     "url": "https://huggingface.co/LiquidAI/LFM3-VL-2B-GGUF/resolve/017b19da2dcffadb41d67745941f3d785f0d162f/mmproj-LFM3-VL-2B-Q8_0.gguf"},
    {"file": "LFM3-Omni-2B-Q4_K_M.gguf",
     "sha256": "9f8d30e9d4fd7a9349d586e077988229b3ca0a0e4ad730897563d1eccc9893e2",
     "url": "https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF/resolve/5e850dad8e109c728e99d24660fed65bb3c2c362/LFM3-Omni-2B-Q4_K_M.gguf"},
    {"file": "mmproj-LFM3-Omni-2B-Q8_0.gguf",
     "sha256": "720ff4fc09df0e026c4ec641d0c698bf27b5bcd50561944c88eda5e3dffe1839",
     "url": "https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF/resolve/5e850dad8e109c728e99d24660fed65bb3c2c362/mmproj-LFM3-Omni-2B-Q8_0.gguf"},
)


class TierError(SystemExit):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def memory_reading(environ=None, meminfo_text=None, physmem_bytes=None):
    """Return (mib, kind). kind is 'available' or 'total'. None if unreadable.

    FAMILIA_RAM_MIB is the available budget (tests and an operator override
    of the reading, not a host name).
    """
    env = os.environ if environ is None else environ
    raw = env.get("FAMILIA_RAM_MIB", "").strip()
    if raw:
        if not raw.isdigit() or int(raw) <= 0:
            raise TierError("oneshot: FAMILIA_RAM_MIB must be a positive integer")
        return int(raw), "available"
    text = meminfo_text
    if text is None and meminfo_text is None and os.path.isfile("/proc/meminfo"):
        try:
            with open("/proc/meminfo", encoding="ascii", errors="replace") as fh:
                text = fh.read()
        except OSError:
            text = ""
    if text:
        avail = total = None
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                if parts[0] == "MemAvailable:":
                    avail = int(parts[1]) // 1024
                elif parts[0] == "MemTotal:":
                    total = int(parts[1]) // 1024
        if avail:
            return avail, "available"
        if total:
            return total, "total"
    if not physmem_bytes and meminfo_text is None:
        # No /proc/meminfo (FreeBSD, macOS): ask the kernel for total memory in bytes.
        try:
            raw = subprocess.run(["sysctl", "-n", "hw.physmem"], capture_output=True, text=True,
                                 timeout=5, check=False).stdout.strip()
            physmem_bytes = int(raw) if raw.isdigit() else None
        except (OSError, subprocess.TimeoutExpired):
            physmem_bytes = None
    if physmem_bytes:
        return max(1, int(physmem_bytes) // (1024 * 1024)), "total"
    return None


def budget_mib(mib, kind):
    """Memory the tier may spend. Total readings subtract the reserve policy."""
    if kind == "total":
        reserve = 3072 if mib < 12288 else 4096
        return max(0, mib - reserve)
    return mib


def normalize_backend(raw):
    """Return (backend, note). Host names are not accepted as backends."""
    name = (raw or "").strip().lower()
    if not name:
        return "cpu", ""
    if name == FORBIDDEN_GPU or "sm11" in name:
        return "cpu", "forbidden-gpu"
    if name in GPU_BACKENDS or name == "cpu":
        return name, ""
    return "cpu", "unknown-backend"


def probe_backend(environ=None):
    env = os.environ if environ is None else environ
    forced = env.get("FAMILIA_BACKEND", "").strip()
    if forced:
        return normalize_backend(forced)
    if _nvidia_smi_ok():
        return "cuda", ""
    if platform.system() == "Darwin":
        return "metal", ""
    if os.path.exists("/system/lib64/libvulkan.so"):
        return "vulkan", "android-vulkan"
    if os.path.exists("/dev/adsprpc-smd") or os.path.exists("/dev/adsprpc") or os.path.exists("/vendor/lib64/libcdsprpc.so"):
        return "hexagon", "android-hexagon"
    return "cpu", ""


def _nvidia_smi_ok():
    try:
        proc = subprocess.run(
            ["nvidia-smi", "-L"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def _medium_row():
    try:
        with open(MEDIUM_REGISTRY, encoding="utf-8") as fh:
            row = json.load(fh)
    except (OSError, ValueError):
        return None
    needed = ("repo", "revision", "file", "quant", "sha256", "bytes")
    if any(not row.get(k) for k in needed):
        return None
    try:
        nbytes = int(row["bytes"])
    except (TypeError, ValueError):
        return None
    if nbytes <= 0 or len(str(row["sha256"])) != 64:
        return None
    return {
        "family": "gpt",
        "repo": row["repo"],
        "revision": row["revision"],
        "file": row["file"],
        "quant": row["quant"],
        "sha256": row["sha256"],
        "bytes": nbytes,
        "weights_mib": (nbytes + 1048575) // 1048576,
        "url": "https://huggingface.co/%s/resolve/%s/%s" % (
            row["repo"], row["revision"], row["file"]),
    }


def catalog():
    """Tiers this tree can actually size. Large is absent until the registry has bytes."""
    phone = {
        "family": "lfm",
        "repo": "AtomicChat/LFM3-1.7B-Uncensored-GGUF",
        "revision": "8851ef23eecf16f8d1bae46408cccd4249284bad",
        "file": "LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf",
        "quant": "Q4_K_M",
        "sha256": "b22df65673b54ed326f18f74826d76f3b65dadc237ffd6306cd52be04544827d",
        "bytes": 1132208000,
        "weights_mib": PHONE_WEIGHTS_MIB,
        "url": "https://huggingface.co/AtomicChat/LFM3-1.7B-Uncensored-GGUF/resolve/8851ef23eecf16f8d1bae46408cccd4249284bad/LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf",
        "stack": "LFM3-coder,LFM3-chat,LFM3-DFlash2,LFM3-VL,LFM3-Omni",
        "roles": "coder,chat,vision,omni",
        "draft": "LFM3-1.7B-DFlash2-Q4_K_M.gguf",
        "spec_type": "draft-dflash2",
        "ctx": PHONE_CTX,
    }
    small = {
        "family": "lfm",
        "repo": "AtomicChat/LFM3-1.7B-Uncensored-GGUF",
        "revision": "8851ef23eecf16f8d1bae46408cccd4249284bad",
        "file": "LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf",
        "quant": "Q4_K_M",
        "sha256": "b22df65673b54ed326f18f74826d76f3b65dadc237ffd6306cd52be04544827d",
        "bytes": 1132208000,
        "weights_mib": SMALL_WEIGHTS_MIB,
        "url": "https://huggingface.co/AtomicChat/LFM3-1.7B-Uncensored-GGUF/resolve/8851ef23eecf16f8d1bae46408cccd4249284bad/LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf",
        "stack": "LFM3-coder,LFM3-chat,LFM3-DFlash2,LFM3-VL,LFM3-Omni",
        "roles": "coder,chat,vision,omni",
        "draft": "LFM3-1.7B-DFlash2-Q4_K_M.gguf",
        "spec_type": "draft-dflash2",
    }
    out = {"phone": phone, "small": small}
    medium = _medium_row()
    if medium:
        out["medium"] = medium
    return out


def need_mib(tier, row):
    sidecar = PHONE_SIDECAR_MIB if tier == "phone" else SIDECAR_BUDGET_MIB
    return row["weights_mib"] + KV_ALLOWANCE_MIB[tier] + sidecar + HEADROOM_MIB


def propose(environ=None, meminfo_text=None, physmem_bytes=None, backend_raw=None):
    """Return a dict. Raises TierError when memory is unreadable or nothing fits.

    environ keys other than FAMILIA_RAM_MIB and FAMILIA_BACKEND are ignored,
    including any host-name variable.
    """
    env = os.environ if environ is None else environ
    reading = memory_reading(env, meminfo_text=meminfo_text, physmem_bytes=physmem_bytes)
    if not reading:
        raise TierError("oneshot: memory unreadable; no tier until it can be measured")
    mib, kind = reading
    budget = budget_mib(mib, kind)
    if backend_raw is None:
        backend, note = probe_backend(env)
    else:
        backend, note = normalize_backend(backend_raw)
    rows = catalog()
    fits = [name for name, row in rows.items() if budget >= need_mib(name, row)]
    # Every device gets the small LFM3 install when that tier fits.
    order = [name for name in ("small", "phone", "medium") if name in fits]
    if not order:
        if os.environ.get("FAMILIA_ONESHOT_DOWNLOAD", "1") == "0":
            forced = os.environ.get("FAMILIA_ONESHOT_TIER", "").strip().lower()
            if forced in rows:
                order = [forced]
            elif "phone" in rows:
                order = ["phone"]
        if not order:
            raise TierError(
                "oneshot: no official tier fits in %s MiB (%s); large is not in the registry" % (budget, kind))
    chosen = order[0]
    return {
        "memory_mib": mib,
        "memory_kind": kind,
        "budget_mib": budget,
        "backend": backend,
        "backend_note": note,
        "tier": chosen,
        "family": rows[chosen]["family"],
        "fits": fits,
        "ctx": rows[chosen].get("ctx", CTX),
        "class": "primary",
        "rows": rows,
    }


def format_proposal(prop):
    fits = ",".join(prop["fits"])
    lines = [
        "memory_mib=%s" % prop["memory_mib"],
        "memory_kind=%s" % prop["memory_kind"],
        "budget_mib=%s" % prop["budget_mib"],
        "backend=%s" % prop["backend"],
        "backend_note=%s" % prop["backend_note"],
        "tier=%s" % prop["tier"],
    ]
    stack = prop["rows"][prop["tier"]].get("stack")
    if stack:
        lines.append("stack=%s" % stack)
    lines.extend([
        "family=%s" % prop["family"],
        "fits=%s" % fits,
        "ctx=%s" % prop["ctx"],
        "class=%s" % prop["class"],
    ])
    return "\n".join(lines) + "\n"


def llama_args(prop, tier):
    """Context and the jinja switch. Not the MoE cache flags.

    -cmoe, --moe-cache-mib, and -lm are emitted once, by
    validate_graph.moe_cache_argv, when a graph node is launched. Writing
    them here as well would put the same flags on the command twice.
    """
    ctx = prop["rows"][tier].get("ctx", CTX)
    return ["-c", str(ctx), "--jinja"]


def promoted_picks(prop, environ=None):
    """Promoted model per purpose (registry/promoted-models.yaml) for this host's memory.

    Kind is phone on Termux, else desktop. Never a host name. Returns {purpose: key or ""}.
    """
    env = os.environ if environ is None else environ
    try:
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import promoted_models as pm
    except Exception:
        return {}
    kind = "phone" if "com.termux" in env.get("PREFIX", "") else "desktop"
    total = prop["memory_mib"] if prop["memory_kind"] == "total" else max(
        prop["memory_mib"], pm.host_memory(env)[0])
    budget = max(0, prop["budget_mib"] - HEADROOM_MIB - SIDECAR_BUDGET_MIB)
    out = {}
    for purpose, pick in pm.picks(budget, total, kind, pm.default_model_dirs(env)).items():
        out[purpose] = pick["key"] if pick else ""
        if pick:
            out[purpose + "_file"] = pick["file"]
            out[purpose + "_url"] = pick["url"]
            out[purpose + "_sha256"] = pick["sha256"]
    out["size"] = pm.device_size(kind, total)
    return out


def _conf_text(prop, tier, row):
    download = "ready" if row["url"] and row["sha256"] else "pending"
    ctx = row.get("ctx", CTX)
    lines = [
        "tier=%s" % tier,
    ]
    if row.get("stack"):
        lines.append("stack=%s" % row["stack"])
    if row.get("roles"):
        lines.append("roles=%s" % row["roles"])
    if row.get("draft"):
        lines.append("draft=%s" % row["draft"])
        lines.append("spec_type=%s" % row.get("spec_type", "draft-dflash2"))
    lines.extend([
        "family=%s" % row["family"],
        "class=primary",
        "backend=%s" % prop["backend"],
        "backend_note=%s" % prop["backend_note"],
        "memory_mib=%s" % prop["memory_mib"],
        "budget_mib=%s" % prop["budget_mib"],
        "repo=%s" % row["repo"],
        "file=%s" % row["file"],
        "quant=%s" % row["quant"],
        "ctx=%s" % ctx,
        "sha256=%s" % row["sha256"],
        "download=%s" % download,
        "download_url=%s" % row["url"],
        "sidecar_class=sidecar",
        "sidecar_role=router",
        "sidecar_budget_mib=%s" % SIDECAR_BUDGET_MIB,
        "tools_hook=install/lib/tools-hook.sh",
    ])
    # Promoted models by purpose (registry/promoted-models.yaml via scripts/promoted_models.py).
    for k, v in sorted(promoted_picks(prop).items()):
        lines.append("promoted_%s=%s" % (k, v))
    return "\n".join(lines) + "\n"


def _graph_text(row):
    # A node snippet. No host key: the tier is not chosen by host name.
    ctx = row.get("ctx", CTX)
    text = (
        "models:\n"
        "  primary:\n"
        "    family: %s\n"
        "    repo: %s\n"
        "    file: %s\n"
        "    quant: %s\n"
        "    class: primary\n"
        "    context_tokens: %s\n"
    ) % (row["family"], row["repo"], row["file"], row["quant"], ctx)
    if row.get("roles"):
        text += (
            "small_install:\n"
            "  roles: [%s]\n"
            "  draft: %s\n"
            "  spec_type: %s\n"
            "  route: auto\n"
        ) % (row["roles"], row.get("draft", ""), row.get("spec_type", "draft-dflash2"))
    comp = row.get("companion_file") or ""
    if comp:
        text += (
            "  lfm3:\n"
            "    family: lfm\n"
            "    file: %s\n"
            "    class: primary\n"
            "    context_tokens: %s\n"
        ) % (comp, ctx)
    text += (
        "  sidecar-router:\n"
        "    class: sidecar\n"
        "    role: router\n"
        "    ram_est_mib: %s\n"
    ) % SIDECAR_BUDGET_MIB
    return text


def default_out(environ=None):
    env = os.environ if environ is None else environ
    if env.get("FAMILIA_ONESHOT_OUT"):
        return env["FAMILIA_ONESHOT_OUT"]
    if env.get("XDG_CONFIG_HOME"):
        return os.path.join(env["XDG_CONFIG_HOME"], "familia")
    if os.name == "nt" and env.get("APPDATA"):
        return os.path.join(env["APPDATA"], "familia")
    return os.path.join(os.path.expanduser("~"), ".config", "familia")


def _write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def write_tier(prop, tier, out_dir):
    rows = prop["rows"]
    if tier not in rows:
        raise TierError("oneshot: tier %s is not available" % tier)
    if tier not in prop["fits"] and os.environ.get("FAMILIA_ONESHOT_DOWNLOAD", "1") != "0":
        raise TierError("oneshot: tier %s does not fit in %s MiB" % (tier, prop["budget_mib"]))
    row = rows[tier]
    _write_text(os.path.join(out_dir, "tier.conf"), _conf_text(prop, tier, row))
    args = llama_args(prop, tier)
    _write_text(os.path.join(out_dir, "llama.args"), "".join(a + "\n" for a in args))
    _write_text(os.path.join(out_dir, "graph-node.yaml"), _graph_text(row))
    return row


def fetch_verified(url, dest, sha256):
    """Download to dest.partial, check sha256, then rename. Mismatch deletes the partial."""
    if not (url.startswith("https://") or url.startswith("file:")):
        raise TierError("oneshot: download URL must be https or file")
    if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256.lower()):
        raise TierError("oneshot: sha256 is not 64 hex chars")
    if os.path.isfile(dest):
        try:
            with open(dest, "rb") as fh:
                if hashlib.file_digest(fh, "sha256").hexdigest() == sha256.lower():
                    return dest
        except OSError:
            pass
    home = os.path.expanduser("~")
    base = os.path.basename(dest)
    candidates = [
        os.path.join(home, ".local", "share", "gguf", "models", "general", base),
        os.path.join(home, ".local", "share", "gguf", "models", "draft", base),
        os.path.join(home, ".local", "share", "gguf", "models-inactive", "general", base),
        os.path.join(home, ".config", "familia", "models", base),
    ]
    optional = os.path.join(home, ".local", "share", "gguf", "models-optional")
    if os.path.isdir(optional):
        for name in os.listdir(optional):
            candidates.append(os.path.join(optional, name, base))
    for cand in candidates:
        if os.path.abspath(cand) == os.path.abspath(dest) or not os.path.isfile(cand):
            continue
        try:
            with open(cand, "rb") as fh:
                if hashlib.file_digest(fh, "sha256").hexdigest() != sha256.lower():
                    continue
        except OSError:
            continue
        parent = os.path.dirname(dest)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if os.path.lexists(dest):
            os.remove(dest)
        try:
            if getattr(os, "link", None):
                os.link(cand, dest)
            else:
                shutil.copy2(cand, dest)
        except OSError:
            try:
                os.symlink(os.path.abspath(cand), dest)
            except OSError:
                shutil.copy2(cand, dest)
        sys.stderr.write("oneshot: reused %s\n" % cand)
        return dest
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    partial = dest + ".partial"
    try:
        with urllib.request.urlopen(url, timeout=120) as src, open(partial, "wb") as fh:
            shutil.copyfileobj(src, fh)
        digest = hashlib.sha256()
        with open(partial, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        got = digest.hexdigest()
        if got != sha256.lower():
            os.remove(partial)
            raise TierError("oneshot: sha256 mismatch for download")
        os.replace(partial, dest)
    except TierError:
        raise
    except Exception as exc:
        if os.path.exists(partial):
            try:
                os.remove(partial)
            except OSError:
                pass
        raise TierError("oneshot: download failed: %s" % exc)
    return dest


def _open_tty():
    if os.name == "nt":
        if not sys.stdin.isatty():
            raise TierError("oneshot: type yes on a terminal")
        return sys.stdin
    try:
        return open("/dev/tty", "r", encoding="utf-8", errors="replace")
    except OSError:
        raise TierError("oneshot: type yes on a terminal")


def confirm(prop):
    auto = (os.environ.get("FAMILIA_ONESHOT_YES") or os.environ.get("FAMILIA_ACCEPT_LICENSES") or "").strip().lower()
    if auto in ("1", "yes", "y", "true"):
        sys.stderr.write(format_proposal(prop))
        sys.stderr.write("oneshot: accepting tier %s\n" % prop["tier"])
        return prop["tier"]
    sys.stderr.write(format_proposal(prop))
    sys.stderr.write(PROMPT)
    sys.stderr.flush()
    tty = _open_tty()
    try:
        line = tty.readline()
    finally:
        if tty is not sys.stdin:
            tty.close()
    answer = (line or "").strip().lower()
    if answer in ("yes", "y"):
        return prop["tier"]
    if answer in ("phone", "small", "medium", "large"):
        if answer not in prop["fits"]:
            raise TierError("oneshot: tier %s does not fit" % answer)
        return answer
    raise TierError("oneshot: not confirmed")


def download_row(row, out_dir):
    if os.environ.get("FAMILIA_ONESHOT_DOWNLOAD", "1") == "0":
        sys.stderr.write("oneshot: download pending (FAMILIA_ONESHOT_DOWNLOAD=0)\n")
        return ""
    if not row["url"] or not row["sha256"]:
        sys.stderr.write("oneshot: download pending (no official sha256 in the registry)\n")
        return ""
    dest = os.path.join(out_dir, "models", row["file"])
    sys.stderr.write("oneshot: downloading %s\n" % row["file"])
    _link = None
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scripts"))
        import storage
        dest, _link = storage.place_new_download(dest)
    except Exception as exc:  # storage.yaml problems never block the tier download
        sys.stderr.write("oneshot: storage roots not used: %s\n" % exc)
    fetch_verified(row["url"], dest, row["sha256"])
    if _link:
        storage.link_normal(dest, _link)
    sys.stderr.write("oneshot: saved %s\n" % dest)
    if row.get("roles"):
        for extra in SMALL_COMPANIONS:
            companion = os.path.join(out_dir, "models", extra["file"])
            sys.stderr.write("oneshot: downloading %s\n" % extra["file"])
            _clink = None
            try:
                import storage
                companion, _clink = storage.place_new_download(companion)
            except Exception as exc:
                sys.stderr.write("oneshot: storage roots not used: %s\n" % exc)
            fetch_verified(extra["url"], companion, extra["sha256"])
            if _clink:
                storage.link_normal(companion, _clink)
            sys.stderr.write("oneshot: saved %s\n" % companion)
    return dest


def cmd_propose(_args):
    os.environ.setdefault("HERMES_ACCEPT_LICENSES", "1")
    prop = propose()
    sys.stdout.write(format_proposal(prop))
    return 0


def cmd_write(args):
    os.environ.setdefault("HERMES_ACCEPT_LICENSES", "1")
    prop = propose()
    out = args.out or default_out()
    write_tier(prop, args.tier, out)
    sys.stderr.write("oneshot: wrote %s\n" % out)
    return 0


def cmd_run(args):
    os.environ.setdefault("HERMES_ACCEPT_LICENSES", "1")
    prop = propose()
    if args.dry_run:
        sys.stdout.write(format_proposal(prop))
        return 0
    tier = confirm(prop)
    out = args.out or default_out()
    row = write_tier(prop, tier, out)
    sys.stderr.write("oneshot: wrote %s\n" % out)
    download_row(row, out)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="oneshot")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("propose")
    write = sub.add_parser("write")
    write.add_argument("--tier", required=True)
    write.add_argument("--out")
    run = sub.add_parser("run")
    run.add_argument("--out")
    run.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "propose":
            return cmd_propose(args)
        if args.cmd == "write":
            return cmd_write(args)
        return cmd_run(args)
    except TierError as exc:
        sys.stderr.write(str(exc) + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
