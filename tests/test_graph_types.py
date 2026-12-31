import copy, os, subprocess, sys
import pytest, yaml
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from graph_types import validate_types, TYPES  # noqa: E402
import validate_graph  # noqa: E402
import llama_flags  # noqa: E402

BASE = validate_graph.load(os.path.join(ROOT, "graph.yaml"))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from retired_hosts import with_retired  # noqa: E402  (qodesh/shalom retired 2026-11-23)
RT = with_retired(BASE)
def rt(): return copy.deepcopy(RT)

def g(): return copy.deepcopy(BASE)
def errs(graph): return validate_types(graph)
def has(graph, frag):
    e = errs(graph); assert any(frag in x for x in e), e

def test_baseline_valid():
    assert errs(g()) == []

def test_llama_070_runtime_preserves_existing_model_architectures():
    runtime = BASE["runtimes"]["llama-b11669"]
    previous_archs = {
        arch
        for name, spec in BASE["runtimes"].items()
        # only builds older than 0.7.0 (b11669); newer runtimes may add archs (e.g. b11944 lfm3)
        if name.startswith("llama-b") and int(name[7:].split("-")[0]) < 11669
        for arch in spec["supported_archs"]
    }
    assert runtime["build"] == "b11669 (llama.cpp 0.7.0)"
    assert previous_archs <= set(runtime["supported_archs"])
    assert int(BASE["nodes"]["coder"]["runtime"].split("-b")[1].split("-")[0]) >= 11669  # 0.7.0 or newer
    assert int(BASE["nodes"]["laptop-chat"]["runtime"].split("-b")[1].split("-")[0]) >= 11669  # 0.7.0 or newer
    assert not [k for k, m in BASE["models"].items() if m.get("role") in ("decision", "embed")]
    assert not [k for k, n in BASE["nodes"].items() if n.get("role") in ("decision", "embed")]
    freebsd = BASE["runtimes"]["llama-b12977-freebsd"]
    assert freebsd["hosts"] == ["angel"]
    assert freebsd["backends"] == ["cpu"]
    assert previous_archs <= set(freebsd["supported_archs"])
    assert freebsd["build"] == "b12977 (minimum; llama.cpp 1.1.1, FreeBSD x86_64 CPU build)"
    assert freebsd["min_build"] == 12977
    assert freebsd["commit"] == "f1ede44c26dfe03518d9e5502d28daa03653bf61"

def test_version_required():
    x = g(); x["version"] = 1; has(x, "version: expected 2")

def test_unknown_section_and_field():
    x = g(); x["nodez"] = {}; has(x, "nodez: unknown section")
    x = g(); x["nodes"]["coder"]["ctx_size"] = 1; has(x, "unknown field 'ctx_size'")

def test_network_reachability_section_is_registered():
    x = g()
    x["networks"] = {"home": {
        "stability": "permanent", "members": ["miryam"], "meshes": [],
        "ouis": ["00:11:22"], "prefix": "10.0.0.0/24", "dn": {"dc": ["home"]},
    }}
    assert not errs(x)

@pytest.mark.parametrize("sec,name,key", [("nodes", "coder", "cache_ram_mib"), ("models", "qwen35-2b-q4km", "role"),
                                          ("runtimes", "llama-b11374", "supported_archs"), ("agents", "hermes", "min_ctx")])
def test_no_defaults(sec, name, key):
    x = g(); del x[sec][name][key]; has(x, f"missing required '{key}'")

def test_enums():
    x = g(); x["hosts"]["miryam"]["kind"] = "server"; has(x, "not one of")
    x = g(); x["models"]["qwen35-2b-q4km"]["role"] = "magic"; has(x, "not one of")
    x = g(); x["transports"]["local-loopback"]["kind"] = "ftp"; has(x, "not one of")



def test_host_kind_vm_obsolete_fail_loud():
    x = g(); x["hosts"]["miryam"]["kind"] = "vm"
    has(x, "obsolete")


def test_host_kind_accepts_form_factors_and_dedicated():
    for kind in ("desktop", "phone", "tablet", "notebook", "laptop", "1U", "2U", "3U",
                 "console", "appliance", "drone", "watch"):
        x = g(); x["hosts"]["miryam"]["kind"] = kind
        # may still have other errs from unrelated graph state — kind itself must not complain
        bad = [e for e in errs(x) if "hosts.miryam.kind" in e]
        assert bad == [], (kind, bad)


def test_box_archetypes_shapes_cover_all_kinds():
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
    import box_archetypes as ba
    assert ba.HOST_KINDS == set(ba.DEFAULT_SHAPES)
    assert "vm" not in ba.HOST_KINDS
    phone = ba.shape_for("phone")
    assert {"coder", "chat", "vision", "omni"} <= set(phone["roles"]) and phone["reserve_ram_mib"] >= 3072
    assert "decision" not in phone["roles"] and "embed" not in phone["roles"]
    assert ba.shape_for("1U")["notes"]

def test_measured_host_needs_facts_and_unmeasured_excluded():
    x = g(); del x["hosts"]["miryam"]["ram_mib"]; has(x, "measured host missing required 'ram_mib'")
    # an unknown GPU inventory is fine while no active node offloads to it; an active Vulkan
    # offload must be refused until the inventory is measured
    x = g(); x["hosts"]["miryam"]["gpus"] = None
    runtime = x["nodes"]["coder"]["runtime"]
    x["runtimes"][runtime]["backends"] = list(x["runtimes"][runtime]["backends"]) + ["vulkan"]
    x["nodes"]["coder"]["offload"].update(backend="vulkan", ngl=1)
    found = errs(x)
    assert "nodes.coder.offload: GPU inventory on host 'miryam' is unknown; measure it before enabling offload" in found
    assert all("GPU inventory on host 'miryam' is unknown" in e for e in found)
    x = g(); x["hosts"]["godslove"]["ram_mib"] = 6000; has(x, "measured is false")
    x = g(); x["hosts"]["godslove"].pop("allow_unmeasured_placement", None)
    x["runtimes"]["llama-b11374"]["hosts"].append("godslove"); x["nodes"]["coder"]["host"] = "godslove"
    has(x, "not measured; unmeasured hosts are excluded")

def test_transport_rules():
    x = g(); x["transports"]["bad"] = {"kind": "local", "from": "miryam", "to": "godslove"}; has(x, "requires from == to")
    x = g(); x["transports"]["bad"] = {"kind": "ssh", "from": "miryam", "to": "nowhere"}; has(x, "no such hosts entry 'nowhere'")

def test_runtime_commit_must_be_sha():
    x = g(); x["runtimes"]["llama-b11374"]["commit"] = "main"; has(x, "not a git sha")

def test_llama_runtime_commit_is_provenance_and_newer_builds_meet_minimum():
    runtime = {"kind": "llama-server", "commit": "f1ede44c26dfe03518d9e5502d28daa03653bf61",
               "min_build": 12977}
    assert validate_graph.runtime_version_error(
        runtime, 0, "version: 1.1.2 (build 13001, commit newer123)") is None
    assert validate_graph.runtime_version_error(
        runtime, 0, "version: 1.1.1 (build 12977, commit f1ede44)") is None


def test_runtime_binary_check_only_selects_runtimes_used_by_host_nodes():
    selected = validate_graph.runtime_names_for_host(g(), "angel")
    assert "llama-b13450-freebsd" in selected
    assert "llama-b12977-freebsd" not in selected

def test_llama_runtime_build_label_supplies_legacy_minimum():
    runtime = {"kind": "llama-server", "build": "b11944 legacy", "commit": "1" * 40}
    assert validate_graph.runtime_version_error(runtime, 0, "version: (build 11945, commit newer)") is None

def test_llama_runtime_rejects_below_or_unverifiable_minimum():
    runtime = {"kind": "llama-server", "commit": "f1ede44c26dfe03518d9e5502d28daa03653bf61",
               "min_build": 12977}
    assert "below minimum" in validate_graph.runtime_version_error(
        runtime, 0, "version: 1.0.0 (build 12900, commit older123)")
    assert "does not report a build number" in validate_graph.runtime_version_error(
        runtime, 0, "version: unknown")

def test_llama_runtime_still_requires_auth_feature():
    runtime = {"kind": "llama-server"}
    assert validate_graph.runtime_feature_error(runtime, 0, "--api-key-file FNAME") is None
    assert "required --api-key-file" in validate_graph.runtime_feature_error(runtime, 0, "--host HOST")
    assert "required --api-key-file" in validate_graph.runtime_feature_error(runtime, 1, "")

def test_distro_llama_runtime_uses_package_version_pin():
    runtime = {"kind": "llama-server", "commit": "pkg:llama-cpp=1.1.1"}
    assert validate_graph.runtime_version_error(runtime, 0, "version: 1.1.1 (build 0)") is None

def test_alternate_runtime_requires_adapter_contract():
    x = g()
    x["runtimes"]["mlc-a57"] = {
        "kind": "mlc-llm", "build": "mlc-llm Android", "commit": "0123456789abcdef",
        "hosts": ["galaxy1"], "supported_archs": ["llama"], "backends": ["cpu", "vulkan"],
        "spec_types": [], "adapter": "green-roomz-mlc", "protocols": ["openai-http"],
        "model_formats": ["mlc"], "modalities": ["text"], "health_path": "/health",
    }
    assert errs(x) == []

def test_alternate_runtime_without_adapter_is_rejected():
    x = g()
    x["runtimes"]["mlc-a57"] = {
        "kind": "mlc-llm", "build": "mlc-llm Android", "commit": "0123456789abcdef",
        "hosts": ["galaxy1"], "supported_archs": ["llama"], "backends": ["cpu", "vulkan"],
        "spec_types": [],
    }
    has(x, "requires a non-empty adapter")

def test_arch_not_supported_catches_gemma_embedding2():
    x = g()
    x["models"]["egemma2"] = {"gguf": "/x.gguf", "sha256": "unmeasured", "arch": "gemma-embedding2", "trained_ctx": 8192, "role": "embed"}
    x["nodes"]["embed"] = dict(x["nodes"]["coder"], model="egemma2", ctx=8192, port=9942)
    x["nodes"]["embed"]["runtime"] = "llama-b11374"
    has(x, "arch 'gemma-embedding2' not in runtime 'llama-b11374'")

def test_sha_format():
    x = g(); x["models"]["qwen35-2b-q4km"]["sha256"] = "abc"; has(x, "64 lowercase hex")

def test_runtime_not_on_host_and_port_clash():
    x = g(); runtime = x["nodes"]["coder"]["runtime"]; x["runtimes"][runtime]["hosts"] = ["godslove"]
    has(x, "not installed on host 'miryam'")
    x = g(); x["nodes"]["c2"] = dict(x["nodes"]["coder"]); has(x, "port 9941 on host 'miryam' also used")

def test_ctx_rules():
    x = g(); x["nodes"]["coder"]["ctx"] = 524288; x["agents"]["hermes"]["context_length"] = 524288
    has(x, "exceeds model trained_ctx")
    x = g(); x["nodes"]["coder"]["parallel"] = 4; has(x, "per-slot ctx 32000 < agent min_ctx 64000")
    x = g(); x["agents"]["hermes"]["context_length"] = 131072; has(x, "context_length 131072 != alias 'coder' per-slot ctx 128000")
    x = g(); x["nodes"]["coder"]["parallel"] = 3; has(x, "not divisible")

def test_offload_rules():
    x = g(); x["nodes"]["coder"]["gpu_layers"] = 10; has(x, "unknown field 'gpu_layers'")
    x = g(); del x["nodes"]["coder"]["offload"]["split"]; has(x, "offload: missing required 'split'")
    x = g(); x["nodes"]["coder"]["offload"].update(backend="cpu", ngl=5); has(x, "backend cpu requires ngl 0")
    x = g(); x["nodes"]["coder"]["offload"].update(backend="cuda", ngl=5); has(x, "backend 'cuda' not in runtime")
    x = g(); x["hosts"]["miryam"]["gpus"][0]["backend_status"] = "tbd"; x["nodes"]["coder"]["offload"].update(backend="vulkan", ngl=5); has(x, "unmeasured/unverified GPU 0")
    x = g(); x["nodes"]["coder"]["offload"].update(backend="vulkan", ngl=5, main_gpu=3); has(x, "declares 1 GPU")
    x = g(); x["nodes"]["coder"]["offload"]["split"] = "diag"; has(x, "not one of")

def test_qodesh_gpu_offload_rejected():
    # plain cuda still mismatches the verified cuda-sm11-ptx GPU
    x = rt(); x["runtimes"]["llama-b11374"]["hosts"].append("qodesh"); x["runtimes"]["llama-b11374"]["backends"].append("cuda")
    n = x["nodes"]["cpu-resident-coder"]; n["status"] = "active"; n["offload"].update(backend="cuda", ngl=4)
    has(x, "backend 'cuda' but GPU 0 backend is 'cuda-sm11-ptx'")

def test_gpu_fields():
    x = rt(); x["hosts"]["godslove"]["gpus"][0]["vram_mib"] = 4096; has(x, "measured is false; leave null")
    x = rt(); x["hosts"]["godslove"]["gpus"][0]["backend_status"] = "verified"; has(x, "verified requires measured")
    x = rt(); x["hosts"]["miryam"]["gpus"][0]["backend"] = "directx"; has(x, "not one of")
    x = rt(); del x["hosts"]["shalom"]["gpus"]; has(x, "missing required 'gpus'")
    x = rt(); x["hosts"]["miryam"]["gpus"][0]["vram_mib"] = None; has(x, "measured GPU needs vram_mib")
    for h in BASE["hosts"].values(): assert isinstance(h["gpus"], list) or h["gpus"] is None
    x = rt(); x["hosts"]["miryam"]["gpus"] = None
    x["nodes"]["coder"]["offload"].update(backend="vulkan", ngl=1)
    has(x, "GPU inventory on host 'miryam' is unknown")

def test_windows_host_block():
    x = rt(); del x["hosts"]["qodesh"]["windows"]; has(x, "os windows requires a 'windows' block")
    x = rt(); x["hosts"]["qodesh"]["windows"]["startup"] = "magic"; has(x, "windows.startup")
    x = rt(); del x["hosts"]["qodesh"]["windows"]["wake"]; has(x, "missing required 'wake'")
    x = rt(); x["hosts"]["miryam"]["windows"] = dict(RT["hosts"]["qodesh"]["windows"]); has(x, "requires os: windows")

def test_reported_only_unmeasured():
    x = g(); x["hosts"]["miryam"]["reported"] = {"source": "x"}; has(x, "only for unmeasured")
    x = g(); x["hosts"]["godslove"]["reported"] = {"ram_mib": 1}; has(x, "with a 'source'")

def test_planned_node_skips_placement():
    x = rt(); n = x["nodes"]["cpu-resident-coder"]; n["status"] = "planned"; n["runtime"] = "llama-b11374"; assert errs(x) == []
    n["status"] = "active"; has(x, "not installed on host 'qodesh'")

def test_node_selection_fallback():
    assert RT["nodes"]["cpu-resident-coder"]["selection"] == "fallback" and errs(rt()) == []
    x = rt(); x["nodes"]["cpu-resident-coder"]["selection"] = "maybe"; has(x, "maybe")

def spec_draft(**kw):
    d = {"experimental": True, "status": "planned", "mode": "draft", "target": "coder", "draft": "lfm3-dflash2-q4km",
         "spec_type": "draft-dflash2", "draft_max": 8, "draft_min": 1, "p_min": 0.75}
    d.update(kw); return d

def _without_coder_spec(x):
    x["speculative"] = {k: v for k, v in (x.get("speculative") or {}).items() if v.get("target") != "coder"}
    return x

def test_speculative_draft():
    x = _without_coder_spec(g()); x["speculative"]["d"] = spec_draft(); assert errs(x) == []
    x = _without_coder_spec(g()); x["speculative"]["d"] = spec_draft(draft_min=9); has(x, "draft_min 9 > draft_max 8")
    x = _without_coder_spec(g()); x["speculative"]["d"] = spec_draft(p_min=2); has(x, "expected 0..1")
    x = _without_coder_spec(g()); d = spec_draft(); del d["draft_max"]; x["speculative"]["d"] = d; has(x, "requires 'draft_max'")
    x = _without_coder_spec(g()); x["speculative"]["d"] = spec_draft(draft="lfm3-17b-uncensored-q4km"); has(x, "draft model is the target")
    x = _without_coder_spec(g()); x["speculative"]["d"] = spec_draft(experimental=False); has(x, "experimental type")
    x = _without_coder_spec(g()); runtime = x["nodes"]["coder"]["runtime"]; x["runtimes"][runtime]["spec_types"] = []
    x["speculative"]["d"] = spec_draft(); has(x, "does not list spec_type")

def test_speculative_ngram():
    ngram = {"experimental": True, "status": "planned", "mode": "ngram", "target": "coder", "spec_type": "ngram-simple"}
    x = _without_coder_spec(g()); x["speculative"]["coder-ngram"] = dict(ngram, spec_type="draft-simple")
    has(x, "needs an ngram-* spec_type")
    x = _without_coder_spec(g()); x["speculative"]["coder-ngram"] = dict(ngram, draft="lfm3-dflash2-q4km")
    has(x, "only applies to mode draft")

def test_speculative_vocab_mismatch_and_ram(monkeypatch):
    monkeypatch.setenv("FAMILIA_HOST", "miryam")  # models miryam; validate() scopes to the local host
    monkeypatch.setattr(validate_graph, "host_swap_total_mib", lambda: None)  # not this machine's swap
    # qwen35 (gpt2 tokenizer) cannot draft for lfm3: file-level check
    x = _without_coder_spec(g()); x["_path"] = os.path.join(ROOT, "graph.yaml")
    x["speculative"]["d"] = spec_draft(status="experimental", draft="qwen35-2b-q4km", spec_type="draft-simple")
    tgt = BASE["models"][BASE["nodes"]["coder"]["model"]]["gguf"]
    if not all(os.path.isfile(os.path.expanduser(p)) for p in (BASE["models"]["qwen35-2b-q4km"]["gguf"], tgt)):
        pytest.skip("draft and target GGUFs not both on this machine")
    e, tot = validate_graph.validate(x); assert any("tokenizer/vocab mismatch" in m for m in e), e
    _, base = validate_graph.validate(_without_coder_spec(g())); assert tot["miryam"] > base["miryam"] + 290  # draft weights counted

def test_server_args_spec_flags():
    x = _without_coder_spec(g()); x["speculative"]["d"] = spec_draft(status="experimental")
    a = validate_graph.server_args(x, "coder")
    for f in ("-md", "--spec-draft-n-max", "--spec-draft-n-min", "--spec-draft-p-min"): assert f in a
    assert "--draft-max" not in a  # removed upstream
    assert "draft-dflash2" in a
    assert "--embeddings" not in a


def test_server_args_unified_kv_and_cpu_moe(monkeypatch):
    x = g()
    x["nodes"]["coder"]["parallel"] = 2
    x["nodes"]["coder"]["ctx"] = 262144
    x["nodes"]["coder"]["offload"]["ngl"] = 0
    x["models"][x["nodes"]["coder"]["model"]]["arch"] = "qwen4exp"
    monkeypatch.setattr(llama_flags, "supports",
                        lambda _build, flag: flag in ("-cmoe", "--lazy-mode"))
    a = validate_graph.server_args(x, "coder")
    assert "--kv-unified" in a
    assert a[a.index("--kv-unified-per-slot") + 1] == "131072"
    assert "-cmoe" not in a
    assert "-lm" in a
    assert a[a.index("-lm") + 1] == "mmap"
    assert "--lazy-mode" in a
    assert a[a.index("--lazy-mode") + 1] == "auto"


def test_prompt_cache_is_sized_for_host_not_fixed_256():
    x = g()
    x["hosts"]["angel"]["ram_mib"] = 24442
    x["hosts"]["angel"]["reserve_ram_mib"] = 4096
    x["nodes"]["freebsd-coder"]["host"] = "angel"
    x["nodes"]["freebsd-coder"]["cache_ram_mib"] = 256
    assert validate_graph.prompt_cache_mib(x, "freebsd-coder") == 4096


def test_prompt_cache_honors_small_phone_config():
    x = g()
    x["hosts"]["galaxy1"]["kind"] = "phone"
    x["nodes"]["handset-coder"]["cache_ram_mib"] = 128
    assert validate_graph.prompt_cache_mib(x, "handset-coder") == 128


@pytest.mark.parametrize("binary, expected", [
    ("llama-server", "llama-server"),
    ("./llama-server", "/tmp/familia/./llama-server"),
    ("bin/llama-server", "/tmp/familia/bin/llama-server"),
    ("/opt/bin/llama-server", "/opt/bin/llama-server"),
])
def test_server_args_runtime_binary_resolution(binary, expected):
    x = g()
    x["_path"] = "/tmp/familia/graph.yaml"
    x["runtimes"][x["nodes"]["coder"]["runtime"]]["bin"] = binary
    assert validate_graph.server_args(x, "coder")[0] == expected


def test_server_tools_args_and_loopback():
    """removed-large-coder-style server_tools emits --tools; non-loopback bind needs the opt-out."""
    import graph_types
    x = g()
    x["nodes"]["coder"]["server_tools"] = "all"
    x["nodes"]["coder"]["bind"] = "127.0.0.1"
    assert errs(x) == []
    a = validate_graph.server_args(x, "coder")
    assert a[a.index("--tools") + 1] == "all"
    x["nodes"]["coder"]["server_tools"] = ["read_file", "get_info"]
    assert errs(x) == []
    a = validate_graph.server_args(x, "coder")
    assert a[a.index("--tools") + 1] == "read_file,get_info"
    x["nodes"]["coder"]["server_tools"] = "all"
    x["nodes"]["coder"]["bind"] = "0.0.0.0"
    has(x, "requires allow_unauthenticated_tools: true")
    for bind in ("127.0.0.2", "::ffff:127.0.0.1", "[::1]", "LOCALHOST"):
        x = g(); x["nodes"]["coder"]["server_tools"] = "all"; x["nodes"]["coder"]["bind"] = bind
        st = [e for e in errs(x) if "server_tools" in e and "loopback" in e]
        assert st == [], (bind, st)
    for bind in ("127.evil.example", "lan.example", "::", "0.0.0.0"):
        x = g(); x["nodes"]["coder"]["server_tools"] = "all"; x["nodes"]["coder"]["bind"] = bind
        has(x, "requires allow_unauthenticated_tools: true")
        x["nodes"]["coder"]["allow_unauthenticated_tools"] = True
        st = [e for e in errs(x) if "allow_unauthenticated_tools" in e]
        assert st == [], (bind, st)
    x = g(); x["nodes"]["coder"]["server_tools"] = ["nope"]; has(x, "unknown tool")


def test_fail_closed_roles_are_normalized_in_graph_types():
    """#340: casefold/NFKC Guardian (etc.) cannot grant server_tools or be a tool_route target."""
    import unicodedata
    fw = unicodedata.normalize("NFKC", "ｇｕａｒｄｉａｎ")
    assert fw == "guardian"
    for role in ("Guardian", "GUARDIAN", "ｇｕａｒｄｉａｎ"):
        x = g(); x["nodes"]["coder"]["role"] = role; x["nodes"]["coder"]["server_tools"] = "all"
        has(x, "not allowed for")
        x = g()
        x["nodes"]["chat"] = dict(x["nodes"]["coder"], role="chat", port=19999)
        x["nodes"]["chat"]["tool_route"] = "coder"
        x["nodes"]["coder"]["role"] = role
        has(x, "fail-closed")


def test_alias_node_or_fallback_list():
    """CFG-SPEC-ALIAS-001: aliases.<a>.node is one node (unchanged) or a fallback list."""
    x = g(); x["aliases"]["coder"]["node"] = "auto"; has(x, "no such nodes entry 'auto'")
    x = g(); x["aliases"]["coder"]["node"] = ["coder"]; assert errs(x) == []
    x = g(); x["aliases"]["coder"]["node"] = ["coder", "auto"]; has(x, "no such nodes entry 'auto'")
    x = g(); x["aliases"]["coder"]["node"] = []; has(x, "non-empty list")
    x = g(); x["aliases"]["coder"]["node"] = ["coder", "coder"]; has(x, "duplicate entries")
    x = g()
    x["models"]["egemma2"] = {"gguf": "/x.gguf", "sha256": "unmeasured", "arch": "gemma-embedding2", "trained_ctx": 8192, "role": "embed"}
    x["nodes"]["embed"] = dict(x["nodes"]["coder"], model="egemma2", role="embed", embeddings=True, ctx=8192, port=19942)
    x["aliases"]["coder"]["node"] = ["coder", "embed"]; has(x, "mixes embedding and chat")
    x = g(); x["aliases"]["coder"]["node"] = 7; has(x, "expected a nodes name or a non-empty list")
    x = g(); x["aliases"]["coder"]["remote"] = "yes"; has(x, "expected true/false")

def test_duplicate_yaml_keys_rejected(tmp_path):
    p = tmp_path / "g.yaml"; p.write_text("version: 2\naliases:\n  coder: {node: a}\n  coder: {node: b}\n")
    with pytest.raises(yaml.YAMLError): validate_graph.load(str(p))

def test_alias_gateway_needs_transport():
    x = g(); x["hosts"]["box2"] = dict(x["hosts"]["miryam"]); x["gateways"]["roomz"]["host"] = "box2"
    has(x, "has no transport to node host")
    x["transports"]["l"] = {"kind": "ssh", "from": "box2", "to": "miryam"}; assert errs(x) == []

def test_agent_roles():
    x = g(); del x["agents"]["hermes"]["aliases"]["auxiliary"]; has(x, "missing required role 'auxiliary'")
    x = g(); x["agents"]["hermes"]["aliases"]["vision"] = "coder"; has(x, "unknown role 'vision'")
    x = g(); x["agents"]["hermes"]["aliases"]["main"] = ["coder", "coder"]; has(x, "exactly one alias per role")
    x = g(); x["agents"]["hermes"]["aliases"]["main"] = "nope"; has(x, "no such alias 'nope'")

def test_fleet_and_agency():
    x = g(); x["fleets"]["green-agentz"]["agents"] = ["ghost"]; has(x, "no such agents entry 'ghost'")
    x = g(); x["agencies"]["familia-issues"]["assignments"]["wontfix"] = "hermes"; has(x, "label 'wontfix' not in labels")
    x = g(); x["agencies"]["familia-issues"]["assignments"]["bug"] = "ghost"; has(x, "no such agent 'ghost'")
    x = g(); x["agencies"]["familia-issues"]["repo"] = "familia"; has(x, "expected owner/name")

def test_experimental_stubs():
    x = g()
    x["rooms"] = {"r": {"experimental": True, "gateway": "roomz", "agents": ["hermes"]}}
    x["swarms"] = {"s": {"experimental": True, "rooms": ["r"]}}
    x["stores"] = {"st": {"experimental": True, "kind": "fs", "host": "miryam", "path": "~/.familia"}}
    x["reaches"] = {"re": {"experimental": True, "repo": "brianreborn/agent-reach", "agents": ["hermes"]}}
    x["councils"] = {"q": {"experimental": True, "mode": "quorum", "quorum": 1, "agents": ["hermes"]},
                     "c": {"experimental": True, "mode": "cascade", "agents": ["hermes"]}}
    assert errs(x) == []
    y = copy.deepcopy(x); y["rooms"]["r"]["experimental"] = False; has(y, "experimental type")
    y = copy.deepcopy(x); y["councils"]["q"]["quorum"] = 2; has(y, "quorum 2 must be between 1 and 1")
    y = copy.deepcopy(x); del y["councils"]["q"]["quorum"]; has(y, "requires integer 'quorum'")
    y = copy.deepcopy(x); y["councils"]["c"]["quorum"] = 1; has(y, "only applies to mode quorum")

def test_registry_extension():
    TYPES["probes"] = type(TYPES["fleets"])({"target": TYPES["aliases"].fields["node"]}, experimental=False)
    try:
        x = g(); x["probes"] = {"p": {"target": "coder"}}; assert errs(x) == []
        x["probes"]["p"]["target"] = "zzz"; has(x, "probes.p.target: no such nodes entry")
    finally:
        del TYPES["probes"]

def test_cli_baseline_schema_only():
    r = subprocess.run([sys.executable, "scripts/validate_graph.py", "--no-files"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr

def test_cli_fails_loud(tmp_path):
    x = g(); x["agents"]["hermes"]["context_length"] = 16384
    p = tmp_path / "g.yaml"; p.write_text(yaml.safe_dump(x))
    r = subprocess.run([sys.executable, "scripts/validate_graph.py", "--no-files", "--graph", str(p)], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 1 and "graph: ERROR: agents.hermes: context_length 16384" in r.stderr


# ---- pentest (authorized fleet testing; launch-test only) -------------------
# These tests only validate the graph schema and launch preconditions.
# They must NEVER run live scans, exploits, network probes, or attack procedures.

def _pentest(**kw):
    d = {
        "name": "Android fleet authorized testing",
        "node": "coder",
        "agent": "pentest-ops",
        "scope": {"allow": [], "deny": []},
        "tools": {"allow": []},
        "report_to": "familia-issues",
        "requires_operator_confirm": True,
        "launch_test_only": True,
        "status": "planned",
    }
    d.update(kw)
    return d

def test_pentest_baseline_planned():
    """Fleet ships a planned guardian entry; seatbelts on by default."""
    assert "fleet" in BASE.get("pentests", {})
    assert BASE["pentests"]["fleet"]["status"] == "planned"
    assert BASE["pentests"]["fleet"]["launch_test_only"] is True
    assert BASE["pentests"]["fleet"]["tools"]["allow"] == []
    assert BASE["nodes"]["fleet-guardian"]["role"] == "guardian"
    x = g()
    x["pentests"]["android-fleet"] = _pentest()
    assert x["pentests"]["android-fleet"]["status"] == "planned"
    assert errs(x) == []

def test_pentest_launch_test_only_required():
    """Seatbelts: missing field errors; false needs confirm + non-empty allow."""
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    del x["pentests"]["android-fleet"]["launch_test_only"]
    has(x, "launch_test_only required")
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["launch_test_only"] = False
    has(x, "non-empty scope.allow")
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["launch_test_only"] = False
    x["pentests"]["android-fleet"]["scope"] = {"allow": ["miryam"], "deny": []}
    x["pentests"]["android-fleet"]["requires_operator_confirm"] = True
    assert errs(x) == []

def test_pentest_no_tool_wildcards():
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["tools"] = {"allow": ["nmap*"]}
    has(x, "wildcard")
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["tools"] = {"allow": ["all"]}
    has(x, "wildcard")

def test_pentest_network_tools_need_scope():
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["tools"] = {"allow": ["nmap"]}
    has(x, "need network/exec scope")
    x = g()
    x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["scope"] = {"allow": ["miryam"], "deny": []}
    x["pentests"]["android-fleet"]["tools"] = {"allow": ["nmap"]}
    assert errs(x) == []

def test_pentest_scope_target_kinds():
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["scope"] = {"allow": ["not-a-host"], "deny": []}
    has(x, "not a graph host name, CIDR/IP, or URL")
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["scope"] = {"allow": ["192.168.1.0/24"], "deny": []}
    assert errs(x) == []
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["scope"] = {"allow": ["https://miryam.local/"], "deny": []}
    assert errs(x) == []
    x = g(); x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["scope"] = {"allow": ["miryam"], "deny": ["miryam"]}
    has(x, "both allow and deny")

def test_pentest_active_requires_scope_confirm_and_role():
    x = g()
    x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["status"] = "active"
    has(x, "status active requires non-empty scope.allow")
    x = g()
    x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["status"] = "active"
    x["pentests"]["android-fleet"]["scope"] = {"allow": ["miryam"], "deny": []}
    x["pentests"]["android-fleet"]["requires_operator_confirm"] = False
    has(x, "requires_operator_confirm: true")
    x = g()
    x["pentests"] = {"android-fleet": _pentest()}
    x["pentests"]["android-fleet"]["status"] = "active"
    x["pentests"]["android-fleet"]["scope"] = {"allow": ["miryam"], "deny": []}
    # coder node uses role coder, not pentest
    has(x, "expected role pentest or guardian")

def test_pentest_active_with_pentest_role_model():
    x = g()
    x["pentests"] = {"android-fleet": _pentest()}
    x["models"]["cyber"] = dict(x["models"]["qwen35-2b-q4km"], role="pentest")
    x["nodes"]["pentest-node"] = dict(x["nodes"]["coder"], model="cyber", port=9961, status="planned", role="pentest")
    x["nodes"]["pentest-node"].pop("server_tools", None)
    x["nodes"]["pentest-node"].pop("card_set", None)
    x["nodes"]["pentest-node"].pop("sampling", None)
    x["pentests"]["android-fleet"].update({
        "node": "pentest-node",
        "status": "active",
        "scope": {"allow": ["miryam", "192.168.1.0/24"], "deny": []},
        "tools": {"allow": ["http"]},
    })
    assert errs(x) == []

def test_pentest_required_fields_and_refs():
    x = g(); x["pentests"] = {"android-fleet": _pentest()}; del x["pentests"]["android-fleet"]["name"]
    has(x, "missing required 'name'")
    x = g(); x["pentests"] = {"android-fleet": _pentest()}; x["pentests"]["android-fleet"]["agent"] = "ghost"
    has(x, "no such agents entry 'ghost'")
    x = g(); x["pentests"] = {"android-fleet": _pentest()}; x["pentests"]["android-fleet"]["report_to"] = "nowhere"
    has(x, "no such agencies entry 'nowhere'")
    x = g(); x["pentests"] = {"android-fleet": _pentest()}; x["pentests"]["android-fleet"]["node"] = "ghost"
    has(x, "no such nodes entry 'ghost'")

def test_model_role_pentest_allowed():
    x = g(); x["models"]["qwen35-2b-q4km"]["role"] = "pentest"
    # node.role must follow models.role when both are set (L-node-type)
    for _n, nd in (x.get("nodes") or {}).items():
        if isinstance(nd, dict) and nd.get("model") == "qwen35-2b-q4km":
            nd["role"] = "pentest"
            nd.pop("server_tools", None)
    assert errs(x) == []


def test_ram_safety_reserve_and_small_host_floor(monkeypatch):
    """reserve and small-host floor are provisional guidance -> warnings (docs/ram-safety.md)."""
    monkeypatch.setenv("FAMILIA_HOST", "miryam")  # models miryam; validate() scopes to the local host
    monkeypatch.setattr(validate_graph, "host_swap_total_mib", lambda: None)  # not this machine's swap
    coder = os.path.expanduser("~/.local/share/gguf/models/coder/Qwen3.5-2B-Q4_K_M.gguf")
    embed = os.path.expanduser("~/.local/share/gguf/models/embed/embeddinggemma-2-Q8_0.gguf")
    if not (os.path.isfile(coder) and os.path.isfile(embed)):
        pytest.skip("GGUF fixtures absent")
    # Baseline with raised reserve still fits.
    errs, totals = validate_graph.validate(g(), check_files=True)
    ram_errs = [e for e in errs if "RAM" in e or "free after" in e or "OOM" in e]
    assert ram_errs == [], (ram_errs, totals)
    assert totals.get("miryam", 0) < 6000
    # Inflate reserve so coder+embed no longer fit.
    x = g(); x["hosts"]["miryam"]["reserve_ram_mib"] = 6000
    errs, _ = validate_graph.validate(x, check_files=True)
    assert any("reserve" in w and "exceeds ram_mib" in w for w in validate_graph.WARNINGS), validate_graph.WARNINGS
    # Soft floor: tiny reserve but free-after-estimate under 2048 on a small host.
    x = g(); x["hosts"]["miryam"]["ram_mib"] = 6000; x["hosts"]["miryam"]["reserve_ram_mib"] = 200
    errs, _ = validate_graph.validate(x, check_files=True)
    assert any("2048 MiB provisional floor" in w for w in validate_graph.WARNINGS), validate_graph.WARNINGS



def test_decision_role_enum():
    x = g(); x["models"]["minicpm5-1b-q4km"]["role"] = "magic"; has(x, "not one of")
    x = g(); x["models"]["minicpm5-1b-q4km"]["role"] = "decision"; assert errs(x) == []

def test_cuda_sm11_ptx_backend_allowed():
    # the backend enum accepts cuda-sm11-ptx; an active Vulkan offload on that GPU is a mismatch
    x = g(); x["hosts"]["miryam"]["gpus"][0]["backend"] = "cuda-sm11-ptx"
    for n in x["nodes"].values():
        if n.get("host") == "miryam" and (n.get("offload") or {}).get("backend") == "vulkan":
            n["offload"].update(backend="cpu", ngl=0)
    assert errs(x) == []
    runtime = x["nodes"]["coder"]["runtime"]
    x["runtimes"][runtime]["backends"] = list(x["runtimes"][runtime]["backends"]) + ["vulkan"]
    x["nodes"]["coder"]["offload"].update(backend="vulkan", ngl=1)
    assert errs(x) == ["nodes.coder.offload: backend 'vulkan' but GPU 0 backend is 'cuda-sm11-ptx'"]

def test_qodesh_sm11_decision_accepted():
    x = rt()
    assert x["hosts"]["qodesh"]["gpus"][0]["backend"] == "cuda-sm11-ptx"
    assert x["hosts"]["qodesh"]["gpus"][0]["backend_status"] == "verified"
    assert x["nodes"]["cuda-sm11-decision"]["offload"]["backend"] == "cuda-sm11-ptx"
    assert x["models"]["stories15m-fp32"]["role"] == "decision"
    assert x["runtimes"]["sm11-legacy"]["kind"] == "sm11-legacy"
    assert errs(x) == []

@pytest.mark.proving_ground  # depends on local model files / host fleet state
def test_host_scoped_validation_skips_remote_artifacts_and_ram():
    errs, totals = validate_graph.validate(g(), check_files=True, host="angel")
    assert errs == []
    import start_graph
    try:
        local = start_graph.select_host(BASE)
    except BaseException:
        local = None
    if local == "angel":  # on angel the scope is local: only angel's RAM is totalled
        assert set(totals) <= {"angel"}
    else:  # elsewhere angel's artifacts and RAM are remote: skipped
        assert totals == {}

def test_validate_graph_host_option_requires_declared_host():
    assert validate_graph.parse_argv(["--host", "miryam"])["host"] == "miryam"

def test_qodesh_plain_cuda_still_rejected():
    x = rt()
    x["nodes"]["cuda-sm11-decision"]["offload"]["backend"] = "cuda"
    x["runtimes"]["sm11-legacy"]["backends"] = ["cpu", "cuda", "cuda-sm11-ptx"]
    has(x, "backend 'cuda' but GPU 0 backend is 'cuda-sm11-ptx'")


def test_smollm2_catalog_and_measured_notes():
    x = rt()
    assert "smollm2-135m-q4" in x["models"]
    assert x["models"]["smollm2-135m-q4"]["role"] == "decision"
    assert x["nodes"]["cpu-smol-decision"]["status"] == "planned"
    notes = x["hosts"]["qodesh"]["gpus"][0]["notes"]
    assert "34.3" in notes and "SmolLM2" in notes
    assert errs(x) == []


def test_runtime_pkg_pin_and_phone7_vulkan():
    x = g(); assert x["runtimes"]["termux-llama-cpp-1.1.1"]["commit"] == "pkg:llama-cpp=1.1.1"
    assert x["hosts"]["phone7"]["gpus"][0]["backend_status"] == "verified"
    assert x["hosts"]["phone8"]["gpus"][0]["backend_status"] == "verified"
    assert x["hosts"]["miryam"]["gpus"][0]["backend_status"] == "verified" and x["nodes"]["coder"]["status"] == "active"
    assert "vulkan-igpu-decision" not in x["nodes"] and "vulkan-handset-decision" not in x["nodes"]
    assert x["nodes"]["handset-coder"]["offload"]["backend"] == "vulkan"
    x = g(); x["runtimes"]["termux-llama-cpp-1.1.1"]["commit"] = "main"; has(x, "is not a git sha")
    x = g(); x["runtimes"]["termux-llama-cpp-1.1.1"]["commit"] = "pkg:llama-cpp"; has(x, "is not a git sha")


@pytest.mark.parametrize(("model_name", "pick"), [
    ("lfm3-vl-2b-q4km", "lfm3-vl"),
    ("lfm3-omni-2b-q4km", "lfm3-omni"),
    ("lfm3-audio-2b-q4km", "lfm3-audio"),
])
def test_lfm3_media_projector_is_pinned_and_passed_to_server(model_name, pick):
    x = g()
    node = x["nodes"]["lfm3-vision-chat-1"]
    node["model"] = model_name
    node.pop("card_set", None)
    node.pop("sampling", None)
    model = x["models"][model_name]
    node["role"] = model["role"]
    assert model["fetch_pick"] == pick
    assert model["mmproj_sha256"]
    args = validate_graph.server_args(x, "lfm3-vision-chat-1")
    assert args[args.index("--mmproj") + 1] == os.path.expanduser(model["mmproj"])
    assert validate_graph.validate(x, check_files=False)[0] == []
    del model["mmproj"]
    has(x, "mmproj_sha256: requires mmproj")


def test_model_extra_args_pass_through_and_refuse_owned_flags():
    x = g()
    name = x["nodes"]["lfm3-vision-chat-1"]["model"]
    x["models"][name]["extra_args"] = ["-ot", "per_layer_token_embd=CPU"]
    assert validate_graph.server_args(x, "lfm3-vision-chat-1")[-2:] == ["-ot", "per_layer_token_embd=CPU"]
    assert validate_graph.validate(x, check_files=False)[0] == []
    x["models"][name]["extra_args"] = ["--port=9", "--api-key", "k", "--tools", "all", "-m", "x", "--temp", "1"]
    errs = validate_graph.validate(x, check_files=False)[0]
    assert sum("is owned by the graph" in e for e in errs) == 5


def test_model_loras_validate_and_emit_server_args():
    x = g()
    name = x["nodes"]["lfm3-vision-chat-1"]["model"]
    x["models"][name]["loras"] = [{"path": "/m/a.gguf"}, {"path": "/m/b.gguf", "scale": 1.8, "sha256": "0" * 64}]
    args = validate_graph.server_args(x, "lfm3-vision-chat-1")
    assert args[args.index("--lora") + 1] == "/m/a.gguf"
    assert args[args.index("--lora-scaled") + 1] == "/m/b.gguf:1.8"
    assert validate_graph.validate(x, check_files=False)[0] == []
    x["models"][name]["loras"] = [{"path": "/m/a:b.gguf", "scale": 0.5, "bogus": 1}]
    has(x, "loras[0].bogus: unknown key")
    has(x, "cannot contain ':'")


def test_lfm3_vision_uses_card_reasoning_preservation_setting():
    x = g()
    for name in ("lfm3-vision-chat-1", "lfm3-vision-chat-2"):
        args = validate_graph.server_args(x, name)
        assert "--no-reasoning-preserve" in args


def test_context_target_is_per_slot_and_reports_small_host_exceptions():
    graph = {"nodes": {
        "target": {"ctx": 131072, "parallel": 2},
        "exception": {"ctx": 65536, "parallel": 2},
        "legacy": {"ctx": 8192, "parallel": 1},
    }}
    warnings = validate_graph.context_target_warnings(graph)
    assert len(warnings) == 2
    assert any("nodes.exception" in w and "exception" in w for w in warnings)
    assert any("nodes.legacy" in w and "below even" in w for w in warnings)
    validate_graph.validate(rt(), check_files=False)  # cpu-smol-decision is on qodesh, retired 2026-11-23: fixture
    assert any("nodes.cpu-smol-decision" in w and "fleet target" in w for w in validate_graph.WARNINGS)


def test_server_env_hides_vulkan_when_cpu_only():
    x = g()
    name = next(k for k, n in x["nodes"].items() if n["offload"]["ngl"] == 0)
    assert validate_graph.server_env(x, name, {})["GGML_VK_VISIBLE_DEVICES"] == ""
    assert validate_graph.server_env(x, name, {"GGML_VK_VISIBLE_DEVICES": "1"})["GGML_VK_VISIBLE_DEVICES"] == "1"
    x["nodes"][name]["offload"]["ngl"] = 5
    assert "GGML_VK_VISIBLE_DEVICES" not in validate_graph.server_env(x, name, {})


def test_validate_graph_positional_yaml_path(tmp_path, capsys):
    """#74: a bare GRAPH.yaml path is accepted as --graph (with a deprecation note)."""
    gpath = tmp_path / "tiny.yaml"
    # Minimal valid-enough file: parse_argv only; full validate needs a real graph.
    assert validate_graph.parse_argv([str(gpath)])["graph"] == str(gpath)
    assert validate_graph.parse_argv(["--graph", str(gpath), "--no-files"])["graph"] == str(gpath)
    # Explicit --graph wins over a different positional
    o = validate_graph.parse_argv(["other.yaml", "--graph", str(gpath)])
    assert o["graph"] == str(gpath)


def test_options_may_carry_db_field():
    """#136/#74: options.*.db is a catalog pointer (same key as models.*.db)."""
    x = g()
    # Pick an existing options entry if any; otherwise inject one.
    opts = x.setdefault("options", {})
    name = next(iter(opts), None)
    if name is None:
        opts["toy-opt"] = {
            "role": "decision", "unverified": True, "sources": ["test"],
            "db": "example--toy--Q4_0",
        }
        name = "toy-opt"
    else:
        opts[name]["db"] = "example--toy--Q4_0"
    assert errs(x) == []


def test_server_tools_rejected_for_guardian_pentest_defender():
    """Boundary: a server_tools override on guardian/pentest/defender would bypass the
    pentest mode ladder; graph_types must reject it (CFG-PENT-POL / CFG-SPEC-TOOLS)."""
    import graph_types  # noqa: F401
    for node, override in (("fleet-guardian", "all"), ("freebsd-guardian", ["read_file"])):
        x = g(); x["nodes"][node]["server_tools"] = override
        has(x, "not allowed for")
    # defender TYPE via explicit node role on a guardian-model node
    x = g(); x["nodes"]["fleet-guardian"]["role"] = "defender"; x["nodes"]["fleet-guardian"]["server_tools"] = "all"
    has(x, "not allowed for defender")
    # a non-guardian node (coder) still accepts server_tools: all on loopback
    x = g(); x["nodes"]["coder"]["server_tools"] = "all"; x["nodes"]["coder"]["bind"] = "127.0.0.1"
    assert [e for e in errs(x) if "coder.server_tools" in e] == []


def test_mcp_env_names_posix_any_case():
    x = g()
    agents = x.setdefault("agents", {})
    a = next(iter(agents.values())) if agents else agents.setdefault("hermes", {})
    a.setdefault("mcp", {})["srv"] = {"command": "x", "env_from": ["1bad-name"]}
    has(x, "env var names only")
    for ok in (["GOOD_NAME"], ["http_proxy"], ["Mixed_1"]):
        a["mcp"]["srv"]["env_from"] = ok
        assert [e for e in errs(x) if "env var names only" in e] == [], ok


def test_server_tools_explicit_opt_out_validates():
    """CFG-SPEC-TOOLS-006: [] / none / false is an explicit opt-out: valid on any bind and
    any TYPE (incl. guardian), and emits no --tools flag."""
    for opt in ([], "none", False):
        x = g(); x["nodes"]["coder"]["server_tools"] = opt; x["nodes"]["coder"]["bind"] = "0.0.0.0"
        assert [e for e in errs(x) if "server_tools" in e] == [], opt
        assert "--tools" not in validate_graph.server_args(x, "coder"), opt
        x = g(); x["nodes"]["freebsd-guardian"]["server_tools"] = opt
        assert [e for e in errs(x) if "server_tools" in e] == [], opt
    x = g(); x["nodes"]["coder"]["server_tools"] = "some"; has(x, "opt-out")


def test_model_text_roles_allow_explicit_coder_view_and_reject_modalities():
    x = g()
    x["models"]["qwen35-2b-q4km"]["role"] = "chat"
    x["models"]["qwen35-2b-q4km"]["text_roles"] = ["general", "coder"]
    assert errs(x) == []

    x["models"]["qwen35-2b-q4km"]["text_roles"] = ["audio"]
    has(x, "unknown text-role view")

def test_quantized_kv_without_fa_forces_fa_on_and_warns():
    """sysrescue bring-up: kv q8_0 + flash_attn false -> llama-server 'quantized V cache requires flash_attn'."""
    x = g(); n = x["nodes"]["coder"]; n["kv_type"] = "q8_0"; n["flash_attn"] = False
    a = validate_graph.server_args(x, "coder")
    assert a[a.index("-fa") + 1] == "on"
    assert any(w.startswith("nodes.coder: kv_type q8_0 with flash_attn: false") for w in validate_graph.routing_warnings(x))
    n["kv_type"] = "f16"
    assert "-fa" not in validate_graph.server_args(x, "coder")
    assert not any(w.startswith("nodes.coder: kv_type") for w in validate_graph.routing_warnings(x))


def test_server_args_argv0_is_binary_and_threads_from_host():
    x = g(); rt = x["runtimes"][x["nodes"]["coder"]["runtime"]]
    rt.pop("bin", None); x["nodes"]["coder"].pop("threads", None)
    a = validate_graph.server_args(x, "coder")
    assert a[0] == "llama-server" and a[1] == "-m"            # never a bare "-m ..." argv
    assert a[a.index("-t") + 1] == str(x["hosts"][x["nodes"]["coder"]["host"]]["threads"])
    rt["bin"] = "bin/llama-server"; x["nodes"]["coder"]["threads"] = 3
    a = validate_graph.server_args(x, "coder")
    assert a[0].endswith("bin/llama-server") and a[a.index("-t") + 1] == "3"   # node.threads wins
    rt["bin"] = "~/.local/share/familia/runtime/b12977/llama-server"
    a = validate_graph.server_args(x, "coder")
    assert a[0] == os.path.expanduser(rt["bin"])


def test_allow_unauthenticated_tools_never_reaches_llama_server_argv():
    """Keel R1 (#788): the opt-in is a graph field only. llama-server's own
    --allow-unauthenticated-tools would turn an empty key file at open time from
    fail-closed into fail-open, so it is never emitted; the key file always is."""
    x = g()
    x["nodes"]["coder"]["server_tools"] = "all"
    x["nodes"]["coder"]["bind"] = "0.0.0.0"
    x["nodes"]["coder"]["allow_unauthenticated_tools"] = True
    assert not [e for e in errs(x) if "server_tools" in e]
    a = validate_graph.server_args(x, "coder")
    assert not [t for t in a if "unauthenticated" in str(t)], a
    assert "--api-key-file" in a and "--tools" in a
    x["nodes"]["coder"]["allow_unauthenticated_tools"] = False
    assert not [t for t in validate_graph.server_args(x, "coder") if "unauthenticated" in str(t)]


# --- Keel P2 (#788): gateways.bind is a literal address, not free text ---------------

def _gw_bind_errs(bind):
    x = g()
    gw = next(iter(x["gateways"]))
    x["gateways"][gw]["bind"] = bind
    return [e for e in errs(x) if "gateways." in e and ".bind" in e]


@pytest.mark.parametrize("bind", ["0.0.0.0", "::", "127.0.0.1", "::1", "10.1.2.3", "fe80::1%eth0", "localhost"])
def test_gateway_bind_literal_addresses_pass(bind):
    assert _gw_bind_errs(bind) == []


@pytest.mark.parametrize("bind", ["gw.example", "localhost.", "LOCALHOST", "[::1]", "0.0.0.0:8080",
                                  "1.2.3.4 ", " ::1", "", "a b", "999.1.1.1", "127.1", "1.2.3"])
def test_gateway_bind_free_text_is_refused(bind):
    e = _gw_bind_errs(bind)
    assert e and "bind" in e[0], (bind, e)


def test_gateway_without_bind_is_unchanged():
    x = g()
    for gw in x["gateways"].values():
        gw.pop("bind", None)
    assert not [e for e in errs(x) if ".bind" in e and "gateways." in e]
