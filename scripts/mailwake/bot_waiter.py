#!/usr/bin/env python3
# Per-bot zero-token mail waiter. Usage: bot-waiter.py <maildir-name> <webhook-url> <secret-file>
# Lists /workspace/mail/bots/<maildir>/new every 30 s. On new mail (60 s settle, max 1 post / 4 min)
# posts a Stripe-style signed webhook (header X-Bot-Signature) to the bot's own wake routine.
# Reads the secret file once, then deletes it. Heartbeat: /workspace/handoff/crew-waiter/hb/<maildir>.hb
import os, sys, time, json, hmac, hashlib, urllib.request
md, url, kf = sys.argv[1], sys.argv[2], sys.argv[3]
NEW = "/workspace/mail/bots/%s/new" % md
HOME = os.path.expanduser("~/bot-waiter-%s" % md); os.makedirs(HOME, mode=0o700, exist_ok=True)
STATE, LOG, HB = HOME + "/state.json", HOME + "/waiter.log", "/workspace/handoff/crew-waiter/hb/%s.hb" % md
def log(m):
    with open(LOG, "a") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S %Z ") + m + "\n")
def newest():
    m = 0.0
    try:
        for e in os.scandir(NEW):
            if e.is_file(): m = max(m, e.stat().st_mtime)
    except OSError: pass
    return m
key = open(kf).read().strip().encode(); os.remove(kf)
try: seen = json.load(open(STATE))["seen"]
except Exception: seen = newest()
last, pend = 0.0, None
log("start pid %d" % os.getpid())
while True:
    with open(HB, "w") as f: f.write("%d %d" % (os.getpid(), int(time.time())))
    cur, now = newest(), time.time()
    if cur > seen:
        pend = pend or now
        if now - pend >= 60 and now - last >= 240:
            body = json.dumps({"maildir": md, "new_mail": True}).encode(); t = str(int(now))
            sig = hmac.new(key, t.encode() + b"." + body, hashlib.sha256).hexdigest()
            req = urllib.request.Request(url, data=body, method="POST", headers={
                "Content-Type": "application/json", "X-Bot-Signature": "t=%s,v1=%s" % (t, sig)})
            try:
                with urllib.request.urlopen(req, timeout=20) as r: code = r.status
            except Exception as e: code = "err %s" % e
            log("post -> %s" % code)
            if isinstance(code, int) and 200 <= code < 300:
                seen, last, pend = cur, now, None; json.dump({"seen": seen}, open(STATE, "w"))
    else: pend = None
    time.sleep(30)
