"""Model classes (#199): `class: primary|sidecar` per model, sidecar RAM budget per host, admission counting.

Primary (default) = heavyweight work model; sidecar = small router/tuner/embedder/classifier model with its
own small RAM budget that never counts toward the primaries. No swap pool, resident limit or eviction exists
on main yet (#694 memory admission is not merged); this covers the schema, the RAM-budget check in
validate_graph and the launch admission ledger."""
import copy
import os
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import graph_types as gt  # noqa: E402
import launch_status as ls  # noqa: E402
import validate_graph as vg  # noqa: E402

BASE = vg.load(os.path.join(ROOT, "graph.yaml"))


def g():
    return copy.deepcopy(BASE)


def errs(x):
    return gt.validate_types(x)


# ------------------------------------------------------------------ schema
def test_baseline_graph_has_no_class_keys_and_is_valid():
    assert errs(g()) == []
    assert all("class" not in m or m.get("role") == "draft" for m in BASE["models"].values())
    assert BASE["models"]["lfm3-dflash2-q4km"]["class"] == "sidecar"


@pytest.mark.parametrize("value", ["primary", "sidecar"])
def test_class_accepts_primary_and_sidecar(value):
    x = g()
    next(iter(x["models"].values()))["class"] = value
    assert errs(x) == []


@pytest.mark.parametrize("value", ["tiny", "Primary", "", None, 1, True, ["sidecar"]])
def test_class_rejects_anything_else(value):
    x = g()
    name = next(iter(x["models"]))
    x["models"][name]["class"] = value
    e = errs(x)
    assert e and any(f"models.{name}.class" in m for m in e), e


def test_class_is_a_model_field_not_a_node_field():
    x = g()
    next(iter(x["nodes"].values()))["class"] = "sidecar"
    assert any("class" in m for m in errs(x))


def test_missing_class_means_primary():
    x = g()
    for node in x["nodes"]:
        assert gt.model_class(x, node) == "primary"
    assert gt.DEFAULT_MODEL_CLASS == "primary"


def test_model_class_reads_the_nodes_model():
    x = g()
    node = next(iter(x["nodes"]))
    x["models"][x["nodes"][node]["model"]]["class"] = "sidecar"
    assert gt.model_class(x, node) == "sidecar"
    assert gt.model_class(x, "no-such-node") == "primary"
    x["models"][x["nodes"][node]["model"]]["class"] = "garbage"
    assert gt.model_class(x, node) == "primary"      # unknown value never makes a node a sidecar


def test_host_sidecar_ram_mib_field():
    x = g()
    h = next(iter(x["hosts"]))
    x["hosts"][h]["sidecar_ram_mib"] = 512
    assert errs(x) == []
    x["hosts"][h]["sidecar_ram_mib"] = -1
    assert errs(x)


# ------------------------------------------------------------------ budget resolution
def test_budget_default_host_env_precedence():
    assert gt.DEFAULT_SIDECAR_RAM_MIB == 1024
    assert gt.sidecar_budget_mib({}, env={}) == 1024
    assert gt.sidecar_budget_mib(None, env={}) == 1024
    assert gt.sidecar_budget_mib({}, env={gt.SIDECAR_BUDGET_ENV: "2048"}) == 2048
    assert gt.sidecar_budget_mib({"sidecar_ram_mib": 256}, env={gt.SIDECAR_BUDGET_ENV: "2048"}) == 256
    assert gt.sidecar_budget_mib({"sidecar_ram_mib": 0}, env={}) == 0


@pytest.mark.parametrize("bad", ["abc", "-5", "1.5", " "])
def test_budget_bad_env_falls_back_to_default(bad):
    assert gt.sidecar_budget_mib({}, env={gt.SIDECAR_BUDGET_ENV: bad}) == 1024


def test_budget_ignores_a_bad_host_value():
    for bad in (True, -1, "9", 1.5):
        assert gt.sidecar_budget_mib({"sidecar_ram_mib": bad}, env={}) == 1024


def test_launch_status_defaults_match_graph_types():
    assert ls.SIDECAR_BUDGET_MIB == gt.DEFAULT_SIDECAR_RAM_MIB or os.environ.get(gt.SIDECAR_BUDGET_ENV)
    assert ls.CLASSES == gt.MODEL_CLASSES


# ------------------------------------------------------------------ validate_graph budget check
def test_sidecars_within_budget_are_fine():
    x = g()
    assert vg.sidecar_budget_errors(x, {"miryam": 900.0}, env={}) == []
    assert vg.sidecar_budget_errors(x, {"miryam": 1024.0}, env={}) == []
    assert vg.sidecar_budget_errors(x, {}, env={}) == []


def test_sidecars_over_budget_are_refused_with_the_fix_named():
    x = g()
    e = vg.sidecar_budget_errors(x, {"miryam": 1500.0}, env={})
    assert len(e) == 1 and "hosts.miryam" in e[0] and "1500" in e[0] and "1024" in e[0]
    assert "sidecar_ram_mib" in e[0] and "FAMILIA_SIDECAR_BUDGET_MIB" in e[0]


def test_budget_is_per_host_and_configurable():
    x = g()
    x["hosts"]["miryam"]["sidecar_ram_mib"] = 2048
    assert vg.sidecar_budget_errors(x, {"miryam": 1500.0}, env={}) == []
    e = vg.sidecar_budget_errors(x, {"miryam": 1500.0, "angel": 1100.0}, env={})
    assert len(e) == 1 and "hosts.angel" in e[0]
    assert vg.sidecar_budget_errors(x, {"angel": 1100.0}, env={gt.SIDECAR_BUDGET_ENV: "4096"}) == []
    x["hosts"]["miryam"]["sidecar_ram_mib"] = 0
    assert vg.sidecar_budget_errors(x, {"miryam": 1.0}, env={})


def test_validate_without_files_is_unchanged_by_sidecar_class():
    x = g()
    x["models"][x["nodes"]["coder"]["model"]]["class"] = "sidecar"
    base_errs, _ = vg.validate(g(), check_files=False)
    new_errs, _ = vg.validate(x, check_files=False)
    assert new_errs == base_errs


# ------------------------------------------------------------------ admission ledger
@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(ls, "LEDGER", str(tmp_path / "led.json"))
    monkeypatch.setattr(ls, "_rss", lambda pid: 99999)      # fully resident: only the reserved totals bind
    monkeypatch.setattr(ls, "SIDECAR_BUDGET_MIB", 1024)
    return ls


def test_sidecar_ram_is_subtracted_from_the_primary_pool_but_not_counted_as_a_primary(ledger):
    T = dict(avail=99999, total=12000)          # pool: 12000 - 1536 reserve = 10464
    assert ledger.admit(9000, 1, **T)[0]
    assert ledger.admit(900, 2, klass="sidecar", **T)[0]
    assert ledger.admit(1000, 3, klass="sidecar", **T)[0] is False      # sidecar budget 1024 binds
    ok, why = ledger.admit(600, 4, **T)                                  # 9000 + 900 + 600 = 10500 > 10464
    assert not ok and "900" in why and "sidecars" in why
    assert ledger.admit(500, 5, **T)[0]                                  # 10400 fits; sidecar did not evict anyone
    led = ledger._locked(lambda l: {k: v["class"] for k, v in l.items()})
    assert led == {"1": "primary", "2": "sidecar", "5": "primary"}
    ledger.release(2)                                                    # freeing the sidecar frees primary room
    assert ledger.admit(900, 6, **T)[0]


def test_primary_sums_ignore_sidecars_for_the_resident_count(ledger):
    T = dict(avail=99999, total=60000)
    for i in range(1, 4):
        assert ledger.admit(100, i, klass="sidecar", **T)[0]
    primaries = [ledger.admit(1000, 10 + i, **T)[0] for i in range(5)]
    assert all(primaries)                                                # no sidecar ever blocks or displaces a primary


def test_primaries_do_not_use_up_the_sidecar_budget(ledger):
    T = dict(avail=99999, total=60000)
    assert ledger.admit(30000, 1, **T)[0] and ledger.admit(20000, 2, **T)[0]
    assert ledger.admit(1000, 3, klass="sidecar", **T)[0]


def test_sidecar_over_its_budget_is_refused_with_a_reason(ledger):
    ok, why = ledger.admit(2000, 1, klass="sidecar", avail=99999, total=60000)
    assert not ok and "sidecar budget" in why and "1024" in why


def test_sidecar_budget_param_overrides_default(ledger):
    assert ledger.admit(2000, 1, klass="sidecar", avail=99999, total=60000, sidecar_budget=4096)[0]
    ok, why = ledger.admit(2500, 2, klass="sidecar", avail=99999, total=60000, sidecar_budget=4096)
    assert not ok and "4096" in why


def test_sidecar_still_cannot_exceed_physical_memory(ledger):
    assert ledger.admit(9000, 1, avail=99999, total=11000)[0]
    ok, why = ledger.admit(1000, 2, klass="sidecar", avail=99999, total=11000)    # 10000 > 9464
    assert not ok and "MemTotal" in why
    ok, why = ledger.admit(500, 3, klass="sidecar", avail=1700, total=60000)      # MemAvailable binds
    assert not ok and "MemAvailable" in why


def test_unknown_class_is_refused_and_nothing_reserved(ledger):
    ok, why = ledger.admit(10, 1, klass="tiny", avail=99999, total=60000)
    assert not ok and "unknown model class" in why
    assert ledger._locked(lambda led: dict(led)) == {}


def test_release_frees_a_sidecar_slot(ledger):
    T = dict(avail=99999, total=60000)
    assert ledger.admit(1000, 1, klass="sidecar", **T)[0]
    assert not ledger.admit(100, 2, klass="sidecar", **T)[0]
    ledger.release(1)
    assert ledger.admit(100, 2, klass="sidecar", **T)[0]


def test_entries_without_a_class_are_primaries(ledger):
    import json
    ledger.admit(10, 1, avail=99999, total=60000)
    led = json.load(open(ledger.LEDGER))
    led["1"].pop("class")
    json.dump(led, open(ledger.LEDGER, "w"))
    ledger.admit(10, 9, klass="sidecar", avail=99999, total=11000)
    assert ledger.admit(9450, 2, avail=99999, total=11000)[0] is False     # 10 + 10 + 9450 > 9464
    assert ledger.admit(9440, 3, avail=99999, total=11000)[0]
