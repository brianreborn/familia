import copy, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from graph_types import validate_types  # noqa: E402
import validate_graph  # noqa: E402
BASE = validate_graph.load(os.path.join(ROOT, "graph.yaml"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from retired_hosts import with_retired  # noqa: E402  (qodesh/shalom retired 2026-11-23)
def g(): return copy.deepcopy(BASE)
def has(x, frag):
    e = validate_types(x); assert any(frag in m for m in e), e

def test_all_options_unverified_and_unplaced():
    opts = BASE["options"]
    assert opts and all(o["unverified"] is True for o in opts.values())
    assert not set(opts) & set(BASE["models"])

def test_decision_gpu_candidates():
    d = {n: o for n, o in BASE["options"].items() if o["role"] == "decision"}
    assert {"k2-type-0.9b", "drex-1.5", "drex-1.1", "glide", "cloudflare-clef", "gev-26b-decide"} <= set(d)
    # qodesh (the 8600 GT host) retired 2026-11-23: no decision option is a GPU candidate now.
    assert d["k2-type-0.9b"]["gpu_candidate"] is False and d["gev-26b-decide"]["gpu_candidate"] is False
    assert not any(o.get("gpu_candidate") for o in d.values()) and not any("gpu_host" in o for o in d.values())

def test_option_checks():
    x = g(); x["options"]["glide"]["unverified"] = False; has(x, "needs hf_repo")
    x = g(); x["options"]["qwen35-9b-coder"]["gpu_candidate"] = True; has(x, "only for role decision")
    x = g(); x["options"]["glide"]["gpu_candidate"] = True; has(x, "needs gpu_host")
    x = g(); x["options"]["glide"]["candidate_hosts"] = ["nowhere"]; has(x, "no such host")
    x = g(); x["options"]["qwen35-2b-q4km"] = copy.deepcopy(x["options"]["glide"]); has(x, "same name as a placed model")
    x = g(); x["options"]["glide"]["role"] = "oracle"; has(x, "not one of")
    x = g(); del x["options"]["glide"]["unverified"]; has(x, "missing required 'unverified'")

def test_options_not_ram_counted():
    x = g(); x["options"]["huge"] = {"role": "coder", "unverified": True, "sources": ["s"], "size_note": "999 GB"}
    assert validate_types(x) == []

def test_speech_and_coder_options():
    o = BASE["options"]
    assert o["whistle-stt"]["role"] == "stt" and o["paradee-tts"]["role"] == "tts"
    assert o["qwen35-9b-coder"].get("candidate_hosts", []) == []  # only candidate (qodesh) retired 2026-11-23

def test_lfm_decision_option_is_available_to_freebsd_cpu():
    option = BASE["options"]["lfm25-350m-q4km"]
    runtime = BASE["runtimes"]["llama-b12977-freebsd"]
    assert "angel" in option["candidate_hosts"]
    assert "lfm2" in runtime["supported_archs"]
    assert option["db"] == "LiquidAI--LFM2.5-350M-GGUF--LFM2.5-350M-Q4_K_M"
    assert "lfm1.0" in option["placement_note"]

def test_laya_decision_option_is_available_to_freebsd_cpu():
    option = BASE["options"]["laya-q8"]
    runtime = BASE["runtimes"]["llama-b12977-freebsd"]
    with open(os.path.join(ROOT, "registry", "models", option["db"] + ".json"), encoding="utf-8") as f:
        model = json.load(f)
    assert "angel" in option["candidate_hosts"]
    assert model["arch"] in runtime["supported_archs"]
    assert model["arch"] == "modern-bert"

def test_gpu_candidate_by_capability_not_host_name():
    x = with_retired(g())  # the sm11 GPU host qodesh is retired 2026-11-23: fixture
    h = copy.deepcopy(x["hosts"]["qodesh"]); x["hosts"]["generic-gpu-box"] = h
    x["options"]["k2-type-0.9b"]["gpu_host"] = "generic-gpu-box"
    x["options"]["k2-type-0.9b"]["gpu_candidate"] = True  # live graph: false since qodesh retired
    assert not any("gpu_candidate" in m for m in validate_types(x))
    x["hosts"]["generic-gpu-box"]["gpus"] = []
    has(x, "gpu_candidate true needs gpu_host")
    y = with_retired(g()); y["hosts"]["qodesh"]["gpus"] = []      # the old name alone no longer suffices (qodesh from fixture)
    y["options"]["k2-type-0.9b"]["gpu_candidate"] = True
    has(y, "gpu_candidate true needs gpu_host")
