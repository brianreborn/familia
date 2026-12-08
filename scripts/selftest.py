#!/usr/bin/env python3
"""Post-install self-test: the local model server gives a real answer.

usage: python3 scripts/selftest.py [--url URL] [--wait SECONDS] [--model NAME]

Waits for http://127.0.0.1:$PORT (default 9931) to answer /v1/models with this
instance's API key, then asks one short chat question and checks that the
reply has real text (not empty, not only reasoning, not an echo of the prompt).
Exit 0: answered. 1: no real answer. 3: nothing is listening after --wait.
4: a server is there but rejects this instance's key.
The key is read from the instance key file; it is never printed.
example: python3 scripts/selftest.py --wait 300
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import familia_auth  # noqa: E402

QUESTION = "What is the capital of France? Answer in one word."


def say(msg):
    print("selftest: " + msg, file=sys.stderr, flush=True)


def _models(url):
    with familia_auth.open_url(url + "/v1/models", timeout=10) as r:
        data = json.loads(r.read().decode("utf-8", "replace") or "{}")
    return [m.get("id") for m in data.get("data") or [] if isinstance(m, dict) and m.get("id")]


def real_answer(text, question=QUESTION):
    """True when text is a real reply: some letters, and not the prompt echoed back."""
    t = (text or "").strip()
    if len([c for c in t if c.isalpha()]) < 2:
        return False
    if question.strip().lower() in t.lower():
        return False
    return True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    port = os.environ.get("FAMILIA_PORT") or os.environ.get("PORT") or "9931"
    url = "http://127.0.0.1:%s" % port
    wait = int(os.environ.get("FAMILIA_SELFTEST_WAIT") or "300")
    model = os.environ.get("FAMILIA_SELFTEST_MODEL") or ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--help"):
            print(__doc__.strip())
            return 0
        if a in ("--url", "--wait", "--model") and i + 1 < len(argv):
            v = argv[i + 1]
            if a == "--url":
                url = v.rstrip("/")
            elif a == "--wait":
                if not v.isdigit():
                    say("--wait needs a number of seconds")
                    return 2
                wait = int(v)
            else:
                model = v
            i += 2
            continue
        say("unknown option %r (see --help)" % a)
        return 2
    deadline = time.monotonic() + wait
    last = None
    say("waiting up to %ds for the model server at %s" % (wait, url))
    while True:
        rc = familia_auth.probe(url)
        if rc == familia_auth.UP:
            break
        if rc == familia_auth.AUTH_REJECTED:
            say("FAILED: a server answers but rejects this instance's API key; nothing else was started")
            return 4
        last = rc
        if time.monotonic() >= deadline:
            say("FAILED: no model server answered within %ds (last probe result %s). "
                "Check the log named by start.sh (.cache/server.log or .cache/graph.log)." % (wait, last))
            return 3
        time.sleep(3)
    try:
        ids = _models(url)
    except (urllib.error.URLError, OSError, ValueError) as e:
        say("FAILED: /v1/models did not return a model list (%s)" % e)
        return 1
    if not model:
        model = "general" if "general" in ids else (ids[0] if ids else "general")
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": QUESTION}],
        "max_tokens": 64,
        "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode("utf-8")
    remaining = max(30, int(deadline - time.monotonic()) + 120)
    t0 = time.monotonic()
    try:
        with familia_auth.open_url(url + "/v1/chat/completions", data=body,
                                   headers={"Content-Type": "application/json"},
                                   method="POST", timeout=remaining) as r:
            data = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        say("FAILED: chat request returned HTTP %d for model %s" % (e.code, model))
        return 1
    except (urllib.error.URLError, OSError, ValueError) as e:
        say("FAILED: chat request did not complete (%s)" % e)
        return 1
    choice = (data.get("choices") or [{}])[0]
    text = ((choice.get("message") or {}).get("content") or "").strip()
    if not real_answer(text):
        say("FAILED: model %s gave no real answer (content %r, finish %s)"
            % (model, text[:80], choice.get("finish_reason")))
        return 1
    say("OK: model %s answered %r in %.1fs" % (model, text[:80], time.monotonic() - t0))
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
