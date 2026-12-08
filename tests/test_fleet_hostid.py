"""Fleet host IDs: one physical device -> one canonical ID over every transport."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fleet"))
sys.path.insert(0, str(ROOT / "scripts" / "swarm"))
import hostid  # noqa: E402

REG = hostid.load_registry()


def test_id_format_and_hash_only():
    r = hostid.make_id("Note9.lan", "soc-serial", "ABC 123")
    assert r["host_id"] == "note9-" + r["fingerprint"]
    assert re.fullmatch(r"[0-9a-f]{8}", r["fingerprint"])
    assert "abc" not in json.dumps(r).lower()
    assert r["weak"] is False
    # whitespace/case of the raw anchor do not change the ID
    assert hostid.make_id("note9", "soc-serial", "abc123") == r


def test_two_transports_dedupe_to_one_id():
    # The device reports the same anchor whether reached over Wi-Fi or the adb forward.
    wifi = hostid.make_id("note9", "soc-serial", "deadbeef01")
    usb = hostid.make_id("note9", "soc-serial", "deadbeef01")
    obs = [dict(wifi, alias="note9", transport="wifi"),
           dict(usb, alias="note9-usb", transport="usb-adb-forward")]
    merged = hostid.merge_observations(obs)
    assert list(merged) == [wifi["host_id"]]
    e = merged[wifi["host_id"]]
    assert e["aliases"] == ["note9", "note9-usb"]
    assert [t["kind"] for t in e["transports"]] == ["wifi", "usb-adb-forward"]


def test_label_drift_still_dedupes_by_fingerprint():
    a = hostid.make_id("phone7", "state-uuid", "1b4e28ba-2fa1-41d2-883f-0016d3cca427")
    b = hostid.make_id("galaxy1", "state-uuid", "1b4e28ba-2fa1-41d2-883f-0016d3cca427")
    assert a["host_id"] != b["host_id"] and a["fingerprint"] == b["fingerprint"]
    assert len(hostid.merge_observations([dict(a, alias="phone7"), dict(b, alias="galaxy1")])) == 1


def test_different_devices_stay_separate():
    a = hostid.make_id("galaxy", "soc-serial", "one")
    b = hostid.make_id("galaxy", "soc-serial", "two")
    assert len(hostid.merge_observations([dict(a, alias="x"), dict(b, alias="y")])) == 2


@pytest.mark.parametrize("anchor", [None, "", "unknown", "0123456789ABCDEF", "00000000-0000-0000-0000-000000000000"])
def test_unknown_anchor_falls_back_to_weak_hostname(anchor):
    r = hostid.make_id("galaxy2", "android-serial" if anchor is not None else None, anchor)
    assert r["anchor_type"] == "hostname" and r["weak"] is True
    assert r["host_id"] == "galaxy2-" + hostid.fingerprint("hostname", "galaxy2")


def test_localhost_label_becomes_host():
    assert hostid.make_id("localhost", None, None)["label"] == "host"
    assert hostid.slug("Weird Name!!.local") == "weird-name"


def test_unknown_anchor_type_rejected():
    with pytest.raises(ValueError):
        hostid.fingerprint("ip-address", "192.0.2.1")


def test_registry_and_graph_are_consistent():
    graph = hostid.load_yaml(ROOT / "graph.yaml")
    assert hostid.check(REG, graph) == []
    for g in ("generated/graph-miryam.yaml", "generated/graph-angel.yaml"):
        assert hostid.check(REG, hostid.load_yaml(ROOT / g)) == []


def test_registry_stores_no_raw_identifiers_or_addresses():
    text = (ROOT / "registry" / "fleet-hosts.yaml").read_text(encoding="ascii")
    text = re.sub(r"host_uuid: [0-9a-f-]{36}", "host_uuid: U", text)  # derived/random UUIDs are fine
    assert not re.search(r"\b[0-9a-f]{12,}\b", text, re.I)          # no raw serial/machine-id
    assert not re.search(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", text, re.I)  # no MACs
    assert not re.search(r"\b(10|127|192\.168|172\.(1[6-9]|2\d|3[01]))\.\d+\.\d+", text)  # no LAN IPs
    assert "u0_a" not in text


def test_note9_and_galaxy_aliases_resolve_to_one_entry():
    assert hostid.resolve("note9", REG) == hostid.resolve("note9-usb", REG) == "note9-7140b66c"
    assert hostid.resolve("phone7", REG) == hostid.resolve("galaxy1", REG)
    assert hostid.resolve("phone8", REG) == hostid.resolve("galaxy2", REG)
    assert hostid.resolve("renamed-7140b66c", REG) == "note9-7140b66c"
    assert hostid.resolve("no-such-host", REG) is None
    labels = [e["label"] for e in REG.values()]
    assert "note9-usb" not in labels and len(labels) == len(set(labels))


def test_check_flags_duplicates():
    u = hostid.host_uuid("soc-serial", "x")
    fp = u[:8]
    reg = {"a-" + fp: {"label": "a", "fingerprint": fp, "anchor_type": "soc-serial", "host_uuid": u},
           "b-" + fp: {"label": "b", "fingerprint": fp, "anchor_type": "soc-serial", "host_uuid": u}}
    errs = hostid.check(reg)
    assert any("duplicate device" in e for e in errs) and any("duplicate host_uuid" in e for e in errs)
    one = {"a-" + fp: {"label": "a", "fingerprint": fp, "anchor_type": "soc-serial", "aliases": ["b"], "host_uuid": u}}
    graph = {"hosts": {"a": {"host_id": "a-" + fp}, "b": {"host_id": "a-" + fp}}}
    assert any("share host_id" in e for e in hostid.check(one, graph))
    graph["hosts"]["b"]["alias_of"] = "a"
    assert hostid.check(one, graph) == []


def test_init_state_uuid_only_without_hardware_anchor(tmp_path, monkeypatch):
    env = {"XDG_STATE_HOME": str(tmp_path)}
    monkeypatch.setattr(hostid, "local_anchor", lambda environ=None: (None, None))
    p = hostid.init_state_uuid(env)
    assert p and p.exists() and len(p.read_text().strip()) == 36
    before = p.read_text()
    assert hostid.init_state_uuid(env).read_text() == before  # idempotent
    monkeypatch.setattr(hostid, "local_anchor", lambda environ=None: ("machine-id", "x"))
    assert hostid.init_state_uuid(env) is None


def test_sh_and_python_agree_on_this_host():
    sh = ROOT / "scripts" / "fleet" / "hostid.sh"
    out = subprocess.run(["sh", str(sh), "--json", "--label", "parity"], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    s = json.loads(out.stdout)
    p = hostid.local_id("parity")
    if s["anchor_type"] != p["anchor_type"]:
        pytest.skip("anchor sources differ on this platform: %s vs %s" % (s["anchor_type"], p["anchor_type"]))
    assert s == p


def test_sh_never_prints_raw_machine_id():
    mid = Path("/etc/machine-id")
    if not mid.exists():
        pytest.skip("no /etc/machine-id")
    raw = mid.read_text().strip()
    out = subprocess.run(["sh", str(ROOT / "scripts" / "fleet" / "hostid.sh"), "--json"],
                         capture_output=True, text=True, timeout=30).stdout
    assert raw and raw not in out


def test_deploy_fleet_skips_second_alias_of_same_device():
    import deploy_fleet
    got = deploy_fleet.dedupe_hosts(["note9", "note9-usb", "phone7", "galaxy1", "angel", "newhost"], REG)
    assert [h for h, _ in got] == ["note9", "phone7", "angel", "newhost"]
    assert dict(got)["newhost"] is None


def test_new_files_are_ascii():
    for rel in ("scripts/fleet/hostid.sh", "scripts/fleet/hostid.py", "scripts/fleet/hostid.ps1",
                "scripts/fleet/hostid.cmd", "registry/fleet-hosts.yaml", "docs/fleet-host-ids.md"):
        data = (ROOT / rel).read_bytes()
        if rel.endswith(".ps1"):  # repo rule: UTF-8 BOM for PowerShell 5.1, ASCII after it
            assert data.startswith(b"\xef\xbb\xbf")
            data = data[3:]
        data.decode("ascii")


# ---------------------------------------------------------------- host UUIDs
def test_host_uuid_is_rfc4122_v4_and_prefix_is_the_id_suffix():
    r = hostid.make_id("box", "machine-id", "0123456789abcdef0123456789abcdee")
    u = r["host_uuid"]
    assert hostid.UUID_RE.match(u)
    import uuid as _uuid
    assert _uuid.UUID(u).version == 4 and _uuid.UUID(u).variant == _uuid.RFC_4122
    assert u[:8] == r["fingerprint"] and r["host_id"].endswith(u[:8])
    assert "0123456789abcdef" not in u


def test_state_uuid_is_used_verbatim():
    v = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"
    r = hostid.make_id("galaxy1", "state-uuid", v.upper())
    assert r["host_uuid"] == v and r["host_id"] == "galaxy1-1b4e28ba" and not r["weak"]
    # not a v4 UUID -> falls back to weak hostname instead of trusting it
    assert hostid.make_id("galaxy1", "state-uuid", "1b4e28ba-2fa1-11d2-883f-0016d3cca427")["anchor_type"] == "hostname"


def test_registry_has_unique_uuid_per_host_and_galaxies_are_pinned():
    us = [e["host_uuid"] for e in REG.values()]
    assert len(us) == len(set(us)) and all(hostid.UUID_RE.match(u) for u in us)
    for name in ("galaxy1", "galaxy2"):
        hid = hostid.resolve(name, REG)
        e = REG[hid]
        assert e["anchor_type"] == "state-uuid" and hid.endswith(e["host_uuid"][:8])
        # the phone still reports its weak ID until --init is run on it
        weak = hostid.make_id(name, None, None)["host_id"]
        assert weak in e["previous_ids"]
        # weak previous IDs are history, not live aliases (Boundary M2)
        assert hostid.resolve(weak, REG) is None
        assert hostid.resolve(weak, REG, historical=True) == hid
    assert hostid.resolve("phone7", REG) == hostid.resolve("galaxy1", REG)


def test_check_flags_bad_and_duplicate_uuids():
    a = hostid.make_id("a", "soc-serial", "1")
    b = hostid.make_id("b", "soc-serial", "2")
    ent = lambda r, u: {"label": r["label"], "fingerprint": r["fingerprint"], "anchor_type": "soc-serial", "host_uuid": u}
    assert hostid.check({a["host_id"]: ent(a, a["host_uuid"]), b["host_id"]: ent(b, b["host_uuid"])}) == []
    assert any("not a lowercase RFC 4122" in e for e in hostid.check({a["host_id"]: ent(a, "nope")}))
    assert any("prefix" in e for e in hostid.check({a["host_id"]: ent(a, b["host_uuid"])}))
    reg = {a["host_id"]: ent(a, a["host_uuid"]), b["host_id"]: ent(b, a["host_uuid"])}
    assert any("prefix" in e for e in hostid.check(reg))


def test_sh_state_uuid_matches_python(tmp_path):
    v = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"
    (tmp_path / "familia").mkdir()
    (tmp_path / "familia" / "host-uuid").write_text(v + "\n")
    sh = ROOT / "scripts" / "fleet" / "hostid.sh"
    # run with no machine-id visible is not possible here; check the derivation path directly
    out = subprocess.run(["sh", str(sh), "--json", "--label", "x"], capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "XDG_STATE_HOME": str(tmp_path), "HOME": str(tmp_path)})
    s = json.loads(out.stdout)
    assert hostid.UUID_RE.match(s["host_uuid"]) and s["host_id"] == "x-" + s["host_uuid"][:8]
    if s["anchor_type"] == "state-uuid":
        assert s["host_uuid"] == v


# ---------------------------------------------------------------- Boundary #758 review
import stat as _stat

needs_posix = pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")


def _no_anchor(monkeypatch):
    def fake(environ=None):
        v = hostid.read_private(hostid.state_dir(environ) / "host-uuid")
        return ("state-uuid", v) if v else (None, None)
    monkeypatch.setattr(hostid, "local_anchor", fake)


@needs_posix
def test_m1_init_creates_0600_atomically_even_with_open_umask(tmp_path, monkeypatch):
    _no_anchor(monkeypatch)
    old = os.umask(0)
    try:
        p = hostid.init_state_uuid({"XDG_STATE_HOME": str(tmp_path)})
    finally:
        os.umask(old)
    assert _stat.S_IMODE(p.stat().st_mode) == 0o600
    assert _stat.S_IMODE(p.parent.stat().st_mode) == 0o700
    assert hostid.UUID_RE.match(p.read_text().strip())


@needs_posix
def test_m1_init_refuses_symlink_and_dangling_symlink(tmp_path, monkeypatch):
    _no_anchor(monkeypatch)
    d = tmp_path / "familia"
    d.mkdir(mode=0o700)
    target = tmp_path / "elsewhere"
    (d / "host-uuid").symlink_to(target)          # dangling
    with pytest.raises(hostid.HostIdError):
        hostid.init_state_uuid({"XDG_STATE_HOME": str(tmp_path)})
    assert not target.exists()
    target.write_text("1b4e28ba-2fa1-41d2-883f-0016d3cca427\n")
    with pytest.raises(hostid.HostIdError):        # a live symlink is not followed either
        hostid.init_state_uuid({"XDG_STATE_HOME": str(tmp_path)})


def test_m1_init_does_not_take_registry_value():
    import inspect
    assert "value" not in inspect.signature(hostid.init_state_uuid).parameters
    with pytest.raises(SystemExit):
        hostid.main(["--init", "--init-value", "845f9d5a-27b0-4cfe-a894-e9e93a5f4363"])


@needs_posix
def test_m1_main_init_fails_loudly(tmp_path, monkeypatch, capsys):
    _no_anchor(monkeypatch)
    d = tmp_path / "familia"
    d.mkdir()
    os.chmod(d, 0o777)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert hostid.main(["--init"]) == 1
    assert "world-writable" in capsys.readouterr().err
    assert not (d / "host-uuid").exists()


@needs_posix
def test_m1_read_private_rejects_unsafe_files(tmp_path, capsys):
    v = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"
    ok = tmp_path / "ok"; ok.write_text(v + "\n"); os.chmod(ok, 0o600)
    assert hostid.read_private(ok) == v
    ww = tmp_path / "ww"; ww.write_text(v); os.chmod(ww, 0o666)
    assert hostid.read_private(ww) == ""
    gw = tmp_path / "gw"; gw.write_text(v); os.chmod(gw, 0o620)
    assert hostid.read_private(gw) == ""
    ln = tmp_path / "ln"; ln.symlink_to(ok)
    assert hostid.read_private(ln) == ""
    dd = tmp_path / "dir"; dd.mkdir()
    assert hostid.read_private(dd) == ""
    assert hostid.read_private(tmp_path / "missing") == ""
    assert "ignoring" in capsys.readouterr().err


@needs_posix
def test_m1_existing_unsafe_file_is_not_trusted_or_touched(tmp_path, monkeypatch):
    _no_anchor(monkeypatch)
    d = tmp_path / "familia"; d.mkdir(mode=0o700)
    f = d / "host-uuid"; f.write_text("1b4e28ba-2fa1-41d2-883f-0016d3cca427\n"); os.chmod(f, 0o666)
    with pytest.raises(hostid.HostIdError):
        hostid.init_state_uuid({"XDG_STATE_HOME": str(tmp_path)})
    assert _stat.S_IMODE(f.stat().st_mode) == 0o666


@needs_posix
def test_m1_sh_ignores_unsafe_state_uuid(tmp_path):
    # Run the sh helper's state-uuid block in isolation (no machine-id/getprop branch).
    src = (ROOT / "scripts" / "fleet" / "hostid.sh").read_text()
    block = src[src.index('# state-uuid file must be'):src.index('if [ -z "$AT" ] && [ -d /sys/class/net ]')]
    prog = 'AT=""; AV=""\ntry() { AT=$1; AV=$2; }\nSD="$1"\n' + block + 'echo "AT=$AT"\n'
    d = tmp_path / "familia"; d.mkdir()
    f = d / "host-uuid"; f.write_text("1b4e28ba-2fa1-41d2-883f-0016d3cca427\n")
    os.chmod(f, 0o600)
    run = lambda: subprocess.run(["sh", "-c", prog, "x", str(d)], capture_output=True, text=True)
    assert run().stdout.strip() == "AT=state-uuid"
    os.chmod(f, 0o666)
    r = run()
    assert r.stdout.strip() == "AT=" and "group/world-writable" in r.stderr
    os.chmod(f, 0o600)
    f.rename(d / "real"); (d / "host-uuid").symlink_to(d / "real")
    assert run().stdout.strip() == "AT="


def _bound_reg():
    u = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"
    return u, {"galaxy1-1b4e28ba": {"label": "galaxy1", "fingerprint": "1b4e28ba", "host_uuid": u,
                                    "anchor_type": "state-uuid", "aliases": ["phone7"],
                                    "previous_ids": ["galaxy1-" + hostid.fingerprint("hostname", "galaxy1")],
                                    "transports": [{"kind": "wifi", "ssh_alias": "galaxy1"}]}}


def test_m2_state_uuid_claim_only_over_registered_transport():
    u, reg = _bound_reg()
    claim = hostid.make_id("galaxy1", "state-uuid", u)
    good = hostid.merge_observations([dict(claim, alias="galaxy1", transport="wifi")], reg)
    assert list(good) == ["galaxy1-1b4e28ba"] and "unverified" not in good["galaxy1-1b4e28ba"]
    bad = hostid.merge_observations([dict(claim, alias="stranger", transport="wifi")], reg)
    assert "galaxy1-1b4e28ba" not in bad
    (k, e), = bad.items()
    assert k.startswith("unverified-") and "unverified claim" in e["unverified"]
    both = hostid.merge_observations([dict(claim, alias="galaxy1"), dict(claim, alias="stranger")], reg)
    assert both["galaxy1-1b4e28ba"]["aliases"] == ["galaxy1"] and len(both) == 2


def test_m2_weak_previous_id_is_not_a_live_alias():
    _, reg = _bound_reg()
    weak = hostid.make_id("galaxy1", None, None)
    assert hostid.resolve(weak["host_id"], reg) is None
    out = hostid.merge_observations([dict(weak, alias="somebox", transport="wifi")], reg)
    assert "galaxy1-1b4e28ba" not in out
    # label drift is not accepted for a bound (state-uuid) entry ...
    assert hostid.resolve("renamed-1b4e28ba", reg) is None
    # ... but still is for a hardware anchor
    assert hostid.resolve("renamed-7140b66c", REG) == "note9-7140b66c"


def test_s3_fp8_collision_with_different_uuid_is_not_merged():
    u, reg = _bound_reg()
    other = "1b4e28ba-0000-4000-8000-000000000001"
    obs = [{"host_id": "galaxy1-1b4e28ba", "host_uuid": other, "anchor_type": "state-uuid",
            "alias": "galaxy1", "transport": "wifi"}]
    out = hostid.merge_observations(obs, reg)
    assert "galaxy1-1b4e28ba" not in out and any("collision" in e.get("unverified", "") for e in out.values())
    a = {"host_id": "x-11111111", "host_uuid": "11111111-0000-4000-8000-000000000001", "alias": "a"}
    b = {"host_id": "x-11111111", "host_uuid": "11111111-0000-4000-8000-000000000002", "alias": "b"}
    assert len(hostid.merge_observations([a, b])) == 2


def test_s1_docs_call_it_an_identifier_not_a_secret():
    doc = (ROOT / "docs" / "fleet-host-ids.md").read_text(encoding="ascii")
    assert "not secrets or" in doc and "authenticators" in doc and "salted" not in doc
    for rel in ("scripts/fleet/hostid.py", "scripts/fleet/hostid.sh", "registry/fleet-hosts.yaml"):
        assert "salted" not in (ROOT / rel).read_text()
    assert "n^2 / 2^33" in doc
