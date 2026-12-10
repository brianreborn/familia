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


@pytest.mark.skipif(not shutil.which("openssl"), reason="needs openssl")
def test_cross_host_link_unit_and_cert_only_sync(tmp_path, monkeypatch):
    """A hub and a leaf on different hosts over loopback: the hub gets the SSH reverse-forward unit, the leaf
    the local-forward one, and only this host's key is made; peer certificates are swapped, never keys."""
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import irc_nexus as irc  # noqa: PLC0415
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("socket.gethostname", lambda: "hub-a")
    cfg_path = str(tmp_path / "cfg" / "familia" / "irc.yaml")
    cfg = irc.load(cfg_path)
    cfg["nodes"] = [dict({"name": "hub-a", "role": "hub"}, **{k: v for k, v in irc.NODE_DEFAULTS.items() if k != "role"}),
                    dict({"name": "leaf-b"}, **irc.NODE_DEFAULTS)]
    cfg["nodes"][0].update(client_port=16697, link_port=17000)
    cfg["nodes"][1].update(client_port=16698, link_port=17001)
    irc.make_certs(cfg, cfg_path)
    tls = tmp_path / "cfg" / "familia" / "irc" / "tls"
    assert (tls / "hub-a.key").exists() and not (tls / "leaf-b.key").exists()
    (peer,) = [t for t in irc.link_tunnels(cfg, "hub-a")]
    assert peer[0]["name"] == "leaf-b" and peer[1] == "R" and peer[2] == 17000
    unit = irc.tunnel_unit(cfg, "hub-a", *peer)
    assert "-R 127.0.0.1:17000:127.0.0.1:17000 leaf-b" in unit and "After=familia-irc-hub-a.service" in unit
    monkeypatch.setattr("socket.gethostname", lambda: "leaf-b")
    (peer,) = irc.link_tunnels(cfg, "leaf-b")
    assert peer[1] == "L" and peer[2] == 17000
    assert "-L 127.0.0.1:17000:127.0.0.1:17000 hub-a" in irc.tunnel_unit(cfg, "leaf-b", *peer)
