#!/usr/bin/env python3
"""Loop guard for model replies (stdlib only, no I/O).

Small models (LFM3 especially) fall into repetition: a thought or answer that repeats a
span, or an agent that issues the same tool call again and again. This module detects both so
the router's agent loop (scripts/tool_loop.py) can stop, retry once with the DRY sampler,
and then fail cleanly instead of burning tokens.

  * LoopGuard      incremental text check: a SPAN_CHARS-char span that occurs REPEATS times,
                   without overlap, inside the last WINDOW_CHARS chars. Feed it chunks; work
                   per chunk is O(len(chunk)) and memory is bounded by the window.
  * find_text_loop one-shot check of a finished string.
  * ToolCallGuard  trips on the TOOL_REPEAT_LIMIT-th identical call (name + canonical JSON
                   args) in a row. snapshot()/restore() let a retried round forget its reply.
  * reply_loop     check one assistant message (content, reasoning_content, tool_calls).
"""
import hashlib
import json

WINDOW_CHARS = 1500
SPAN_CHARS = 40
SPAN_REPEATS = 3
TOOL_REPEAT_LIMIT = 3
MAX_TOOL_ROUNDS = 8        # hard cap on tool rounds in the router's agent loop
TOOL_MAX_TOKENS = 2048     # max_tokens for a tool-offering model call
# Sent only on the one retry after a trip. Never sent otherwise: the server owns the sampler.
DRY_RETRY_SAMPLER = {
    "dry_multiplier": 0.8,
    "dry_base": 1.75,
    "dry_allowed_length": 3,
    "dry_penalty_last_n": 512,
}


class LoopGuard(object):
    """Incremental repeat detector for streamed or chunked text.

    A longer repeated span always contains a repeated SPAN_CHARS-char span, so only
    SPAN_CHARS-char shingles are tracked. Each shingle is hashed once, evicted once, and only
    shingles touched by the new chunk are counted. Whitespace-only shingles are ignored."""

    def __init__(self, window=WINDOW_CHARS, span=SPAN_CHARS, repeats=SPAN_REPEATS):
        self.window = int(window)
        self.span = int(span)
        self.repeats = int(repeats)
        self._buf = ""        # last window + span chars
        self._base = 0        # absolute offset of _buf[0]
        self._seen = {}       # shingle -> absolute start offsets, ascending
        self._order = []      # (start, shingle) in arrival order, for eviction
        self._head = 0
        self.tripped = ""

    def feed(self, chunk):
        """Add text. Returns the reason string once tripped, else ''."""
        if self.tripped or not chunk:
            return self.tripped
        old_len = self._base + len(self._buf)
        self._buf += chunk
        total = self._base + len(self._buf)
        touched = set()
        for start in range(max(self._base, old_len - self.span + 1), total - self.span + 1):
            sh = self._buf[start - self._base:start - self._base + self.span]
            if not sh.strip():
                continue
            self._seen.setdefault(sh, []).append(start)
            self._order.append((start, sh))
            touched.add(sh)
        floor = total - self.window
        while self._head < len(self._order) and self._order[self._head][0] < floor:
            st, sh = self._order[self._head]
            self._head += 1
            lst = self._seen.get(sh)
            if lst and lst[0] == st:
                lst.pop(0)
                if not lst:
                    del self._seen[sh]
        if self._head > 4096:
            self._order = self._order[self._head:]
            self._head = 0
        if floor > self._base:
            self._buf = self._buf[floor - self._base:]
            self._base = floor
        for sh in touched:
            lst = self._seen.get(sh)
            if lst and len(lst) >= self.repeats and self._non_overlapping(lst) >= self.repeats:
                self.tripped = "%d-char span repeated %d times in the last %d chars" % (
                    self.span, self.repeats, self.window)
                return self.tripped
        return ""

    def _non_overlapping(self, offsets):
        n, last = 0, None
        for o in offsets:
            if last is None or o - last >= self.span:
                n += 1
                last = o
        return n


def find_text_loop(text):
    """One-shot check of finished text. Returns a reason string or ''."""
    g = LoopGuard()
    text = text or ""
    for i in range(0, len(text), 256):
        if g.feed(text[i:i + 256]):
            return g.tripped
    return ""


def tool_call_key(name, args):
    """Stable identity of a tool call: name plus canonical JSON args."""
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except ValueError:
            pass
    try:
        canon = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    except (TypeError, ValueError):
        canon = repr(args)
    return hashlib.sha256((str(name) + "\0" + canon).encode("utf-8", "replace")).hexdigest()


class ToolCallGuard(object):
    """Trips on the TOOL_REPEAT_LIMIT-th identical tool call in a row."""

    def __init__(self, limit=TOOL_REPEAT_LIMIT):
        self.limit = int(limit)
        self._last = None
        self._n = 0

    def check(self, name, args):
        key = tool_call_key(name, args)
        if key == self._last:
            self._n += 1
        else:
            self._last, self._n = key, 1
        if self._n >= self.limit:
            return "tool call %s repeated %d times" % (str(name)[:64], self._n)
        return ""

    def snapshot(self):
        return (self._last, self._n)

    def restore(self, snap):
        self._last, self._n = snap


def reply_loop(msg, call_guard):
    """Check one assistant message dict. Returns a reason string or ''. Tool calls are fed to
    call_guard in order, so a call that would be the 3rd identical one trips before it runs.
    call_guard None checks text only (a reply that was given no tools)."""
    if not isinstance(msg, dict):
        return ""
    for key in ("content", "reasoning_content"):
        v = msg.get(key)
        if isinstance(v, str):
            why = find_text_loop(v)
            if why:
                return ("reasoning: " if key == "reasoning_content" else "") + why
    calls = msg.get("tool_calls") if call_guard is not None else None
    for c in calls if isinstance(calls, list) else []:
        fn = c.get("function") if isinstance(c, dict) else None
        fn = fn if isinstance(fn, dict) else {}
        why = call_guard.check(fn.get("name", ""), fn.get("arguments", ""))
        if why:
            return why
    return ""
