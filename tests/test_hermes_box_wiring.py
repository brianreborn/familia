"""Hermes on box: the rendered config reaches the box node with that node's own
instance key, the box resolves as graph host 'box' (not a stale pin), and the box
coder clears the hermes-agent 64K floor so `scripts/hermes.sh --model dogfood-coder`
can adopt it. Frontend only: nothing here starts or probes a server."""
import os
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import hermes_harness as hh
import hermes_modes as hm

BOX_HOSTNAME = "grok-bot-vm-414137730"   # one of hosts.box.local_names


def _graph():
    g = yaml.safe_load(open(os.path.join(ROOT, "graph.yaml")))
    g["_path"] = os.path.join(ROOT, "graph.yaml")
    return g


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
    for name in ("FAMILIA_API_KEY", "LLAMA_API_KEY", "API_KEY_FILE", "FAMILIA_PORT", "FAMILIA_HOST",
                 "FAMILIA_ALLOW_CLOUD"):
        monkeypatch.delenv(name, raising=False)
    return home


def _key_file(home, port, key):
    d = home / ".config" / "familia" / "instances" / str(port)
    d.mkdir(parents=True)
    f = d / "api-keys"
    f.write_text(f"# familia instance key for :{port}\n{key}\n", encoding="utf-8")
    f.chmod(0o600)


def _pin(home, name):
    d = home / ".local" / "state" / "familia"
    d.mkdir(parents=True)
    (d / "hostname").write_text(name + "\n", encoding="utf-8")


def test_box_coder_clears_the_hermes_floor():
    g = _graph()
    n = g["nodes"]["dogfood-coder"]
    assert n["host"] == "box" and n["port"] == 18121 and n["status"] == "active"
    assert hm.slot(n) >= g["agents"]["hermes"]["min_ctx"]


def test_stale_pin_does_not_hide_the_box(isolated_home, monkeypatch):
    """A leftover pin naming another declared host must not make Hermes think the box is it."""
    _pin(isolated_home, "shalom")
    monkeypatch.setattr(hm.socket, "gethostname", lambda: BOX_HOSTNAME)
    assert hh.local_graph_host(_graph()) == "box"


def test_explicit_host_still_wins(isolated_home, monkeypatch):
    monkeypatch.setattr(hm.socket, "gethostname", lambda: BOX_HOSTNAME)
    monkeypatch.setenv("FAMILIA_HOST", "miryam")
    assert hh.local_graph_host(_graph()) == "miryam"


def test_unknown_machine_has_no_graph_host(isolated_home, monkeypatch):
    monkeypatch.setattr(hm.socket, "gethostname", lambda: "not-a-fleet-host")
    assert hh.local_graph_host(_graph()) is None


def test_single_mode_on_box_refuses_another_hosts_node(isolated_home, monkeypatch):
    """The OS hostname is not a graph key on box; the guard must still see host 'box'."""
    monkeypatch.setattr(hm.socket, "gethostname", lambda: BOX_HOSTNAME)
    with pytest.raises(SystemExit) as e:
        hm.single_agent(_graph(), "hermes", "coder")
    assert "this is box" in str(e.value)


def test_render_uses_the_box_nodes_own_instance_key(isolated_home, monkeypatch):
    _key_file(isolated_home, 9931, "default-instance-key")
    _key_file(isolated_home, 18121, "box-coder-key")
    monkeypatch.setattr(hm.socket, "gethostname", lambda: BOX_HOSTNAME)
    g2, name = hm.single_agent(_graph(), "hermes", "dogfood-coder")
    home, base, _, _ = hh.render(g2, name, user_cfg_path=str(isolated_home / "no-user-config.yaml"))
    assert base == "http://127.0.0.1:18121/v1"
    cfg = yaml.safe_load(open(os.path.join(home, "config.yaml")))
    assert cfg["model"]["base_url"] == base
    assert cfg["model"]["context_length"] == 65536
    assert cfg["model"]["api_key"] == "box-coder-key"
    aux = [v for v in cfg["auxiliary"].values() if isinstance(v, dict) and "api_key" in v]
    assert aux and all(v["api_key"] == "box-coder-key" for v in aux)


def test_render_explicit_key_override_still_wins(isolated_home, monkeypatch):
    _key_file(isolated_home, 18121, "box-coder-key")
    monkeypatch.setenv("LLAMA_API_KEY", "operator-key")
    monkeypatch.setattr(hm.socket, "gethostname", lambda: BOX_HOSTNAME)
    g2, name = hm.single_agent(_graph(), "hermes", "dogfood-coder")
    home, _, _, _ = hh.render(g2, name, user_cfg_path=str(isolated_home / "no-user-config.yaml"))
    cfg = yaml.safe_load(open(os.path.join(home, "config.yaml")))
    assert cfg["model"]["api_key"] == "operator-key"
