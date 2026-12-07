"""Termux phone swarm worker (#203): picker, classes, one-shot bootstrap, scrub, graph entries.

The picker is install/lib/model-tier.sh (POSIX sh). It is the only copy: the worker scripts and
install/{termux,linux,unix}/install.sh source it. Nothing here touches the network or a device.
"""
import os
import re
import subprocess
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import graph_types  # noqa: E402

LIB = os.path.join(ROOT, "install", "lib")
TIER = os.path.join(LIB, "model-tier.sh")
BOOT = os.path.join(ROOT, "install", "termux", "bootstrap.sh")
README = os.path.join(ROOT, "install", "termux", "README-A57.md")
NOTES = os.path.join(ROOT, "install", "termux", "worker", "graph", "NOTES.md")
INSTALLERS = [os.path.join(ROOT, "install", d, "install.sh") for d in ("termux", "linux", "unix")]
PHONE_FILES = [BOOT, README, NOTES] + [
    os.path.join(ROOT, "install", "termux", "worker", f)
    for f in sorted(os.listdir(os.path.join(ROOT, "install", "termux", "worker"))) if f.endswith(".sh")
]

pytestmark = pytest.mark.skipif(not os.path.exists("/bin/sh"), reason="needs a POSIX sh")


def tier(snippet, ok_rc=(0,), **env):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("FW_", "MODEL_"))}
    e.update({"MODEL_TIER_SH": TIER, "PATH": os.environ.get("PATH", "/usr/bin:/bin")})
    e.update({k: str(v) for k, v in env.items()})
    r = subprocess.run(["sh", "-c", '. "$MODEL_TIER_SH"; ' + snippet], capture_output=True, text=True,
                       env=e, timeout=60)
    assert r.returncode in ok_rc, r.stderr
    return r.stdout.strip()


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


# --- picker ---------------------------------------------------------------------------------

def test_default_text_is_minicpm5_and_classes():
    assert tier("default_text_key") == "minicpm5"
    assert tier("model_class minicpm5; model_class lfm3; model_class lfm3vl; model_class lfm3audio; "
                "model_class sidecar-router").split() == ["primary"] * 4 + ["sidecar"]


@pytest.mark.parametrize("avail,mx,preload", [
    (1800, "1", "minicpm5"),
    (3000, "1", "minicpm5"),
    (4500, "2", "minicpm5 lfm3vl"),
    (8000, "3", "minicpm5 lfm3vl lfm3audio"),
])
def test_models_max_and_preload(avail, mx, preload):
    assert tier("models_max", FW_MEM_AVAIL_MIB=avail) == mx
    assert tier("preload_primaries", FW_MEM_AVAIL_MIB=avail) == preload


def test_lfm3_text_is_never_preloaded():
    assert "lfm3 " not in tier("preload_primaries", FW_MEM_AVAIL_MIB=64000) + " "


def test_sidecar_budget_is_subtracted_first_and_never_evicted():
    assert tier("sidecar_budget_mib") == "256"
    assert tier("primary_budget_mib 4000") == str(4000 - 256 - 512)
    plan = tier("swap_plan sidecar-router minicpm5 1800")
    assert "sidecar-always-resident" in plan and "evict=minicpm5" not in plan
    tight = tier("swap_plan lfm3vl minicpm5 1800", ok_rc=(0, 1))
    assert "evict=minicpm5" in tight or "cannot-fit" in tight


def test_ports_are_never_keyed_on_a_host_name():
    for name in ("", "a57-0a1b2c", "galaxy2", "anything"):
        assert tier(f'fw_vision_port "{name}"; fw_audio_port "{name}"').split() == ["18110", "18116"]
    assert tier("fw_vision_port x", FW_VISION_PORT=19001) == "19001"


def test_sampler_flags_come_from_the_catalog():
    f = tier("sampler_flags lfm3")
    assert "--temp 0.1" in f and "--top-k 50" in f and "--reasoning-budget" not in f
    assert "--reasoning off" in tier("sampler_flags lfm3vl")
    assert "--temp" not in tier("sampler_flags minicpm5")   # unresearched: only the K/V type is set


def test_model_plan_summary_is_read_only_text():
    out = tier("model_plan_summary", FW_MEM_AVAIL_MIB=4500)
    assert "default text/coding model minicpm5" in out and "preload: minicpm5 lfm3vl" in out
    assert "never evicted" in out


def test_catalog_columns_match_header():
    rows = [l.rstrip("\n").split("\t") for l in read(os.path.join(LIB, "models.tsv")).splitlines()
            if l and not l.startswith("#")]
    width = len(read(os.path.join(LIB, "models.tsv")).splitlines()[0].lstrip("#").split("\t"))
    assert rows and all(len(r) == width for r in rows)
    assert {r[2] for r in rows} <= set(graph_types.MODEL_CLASSES)
    assert [r[0] for r in rows if r[15] == "yes"] == ["minicpm5"]


# --- one copy of the picker; installers source it -------------------------------------------

def test_installers_source_the_shared_picker_and_do_not_copy_it():
    for p in INSTALLERS:
        s = read(p)
        assert "install/lib/model-tier.sh" in s and "model_plan_summary" in s, p
        for fn in ("models_max()", "preload_primaries()", "swap_plan()", "sampler_flags()"):
            assert fn not in s, (p, fn)


def test_installers_still_parse():
    for p in INSTALLERS + [BOOT]:
        assert subprocess.run(["sh", "-n", p], capture_output=True).returncode == 0, p


# --- #178: download-then-run, no pipe-to-shell; no --name; default branch main ----------------

def test_one_shot_is_download_then_run_without_name():
    r = read(README)
    assert "curl -fsSLo familia-phone-bootstrap.sh " in r and "sh ./familia-phone-bootstrap.sh" in r
    assert "raw.githubusercontent.com/brianreborn/familia/main/install/termux/bootstrap.sh" in r
    for p in PHONE_FILES:
        for i, line in enumerate(read(p).splitlines(), 1):
            assert not re.search(r"(?<!\|)\|\s*(sh|bash|zsh|iex)\b", line), (p, i, line)
    cmd = [l for l in r.splitlines() if "familia-phone-bootstrap.sh" in l]
    assert cmd and not any("--name" in l for l in cmd)
    assert "deploy/a57-worker" not in read(BOOT)
    assert "OVERLAY_BRANCH=${FW_OVERLAY_BRANCH:-main}" in read(BOOT)


def test_bootstrap_uses_a_private_tempdir_and_cleans_up():
    s = read(BOOT)
    assert "umask 077" in s and "mktemp -d" in s and "trap " in s


# --- scrub: public text carries no IPs, usernames, internal paths or real fleet names ---------

def test_public_text_is_scrubbed():
    bad = re.compile(r"galaxy[12]|miryam|shalom|godslove|qodesh|\bangel\b|/workspace|/home/\w|"
                     r"\b(?!127\.0\.0\.1\b)\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
    for p in PHONE_FILES + [os.path.join(LIB, "models.tsv"), TIER]:
        for i, line in enumerate(read(p).splitlines(), 1):
            assert not bad.search(line), (p, i, line[:120])


# --- graph.yaml and the class schema ---------------------------------------------------------

@pytest.fixture(scope="module")
def graph():
    return yaml.safe_load(read(os.path.join(ROOT, "graph.yaml")))


def test_class_schema_accepts_primary_and_sidecar_only():
    assert graph_types.MODEL_CLASSES == ("primary", "sidecar")
    assert graph_types.DEFAULT_MODEL_CLASS == "primary"
    g = {"models": {"m": {"class": "sidecar"}, "n": {}}, "nodes": {"a": {"model": "m"}, "b": {"model": "n"}}}
    assert graph_types.model_class(g, "a") == "sidecar" and graph_types.model_class(g, "b") == "primary"
    errs = []
    spec = graph_types.TYPES["models"].fields["class"]
    graph_types.check_field({}, "models", "m", "class", spec, "worker", errs)
    assert errs
    errs = []
    graph_types.check_field({}, "models", "m", "class", spec, "sidecar", errs)
    assert not errs


def test_graph_models_for_the_worker_match_the_catalog(graph):
    tsv = {l.split("\t")[0]: l.split("\t") for l in read(os.path.join(LIB, "models.tsv")).splitlines()
           if l and not l.startswith("#")}
    pairs = {"minicpm5": "minicpm5-1b-q4km", "lfm3": "lfm3-17b-uncensored-q4km",
             "lfm3vl": "lfm3-vl-2b-q4km", "lfm3audio": "lfm3-audio-2b-q4km"}
    for key, gname in pairs.items():
        m = graph["models"][gname]
        assert m["sha256"] == tsv[key][4], key
        assert m.get("class", "primary") == tsv[key][2] == "primary", key
        assert m["class"] == "primary"


def test_phone_nodes_are_named_by_role_and_validate(graph):
    nodes = graph["nodes"]
    hosts = set(graph["hosts"])
    for name in ("phone-coder-minicpm5", "phone-coder-lfm3", "phone-audio-lfm3"):
        n = nodes[name]
        assert n["status"] == "planned" and n["bind"] == "127.0.0.1"
        assert not any(h in name for h in hosts), name
    assert nodes["phone-coder-minicpm5"]["selection"] == "default"
    assert nodes["phone-coder-lfm3"]["selection"] == "fallback"
    assert nodes["phone-coder-minicpm5"]["model"] == "minicpm5-1b-q4km"
    errs = graph_types.validate_types(graph)
    mine = [e for e in errs if "phone-coder" in e or "phone-audio" in e or "minicpm5" in e or "class" in e]
    assert not mine, mine
