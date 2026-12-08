#!/usr/bin/env python3
"""Localhost OpenAI-compatible proxy that implements escalation for hermes (docs/escalation.md).

hermes -> proxy (127.0.0.1) -> current upstream node. The proxy records session
signals from the traffic (assistant outputs, failed tool results, user phrases,
elapsed time), calls escalation.decide() after each reply, and:
  suggest -> prints the prompt to stderr, appends it to the reply hermes sees,
             writes .cache/familia/escalation-pending.json; accept with
             `scripts/escalate.py accept` (or FAMILIA_ESCALATE=auto).
  auto    -> swaps immediately.
On swap the next request goes to the target node with a compact handoff instead
of the full history; after one clean reply it swaps back (swap_back=True).

Thread safety (#101): ThreadingHTTPServer runs one handler per request. Each
Escalator holds an RLock covering its request path so concurrent requests on the
same session cannot corrupt current/pending/handoff_next/signals. Distinct
clients are isolated when they send X-Familia-Session (preferred) or a Bearer
token; requests with neither share the "default" session (serialized by that
session's lock). True multi-session isolation needs one of those headers —
hermes does not send a session id today.
"""
import json, os, re, select, socket, sys, threading, time, urllib.error, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import escalation as E
import familia_auth  # noqa: E402

# R1 (#244): global admission cap on upstream calls across all sessions.
UPSTREAM_CAP = int(os.environ.get("FAMILIA_UPSTREAM_CAP", "6"))
UPSTREAM_WARN = 4
UPSTREAM_WAIT_S = float(os.environ.get("FAMILIA_UPSTREAM_WAIT_S", "30"))
_UPSTREAM_SEM = threading.BoundedSemaphore(UPSTREAM_CAP)
_inflight = [0]
_inflight_lock = threading.Lock()


# R4 (#247): finite, configurable upstream timeout (was 3600 s).
UPSTREAM_TIMEOUT_S = float(os.environ.get("FAMILIA_PROXY_TIMEOUT_S", "600"))
# R4 follow-up (#247 review): UPSTREAM_TIMEOUT_S is per socket op, so a slow-trickling
# stream could hold the session lock forever. PROXY_DEADLINE_S caps one request's total time
# (dial + relay); SESSION_WAIT_S caps how long a same-session caller queues for the lock.
PROXY_DEADLINE_S = float(os.environ.get("FAMILIA_PROXY_DEADLINE_S", "1800"))
SESSION_WAIT_S = float(os.environ.get("FAMILIA_SESSION_WAIT_S", str(PROXY_DEADLINE_S)))


class DeadlineExceeded(TimeoutError):
    """The request ran past PROXY_DEADLINE_S (R4 #247)."""


class ClientGone(Exception):
    """The caller hung up while we waited on upstream (R4 #247)."""


_SEQ = __import__("itertools").count()   # global arrival order (accept order for HTTP)
_SEQ_LOCK = threading.Lock()


_PENDING = {}       # seq -> accept time: accepted, not yet queued on a session lock
PENDING_GRACE_S = 0.5


def next_seq(pending=False):
    with _SEQ_LOCK:
        n = next(_SEQ)
        if pending: _PENDING[n] = time.monotonic()
        return n


def _settle(seq):
    with _SEQ_LOCK:
        _PENDING.pop(seq, None)


def _earlier_pending(seq):
    """An earlier-accepted request is still parsing headers (bounded by PENDING_GRACE_S)."""
    now = time.monotonic()
    with _SEQ_LOCK:
        return any(k < seq and now - t < PENDING_GRACE_S for k, t in _PENDING.items())


class FairLock:
    """Re-entrant FIFO lock: the waiter with the lowest arrival sequence goes next (R5 #248).

    Drop-in for the per-session ``threading.RLock``. HTTP requests pass the sequence the
    server stamped at accept time, so handler-thread scheduling jitter cannot reorder them.
    """
    def __init__(self):
        self._cv = threading.Condition(threading.Lock())
        self._waiting = set(); self._owner = None; self._depth = 0

    def acquire(self, blocking=True, timeout=-1, seq=None):
        me = threading.get_ident()
        with self._cv:
            if self._owner == me:
                self._depth += 1; return True
            seq = next_seq() if seq is None else seq
            if not blocking and (self._owner is not None or self._waiting):
                return False
            self._waiting.add(seq); _settle(seq)
            deadline = None if timeout is None or timeout < 0 else time.monotonic() + timeout
            try:
                while True:
                    blocked = self._owner is not None or seq != min(self._waiting)
                    early = not blocked and _earlier_pending(seq)
                    if not blocked and not early:
                        break
                    left = None if deadline is None else deadline - time.monotonic()
                    if left is not None and left <= 0:
                        return False
                    w = 0.002 if early else left
                    self._cv.wait(w if left is None else min(w if w is not None else left, left))
                self._owner, self._depth = me, 1
                return True
            finally:
                self._waiting.discard(seq)
                self._cv.notify_all()

    def release(self):
        with self._cv:
            if self._owner != threading.get_ident():
                raise RuntimeError("release of un-acquired FairLock")
            self._depth -= 1
            if self._depth == 0:
                self._owner = None; self._cv.notify_all()

    __enter__ = acquire
    def __exit__(self, *a): self.release()


def _nothing_sent(e):
    """R3 (#246): True only when the request never reached upstream (safe to retry)."""
    r = getattr(e, "reason", e)
    return isinstance(r, (ConnectionRefusedError,)) or isinstance(e, ConnectionRefusedError)


def tool_target(g, name):
    """Validated graph `tool_route` target for `name` (validate_graph.tool_route), else None.

    Agrees with Hermes route_tools and tool_policy (#340):
    - a directly tool-capable source stays direct (no forward), even if it also has tool_route;
    - an explicit server_tools opt-out (or any empty tool_policy) on the source blocks forward.
    Fails safe to None (no forward) on any graph shape the validator cannot evaluate; the
    validator error is logged, not swallowed."""
    if not (((g.get("nodes") or {}).get(name) or {}).get("tool_route")):
        return None
    try:
        import validate_graph as VG
        n = (g.get("nodes") or {}).get(name) or {}
        # Empty source tool_policy blocks forward, even when server_tools is absent
        # (opt-out, fail-closed, or off-loopback with no grant / no valid tool_route).
        if VG.tool_policy(g, name) == []:
            return None
        # BUG-TR-2: a source that Hermes would treat as direct (loopback default grant, or
        # an explicit server_tools grant) stays direct even if it also has tool_route.
        # Off-loopback without server_tools is not direct (#345); an explicit tool_route
        # (non-empty routed policy) may still forward.
        if VG.tool_capable(g, name) and ("server_tools" in n or VG._loopback(n.get("bind"))):
            return None
        return VG.tool_route(g, name)
    except Exception as e:
        print(f"[familia] tool_route for {name}: validate_graph error ({type(e).__name__}: {e}); not forwarding",
              file=sys.stderr, flush=True)
        return None

def tool_bearing(body):
    """True if the request asks for tools: `tools`, legacy `functions`, or a `tool_choice` /
    legacy `function_call` other than "none" (those are only meaningful with tools)."""
    if body.get("tools") or body.get("functions"):
        return True
    return any(body.get(k) not in (None, "", "none") for k in ("tool_choice", "function_call"))

STATE = os.path.join(E.ROOT, ".cache", "familia")
PENDING = os.path.join(STATE, "escalation-pending.json")
ACCEPT = os.path.join(STATE, "escalation-accept.json")
CTX_MSG_RE = re.compile(r"(exceed[a-z]* (the )?(available )?context|context (size|length|window)[^.]{0,40}(exceed|too (long|large))|"
                        r"maximum context length|prompt is too long|too many tokens|input (is )?too long)", re.I)
FAIL_RE = re.compile(r"(error|traceback|failed|exception|exit code [1-9]|FAILED)", re.I)
DEFAULT_SESSION = "default"
SESSION_HEADER = "X-Familia-Session"
# Hop count set only by this proxy when it forwards a tool request. An incoming
# value is untrusted: it can only *refuse* a further forward (no loop / no policy
# bypass). It must never widen tool access. MAX_TOOL_HOPS=1 is one graph hop.
TOOL_HOP_HEADER = "X-Familia-Tool-Hop"
MAX_TOOL_HOPS = 1
# Inbound X-Familia-* are untrusted (policy comes only from the graph). They are
# stripped on the way upstream; the proxy then sets only the headers it owns.


def tool_hops_from(headers):
    """Incoming hop count. Malformed or negative values fail closed to MAX_TOOL_HOPS."""
    if headers is None:
        return 0
    raw = headers.get(TOOL_HOP_HEADER)
    if raw is None or str(raw).strip() == "":
        return 0
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        return MAX_TOOL_HOPS
    return n if n >= 0 else MAX_TOOL_HOPS


def outbound_headers(incoming, *, request_id, hop=None):
    """Headers for one upstream hop. Cleartext HTTP; no inbound X-Familia-* survive.

    Strips every X-Familia-* (a named denylist would miss the next policy header),
    then sets X-Familia-Request-Id (the caller's id when present, else a new one;
    R3 dedupe) and, only on a real tool forward, X-Familia-Tool-Hop.
    """
    hdrs = familia_auth.auth_headers({"Content-Type": "application/json"}, incoming=incoming, required=True)
    for k in [k for k in hdrs if k.lower().startswith("x-familia-")]:
        del hdrs[k]
    if request_id:
        hdrs["X-Familia-Request-Id"] = request_id
    if hop is not None:
        hdrs[TOOL_HOP_HEADER] = str(hop)
    return hdrs


def node_url(g, name, local_host):
    """Base URL for a node. Always cleartext HTTP: this hop is not TLS.

    Same-host dials the loopback interface. A remote node uses validate_graph._loopback
    (not an IPv4-prefix test): a loopback bind returns None and needs a tunnel; any
    other bind is dialed at the host address, still over HTTP.
    """
    n = g["nodes"][name]
    if n["host"] == local_host: return f"http://127.0.0.1:{n['port']}/v1"
    addr = (g["hosts"].get(n["host"]) or {}).get("addr")
    import validate_graph as VG
    if VG._loopback(n.get("bind", "127.0.0.1")) or not addr: return None
    return f"http://{addr}:{n['port']}/v1"

def alias_for(g, name):
    return next((a for a, x in (g.get("aliases") or {}).items() if __import__("graph_types").alias_primary(x) == name), name)

def session_id_from(headers):
    """Stable session key for per-client Escalator isolation (#101)."""
    s = (headers.get(SESSION_HEADER) or "").strip()
    if s:
        return s
    auth = (headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if tok:
            return "bearer:" + tok
    return DEFAULT_SESSION

def _pending_path(session_id):
    if not session_id or session_id == DEFAULT_SESSION:
        return PENDING
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", session_id)[:80]
    if safe != session_id:   # lossy (non-ASCII, long): keep distinct ids distinct (routing-l10n)
        import hashlib
        safe = safe[:60] + "-" + hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    return os.path.join(STATE, f"escalation-pending-{safe}.json")

class Signals:
    def __init__(self): self.reset()
    def reset(self):
        # failures = tool-result failures (recomputed each request).
        # transport_failures = upstream/HTTP errors (persist across observe_request).
        self.outputs, self.failures, self.transport_failures = [], 0, 0
        self.user_messages, self.t0 = [], time.time()
    def observe_request(self, body):
        msgs = body.get("messages") or []
        users = [m for m in msgs if m.get("role") == "user"]
        if users: self.user_messages = [_text(users[-1])]
        # count failed tool results since the last user turn (does not clear transport_failures)
        last_u = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=-1)
        self.failures = sum(1 for m in msgs[last_u + 1:] if m.get("role") == "tool" and FAIL_RE.search(_text(m)))
    def observe_reply(self, text):
        if text: self.outputs.append(text); self.outputs = self.outputs[-10:]
    def dict(self):
        return {"outputs": self.outputs,
                "failures": self.failures + self.transport_failures,
                "user_messages": self.user_messages,
                "elapsed_s": round(time.time() - self.t0)}

def _text(m):
    c = m.get("content")
    if isinstance(c, list): return " ".join(p.get("text", "") for p in c if isinstance(p, dict))
    return c or ""

class Escalator:
    """State machine: light node <-> target. Pure logic; HTTP lives in Proxy.

    ``lock`` (RLock) must be held for the whole request path that mutates this
    instance (rewrite / observe / after_reply / swap). Concurrent clients on the
    same session serialize; different sessions use different Escalators (#101).
    """
    def __init__(self, g, light, recs, local_host, ensure=None, consent=None, swap_back=True, reachable=None,
                 session_id=DEFAULT_SESSION):
        self.g, self.light, self.recs, self.local_host = g, light, recs, local_host
        self.ensure = ensure or (lambda name: True)
        self.consent, self.swap_back, self.reachable = consent, swap_back, reachable
        self.current, self.pending, self.handoff_next, self.sig = light, None, False, Signals()
        self.auto_env = os.environ.get("FAMILIA_ESCALATE") == "auto"
        self.session_id = session_id or DEFAULT_SESSION
        self.lock = FairLock()
        self.tool_note = None  # last rewrite's tool-forward log line (no bodies/keys)
        self.tool_fwd = None   # tool_route target the last rewrite forwarded to, if any

    def upstream(self):
        return node_url(self.g, self.current, self.local_host), alias_for(self.g, self.current)

    def after_reply(self, ok):
        """Returns a user-visible note or None."""
        if self.current != self.light:
            if not ok:
                # Heavy (or non-light) upstream failed: fall back so we do not stick forever (#98).
                failed = self.current
                self.current, self.handoff_next = self.light, False
                self.sig.reset()
                return f"[familia] {failed} failed; back on {self.light}"
            if ok and self.swap_back:
                self.current = self.light; self.sig.reset(); return f"[familia] escalation done; back on {self.light}"
            return None
        d = E.decide(self.g, self.light, self.sig.dict(), self.recs,
                     E.load_consent() if self.consent is None else self.consent, self.reachable)
        if d["decision"] == "none": return None
        if d["decision"] == "auto" or (self.auto_env and not d["needs_consent"]) or self._accepted(d):
            return self.swap(d)
        self.pending = d
        path = _pending_path(self.session_id)
        os.makedirs(STATE, exist_ok=True); json.dump(d, open(path, "w"), indent=2)
        return f"[familia] {d['prompt']} Accept: python3 scripts/escalate.py accept"

    def _accepted(self, d):
        try: a = json.load(open(ACCEPT))
        except Exception: return False
        # Optional session key on accept file; absent means default session only.
        if a.get("session", DEFAULT_SESSION) != self.session_id: return False
        if a.get("target") != d["target"]: return False
        os.remove(ACCEPT)
        if d["crosses_host"]: E.record_consent(self.light, d["target"])  # first yes = consent
        return True

    def check_accept(self):
        if self.pending and self._accepted(self.pending): return self.swap(self.pending)

    def swap(self, d):
        t = d["target"]
        if node_url(self.g, t, self.local_host) is None:
            return f"[familia] cannot reach {t} on {d['host']} (loopback-bound; needs ssh tunnel). Staying on {self.light}."
        if self.g["nodes"][t]["host"] == self.local_host and not self.ensure(t):
            return f"[familia] could not start {t}; staying on {self.light}"
        self.current, self.pending, self.handoff_next = t, None, True
        try: os.remove(_pending_path(self.session_id))
        except OSError: pass
        return f"[familia] escalated to {t} on {d['host']} ({d.get('eta_s') or '?'}s est.)"

    def rewrite(self, body, hops=0):
        self.sig.observe_request(body)
        url, alias = self.upstream()
        # Tool forward (#243 runtime half): a tool-bearing request on a node with a validated
        # tool_route goes whole (chat + tools loop) to the target, which runs under its own
        # tool_policy/--tools. Unreachable target -> fail closed: rewrite returns url None and
        # the handler answers 502, so the tools never run on the current node.
        # hops: incoming X-Familia-Tool-Hop; a re-entered forward (hops >= MAX_TOOL_HOPS)
        # must not loop or fall through to the source with tools.
        self.tool_note = None; self.tool_fwd = None
        if tool_bearing(body) and hops >= MAX_TOOL_HOPS:
            self.tool_note = "[familia] tool forward re-entry refused (hop limit)"
            return None, body
        tt = tool_target(self.g, self.current) if tool_bearing(body) else None
        if tt:
            turl = node_url(self.g, tt, self.local_host)
            if turl:
                url, alias = turl, alias_for(self.g, tt)
                self.tool_note = f"[familia] tool forward: {self.current} -> {tt}"; self.tool_fwd = tt
            else:
                self.tool_note = f"[familia] tool_route {tt} unreachable; refusing tool request (502)"
                return None, body
        body = dict(body, model=alias)
        if self.handoff_next:
            msgs = body.get("messages") or []
            sysm = [m for m in msgs if m.get("role") == "system"][:1]
            turns = [{"role": m["role"], "content": _text(m)} for m in msgs if m.get("role") in ("user", "assistant")]
            problem = turns[-1]["content"] if turns else ""
            h = E.handoff(turns, problem)
            body["messages"] = sysm + [{"role": "user", "content": json.dumps(h)}]
            # #106: keep tools / tool_choice so the heavy model can finish tool-using
            # turns (hermes agent sessions). Swap-back still follows the first
            # successful heavy reply (after_reply).
            self.handoff_next = False
        return url, body

class EscalatorPool:
    """Per-session Escalator map. Factory builds a fresh Escalator for a new session id."""
    def __init__(self, factory, seed=None):
        self._factory = factory
        self._lock = threading.Lock()
        self._by = {}
        if seed is not None:
            sid, esc = seed
            esc.session_id = sid
            if not hasattr(esc, "lock") or esc.lock is None:
                esc.lock = FairLock()
            self._by[sid] = esc

    def get(self, session_id):
        sid = session_id or DEFAULT_SESSION
        with self._lock:
            e = self._by.get(sid)
            if e is None:
                e = self._factory()
                e.session_id = sid
                self._by[sid] = e
            return e

def make_handler(pool, log=sys.stderr):
    """``pool`` is an EscalatorPool (or any object with get(session_id) -> Escalator)."""
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _esc(self):
            return pool.get(session_id_from(self.headers))

        def handle(self):
            try:
                super().handle()
            finally:
                seq = getattr(self.server, "seq_of", {}).pop(self.request, None)
                if seq is not None: _settle(seq)

        def _client_gone(self):
            try:
                r, _, _ = select.select([self.connection], [], [], 0)
                return bool(r) and self.connection.recv(1, socket.MSG_PEEK) == b""
            except (OSError, ValueError):
                return True

        def _urlopen(self, rq, timeout):
            """urlopen in a worker thread; raise ClientGone if the caller disconnects (R4)."""
            box = {}
            def run():
                try: box["r"] = urllib.request.urlopen(rq, timeout=timeout)
                except BaseException as e: box["e"] = e
            t = threading.Thread(target=run, daemon=True); t.start()
            while t.is_alive():
                t.join(0.05)
                if t.is_alive() and self._client_gone():
                    raise ClientGone()
                if t.is_alive() and self._past_deadline():
                    raise DeadlineExceeded(f"no upstream reply within FAMILIA_PROXY_DEADLINE_S={PROXY_DEADLINE_S:g}s")
            if "e" in box: raise box["e"]
            return box["r"]

        def _past_deadline(self):
            d = getattr(self, "_deadline", None)
            return d is not None and time.monotonic() >= d

        def _copy_headers(self, r):
            for k, v in r.headers.items():
                if k.lower() not in ("content-length", "transfer-encoding", "connection"):
                    self.send_header(k, v)

        def _record_transport_fail(self, esc, body):
            if body is not None:
                esc.sig.transport_failures += 1

        @staticmethod
        def _read_err(he):
            try: return he.read() or b""
            except Exception: return b""

        @staticmethod
        def _is_ctx_overflow(code, raw):
            """True for an upstream "request does not fit the context window" reply: llama.cpp
            exceed_context_size_error, OpenAI-style context_length_exceeded, or the same wording in the
            message of a 400/413/422. Every other 4xx is a caller error and is relayed unchanged."""
            if code not in (400, 413, 422): return False
            try: err = json.loads(raw or b"{}")
            except Exception: return False
            e = err.get("error") if isinstance(err, dict) else None
            if isinstance(e, str): e = {"message": e}
            if not isinstance(e, dict): return False
            tag = f"{e.get('type') or ''} {e.get('code') or ''}".lower()
            if "exceed_context_size" in tag or "context_length_exceeded" in tag: return True
            return bool(CTX_MSG_RE.search(str(e.get("message") or "")))

        def _relay_client_error(self, he, body, raw=None):
            """Upstream answered 4xx (e.g. a bad request, 401, 404, 429): relay its status and its own
            error text, framed as SSE when the caller asked for stream:true. Not a transport failure,
            so no escalation state moves and no 502 replaces it."""
            if raw is None: raw = self._read_err(he)
            try: err = json.loads(raw or b"{}")
            except Exception: err = {}
            if not isinstance(err, dict) or "error" not in err:
                err = {"error": {"message": f"upstream answered HTTP {he.code}", "code": he.code}}
            if body is not None and body.get("stream"):
                out = b"data: " + json.dumps(err).encode() + b"\n\ndata: [DONE]\n\n"; ctype = "text/event-stream"
            else:
                out = json.dumps(err).encode(); ctype = "application/json"
            self.send_response(he.code); self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

        def _502(self, msg):
            self.send_response(502); self.end_headers(); self.wfile.write(str(msg).encode())

        def _write_chat(self, esc, r, body, note, method, raw):
            """Relay a successful chat/completions upstream response; run after_reply(ok=True)."""
            stream = body is not None and body.get("stream")
            if body is None:
                self.send_response(r.status); self._copy_headers(r); self.end_headers()
                self.wfile.write(r.read()); return
            text = []
            if stream:
                self.send_response(r.status); self._copy_headers(r); self.end_headers()
                try:
                    for line in r:
                        if line.strip() == b"data: [DONE]": break
                        if self._past_deadline():
                            # R4 (#247): stop relaying, close upstream, tell the caller; the
                            # session lock is released by _fwd's finally right after this.
                            err = {"error": {"message": "[familia] stream cut at FAMILIA_PROXY_DEADLINE_S="
                                                        f"{PROXY_DEADLINE_S:g}s", "code": 504}}
                            self.wfile.write(b"data: " + json.dumps(err).encode() + b"\n\ndata: [DONE]\n\n")
                            self._record_transport_fail(esc, body)
                            note = esc.after_reply(ok=False)
                            if note: print(note, file=log, flush=True)
                            return
                        self.wfile.write(line); self.wfile.flush()
                        if line.startswith(b"data: "):
                            try: text.append(json.loads(line[6:])["choices"][0]["delta"].get("content") or "")
                            except Exception: pass
                except (BrokenPipeError, ConnectionResetError):
                    # Caller hung up mid-stream: stop, close upstream (finally) so llama stops
                    # decoding; no after_reply, so the dropped turn does not move escalation state.
                    return
                finally:
                    try: r.close()
                    except Exception: pass
                esc.sig.observe_reply("".join(text))
                esc.sig.transport_failures = 0
                done = esc.after_reply(ok=True)
                if done: print(done, file=log, flush=True); note = note or done
                if note:
                    ch = {"choices": [{"index": 0, "delta": {"content": "\n\n" + note}, "finish_reason": None}]}
                    self.wfile.write(b"data: " + json.dumps(ch).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")
                return
            # Non-stream: parse BEFORE sending headers (#99).
            try:
                j = json.load(r); m = j["choices"][0]["message"]; text.append(m.get("content") or "")
            except Exception as e:
                # #251 F1: forwarded tool request with malformed JSON must fail closed.
                # Never after_reply/_retry_once (those resend self._orig with tools to another node).
                if getattr(esc, "tool_fwd", None):
                    self._502(f"[familia] tool_route {esc.tool_fwd} returned invalid JSON: {e}")
                    return
                self._record_transport_fail(esc, body)
                fb = esc.after_reply(ok=False)
                if fb and self._retry_once(esc, body, method, raw, fb):
                    return
                self._502(f"upstream returned invalid JSON: {e}")
                return
            esc.sig.observe_reply("".join(text))
            esc.sig.transport_failures = 0
            done = esc.after_reply(ok=True)
            if done: print(done, file=log, flush=True); note = note or done
            self.send_response(r.status); self._copy_headers(r); self.end_headers()
            if note: m["content"] = (m.get("content") or "") + "\n\n" + note
            self.wfile.write(json.dumps(j).encode())

        def _retry_once(self, esc, body, method, raw, note):
            # #251 F1: never redial a forwarded tool request on another node (tools included).
            if getattr(esc, "tool_fwd", None):
                self._502(f"[familia] tool_route {esc.tool_fwd} failed; not retried")
                return True
            if self._past_deadline():   # R4 (#247): no redial once the request deadline passed
                self._502(f"{note}\n[familia] FAMILIA_PROXY_DEADLINE_S passed; not retried")
                return True
            url, _alias = esc.upstream()
            # R2 (#245): health-check the fallback node before redialing; a node that
            # was respawned (or is still down) must not be dialed blind.
            cur = esc.current
            if esc.g["nodes"].get(cur, {}).get("host") == esc.local_host and not esc.ensure(cur):
                self._502(f"{note}\n[familia] {cur} failed health check; not retried")
                return True
            orig = getattr(self, "_orig", None)
            if orig is not None:
                # R2 (#245): resend the caller's original body with the fallback node's
                # alias, not the body rewritten (alias, handoff) for the failed node.
                body = dict(orig, model=_alias); raw = json.dumps(body).encode()
            target = url.rsplit("/v1", 1)[0] + self.path
            rid = self.headers.get("X-Familia-Request-Id") or uuid.uuid4().hex
            req = urllib.request.Request(target, data=raw, method=method,
                                          headers=outbound_headers(self.headers, request_id=rid))
            try:
                r = self._urlopen(req, timeout=UPSTREAM_TIMEOUT_S)
            except ClientGone:
                return True
            except urllib.error.HTTPError as he2:
                if 400 <= he2.code < 500:
                    self._relay_client_error(he2, body)   # the fallback node refused too: relay it, not a 502
                    return True
                self._record_transport_fail(esc, body)
                note2 = esc.after_reply(ok=False)
                self._502(f"{he2}\n{note2}" if note2 else he2)
                return True
            except Exception as e2:
                # Retry failed too. Fall back again so heavy does not stick (#98); do not recurse.
                self._record_transport_fail(esc, body)
                note2 = esc.after_reply(ok=False)
                msg = str(e2)
                if note2: msg = f"{msg}\n{note2}"
                self._502(msg)
                return True
            self._write_chat(esc, r, body, note, method, raw)
            return True

        def _fwd(self, method):
            # Re-entry of a tool forward: refuse before the session lock so a
            # self-forward (target URL is this proxy) cannot deadlock on the same lock.
            self._hops = tool_hops_from(self.headers)
            if self._hops >= MAX_TOOL_HOPS:
                self._502("[familia] tool forward re-entry refused (hop limit)")
                return
            # Session lock first (FIFO per session, R5), then the global cap (R1), so
            # queued same-session requests do not hold upstream slots while they wait.
            esc = self._esc()
            lk = esc.lock
            seq = getattr(self.server, "seq_of", {}).get(self.request)
            # R4 (#247): bounded wait for the session lock; 503 instead of queueing forever.
            if isinstance(lk, FairLock):
                got = lk.acquire(timeout=SESSION_WAIT_S, seq=seq)
            else:
                got = lk.acquire(timeout=SESSION_WAIT_S)
            if not got:
                self.send_response(503); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(b'{"error":{"message":"session busy (FAMILIA_SESSION_WAIT_S)","code":503}}')
                return
            self._deadline = time.monotonic() + PROXY_DEADLINE_S
            deferred_note = None
            try:
                deferred_note = self._fwd_capped(method)
            finally:
                lk.release()
            # F2: emit tool-forward log after releasing the session lock and upstream slot
            # so a stalled log pipe cannot pin either.
            if deferred_note:
                print(deferred_note, file=log, flush=True)

        def _fwd_capped(self, method):
            if not _UPSTREAM_SEM.acquire(timeout=UPSTREAM_WAIT_S):
                self.send_response(503); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(b'{"error":{"message":"upstream at capacity","code":503}}')
                return None
            with _inflight_lock:
                _inflight[0] += 1
                if _inflight[0] > UPSTREAM_WARN:
                    print(f"escalation_proxy: {_inflight[0]} upstream calls in flight (cap {UPSTREAM_CAP})", file=sys.stderr, flush=True)
            try:
                return self._fwd_admitted(method)
            finally:
                with _inflight_lock:
                    _inflight[0] -= 1
                _UPSTREAM_SEM.release()

        def _fwd_admitted(self, method):
            esc = self._esc()
            deferred_tool_note = None
            # The session lock is held by _fwd for the whole request so concurrent clients
            # on the same session cannot interleave rewrite / after_reply / swap (#101).
            if True:
                esc.check_accept()
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else None
                url, alias = esc.upstream()
                body = None
                self._orig = None
                if raw and self.path.endswith("/chat/completions"):
                    self._orig = json.loads(raw)
                    # R2 (#245): re-verify a non-light local node right before dispatch.
                    cur = esc.current
                    if cur != esc.light and esc.g["nodes"].get(cur, {}).get("host") == esc.local_host \
                            and not esc.ensure(cur):
                        note = esc.after_reply(ok=False)
                        if note: print(note, file=log, flush=True)
                        url, alias = esc.upstream()
                    url, body = esc.rewrite(self._orig, hops=getattr(self, "_hops", 0)); raw = json.dumps(body).encode()
                    # F2: capture note under the lock; _fwd prints it after release.
                    deferred_tool_note = esc.tool_note
                    if url is None:   # tool_route target unreachable / re-entry: fail closed (#251)
                        self._502(esc.tool_note); return deferred_tool_note
                target = url.rsplit("/v1", 1)[0] + self.path
                self._rid = self.headers.get("X-Familia-Request-Id") or uuid.uuid4().hex
                hop = (getattr(self, "_hops", 0) + 1) if getattr(esc, "tool_fwd", None) else None
                try:
                    hdrs = outbound_headers(self.headers, request_id=self._rid, hop=hop)
                except familia_auth.MissingKey:
                    # fail closed: never forward an unauthenticated request upstream
                    self.send_response(401); self.send_header("Content-Type", "application/json"); self.end_headers()
                    self.wfile.write(b'{"error":{"message":"no API key for upstream","code":401}}')
                    return deferred_tool_note
                req = urllib.request.Request(target, data=raw, method=method, headers=hdrs)
                try:
                    r = self._urlopen(req, timeout=UPSTREAM_TIMEOUT_S)
                except ClientGone:
                    return deferred_tool_note  # caller hung up: drop the reply, free the session (R4)
                except urllib.error.HTTPError as he:
                    if 400 <= he.code < 500 and not getattr(esc, "tool_fwd", None):
                        eraw = self._read_err(he)
                        if self._is_ctx_overflow(he.code, eraw):
                            # a window too small for this request is a node-capacity failure: count it and
                            # escalate/retry once on the bigger node when there is one (#839 F3)
                            self._record_transport_fail(esc, body)
                            note = esc.after_reply(ok=False)
                            if note and self._retry_once(esc, body, method, raw, note):
                                return deferred_tool_note
                        self._relay_client_error(he, body, eraw)
                        return deferred_tool_note
                    self._record_transport_fail(esc, body)
                    note = esc.after_reply(ok=False)
                    if getattr(esc, "tool_fwd", None):
                        self._502(f"[familia] tool_route {esc.tool_fwd} failed: {he}"); return deferred_tool_note
                    if note and self._retry_once(esc, body, method, raw, note):
                        return deferred_tool_note
                    self._502(he); return deferred_tool_note
                except Exception as e:
                    # Count transport error BEFORE decide (#100), then escalate/fallback (#98).
                    self._record_transport_fail(esc, body)
                    if getattr(esc, "tool_fwd", None):
                        # #251: forwarded tool request failed; never redial it with tools on
                        # another node (fail closed, no off-policy tool execution).
                        self._502(f"[familia] tool_route {esc.tool_fwd} failed: {e}"); return deferred_tool_note
                    note = esc.after_reply(ok=False)
                    if note and _nothing_sent(e) and self._retry_once(esc, body, method, raw, note):
                        return deferred_tool_note
                    self._502(e)
                    return deferred_tool_note
                self._write_chat(esc, r, body, None, method, raw)
            return deferred_tool_note

        def do_POST(self): self._fwd("POST")
        def do_GET(self): self._fwd("GET")
    return H

class _Server(ThreadingHTTPServer):
    request_queue_size = 128  # R6: default 5 resets bursts on FreeBSD
    daemon_threads = True

    def __init__(self, *a, **k):
        self.seq_of = {}
        super().__init__(*a, **k)

    def process_request(self, request, client_address):
        # Runs on the accept thread, in accept order: stamp the FIFO sequence (R5).
        # (socket objects use __slots__, so the sequence lives in a server-side map)
        self.seq_of[request] = next_seq(pending=True)
        super().process_request(request, client_address)


def serve(esc, port=0):
    """Serve ``esc`` as the default session; other X-Familia-Session values get clones."""
    if not hasattr(esc, "lock") or esc.lock is None:
        esc.lock = FairLock()
    esc.session_id = getattr(esc, "session_id", None) or DEFAULT_SESSION

    def factory():
        return Escalator(esc.g, esc.light, esc.recs, esc.local_host,
                         ensure=esc.ensure, consent=esc.consent,
                         swap_back=esc.swap_back, reachable=esc.reachable)

    pool = EscalatorPool(factory, seed=(DEFAULT_SESSION, esc))
    srv = _Server(("127.0.0.1", port), make_handler(pool))  # localhost only
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
