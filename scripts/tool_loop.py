#!/usr/bin/env python3
"""Server-side agentic tool loop for a graph node that is configured for it (backend).

A llama-server started with --tools only *lists and runs* its Server Tools (GET/POST /tools);
the loop that sends tool definitions, executes the model's tool_calls and feeds the results
back has lived in the client (llama-ui, Hermes). A plain OpenAI client (curl, Talk, the
Green-Roomz gateway) therefore got either a one-shot answer (no tools offered) or raw
tool_calls nobody executed. scripts/graph_router.py now runs this loop for a node whose
routes config sets `agent_loop:`; every other node is passed through unchanged.

Rules (fail closed):
  * opt-in per node; `allow` is an explicit, non-empty list of tool names ("all" is refused);
  * only tools that are both allow-listed and listed by the node as type "server" are offered
    or executed; any other name the model emits is answered with an error, never run;
  * at most `max_iterations` tool rounds (hard cap MAX_ITERATIONS_CAP), then one last call
    with no tools so the client still gets a final answer;
  * a tool error, bad arguments or an unknown tool is fed back to the model as the tool
    result (short text, no upstream body echoed), so the model can recover;
  * a client that sends its own `tools`/`functions`, or tool_choice "none", runs its own loop:
    the request is passed through untouched.
This module is stdlib only and does no I/O itself: the router hands it call_model / tools_api.
"""
import json
import re
import time

MAX_ITERATIONS_CAP = 16
DEFAULT_MAX_ITERATIONS = 4
DEFAULT_RESULT_CHARS = 8000
RESULT_CHARS_RANGE = (256, 65536)
MAX_CALLS_PER_TURN = 8
TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
TRUNC_MARKER = "\n...[tool result truncated]...\n"


def parse_config(where, spec):
    """routes.yaml `agent_loop:` -> normalized dict. Raises ValueError with one clear message."""
    if spec is None or spec is False:
        return None
    if not isinstance(spec, dict):
        raise ValueError(f"{where}: agent_loop must be a map with allow: [tool names]")
    unknown = set(spec) - {"allow", "max_iterations", "result_chars"}
    if unknown:
        raise ValueError(f"{where}: agent_loop has unknown keys {sorted(unknown)}")
    allow = spec.get("allow")
    if allow == "all" or (isinstance(allow, list) and "all" in allow):
        raise ValueError(f"{where}: agent_loop.allow must list tool names explicitly ('all' is refused)")
    if not isinstance(allow, list) or not allow:
        raise ValueError(f"{where}: agent_loop.allow must be a non-empty list of tool names")
    for t in allow:
        if not isinstance(t, str) or not TOOL_NAME_RE.match(t):
            raise ValueError(f"{where}: agent_loop.allow has an invalid tool name {t!r}")
    n = spec.get("max_iterations", DEFAULT_MAX_ITERATIONS)
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_ITERATIONS_CAP:
        raise ValueError(f"{where}: agent_loop.max_iterations must be an integer 1..{MAX_ITERATIONS_CAP}")
    rc = spec.get("result_chars", DEFAULT_RESULT_CHARS)
    lo, hi = RESULT_CHARS_RANGE
    if isinstance(rc, bool) or not isinstance(rc, int) or not lo <= rc <= hi:
        raise ValueError(f"{where}: agent_loop.result_chars must be an integer {lo}..{hi}")
    return {"allow": sorted(set(allow)), "max_iterations": n, "result_chars": rc}


def wants_loop(cfg, body):
    """True when this request should run the server-side loop."""
    if not cfg or not isinstance(body, dict):
        return False
    if body.get("tools") or body.get("functions"):
        return False   # the client brought its own tools: it runs its own loop
    return body.get("tool_choice") != "none"


def openai_tools(listed):
    """MCP-shaped tool list ({name, description, inputSchema}) -> OpenAI `tools`."""
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description") or t["name"],
                                              "parameters": t.get("inputSchema") or {"type": "object", "properties": {}}}}
            for t in listed]


def _clip(text, limit):
    if len(text) <= limit:
        return text
    keep = max(0, limit - len(TRUNC_MARKER))
    return text[:keep // 2] + TRUNC_MARKER + text[len(text) - (keep - keep // 2):]


def _show(name):
    return repr(str(name)[:64])


def execute(call, allowed, tools_api, limit):
    """One tool_call -> the text fed back as the tool message. Never raises."""
    fn = call.get("function") if isinstance(call, dict) else None
    fn = fn if isinstance(fn, dict) else {}
    name = fn.get("name")
    if not isinstance(name, str) or name not in allowed:
        return f"error: tool {_show(name)} is not permitted here"
    raw = fn.get("arguments")
    if raw in (None, ""):
        args = {}
    elif isinstance(raw, dict):
        args = raw
    else:
        try:
            args = json.loads(raw)
        except (TypeError, ValueError):
            return f"error: arguments for {_show(name)} are not valid JSON"
    if not isinstance(args, dict):
        return f"error: arguments for {_show(name)} must be a JSON object"
    try:
        res = tools_api.call_tool(name, args)
    except RuntimeError as e:          # Bridge errors are short and never echo the upstream body
        return f"error: tool {_show(name)} failed: {str(e)[:200]}"
    except Exception as e:             # anything else: class name only
        return f"error: tool {_show(name)} failed ({e.__class__.__name__})"
    parts = [c.get("text", "") for c in (res or {}).get("content") or [] if isinstance(c, dict)]
    text = "\n".join(str(p) for p in parts)
    if (res or {}).get("isError"):
        text = "error: " + text
    return _clip(text, limit)


def run(body, cfg, call_model, tools_api, fit=None):
    """Run the loop. call_model(body) -> (status, headers, raw bytes); tools_api has
    list_tools() and call_tool(name, args) (scripts/server_tools_mcp.Bridge).
    Returns (status, headers, raw, info) with info = {state, iterations, tool_calls}."""
    fit = fit or (lambda b: b)
    allow = set(cfg["allow"])
    try:
        listed = [t for t in tools_api.list_tools() if t.get("name") in allow]
    except Exception:
        listed = None
    if not listed:   # nothing permitted is available: answer without tools, and say so
        st, h, raw = call_model(fit(body))
        return st, h, raw, {"state": "no-tools" if listed is not None else "tools-unavailable",
                            "iterations": 1, "tool_calls": 0}
    tools, allowed = openai_tools(listed), {t["name"] for t in listed}
    base = {k: v for k, v in body.items() if k not in ("stream", "stream_options")}
    base["stream"] = False
    messages = list(body.get("messages") or [])
    executed = 0
    for i in range(cfg["max_iterations"]):
        st, h, raw = call_model(fit(dict(base, messages=messages, tools=tools)))
        if st != 200:
            return st, h, raw, {"state": "upstream-error", "iterations": i + 1, "tool_calls": executed}
        try:
            msg = json.loads(raw)["choices"][0]["message"]
        except Exception:
            return st, h, raw, {"state": "bad-reply", "iterations": i + 1, "tool_calls": executed}
        calls = msg.get("tool_calls") if isinstance(msg, dict) else None
        if not calls or not isinstance(calls, list):
            return st, h, raw, {"state": "final", "iterations": i + 1, "tool_calls": executed}
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for j, c in enumerate(calls):
            cid = c.get("id") if isinstance(c, dict) and isinstance(c.get("id"), str) else f"call_{i}_{j}"
            if j >= MAX_CALLS_PER_TURN:
                out = f"error: more than {MAX_CALLS_PER_TURN} tool calls in one turn; this one was not run"
            else:
                out = execute(c, allowed, tools_api, cfg["result_chars"])
                executed += 1
            messages.append({"role": "tool", "tool_call_id": cid, "content": out})
    final = {k: v for k, v in base.items() if k not in ("tools", "tool_choice", "parallel_tool_calls")}
    st, h, raw = call_model(fit(dict(final, messages=messages)))
    return st, h, raw, {"state": "capped", "iterations": cfg["max_iterations"] + 1, "tool_calls": executed}


def to_sse(raw):
    """A non-streamed chat.completion -> the equivalent OpenAI SSE bytes (one content chunk)."""
    try:
        d = json.loads(raw)
        ch = d["choices"][0]
        msg = ch.get("message") or {}
    except Exception:
        return b"data: " + raw + b"\n\ndata: [DONE]\n\n"
    head = {"id": d.get("id") or "chatcmpl-familia", "object": "chat.completion.chunk",
            "created": d.get("created") or int(time.time()), "model": d.get("model") or ""}
    delta = {"role": "assistant", "content": msg.get("content") or ""}
    if msg.get("reasoning_content"):
        delta["reasoning_content"] = msg["reasoning_content"]
    if msg.get("tool_calls"):
        delta["tool_calls"] = [dict(c, index=k) for k, c in enumerate(msg["tool_calls"]) if isinstance(c, dict)]
    out = [dict(head, choices=[{"index": 0, "delta": delta, "finish_reason": None}]),
           dict(head, choices=[{"index": 0, "delta": {}, "finish_reason": ch.get("finish_reason") or "stop"}])]
    if d.get("usage"):
        out[-1]["usage"] = d["usage"]
    return b"".join(b"data: " + json.dumps(o, ensure_ascii=False).encode() + b"\n\n" for o in out) + b"data: [DONE]\n\n"
