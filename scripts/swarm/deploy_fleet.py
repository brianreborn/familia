#!/usr/bin/env python3
"""Deploy an already-tested Familia revision to enrolled hosts.

The controller never invokes a model binary directly. It updates a clean checkout,
regenerates the host graph, runs the graph validator, starts through start.sh, and
checks the declared health endpoints. Failed hosts stay on the attempted revision
and are retried by the caller using the recorded backoff ledger.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import enroll  # noqa: E402  (#848 item 5: inventory comes from the untracked enroll file)

DEFAULT_REMOTE_ROOT = "~/familia"
DEFAULT_LOCAL_HEALTH_PORT = 18080
DEFAULT_REMOTE_HEALTH_PORT = 9931
LEDGER = Path(os.environ.get("FAMILIA_DEPLOY_LEDGER", ROOT / ".cache" / "fleet-deploy.jsonl"))


def dedupe_hosts(hosts: list[str], reg: dict | None = None) -> list[tuple[str, str | None]]:
    """Collapse the names of one physical device (a host and its aliases).

    Names resolve through registry/fleet-hosts.yaml (canonical host IDs); the first
    name given for a device wins and later aliases of the same host ID are dropped.
    Unknown names pass through with host_id None.
    """
    sys.path.insert(0, str(ROOT / "scripts" / "fleet"))
    import hostid  # noqa: E402
    if reg is None:
        try:
            reg = hostid.load_registry()
        except (OSError, ImportError):
            reg = {}
    out, seen = [], set()
    for h in hosts:
        hid = hostid.resolve(h, reg)
        if hid and hid in seen:
            continue
        if hid:
            seen.add(hid)
        out.append((h, hid))
    return out


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run(cmd: list[str], timeout: int) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout, check=False)
        return p.returncode, p.stdout[-12000:]
    except subprocess.TimeoutExpired as e:
        output = e.stdout or ""
        if isinstance(output, bytes):
            output = output.decode(errors="replace")
        return 124, output[-12000:] + "\nTIMEOUT\n"


def record(entry: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")


def this_graph_host() -> str | None:
    """Graph host id for this machine, or None if unknown or ambiguous."""
    try:
        import start_graph
        graph = start_graph.graph_validator.load(str(ROOT / "graph.yaml"))
        return start_graph._os_host_matches(graph, socket.gethostname())
    except Exception:
        return None


def machine_matches_host(host: str) -> bool:
    """True when this machine is the declared graph host (key or local_names)."""
    try:
        import start_graph
        graph = start_graph.graph_validator.load(str(ROOT / "graph.yaml"))
        hostname = socket.gethostname()
        if start_graph._os_host_matches(graph, hostname) == host:
            return True
        return start_graph._pin_claims_hostname(graph, host, hostname)
    except Exception:
        short = (socket.gethostname() or "").strip().split(".", 1)[0]
        return bool(short) and short == host


def is_angel_controller() -> bool:
    """True when this machine is the fleet's local deploy controller.

    The controller is the graph host that claims this OS hostname. Callers that
    apply a local enroll target still check machine_matches_host() for that host.
    """
    me = this_graph_host()
    return bool(me) and machine_matches_host(me)


def _shell_cd(root: str) -> str:
    """Format `cd <root>` preserving leading `~/` expansion while quoting other paths."""
    if root == "~" or root.startswith("~/"):
        return f"cd {root}"
    return f"cd {shlex.quote(root)}"


def _deploy_script(root: str, host: str, ref: str, port: int, detach_mode: str | None = None) -> str:
    qhost = shlex.quote(host)
    qref = shlex.quote(ref)
    if detach_mode:
        dm = f"DETACH_MODE={shlex.quote(detach_mode)}"
    else:
        dm = 'DETACH_MODE=$(command -v screen >/dev/null 2>&1 && echo screen || echo nohup)'
    health = (
        f"{{ i=0; while [ \"$i\" -lt 20 ]; do "
        f"curl -fsS http://127.0.0.1:{int(port)}/health && break; "
        f"i=$((i + 1)); sleep 1; done; "
        f"curl -fsS http://127.0.0.1:{int(port)}/health; }}"
    )
    return (
        f"{_shell_cd(root)} && "
        f"git fetch origin {qref} && "
        f"git checkout --detach FETCH_HEAD && "
        f"git diff --quiet && "
        f"python3 scripts/generate_graph.py {qhost} && "
        f"python3 scripts/validate_graph.py --graph generated/graph-{qhost}.yaml --host {qhost} && "
        f"{dm} sh ./start.sh --host {qhost} --yes && "
        f"{health}"
    )


def deploy(host: str, ref: str, *, apply: bool, timeout: int, entry: dict | None = None) -> dict:
    """Deploy one host. `entry` is its enroll-file settings (target/root/health_port)."""
    entry = entry or {}
    target = entry.get("target") or host
    if not apply:
        return {"host": host, "ref": ref, "status": "dry-run", "target": target, "ts": now()}
    detach_mode = entry.get("detach_mode") or os.environ.get("FAMILIA_DETACH_MODE") or None
    if target == "local":
        root = entry.get("root") or str(ROOT)
        port = entry.get("health_port") or DEFAULT_LOCAL_HEALTH_PORT
        command = ["sh", "-c", _deploy_script(root, host, ref, int(port), detach_mode=detach_mode)]
    else:
        root = entry.get("root") or DEFAULT_REMOTE_ROOT
        port = entry.get("health_port") or DEFAULT_REMOTE_HEALTH_PORT
        command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", target,
                   _deploy_script(root, host, ref, int(port), detach_mode=detach_mode)]
    rc, output = run(command, timeout)
    return {"host": host, "ref": ref, "status": "healthy" if rc == 0 else "failed",
            "rc": rc, "output": output, "ts": now()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default="main")
    ap.add_argument("--hosts", default="",
                    help="comma-separated host names (default: every host in the untracked enroll file)")
    ap.add_argument("--apply", action="store_true", help="perform deployment; default is a plan")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--retry", action="store_true", help="retry failed hosts with documented backoff")
    args = ap.parse_args(argv)
    hosts = [h.strip() for h in args.hosts.split(",") if h.strip()]
    try:
        entries = enroll.load(required=not hosts)
        hosts = hosts or enroll.hosts()
    except enroll.EnrollError as e:
        print(f"deploy_fleet: {e}", file=sys.stderr)
        return 2
    hosts = dedupe_hosts(hosts)
    if args.apply:
        for host, _host_id in hosts:
            entry = entries.get(host) or {}
            target = entry.get("target") or host
            if target == "local" and not machine_matches_host(host):
                print(json.dumps({"host": host, "ref": args.ref, "status": "refused",
                                  "output": "local apply must run on the declared host"}))
                return 2
    failures = 0
    for host, host_id in hosts:
        attempt = 0
        while True:
            attempt += 1
            result = deploy(host, args.ref, apply=args.apply, timeout=args.timeout, entry=entries.get(host))
            result["attempt"] = attempt
            result["host_id"] = host_id
            record(result)
            print(json.dumps(result, sort_keys=True))
            if result["status"] in ("healthy", "dry-run"):
                break
            if not args.retry:
                failures += 1
                break
            time.sleep(min(900, 30 * (2 ** min(attempt - 1, 5))))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
