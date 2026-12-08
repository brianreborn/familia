#!/usr/bin/env python3
"""Operator host enrollment, read from an untracked local file (#848 item 5).

The fleet inventory is not part of the source tree. Deploy and self-heal read the
hosts they may contact from ``local.enroll.yaml`` at the repo root (untracked;
override with ``FAMILIA_ENROLL_FILE``). Tracked code carries no built-in host
list: with no enroll file, deploy is a clean error and peer fallbacks are empty.

Format (see ``local.enroll.example.yaml``)::

    hosts:
      worker-a:                 # the name generate_graph/start.sh --host use
        target: local           # "local" = this checkout; else an ssh alias (default: the name)
        health_port: 18080      # optional; default 18080 local, 9931 remote
      worker-b:
        root: ~/familia         # optional remote checkout; default ~/familia
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
ENV = "FAMILIA_ENROLL_FILE"
DEFAULT_NAME = "local.enroll.yaml"
EXAMPLE_NAME = "local.enroll.example.yaml"

# Values end up inside ssh/sh command strings; allow only plain tokens.
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_ROOT = re.compile(r"^[A-Za-z0-9_./~-]{1,255}$")
_FIELDS = {"target", "root", "health_port"}


class EnrollError(RuntimeError):
    """The enroll file is missing or malformed."""


def enroll_path() -> Path:
    env = os.environ.get(ENV, "").strip()
    return Path(env).expanduser() if env else ROOT / DEFAULT_NAME


def _parse(text: str) -> object:
    import familia_yaml  # stdlib fallback when PyYAML is absent
    return familia_yaml.loads(text)


def load(path: Optional[Path] = None, *, required: bool = True) -> Dict[str, dict]:
    """Return {host: entry}. Missing file: EnrollError if required, else {}."""
    p = Path(path) if path is not None else enroll_path()
    if not p.is_file():
        if required:
            raise EnrollError(
                f"no enroll file at {p}; copy {EXAMPLE_NAME} to {DEFAULT_NAME} "
                f"(or set {ENV}) and list your hosts, or pass --hosts"
            )
        return {}
    try:
        data = _parse(p.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001 - report any parse failure cleanly
        raise EnrollError(f"{p}: cannot parse: {e}") from None
    if not isinstance(data, dict):
        raise EnrollError(f"{p}: top level must be a mapping with a hosts: key")
    hosts = data.get("hosts") or {}
    if not isinstance(hosts, dict):
        raise EnrollError(f"{p}: hosts: must be a mapping of host name to settings")
    out: Dict[str, dict] = {}
    for name, entry in hosts.items():
        name = str(name)
        if not _NAME.match(name):
            raise EnrollError(f"{p}: host name {name!r} is not a plain host token")
        entry = entry or {}
        if not isinstance(entry, dict):
            raise EnrollError(f"{p}: hosts.{name} must be a mapping")
        unknown = sorted(set(entry) - _FIELDS)
        if unknown:
            raise EnrollError(f"{p}: hosts.{name}: unknown keys {unknown}")
        target = entry.get("target")
        if target is not None and not (isinstance(target, str) and _NAME.match(target)):
            raise EnrollError(f"{p}: hosts.{name}.target must be 'local' or an ssh alias token")
        root = entry.get("root")
        if root is not None and not (isinstance(root, str) and _ROOT.match(root) and ".." not in root.split("/")):
            raise EnrollError(f"{p}: hosts.{name}.root must be a plain path")
        port = entry.get("health_port")
        if port is not None and (isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535):
            raise EnrollError(f"{p}: hosts.{name}.health_port must be 1..65535")
        out[name] = dict(entry)
    return out


def hosts(path: Optional[Path] = None) -> List[str]:
    """Enrolled host names in file order. Missing file is an EnrollError."""
    found = list(load(path, required=True))
    if not found:
        raise EnrollError(f"{Path(path) if path is not None else enroll_path()}: no hosts enrolled")
    return found


def peers(self_name: str, path: Optional[Path] = None) -> List[str]:
    """Enrolled hosts other than self; [] when no enroll file exists."""
    me = (self_name or "").lower()
    return [h for h in load(path, required=False) if h.lower() != me]
