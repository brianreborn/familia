"""Common path for nexus chat (#958): setup with defaults, ircd.conf, and the no-sudo installer."""
import os
import shutil
import stat
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "scripts", "irc_nexus.py")
INSTALLER = os.path.join(ROOT, "install", "lib", "ircd-hybrid.sh")


def run(tmp_path, *args, check=True):
    env = dict(os.environ, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / "cfg"),
               XDG_STATE_HOME=str(tmp_path / "state"))
    env.pop("FAMILIA_HOSTS_OVERLAY", None)
    r = subprocess.run([sys.executable, TOOL, "--config", str(tmp_path / "cfg" / "familia" / "irc.yaml")]
                       + list(args), capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    if check:
        assert r.returncode == 0, r.stderr
    return r


@pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
def test_setup_defaults_then_conf_links_hub_and_leaf_over_pinned_tls(tmp_path):
    out = run(tmp_path, "setup", "--defaults", "--nodes", "hub-a,leaf-b", "--hub", "hub-a").stdout
    assert "hub-a" in out and "leaf" in out
    tls = tmp_path / "cfg" / "familia" / "irc" / "tls"
    assert stat.S_IMODE(tls.stat().st_mode) == 0o700
    assert stat.S_IMODE((tls / "hub-a.key").stat().st_mode) == 0o600
    hub = run(tmp_path, "conf", "--node", "hub-a", "--stdout").stdout
    leaf = run(tmp_path, "conf", "--node", "leaf-b", "--stdout").stdout
    assert 'name = "leaf-b.familia";' in hub and "hub = yes;" in hub
    assert "tls_certificate_fingerprint" in leaf and "flags = autoconn, tls;" in leaf
    assert "flags = tls, client;" in hub and "flags = tls, server;" in hub
    # two nodes on one address get distinct ports, all above 1024
    assert "port = 6697;" in hub and "port = 6698;" in leaf
    hook = run(tmp_path, "pair-hook", "--node", "leaf-b").stdout.strip()
    assert hook.startswith("#pair ")


@pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
def test_privileged_port_is_refused(tmp_path):
    run(tmp_path, "setup", "--defaults", "--nodes", "solo")
    r = run(tmp_path, "set", "nodes.solo.client_port", "994", check=False)
    assert r.returncode != 0 and "1025" in r.stderr


def test_installer_never_calls_sudo(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    marker = tmp_path / "sudo-called"
    (fake / "sudo").write_text("#!/bin/sh\ntouch %s\nexit 1\n" % marker)
    (fake / "sudo").chmod(0o755)
    env = dict(os.environ, HOME=str(tmp_path), PATH="%s:%s" % (fake, os.environ.get("PATH", "")))
    for args in (["--dry-run"], ["--where"], ["--help"]):
        subprocess.run(["sh", INSTALLER] + args, capture_output=True, text=True, env=env,
                       stdin=subprocess.DEVNULL)
    assert not marker.exists()
