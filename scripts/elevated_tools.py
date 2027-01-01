#!/usr/bin/env python3
"""Router opt-in for nodes with elevated tools (#199). Off by default.

A graph node whose tool grant goes beyond read-only (server_tools "all", or any tool that can run
commands or write files) is NOT routed implicitly by the graph router. This setting turns that on.

Setting `allow_elevated_tools`, on when ANY of:
  - the file ${XDG_CONFIG_HOME:-~/.config}/familia/allow_elevated_tools exists (the menu writes it;
    %APPDATA%\\familia on Windows)
  - the environment has FAMILIA_ALLOW_ELEVATED_TOOLS=1
  - routes.yaml has `allow_elevated_tools: true`

Usage:
  python3 scripts/elevated_tools.py status    show whether it is on and where it comes from
  python3 scripts/elevated_tools.py toggle    the menu entry: explains, asks, turns it on or off
  python3 scripts/elevated_tools.py enable    show the warning, then ask for typed confirmation
  python3 scripts/elevated_tools.py disable   turn the file setting off (no confirmation needed)
Enabling needs a real terminal and the typed word ENABLE; there is no bypass flag.
"""
import os
import sys
import time

ENV_NAME = "FAMILIA_ALLOW_ELEVATED_TOOLS"
SETTING = "allow_elevated_tools"
CONFIRM_WORD = "ENABLE"
MENU_LABEL = "Router: allow nodes with elevated tools (off by default; asks for confirmation)"

WARNING = (
    "WARNING: ELEVATED TOOLS.\n"
    "Some nodes are launched with tools that can RUN COMMANDS or WRITE FILES on this host.\n"
    "If you turn this on, the router will route requests to those nodes.\n"
    "Anything that can reach the router with a valid key, and any text a model reads, can then\n"
    "trigger those tools on this host. Only turn this on for a host and network you fully trust.\n"
    "It is off by default and stays off until you confirm here."
)
LOG_WARNING = (
    "WARNING: allow_elevated_tools is ON ({source}): nodes whose tools can run commands or write files "
    "on this host are routed, so anything that can reach this router can trigger them. "
    "Turn it off: python3 scripts/elevated_tools.py disable (menu: " + MENU_LABEL + ")."
)
REFUSED_HOW_TO = (
    "{node} grants tools beyond read-only (they can run commands or write files on the host), so it is "
    "not routed by default. To allow it, turn on allow_elevated_tools: menu '" + MENU_LABEL + "', or "
    "python3 scripts/elevated_tools.py enable, or " + ENV_NAME + "=1, or allow_elevated_tools: true in "
    "routes.yaml. Only do this on a host and network you trust. Or route the node explicitly in routes.yaml."
)


def setting_path(env=None):
    env = os.environ if env is None else env
    if os.name == "nt":
        base = env.get("APPDATA") or os.path.expanduser("~")
    else:
        base = env.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "familia", SETTING)


def source(env=None, doc=None):
    """Where the setting is on from ('routes.yaml', 'environment', 'file <path>'), else None."""
    env = os.environ if env is None else env
    if isinstance(doc, dict) and doc.get(SETTING) is True:
        return "routes.yaml"
    if str(env.get(ENV_NAME, "")).strip().lower() in ("1", "true", "yes", "on"):
        return "environment " + ENV_NAME
    p = setting_path(env)
    try:
        with open(p, encoding="utf-8") as f:
            if f.read(16).startswith("enabled"):
                return "file " + p
    except OSError:
        pass
    return None


def enabled(env=None, doc=None):
    return source(env, doc) is not None


def _write(env=None):
    p = setting_path(env)
    os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
    old = os.umask(0o077)
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write("enabled " + time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + "\n")
    finally:
        os.umask(old)
    return p


def enable(stdin=None, out=None, env=None):
    stdin = stdin or sys.stdin
    out = out or sys.stdout
    if not stdin.isatty():
        print("elevated_tools: enabling needs a terminal (typed confirmation); nothing changed", file=sys.stderr)
        return 2
    print(WARNING, file=out)
    print(f"Type {CONFIRM_WORD} to turn this on (anything else cancels): ", end="", file=out, flush=True)
    answer = stdin.readline().strip()
    if answer != CONFIRM_WORD:
        print("Cancelled. Elevated-tool nodes stay off.", file=out)
        return 1
    print(f"allow_elevated_tools ON ({_write(env)}). Restart the router to apply.", file=out)
    return 0


def disable(env=None, out=None):
    out = out or sys.stdout
    try:
        os.unlink(setting_path(env))
    except FileNotFoundError:
        pass
    left = source(env)
    print("allow_elevated_tools OFF. Restart the router to apply (a running router keeps routing elevated nodes until it restarts)."
          if left is None else f"file setting removed, but still ON from {left}. Restart the router to apply.", file=out)
    return 0 if left is None else 1


def status(env=None, out=None):
    out = out or sys.stdout
    src = source(env)
    print(f"allow_elevated_tools: {'ON from ' + src if src else 'OFF (default)'}", file=out)
    return 0


def toggle(stdin=None, out=None, env=None):
    stdin = stdin or sys.stdin
    out = out or sys.stdout
    status(env, out)
    if source(env) is None:
        return enable(stdin, out, env)
    print("Turn it off now? [y/N] ", end="", file=out, flush=True)
    if stdin.readline().strip().lower() in ("y", "yes"):
        return disable(env, out)
    print("Left on.", file=out)
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    cmd = argv[0]
    if len(argv) > 1:   # no flags at all: in particular no way to skip the confirmation
        print(f"elevated_tools: unexpected argument {argv[1]!r}; {cmd} takes none", file=sys.stderr)
        return 2
    if cmd == "status":
        return status()
    if cmd == "toggle":
        return toggle()
    if cmd == "enable":
        return enable()
    if cmd == "disable":
        return disable()
    print(f"elevated_tools: unknown command {cmd!r} (status|toggle|enable|disable)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
