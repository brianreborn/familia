"""Frontend clients (Hermes CLI/desktop/webapp, llama-ui) leave the sampler to the server.

The model card recipe (registry card_defaults, e.g. LFM3: temp 0.1, top-k 50, repeat 1.1)
is applied server-side. A client that sends temperature/top_p/... overrides it and made LFM3
loop. Thinking is per role: agent turns follow the server/template default; quick one-shot
aux calls ask for it off. See docs/hermes-clients.md "Sampler and thinking defaults"."""
import copy
import json
import os
import sys
import urllib.request

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import hermes_harness as hh  # noqa: E402

GRAPH = yaml.safe_load(open(os.path.join(ROOT, "graph.yaml")))
SAMPLER_KEYS = {"temperature", "top_p", "top_k", "min_p", "repeat_penalty", "repetition_penalty",
                "presence_penalty", "frequency_penalty", "dry_multiplier", "extra_body",
                "reasoning_effort", "chat_template_kwargs"}


def _walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield path + "/" + str(k), k
            yield from _walk(v, path + "/" + str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, "%s[%d]" % (path, i))


def test_rendered_hermes_config_sets_no_sampler_or_thinking(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    g = copy.deepcopy(GRAPH)
    home, *_ = hh.render(g, "hermes", user_cfg_path=str(tmp_path / "none.yaml"))
    cfg = yaml.safe_load(open(os.path.join(home, "config.yaml")))
    hits = [p for p, k in _walk(cfg) if k in SAMPLER_KEYS]
    # #754: agent.reasoning_effort is pinned to "none" so a stock medium/high effort never
    # reaches a local backend (it turns thinking OFF; any other value is still a failure).
    assert (cfg.get("agent") or {}).get("reasoning_effort") == "none"
    hits = [p for p in hits if p != "/agent/reasoning_effort"]
    assert hits == [], hits


def test_hermes_aux_chat_is_the_quick_role_thinking_off_and_no_sampler(monkeypatch):
    seen = {}

    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()

    def fake_urlopen(req, timeout=0):
        seen["body"] = json.loads(req.data.decode())
        return R()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert hh.chat("http://127.0.0.1:1/v1", "alias", [{"role": "user", "content": "x"}]) == "ok"
    body = seen["body"]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert not (set(body) & (SAMPLER_KEYS - {"chat_template_kwargs"})), sorted(body)
    assert [t["function"]["name"] for t in body["tools"]] == list(hh.vg.DEFAULT_SERVER_TOOLS)
    hh.chat("http://example.invalid/v1", "alias", [{"role": "user", "content": "x"}])
    assert "tools" not in seen["body"]


LFM3_TEXT_DEFAULTS = {"temp": 0.1, "top-k": 50, "top-p": 1.0, "min-p": 0.0, "repeat-penalty": 1.1}
LFM3_TEXT_DB = "AtomicChat--LFM3-1.7B-Uncensored-GGUF--LFM3-1.7B-Uncensored-AD-Q4_K_M"


def test_lfm3_text_server_defaults_match_liquid_validated_set():
    """LFM3-1.7B (AtomicChat uncensored build; its card states no sampling): Liquid AI's validated
    llama.cpp defaults temp 0.1, top_k 50, top_p 1.0, min_p 0.0, repeat_penalty 1.1
    (docs.liquid.ai/deployment/on-device/llama-cpp/chat). llama.cpp's own top-p 0.95 / min-p 0.05
    must not leak in, so both the graph path (registry) and the phone catalog (models.tsv) pin them."""
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import model_db
    e = model_db.load(LFM3_TEXT_DB)
    assert {k: float(v) for k, v in e["card_defaults"].items()} == LFM3_TEXT_DEFAULTS
    g = {"runtimes": {"rt": {"kind": "llama-server"}}, "nodes": {"n": {"model": "m", "runtime": "rt", "ctx": 16384}}}
    argv = model_db.node_params(g, "n", e)[0]
    got = {argv[i]: float(argv[i + 1]) for i in range(len(argv) - 1) if argv[i] in
           ("--temp", "--top-k", "--top-p", "--min-p", "--repeat-penalty")}
    assert got == {"--" + k: v for k, v in LFM3_TEXT_DEFAULTS.items()}
    hdr, row = None, None
    for line in open(os.path.join(ROOT, "install", "lib", "models.tsv")):
        cols = line.rstrip("\n").lstrip("#").split("\t")
        if hdr is None and cols[0] == "key":
            hdr = cols
        elif hdr and cols[0] == "lfm3":
            row = dict(zip(hdr, cols))
    tsv = {"temp": "temperature", "top-k": "top_k", "top-p": "top_p", "min-p": "min_p", "repeat-penalty": "repeat_penalty"}
    assert {k: float(row[c]) for k, c in tsv.items()} == LFM3_TEXT_DEFAULTS
