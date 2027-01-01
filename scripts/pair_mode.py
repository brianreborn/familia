#!/usr/bin/env python3
"""Pair-programming mode for the graph router (#980).

One model, two roles: a writer (thinking off) drafts, a reviewer (thinking on) checks,
the writer revises, at most max_rounds times; stops when the reviewer approves.
Thinking is set per request with chat_template_kwargs.enable_thinking, so both roles
can share one llama-server.

The topology comes only from graph data (never env vars):
  single    one host fits weights + 2 slots: one llama-server with -np 2 serves both roles
  split     else two linked hosts each fit weights + 1 slot: writer on one, reviewer on the other
  best-fit  else the whole pair runs on the host with the most free RAM (roles take turns, -np 1)
plan() is pure; the router calls it at startup and again when a host drops out.

Graph inputs: hosts.*.ram_mib / reserve_ram_mib (or a measured free_ram_mib), models.*
weights_mib (else size_mib, else model-db bytes, else the local file size), the active
nodes already on each host, and links (meshes.*.members, transports from/to, links).
"""
import json, os, sys

DEFAULT_ROUNDS = 3
DEFAULT_SLOT_MIB = 512
APPROVED = "APPROVED"
REVIEW_PROMPT = (
    "You are the reviewer in a pair-programming session. Check the writer's answer to the task "
    "for correctness, bugs and missed requirements. If it is correct and complete, reply with the "
    "single word " + APPROVED + " on the first line. Otherwise list the concrete problems and fixes; "
    "do not rewrite the whole answer.")
# Roles are a generic list so M:N:O (writers:reviewers:other) is a config change later.
# Shipped and tested now: exactly one writer and one reviewer, each count 1.
DEFAULT_ROLES = [
    {"name": "writer", "count": 1, "thinking": False, "sampling": {},
     "system": "You are the writer in a pair-programming session. Answer the task. When the reviewer "
               "lists problems, reply with the full corrected answer only."},
    {"name": "reviewer", "count": 1, "thinking": True, "sampling": {"max_tokens": 4096}, "system": REVIEW_PROMPT},
]
ROLE_KEYS = {"name", "count", "thinking", "sampling", "system", "max_rounds"}


def parse_roles(where, roles):
    """Validate a roles list (None -> defaults). Returns {name: role}."""
    roles = DEFAULT_ROLES if roles is None else roles
    if not isinstance(roles, list) or not roles:
        raise ValueError(f"{where}: roles must be a non-empty list")
    out = {}
    for r in roles:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str):
            raise ValueError(f"{where}: each role needs a name")
        bad = set(r) - ROLE_KEYS
        if bad:
            raise ValueError(f"{where}: role {r['name']}: unknown keys {sorted(bad)}")
        if r["name"] in out:
            raise ValueError(f"{where}: role {r['name']} listed twice")
        d = next((x for x in DEFAULT_ROLES if x["name"] == r["name"]), {})
        out[r["name"]] = {**d, **r}
    if set(out) != {"writer", "reviewer"} or any(int(r.get("count", 1)) != 1 for r in out.values()):
        raise ValueError(f"{where}: only one writer and one reviewer (count 1 each) are supported so far")
    return out


def model_mib(graph, model):
    m = (graph.get("models") or {}).get(model) or {}
    for k in ("weights_mib", "size_mib"):
        if m.get(k):
            return float(m[k])
    try:
        import model_db
        b = (model_db.load(m.get("db")) or {}).get("bytes") if m.get("db") else None
        if b:
            return b / 1048576.0
    except Exception:
        pass
    p = os.path.expanduser(str(m.get("gguf") or ""))
    return os.path.getsize(p) / 1048576.0 if p and os.path.isfile(p) else None


def free_mib(graph, host, exclude=()):
    h = (graph.get("hosts") or {}).get(host) or {}
    if h.get("free_ram_mib") is not None:
        return float(h["free_ram_mib"])
    ram = h.get("ram_mib") or (h.get("reported") or {}).get("ram_mib")
    if not ram:
        return None
    used = 0.0
    for name, n in (graph.get("nodes") or {}).items():
        if n.get("host") != host or n.get("status") != "active" or name in exclude:
            continue
        used += (model_mib(graph, n.get("model")) or 0) + float(n.get("cache_ram_mib") or 0)
    return float(ram) - float(h.get("reserve_ram_mib") or 0) - used


def linked(graph, a, b):
    if a == b:
        return True
    for m in (graph.get("meshes") or {}).values():
        if a in (m.get("members") or []) and b in (m.get("members") or []):
            return True
    for t in list((graph.get("transports") or {}).values()) + list(graph.get("links") or []):
        if isinstance(t, dict) and {t.get("from"), t.get("to")} == {a, b}:
            return True
    return False


def plan(graph, candidates, model=None, slot_mib=DEFAULT_SLOT_MIB, down=()):
    """candidates: {node_name: {"host": h, "model": m}}. Returns a plan dict or raises ValueError."""
    live = {n: c for n, c in candidates.items() if c.get("host") not in set(down)}
    if not live:
        raise ValueError("pair: no candidate node on a live host")
    models = [model] if model else sorted({c.get("model") for c in live.values() if c.get("model")},
                                          key=lambda m: -(model_mib(graph, m) or 0))
    exclude = set(candidates)
    best = None
    for kind in ("single", "split", "best-fit"):
        for m in models or [None]:
            nodes = {n: c for n, c in live.items() if m is None or c.get("model") == m}
            if not nodes:
                continue
            w = model_mib(graph, m) if m else None
            hosts = {}
            for n, c in sorted(nodes.items()):
                hosts.setdefault(c["host"], n)
            free = {h: free_mib(graph, h, exclude) for h in hosts}
            fits = lambda h, slots: free[h] is not None and w is not None and free[h] >= w + slots * slot_mib
            order = sorted(hosts, key=lambda h: -(free[h] if free[h] is not None else -1e9))
            if kind == "single":
                ok = [h for h in order if fits(h, 2)]
                if ok:
                    return _p(kind, m, hosts[ok[0]], hosts[ok[0]], ok[0], ok[0], 2, free)
            elif kind == "split":
                ok = [h for h in order if fits(h, 1)]
                for i, a in enumerate(ok):
                    b = next((x for x in ok[i + 1:] if linked(graph, a, x)), None)
                    if b:
                        return _p(kind, m, hosts[a], hosts[b], a, b, 1, free)
            elif best is None:
                best = _p(kind, m, hosts[order[0]], hosts[order[0]], order[0], order[0], 1, free)
    if best is None:
        raise ValueError("pair: no candidate node serves the requested model")
    return best


def _p(kind, model, wn, rn, wh, rh, np_, free):
    return {"topology": kind, "model": model, "writer": wn, "reviewer": rn,
            "writer_host": wh, "reviewer_host": rh, "np": np_,
            "free_mib": {h: (round(v) if v is not None else None) for h, v in free.items()}}


def approved(text):
    first = (text or "").strip().splitlines()[:1]
    return bool(first) and first[0].strip().strip("*.!: ").upper() == APPROVED


class Transcript:
    """One shared transcript that every role reads. Entries keep each reply's message
    verbatim (content and reasoning_content). hook(entry) is the IRC (#958) transcript hook."""

    def __init__(self, messages, hook=None):
        self.entries = [{"speaker": "user", "message": dict(m)} for m in messages]
        self.hook = hook

    def add(self, speaker, message):
        e = {"speaker": speaker, "message": dict(message)}
        self.entries.append(e)
        if self.hook:
            self.hook(e)
        return e

    def view(self, role):
        """Messages as `role` sees them: its own turns as assistant, user turns as they came,
        the other role's turns as a user message in the model's own native form (thinking
        block then content), the same text the shared model emitted, nothing added."""
        out = [{"role": "system", "content": role["system"]}] if role.get("system") else []
        for e in self.entries:
            m = e["message"]
            if e["speaker"] == "user" or e["speaker"] == role["name"]:
                if e["speaker"] == "user" and m.get("role") == "system" and role.get("system"):
                    continue
                out.append(m)
            else:
                rc = m.get("reasoning_content")
                text = (f"<think>\n{rc}\n</think>\n\n" if rc else "") + (m.get("content") or "")
                out.append({"role": "user", "content": text})
        return out


def role_body(body, role, messages):
    kw = dict(body.get("chat_template_kwargs") or {}, enable_thinking=bool(role.get("thinking")))
    return dict(body, **(role.get("sampling") or {}), messages=messages, chat_template_kwargs=kw, stream=False)


def reply_message(raw):
    """(message, truncated). truncated: the reply hit max_tokens (finish_reason length)."""
    ch = (json.loads(raw).get("choices") or [{}])[0]
    m = ch.get("message") or {}
    msg = {k: m[k] for k in ("role", "content", "reasoning_content") if m.get(k) is not None} or {"role": "assistant", "content": ""}
    return msg, ch.get("finish_reason") == "length"


def run(body, roles, call, max_rounds, hook=None):
    """One pair session. roles: parse_roles() result. call(role_name, body) -> (status, headers, raw).
    Writer drafts, reviewer reviews, writer revises; at most max_rounds reviews (each role's own
    max_rounds caps it further). Returns (status, headers, raw, info) with the writer's last reply."""
    w, r = roles["writer"], roles["reviewer"]
    limit = min([int(max_rounds)] + [int(x["max_rounds"]) for x in (w, r) if x.get("max_rounds")])
    t = Transcript(body.get("messages") or [], hook)
    st, h, raw = call("writer", role_body(body, w, t.view(w)))
    rounds, ok, note = 0, False, ""
    best = (st, h, raw)
    while st == 200 and rounds < limit:
        wm, wcut = reply_message(raw)
        if rounds and (wcut or not (wm.get("content") or "").strip()):
            note = "writer revision truncated or empty; kept the previous answer"
            break
        best = (st, h, raw)
        t.add("writer", wm)
        rounds += 1
        rst, _, rraw = call("reviewer", role_body(body, r, t.view(r)))
        if rst != 200:
            break
        rm, rcut = reply_message(rraw)
        if rcut:   # reasoning ran out: pass the verdict only, never the truncated reasoning
            rm = {k: v for k, v in rm.items() if k != "reasoning_content"}
        if not (rm.get("content") or "").strip():
            note = "reviewer gave no verdict (reasoning truncated); kept the writer's answer"
            break
        t.add("reviewer", rm)
        if approved(rm.get("content")):
            ok = True
            break
        if rounds >= limit:
            break
        st, h, raw = call("writer", role_body(body, w, t.view(w)))
    if st != 200 or note:
        st, h, raw = best
    return st, h, raw, {"rounds": rounds, "approved": ok, "transcript": t, "note": note}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="print the pair topology the router would choose")
    ap.add_argument("graph"); ap.add_argument("--model"); ap.add_argument("--down", action="append", default=[])
    ap.add_argument("--slot-mib", type=float, default=DEFAULT_SLOT_MIB)
    a = ap.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import familia_yaml
    g = familia_yaml.load(a.graph)
    cands = {n: {"host": v.get("host"), "model": v.get("model")} for n, v in (g.get("nodes") or {}).items()
             if v.get("mode") == "pair" or (a.model and v.get("model") == a.model and v.get("status") == "active")}
    print(json.dumps(plan(g, cands, a.model, a.slot_mib, a.down), indent=2))


if __name__ == "__main__":
    main()
