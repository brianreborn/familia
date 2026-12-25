"""emit_dns_zone.py — zone and resolver templates from graph + overlay."""
import os
import sys
import textwrap

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import emit_dns_zone as edz  # noqa: E402
import hosts_overlay as ho  # noqa: E402


@pytest.fixture
def mini_graph(tmp_path):
    graph_path = tmp_path / "graph.yaml"
    graph_path.write_text(
        textwrap.dedent("""\
            version: 2
            hosts:
              miryam:
                kind: laptop
                measured: false
                gpus: null
                addr: REPLACE_ME
              angel:
                kind: desktop
                measured: false
                gpus: null
                addr: REPLACE_ME
              phone7:
                kind: phone
                measured: false
                gpus: null
                addr: REPLACE_ME
                alias_of: galaxy1
            meshes: {}
        """),
        encoding="utf-8",
    )
    overlay = {
        "dns": {
            "zone": "familia",
            "authoritative_addr": "10.0.0.53",
            "kdc_hosts": ["miryam"],
        },
        "hosts": {
            "miryam": {"addr": "10.0.0.9"},
            "angel": {"addr": "10.0.0.25"},
        },
    }
    graph = ho.load_graph_with_overlay(str(graph_path), apply_overlay=False)
    ho.merge_connection_overlay(graph, overlay=overlay)
    return graph, overlay


def test_default_zone_is_familia(mini_graph):
    graph, overlay = mini_graph
    cfg = edz.dns_config(overlay)
    assert cfg["zone"] == "familia"
    assert cfg["krb5_realm"] == "FAMILIA"


def test_zone_file_origin_and_records(mini_graph):
    graph, overlay = mini_graph
    text = edz.emit_zone_text(graph, overlay, serial=2026122401)
    assert "$ORIGIN familia." in text
    assert "miryam\tIN\tA\t10.0.0.9" in text
    assert "angel\tIN\tA\t10.0.0.25" in text
    assert "phone7" not in text  # alias_of skipped
    assert '_kerberos\tIN\tTXT\t"FAMILIA"' in text
    assert "_kerberos._udp\tIN\tSRV\t0 0 88 miryam.familia." in text


def test_hosts_fragment(mini_graph):
    graph, overlay = mini_graph
    text = edz.emit_hosts_fragment(graph, overlay)
    assert "10.0.0.9\tmiryam.familia miryam" in text


def test_advisory_hosts_fill_zone_without_overlay_addr(tmp_path, monkeypatch):
    graph_path = tmp_path / "graph.yaml"
    graph_path.write_text(
        textwrap.dedent("""\
            version: 2
            hosts:
              galaxy1:
                kind: phone
                measured: false
                gpus: null
                addr: REPLACE_ME
            meshes: {}
        """),
        encoding="utf-8",
    )
    adv = tmp_path / "advisory-hosts.yaml"
    adv.write_text(
        "hosts:\n  galaxy1:\n    addr: 192.168.4.40\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(edz, "ADVISORY_HOSTS_PATH", adv)
    overlay = edz.merge_advisory_dns_hosts({"dns": {"zone": "familia", "authoritative_addr": "192.168.4.29"}})
    graph = ho.load_graph_with_overlay(str(graph_path), apply_overlay=False)
    ho.merge_connection_overlay(graph, overlay=overlay)
    text = edz.emit_zone_text(graph, overlay, serial=2026122402)
    assert "galaxy1\tIN\tA\t192.168.4.40" in text


def test_advisory_dns_supplies_hub_without_overlay(tmp_path, monkeypatch):
    adv = tmp_path / "advisory-hosts.yaml"
    adv.write_text(
        "dns:\n  authoritative_addr: 192.168.4.29\nhosts:\n  miryam:\n    addr: 192.168.4.29\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(edz, "ADVISORY_HOSTS_PATH", adv)
    overlay = edz.merge_advisory_dns_hosts({})
    cfg = edz.dns_config(overlay)
    graph = {"hosts": {"miryam": {"addr": "REPLACE_ME"}}}
    ho.merge_connection_overlay(graph, overlay=overlay)
    assert edz.authoritative_hub_ip(cfg, graph, overlay) == "192.168.4.29"


def test_advisory_dns_loads_without_pyyaml(tmp_path, monkeypatch):
    import familia_yaml

    adv = tmp_path / "advisory-hosts.yaml"
    adv.write_text(
        "dns:\n  authoritative_addr: 192.168.4.29\nhosts:\n  miryam:\n    addr: 192.168.4.29\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(edz, "ADVISORY_HOSTS_PATH", adv)
    real_load = familia_yaml.load

    def stdlib_load(path, force_stdlib=False):
        return real_load(path, force_stdlib=True)

    monkeypatch.setattr(familia_yaml, "load", stdlib_load)
    overlay = edz.merge_advisory_dns_hosts({})
    cfg = edz.dns_config(overlay)
    graph = {"hosts": {"miryam": {"addr": "REPLACE_ME"}}}
    ho.merge_connection_overlay(graph, overlay=overlay)
    assert edz.authoritative_hub_ip(cfg, graph, overlay) == "192.168.4.29"


def test_cli_status_hub_when_home_overlay_unreadable(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can still read mode 000 directories")
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked.chmod(0)
    import json
    import subprocess

    try:
        env = {k: v for k, v in os.environ.items() if k != "FAMILIA_HOSTS_OVERLAY"}
        env["HOME"] = str(blocked)
        r = subprocess.run(
            [
                sys.executable,
                os.path.join(ROOT, "scripts", "emit_dns_zone.py"),
                "--graph",
                os.path.join(ROOT, "graph.yaml"),
                "status",
                "--json",
            ],
            capture_output=True,
            text=True,
            env=env,
        )
    finally:
        blocked.chmod(0o755)
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert payload.get("hub_addr")


def test_unbound_template_substitution(mini_graph):
    graph, overlay = mini_graph
    text = edz.emit_unbound_local(graph, overlay)
    assert "forward-addr: 10.0.0.53" in text
    assert 'name: "familia."' in text
    assert "domain-insecure:" in text
    assert "stub-addr" not in text


def test_resolved_dropin(mini_graph):
    graph, overlay = mini_graph
    text = edz.emit_resolved_dropin(graph, overlay)
    assert "DNS=10.0.0.53" in text
    assert "Domains=~familia" in text


def test_unbound_stub_forward_zone(mini_graph):
    graph, overlay = mini_graph
    text = edz.emit_unbound_stub(graph, overlay, nsd_addr="10.0.0.53")
    assert 'name: "familia."' in text or "familia." in text
    assert "forward-addr: 10.0.0.53" in text
    assert "private-domain:" in text
    assert "domain-insecure:" in text
    assert "stub-addr" not in text


def test_nsd_conf_no_refuse_dnssec_lame(mini_graph):
    graph, overlay = mini_graph
    text = edz.emit_nsd_conf(graph, overlay, listen="10.0.0.53")
    assert "refuse-dnssec-lame" not in text


def test_nsd_conf_contains_listen(mini_graph):
    graph, overlay = mini_graph
    text = edz.emit_nsd_conf(graph, overlay, listen="10.0.0.53", zonefile="/tmp/familia.zone")
    assert "10.0.0.53@53" in text
    assert 'zonefile: "/tmp/familia.zone"' in text
    assert 'name: "familia"' in text


def test_dns_status_mentions_familia_commands(mini_graph):
    graph, overlay = mini_graph
    lines = edz.dns_status_lines(graph, overlay)
    blob = "\n".join(lines)
    assert "familia dns nsd" in blob
    assert "familia." in blob


def test_normalize_zone_rejects_bad():
    with pytest.raises(ValueError):
        edz.normalize_zone("bad..zone")


def test_apply_user_bundle(mini_graph, tmp_path, monkeypatch):
    graph, overlay = mini_graph
    dest = tmp_path / "dns"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    import emit_dns_zone as edz

    paths = edz.write_dns_bundle(dest, graph, overlay)
    assert (dest / "familia.zone").is_file()
    assert (dest / "unbound-local.conf").is_file()
    assert (dest / "README.txt").is_file()
    assert len(paths) >= 4

    assert (
        edz.apply_dns(graph, overlay, target="user", dry_run=True) == 0
    )


def test_apply_system_requires_root(mini_graph):
    graph, overlay = mini_graph
    if os.geteuid() == 0:
        pytest.skip("root")
    import emit_dns_zone as edz

    with pytest.raises(SystemExit, match="root"):
        edz.apply_dns(graph, overlay, target="system")


def test_normalize_cli_argv_moves_graph_after_subcommand():
    assert edz.normalize_cli_argv(["status", "--graph", "g.yaml"]) == [
        "--graph",
        "g.yaml",
        "status",
    ]
    assert edz.normalize_cli_argv(
        ["apply", "--graph", "g.yaml", "--dry-run"]
    ) == ["--graph", "g.yaml", "apply", "--dry-run"]


def test_cli_status_graph_after_subcommand(tmp_path):
    graph_path = tmp_path / "graph.yaml"
    graph_path.write_text(
        "version: 2\nhosts:\n  miryam: {kind: laptop, measured: false, gpus: null, addr: REPLACE_ME}\nmeshes: {}\n",
        encoding="utf-8",
    )
    overlay_path = tmp_path / "hosts.local.yaml"
    overlay_path.write_text(
        "dns:\n  authoritative_addr: 10.0.0.53\nhosts:\n  miryam: {addr: 10.0.0.9}\n",
        encoding="utf-8",
    )
    import subprocess

    r = subprocess.run(
        [
            sys.executable,
            os.path.join(ROOT, "scripts", "emit_dns_zone.py"),
            "status",
            "--graph",
            str(graph_path),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "FAMILIA_HOSTS_OVERLAY": str(overlay_path)},
    )
    assert r.returncode == 0, r.stderr
    assert "familia" in r.stdout.lower()


def test_cli_zone_subprocess(mini_graph, tmp_path):
    graph_path = tmp_path / "graph.yaml"
    graph_path.write_text("version: 2\nhosts:\n  miryam: {kind: laptop, measured: false, gpus: null, addr: REPLACE_ME}\nmeshes: {}\n", encoding="utf-8")
    overlay_path = tmp_path / "hosts.local.yaml"
    overlay_path.write_text(
        textwrap.dedent("""\
            dns:
              authoritative_addr: 192.168.1.53
            hosts:
              miryam: {addr: 192.168.1.9}
        """),
        encoding="utf-8",
    )
    import subprocess

    r = subprocess.run(
        [
            sys.executable,
            os.path.join(ROOT, "scripts", "emit_dns_zone.py"),
            "--graph",
            str(graph_path),
            "zone",
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "FAMILIA_HOSTS_OVERLAY": str(overlay_path)},
    )
    assert r.returncode == 0, r.stderr
    assert "$ORIGIN familia." in r.stdout
    assert "192.168.1.9" in r.stdout