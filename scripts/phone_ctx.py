"""Phone (Termux Android) LFM3 serving context and marginal-RAM policy."""
from __future__ import annotations

import os

# Default per-node ctx on galaxy handsets: half trained max; router clamp still applies.
PHONE_SERVE_CTX = 65536
PHONE_TRAINED_CTX_MAX = 128000


def memory_marginal_ok() -> bool:
    """When set, tight RAM / overcommit preflight becomes advisory (warning) instead of blocking."""
    v = os.environ.get("FAMILIA_MEMORY_MARGINAL_OK", "").strip().lower()
    return v in ("1", "yes", "on", "force", "ok")


def phone_marginal_force() -> bool:
    """Deprecated alias for memory_marginal_ok()."""
    return memory_marginal_ok()


def phone_serve_ctx() -> int:
    """Serving -c for phone graphs; FAMILIA_PHONE_CTX overrides up to trained max."""
    raw = os.environ.get("FAMILIA_PHONE_CTX", "").strip()
    if raw.isdigit():
        n = int(raw)
        if n > 0:
            return min(n, PHONE_TRAINED_CTX_MAX)
    return PHONE_SERVE_CTX


def is_phone_host(host_info) -> bool:
    if not isinstance(host_info, dict):
        return False
    if host_info.get("kind") == "phone":
        return True
    return str(host_info.get("os") or "").lower().startswith("android")