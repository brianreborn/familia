"""pair mode: topology from graph data, writer/reviewer loop through the router (common path)."""
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import graph_router as gr
import pair_mode as pm

G = {"hosts": {"big": {"ram_mib": 16000, "reserve_ram_mib": 4000},
               "mid1": {"ram_mib": 8000, "reserve_ram_mib": 5000},
               "mid2": {"ram_mib": 8000, "reserve_ram_mib": 5000},
               "tiny": {"ram_mib": 4000, "reserve_ram_mib": 2500}},
     "models": {"m": {"weights_mib": 2000}},
     "meshes": {"lan": {"members": ["mid1", "mid2"]}}}


def cands(*hosts):
    return {f"n-{h}": {"host": h, "model": "m"} for h in hosts}


def test_topology_single_split_bestfit_and_replan():
    p = pm.plan(G, cands("big", "mid1", "mid2"), "m")
    assert (p["topology"], p["writer"], p["reviewer"], p["np"]) == ("single", "n-big", "n-big", 2)
    p = pm.plan(G, cands("big", "mid1", "mid2"), "m", down={"big"})       # host dropped out: re-plan
    assert p["topology"] == "split" and {p["writer_host"], p["reviewer_host"]} == {"mid1", "mid2"}
    p = pm.plan(G, cands("mid1", "tiny"), "m")
    assert p["topology"] == "best-fit" and p["writer"] == p["reviewer"] == "n-mid1"


def test_roles_are_a_list_but_one_writer_one_reviewer_for_now():
    r = pm.parse_roles("t", [{"name": "writer", "count": 1, "thinking": False, "sampling": {"temperature": 0.2}},
                             {"name": "reviewer", "count": 1, "thinking": True, "max_rounds": 2}])
    assert r["writer"]["sampling"] == {"temperature": 0.2} and r["reviewer"]["thinking"] is True
    with pytest.raises(ValueError):
        pm.parse_roles("t", [{"name": "writer", "count": 2}, {"name": "reviewer"}])


class PairNode:
    """One fake llama-server: thinking off -> a draft; thinking on -> a review (with reasoning)."""
    def __init__(s):
        s.seen, me = [], s
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                me.seen.append(b)
                if b["chat_template_kwargs"]["enable_thinking"]:
                    n = sum(1 for x in me.seen if x["chat_template_kwargs"]["enable_thinking"])
                    msg = {"role": "assistant", "reasoning_content": "off by one",
                           "content": "APPROVED" if n > 1 else "Bug: range(n) misses n."}
                else:
                    msg = {"role": "assistant", "content": f"draft {len(me.seen)}"}
                raw = json.dumps({"choices": [{"index": 0, "message": msg}]}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
        s.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); s.srv.daemon_threads = True
        s.url = f"http://127.0.0.1:{s.srv.server_address[1]}"
        threading.Thread(target=s.srv.serve_forever, daemon=True).start()


def test_router_pair_route_round_trip():
    node = PairNode()
    graph = {"hosts": {"h": {"ram_mib": 8000}}, "models": {"m": {"weights_mib": 1000}}}
    cfg = gr.compile_config({"version": 1, "pair": {"max_rounds": 3},
                             "nodes": {"c": {"url": node.url, "model": "m", "graph_host": "h"}},
                             "routes": {"code": {"pair": {"model": "m"}}}}, graph=graph)
    seen = []
    r = gr.Router(cfg); r.pair_transcript = seen.append
    st, h, raw, who = r.run("code", "/v1/chat/completions",
                            {"messages": [{"role": "user", "content": "sum 1..n"}]}, [])
    assert st == 200 and who == "c" and json.loads(raw)["choices"][0]["message"]["content"] == "draft 3"
    assert h["X-Familia-Pair-Topology"] == "single" and h["X-Familia-Pair-Approved"] == "yes"
    assert [e["speaker"] for e in seen] == ["writer", "reviewer", "writer", "reviewer"]
    revise = node.seen[2]["messages"]      # writer gets the reviewer's thinking + verdict verbatim
    assert revise[-1] == {"role": "user", "content": "<think>\noff by one\n</think>\n\nBug: range(n) misses n."}
    assert [b["chat_template_kwargs"]["enable_thinking"] for b in node.seen] == [False, True, False, True]


def test_truncated_reviewer_keeps_writer_answer():
    def call(role, b):
        if role == "writer":
            msg, fin = {"role": "assistant", "content": "draft"}, "stop"
        else:
            msg, fin = {"role": "assistant", "content": "", "reasoning_content": "half a thou"}, "length"
        return 200, {}, json.dumps({"choices": [{"message": msg, "finish_reason": fin}]}).encode()
    st, h, raw, info = pm.run({"messages": [{"role": "user", "content": "t"}]}, pm.parse_roles("t", None), call, 3)
    assert json.loads(raw)["choices"][0]["message"]["content"] == "draft" and not info["approved"]
    assert "no verdict" in info["note"] and [e["speaker"] for e in info["transcript"].entries] == ["user", "writer"]
