"""KV handoff phase 1: identical pair hands off; hard fields refuse and fall back; soft fields warn;
commit/digest/turn checked; mapper hook refuses by default; optional guards are off by default."""
import json, logging, os, stat, sys, threading, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "c2c"))
import graph_router as gr
import kv_handoff as kh


_SAFE = __import__("re").compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")


def safe_slot_path(slot_dir, filename):
    """Stub equivalent of llama-server's filename validation: basename only, safe charset, and the
    resolved path must stay inside slot_dir. Returns the path or None."""
    if not isinstance(filename, str) or not _SAFE.match(filename) or ".." in filename or os.path.basename(filename) != filename:
        return None
    root = os.path.realpath(slot_dir)
    path = os.path.realpath(os.path.join(root, filename))
    return path if path.startswith(root + os.sep) and os.path.dirname(path) == root else None


class Llama:
    """llama-server stand-in with --slot-save-path semantics: save/restore/erase under slot_dir."""
    def __init__(s, slot_dir, n_tokens=77):
        s.dir, s.n, s.calls, s.chats, me = slot_dir, n_tokens, [], [], s
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _j(self, obj, st=200):
                raw = json.dumps(obj).encode(); self.send_response(st)
                self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw)))
                self.end_headers(); self.wfile.write(raw)
            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                path, _, q = self.path.partition("?")
                if path == "/tokenize":
                    return self._j({"tokens": [0] * len(b["content"].split())})
                if path.startswith("/slots/"):
                    me.calls.append((q, b.get("filename")))
                    f = safe_slot_path(me.dir, b.get("filename"))
                    if f is None:
                        return self._j({"error": "Invalid filename"}, 400)
                    if q == "action=save":
                        open(f, "wb").write(b"KVDATA" * 100 + str(len(me.calls)).encode())
                        return self._j({"n_saved": me.n, "n_written": os.path.getsize(f)})
                    if q == "action=restore":
                        return self._j({"n_restored": me.n}) if os.path.exists(f) else self._j({"error": "nofile"}, 400)
                    if q == "action=erase":
                        return self._j({"n_erased": me.n})
                me.chats.append(b)
                self._j({"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}}]})
        s.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); s.srv.daemon_threads = True
        s.url = f"http://127.0.0.1:{s.srv.server_address[1]}"
        threading.Thread(target=s.srv.serve_forever, daemon=True).start()
    def close(s): s.srv.shutdown(); s.srv.server_close()


@pytest.fixture
def pair(tmp_path):
    sd, dd = str(tmp_path / "small"), str(tmp_path / "big")
    kh.ensure_private_dir(sd); kh.ensure_private_dir(dd)
    model = tmp_path / "m.gguf"; model.write_bytes(b"GGUF-weights-A")
    a, b = Llama(sd), Llama(dd)
    def ident(**kw):
        base = dict(model_path=str(model), model_version="v1", quant="Q4_0", cache_type_k="f16", cache_type_v="f16",
                    backend="cpu", repack="none")
        base.update(kw); return kh.identity(**base)
    yield a, b, sd, dd, ident, tmp_path
    a.close(); b.close()


def side(node, d, ident): return {"url": node.url, "slot_dir": d, "slot": 0, "identity": ident}


def test_stub_rejects_unsafe_filenames(pair):
    a, b, sd, dd, ident, _ = pair
    for bad in ("../evil.bin", "/etc/passwd", "a/b.bin", "..", "x\x00y"):
        assert safe_slot_path(sd, bad) is None
        req = urllib.request.Request(f"{a.url}/slots/0?action=save", json.dumps({"filename": bad}).encode(),
                                     {"Content-Type": "application/json"}, method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        assert e.value.code == 400
    assert safe_slot_path(sd, "kv-0123.bin").startswith(os.path.realpath(sd) + os.sep)


def test_identical_pair_hands_off(pair):
    a, b, sd, dd, ident, _ = pair
    r = kh.handoff(side(a, sd, ident()), side(b, dd, ident()), turn=3)
    assert r.ok and r.n_restored == 77 and not r.warnings
    name = next(n for n in os.listdir(dd) if n.endswith(".bin"))
    assert open(os.path.join(dd, name), "rb").read() == open(os.path.join(sd, name), "rb").read()   # copied as-is
    assert any(c[0] == "action=restore" for c in b.calls)
    hdr = json.load(open(kh.header_path(dd, name)))
    for k in ("model_sha256", "model_version", "quant", "cache_type_k", "cache_type_v", "backend", "repack", "turn", "file_sha256"):
        assert k in hdr
    assert stat.S_IMODE(os.stat(sd).st_mode) == 0o700 and stat.S_IMODE(os.stat(dd).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(kh.header_path(dd, name)).st_mode) == 0o600


@pytest.mark.parametrize("field,val", [("model_version", "v2"), ("quant", "Q8_0"), ("cache_type_k", "q8_0"),
                                        ("cache_type_v", "q8_0")])
def test_each_hard_field_refuses_and_falls_back(pair, field, val):
    a, b, sd, dd, ident, _ = pair
    r = kh.handoff(side(a, sd, ident()), side(b, dd, ident(**{field: val})), turn=1)
    assert not r.ok and r.fallback == "sliding_window" and field in r.reason
    assert not any(c[0] == "action=restore" for c in b.calls)


def test_model_hash_mismatch_refuses(pair):
    a, b, sd, dd, ident, tmp = pair
    other = tmp / "other.gguf"; other.write_bytes(b"GGUF-weights-B")
    r = kh.handoff(side(a, sd, ident()), side(b, dd, ident(model_path=str(other))), turn=1)
    assert not r.ok and "model_sha256" in r.reason and r.fallback == "sliding_window"


@pytest.mark.parametrize("field,val", [("backend", "vulkan"), ("repack", "q4_0_4_4")])
def test_backend_or_repack_mismatch_warns_and_proceeds(pair, caplog, field, val):
    a, b, sd, dd, ident, _ = pair
    with caplog.at_level(logging.WARNING, logger="familia.kv_handoff"):
        r = kh.handoff(side(a, sd, ident()), side(b, dd, ident(**{field: val})), turn=1)
    assert r.ok and any(field in w for w in r.warnings) and field in caplog.text


def _exported(pair, turn=5):
    a, b, sd, dd, ident, _ = pair
    name, hdr = kh.export_slot(a.url, sd, ident(), turn)
    kh.transfer(sd, dd, name)
    return name, hdr


def test_commit_file_digest_or_turn_mismatch_refuses(pair):
    a, b, sd, dd, ident, _ = pair
    name, hdr = _exported(pair)
    kh.write_commit(dd, name, hdr)
    assert kh.import_slot(b.url, dd, name, ident(), expected_turn=5).ok           # matching commit imports
    for bad in ({"turn": 6, "file_sha256": hdr["file_sha256"]}, {"turn": 5, "file_sha256": "0" * 64}):
        json.dump(bad, open(kh.commit_path(dd, name), "w"))
        r = kh.import_slot(b.url, dd, name, ident(), expected_turn=5)
        assert not r.ok and "commit" in r.reason and r.fallback == "sliding_window"
    os.unlink(kh.commit_path(dd, name))
    r = kh.import_slot(b.url, dd, name, ident(), opts=kh.Options(require_commit=True))   # rsync path: commit mandatory
    assert not r.ok and "commit" in r.reason


def test_partial_file_digest_mismatch_refuses(pair):
    a, b, sd, dd, ident, _ = pair
    name, hdr = _exported(pair)
    with open(os.path.join(dd, name), "ab") as f: f.write(b"x")            # a half-written / altered file
    r = kh.import_slot(b.url, dd, name, ident())
    assert not r.ok and "digest" in r.reason


def test_turn_counter_checked_by_default_stale_or_wrong_refuses(pair):
    a, b, sd, dd, ident, _ = pair
    name, hdr = _exported(pair, turn=5)
    assert not kh.import_slot(b.url, dd, name, ident(), expected_turn=6).ok
    assert not kh.import_slot(b.url, dd, name, ident(), last_turn=5).ok
    assert kh.import_slot(b.url, dd, name, ident(), expected_turn=5, last_turn=4).ok


def test_mapper_hook_default_refuses_and_a_hook_is_consulted(pair):
    a, b, sd, dd, ident, _ = pair
    assert kh.MAPPER is kh.default_mapper and kh.default_mapper({}, {}, "f") is None
    name, hdr = _exported(pair)
    seen = []
    kh.set_mapper(lambda h, l, f: seen.append((h["quant"], l["quant"])))   # a hook that declines
    try:
        r = kh.import_slot(b.url, dd, name, ident(quant="Q8_0"))
    finally:
        kh.set_mapper(None)
    assert seen == [("Q4_0", "Q8_0")] and not r.ok and "no mapper" in r.reason


def test_optional_guards_are_off_by_default(pair):
    o = kh.Options()
    assert o.check_turn and o.check_pair and not o.require_receiver and not o.wipe_after and not o.require_commit
    a, b, sd, dd, ident, _ = pair
    r = kh.handoff(side(a, sd, ident()), side(b, dd, ident()), turn=1)
    assert r.ok and not any(c[0] == "action=erase" for c in a.calls)          # no wipe, no receiver naming
    # when switched on: receiver naming is enforced and the source slot is wiped
    r = kh.handoff(side(a, sd, ident()), side(b, dd, ident()), turn=2,
                   opts=kh.Options(require_receiver=True, wipe_after=True), receiver_name="big")
    assert r.ok and any(c[0] == "action=erase" for c in a.calls)
    name, _ = kh.export_slot(a.url, sd, ident(), 9, receiver="other"); kh.transfer(sd, dd, name)
    assert not kh.import_slot(b.url, dd, name, ident(), opts=kh.Options(require_receiver=True), receiver_name="big").ok


def _router(pair, big_ident):
    a, b, sd, dd, ident, tmp = pair
    model = tmp / "m.gguf"
    kvs = {"model_path": str(model), "model_version": "v1", "quant": "Q4_0"}
    big_kv = dict(kvs, **big_ident)
    return a, b, gr.compile_config({"nodes": {
        "small": {"url": a.url, "context_tokens": 100, "handoff_to": "big", "kv": dict(kvs, slot_dir=sd)},
        "big": {"url": b.url, "context_tokens": 4000, "kv": dict(big_kv, slot_dir=dd)}}})


def _call(cfg, words=300):
    srv = gr.make_server(cfg, "127.0.0.1", 0); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions",
                                 json.dumps({"model": "small", "max_tokens": 16, "messages": [
                                     {"role": "user", "content": "w " * words}, {"role": "assistant", "content": "a"},
                                     {"role": "user", "content": "hi"}]}).encode(), {"Content-Type": "application/json"})
    r = urllib.request.urlopen(req, timeout=10)
    return dict(r.headers), srv


def test_router_overflow_hands_identical_pair_to_the_big_node(pair):
    a, b, cfg = _router(pair, {})
    h, srv = _call(cfg)
    assert h["X-Familia-Node"] == "big" and b.chats and not a.chats
    assert any(c[0] == "action=restore" for c in b.calls)
    srv.shutdown()


def test_router_refused_handoff_falls_back_to_the_same_node_window(pair):
    a, b, cfg = _router(pair, {"quant": "Q8_0"})
    h, srv = _call(cfg)
    assert h["X-Familia-Node"] == "small" and a.chats and not b.chats and "dropped" in h["X-Familia-Context-Warning"]
    assert not any(c[0] == "action=restore" for c in b.calls)
    srv.shutdown()
