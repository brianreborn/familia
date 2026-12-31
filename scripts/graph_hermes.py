#!/usr/bin/env python3
"""Run a private instance of the pinned Hermes Webapp for one graph gateway."""
import asyncio
import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit

import familia_auth
import hermes_harness as harness


def profile(port):
    cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "familia" / ("graph-hermes-%d" % port)


def configure(home, port, options):
    key = familia_auth._read_nofollow(options["keyFile"])
    if not key:
        raise SystemExit("Cannot read graph caller key")
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    alias = options["alias"]
    endpoint = {"provider": "custom", "base_url": f"http://127.0.0.1:{port}/v1", "api_key": key}
    # The Webapp is a graph client. Its auxiliary requests use the same public
    # alias and credential as chat, including any graph fallback or auto route.
    aux = {task: dict(endpoint, model=alias, timeout=3600)
           for task in (*harness.AUX_TASKS, *harness.MODAL_AUX_TASKS)}
    cfg = {
        "_config_version": DEFAULT_CONFIG["_config_version"],
        "model": dict(endpoint, default=alias, context_length=options["ctx"]),
        "auxiliary": dict(aux, free_only=True, transient_retries=2),
        "agent": {"reasoning_effort": "none"},
        "fallback_providers": [],
        "gateway": {"multiplex_profiles": False},
        "webapp": {"enabled": True, "host": "127.0.0.1", "port": options["privatePort"]},
    }
    harness.write_config(home / "config.yaml", cfg)


def link(home, port):
    # This control socket is restricted to the local OS user. A graph inference
    # credential alone must never grant the Webapp's terminal and file access.
    from hermes_cli.webapp_launcher import _control, GatewayUnreachable
    try:
        reply = _control(home, "webapp-launch")
    except GatewayUnreachable:
        raise SystemExit("Hermes Webapp is not running for this port")
    url = (reply.get("result") or {}).get("url", "")
    ticket = parse_qs(urlsplit(url).fragment).get("ticket", [""])[0]
    if not ticket or not all(c.isalnum() or c in "-_" for c in ticket):
        raise SystemExit("Hermes Webapp has no one-use link available yet")
    print(f"http://127.0.0.1:{port}/hermes/webapp/launch#ticket={ticket}")


def main():
    action, public_port, source = sys.argv[1:]
    port = int(public_port)
    home = profile(port)
    source = Path(source).resolve()
    os.umask(0o077)
    harness.ensure_private_dir(home)
    harness.ensure_private_dir(home / "install-state")
    # Isolate host rendezvous as well as config. Never attach to, replace, or
    # publish profiles from the user's normal Hermes gateway.
    os.environ.update({
        "HERMES_HOME": str(home),
        "HERMES_GATEWAY_LOCK_DIR": str(home / "locks"),
        "HERMES_GATEWAY_EXTERNAL_SUPERVISOR": "1",
        "HERMES_WEBAPP_DIST": str(source / "apps/desktop/dist-webapp"),
        # v1.1.2 otherwise selects the dependency environment recorded by its
        # own updater. A named state directory keeps the interpreter Familia chose.
        "HERMES_INSTALL_STATE_DIR": str(home / "install-state"),
    })
    sys.path.insert(0, str(source))
    import hermes_bootstrap  # noqa: F401 - upstream entrypoint bootstrap
    if action == "--link":
        return link(home, port)
    if action != "--serve":
        raise SystemExit("Expected --serve or --link")
    configure(home, port, json.load(sys.stdin))
    # The public proxy handles browser update requests. Refuse updates initiated
    # inside this managed gateway as well, before they can replace its modules.
    from hermes_cli import update_contract
    update_command = str(Path(__file__).resolve().parents[1] / "familia") + " update"

    def managed_update(_project_root):
        return update_contract.UpdateRefusal(
            code="familia-managed",
            message="Familia manages this Hermes installation. Update Familia, rebuild the Hermes webapp, "
                    "and restart Familia: " + update_command,
            update_command=update_command,
        )

    update_contract.evaluate_update_admission = managed_update
    os.chdir(home)
    # Run the gateway lifecycle in the supervised process. The interactive
    # 'webapp' command instead starts a detached gateway and opens a browser.
    from gateway.run import start_gateway
    if not asyncio.run(start_gateway()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
