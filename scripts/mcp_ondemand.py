#!/usr/bin/env python3
"""On-demand MCP bundles for local devices (Hermes graph + llama stdio).

Policy: if the MCP's command is already on PATH, or a pin checkout is present,
we wire config only and never download or run package managers.

usage:
  python3 scripts/mcp_ondemand.py list
  python3 scripts/mcp_ondemand.py status [NAME...]
  python3 scripts/mcp_ondemand.py install [--dry-run] NAME...
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

MCP_DIR = os.path.join(ROOT, "config", "mcp")

# NAME -> spec. path_command: shutil.which gate before any install step.
BUNDLES = {
    "zword": {
        "title": "zword (stdio document analysis for llama-server)",
        "path_command": "zword-mcp",
        "config": "zword.json",
        "config_template": "zword.json.orig",
        "install_hint": "cargo install zword-mcp   # or put zword-mcp on PATH",
        "try_install": ["cargo", "install", "zword-mcp"],
    },
    "agent-reach": {
        "title": "Agent-Reach (reach tools; Hermes skill + doctor MCP)",
        "path_command": "agent-reach",
        "pin_name": "agent-reach",
        "config": "agent-reach.json",
        "install_hint": "python3 scripts/sync_pins.py --pin agent-reach",
    },
}


def say(msg: str) -> None:
    print("mcp-ondemand: %s" % msg, file=sys.stderr)


def _pin_checkout(pin_name: str) -> str | None:
    for cand in (os.path.join(ROOT, pin_name), os.path.join(ROOT, "..", pin_name)):
        if os.path.isdir(os.path.join(cand, "agent_reach")):
            return os.path.realpath(cand)
    return None


def satisfied(spec: dict) -> tuple[bool, str]:
    """True when no download should run; second value is a short reason."""
    cmd = spec.get("path_command")
    if cmd and shutil.which(cmd):
        return True, "on PATH as %s" % shutil.which(cmd)
    pin = spec.get("pin_name")
    if pin:
        checkout = _pin_checkout(pin)
        if checkout:
            return True, "pin checkout %s" % checkout
    return False, "not on PATH and no pin checkout"


def wire_zword(spec: dict, dry: bool) -> list[str]:
    dst = os.path.join(MCP_DIR, spec["config"])
    src = os.path.join(MCP_DIR, spec.get("config_template", spec["config"]))
    actions = []
    if os.path.isfile(dst):
        try:
            cur = json.load(open(dst, encoding="utf-8"))
            if cur.get("mcpServers"):
                actions.append("ok %s (already has mcpServers)" % dst)
                return actions
        except (OSError, json.JSONDecodeError):
            pass
    if not os.path.isfile(src):
        say("missing template %s" % src)
        return actions
    text = open(src, encoding="utf-8").read()
    if dry:
        actions.append("[dry-run] would write %s from %s" % (dst, src))
        return actions
    os.makedirs(MCP_DIR, mode=0o700, exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(text)
    actions.append("wrote %s" % dst)
    return actions


def wire_agent_reach(dry: bool) -> list[str]:
    import familia_agent_reach as ar

    dst = os.path.join(MCP_DIR, "agent-reach.json")
    checkout = ar.pin_checkout() or os.path.join(ROOT, ar.PIN_NAME)
    body = {
        "mcpServers": {
            "agent-reach": {
                "command": "python3",
                "args": ["-m", "agent_reach.integrations.mcp_server"],
                "cwd": checkout,
                "timeout_ms": 30000,
            }
        }
    }
    if dry:
        return ["[dry-run] would write %s" % dst]
    os.makedirs(MCP_DIR, mode=0o700, exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(body, fh, indent=2)
        fh.write("\n")
    return ["wrote %s" % dst]


def try_install(spec: dict, dry: bool) -> int:
    if spec.get("pin_name"):
        if dry:
            say("[dry-run] %s" % spec["install_hint"])
            return 0
        r = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "sync_pins.py"),
             "--pin", spec["pin_name"], "--root", ROOT],
            cwd=ROOT,
        )
        return r.returncode
    cmd = spec.get("try_install")
    if not cmd:
        say(spec.get("install_hint", "no automatic install; see docs"))
        return 1
    if dry:
        say("[dry-run] would run: %s" % " ".join(cmd))
        return 0
    if not shutil.which(cmd[0]):
        say("%s not on PATH; %s" % (cmd[0], spec.get("install_hint", "")))
        return 1
    r = subprocess.run(cmd, cwd=ROOT)
    return r.returncode


def install_one(name: str, dry: bool = False) -> int:
    spec = BUNDLES.get(name)
    if not spec:
        say("unknown bundle %r (choices: %s)" % (name, ", ".join(sorted(BUNDLES))))
        return 2
    ok, reason = satisfied(spec)
    if ok:
        say("%s: %s — wiring only (no download)" % (name, reason))
    else:
        say("%s: %s" % (name, reason))
        if not dry:
            code = try_install(spec, dry=False)
            if code != 0:
                return code
            ok2, reason2 = satisfied(spec)
            if not ok2:
                say("%s: still missing after install (%s)" % (name, reason2))
                return 1
            say("%s: ready (%s)" % (name, reason2))
        else:
            try_install(spec, dry=True)

    if name == "zword":
        for line in wire_zword(spec, dry):
            say(line)
    elif name == "agent-reach":
        for line in wire_agent_reach(dry):
            say(line)
    return 0


def cmd_status(names: list[str]) -> int:
    for name in names:
        spec = BUNDLES[name]
        ok, reason = satisfied(spec)
        cfg = os.path.join(MCP_DIR, spec.get("config", ""))
        cfg_ok = False
        if os.path.isfile(cfg):
            try:
                cfg_ok = bool(json.load(open(cfg, encoding="utf-8")).get("mcpServers"))
            except (OSError, json.JSONDecodeError):
                cfg_ok = False
        print("%s  ready=%s  wired=%s  %s" % (name, ok, cfg_ok, reason))
    return 0


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="bundles we can wire on demand")

    p_st = sub.add_parser("status", help="PATH / pin / config for each bundle")
    p_st.add_argument("names", nargs="*", choices=sorted(BUNDLES))

    p_in = sub.add_parser("install", help="wire MCP config; download only if not on PATH")
    p_in.add_argument("names", nargs="+", choices=sorted(BUNDLES))
    p_in.add_argument("--dry-run", "-n", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd == "list":
        for k, spec in sorted(BUNDLES.items()):
            print("%s\t%s" % (k, spec["title"]))
        return 0
    if args.cmd == "status":
        names = args.names or sorted(BUNDLES)
        return cmd_status(names)
    rc = 0
    for name in args.names:
        if install_one(name, dry=args.dry_run) != 0:
            rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())