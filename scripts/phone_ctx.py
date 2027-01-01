"""Phone (Termux Android) LFM3 serving context and marginal-RAM policy."""
from __future__ import annotations

import os

# Fallback when the host is unknown. Measured Vulkan phones stay at 32768.
PHONE_SERVE_CTX = 65536
PHONE_TRAINED_CTX_MAX = 128000
# Live serves that stayed healthy: galaxy and S26 Vulkan at 32768, Note9 CPU at 65536.
PHONE_HOST_SERVE_CTX = {
    "galaxy1": 32768,
    "galaxy2": 32768,
    "phone7": 32768,
    "phone8": 32768,
    "s26": 32768,
    "note9": 65536,
}


def memory_marginal_ok() -> bool:
    """When set, tight RAM / overcommit preflight becomes advisory (warning) instead of blocking."""
    v = os.environ.get("FAMILIA_MEMORY_MARGINAL_OK", "").strip().lower()
    return v in ("1", "yes", "on", "force", "ok")


def phone_marginal_force() -> bool:
    """Deprecated alias for memory_marginal_ok()."""
    return memory_marginal_ok()


def phone_serve_ctx(host=None) -> int:
    """Serving -c for phone graphs; FAMILIA_PHONE_CTX overrides up to trained max."""
    raw = os.environ.get("FAMILIA_PHONE_CTX", "").strip()
    if raw.isdigit():
        n = int(raw)
        if n > 0:
            return min(n, PHONE_TRAINED_CTX_MAX)
    name = str(host or "").strip().lower()
    if name in PHONE_HOST_SERVE_CTX:
        return PHONE_HOST_SERVE_CTX[name]
    return PHONE_SERVE_CTX


def phone_serve_parallel(parallel) -> int:
    """Phone relaunch stays at one slot. Two slots double KV pressure."""
    try:
        n = int(parallel)
    except (TypeError, ValueError):
        return 1
    return 1 if n > 1 else max(n, 1)


def is_phone_host(host_info) -> bool:
    if not isinstance(host_info, dict):
        return False
    if host_info.get("kind") == "phone":
        return True
    return str(host_info.get("os") or "").lower().startswith("android")