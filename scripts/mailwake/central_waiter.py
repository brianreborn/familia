#!/usr/bin/env python3
"""Central mail waiter (familia #888). Wakes crew bots via a signed Grok routine webhook.

Key handling: the HMAC key is read ONCE from <DIR>/key and the file is deleted (key lives
only in process memory). To restart: write the new key to <DIR>/key (umask 077), then run
this script. Never log or print the key.
Rules:
 - A Maildir is "live" only if its hb file holds "pid epoch", the pid exists, epoch < 90 s old.
 - Mail is marked seen only after the wake post returns 2xx.
 - Seen state persists in <DIR>/state.json and reloads on restart.
 - Wakes are batched; min 30 min between wakes per bot. Unseen mail is retried at the next
   window and never dropped.
"""
import os, sys, time, json, hmac, hashlib, urllib.request

URL = os.environ.get("CREW_WAKE_URL", "https://api2.cursor.sh/automations/webhook/978fa805-5377-5eb8-bd4a-b37cfe0a4125")
DIR = os.environ.get("CREW_WAITER_DIR", "/home/box/crew-central-waiter")
MAILROOT = os.environ.get("CREW_MAIL_ROOT", "/workspace/mail/bots")
HBDIR = os.environ.get("CREW_HB_DIR", "/workspace/handoff/crew-waiter/hb")
MAP = {"release-engineer": "Shipwright", "security-reviewer": "Sentinel", "systems-reviewer": "Keel",
       "test-engineer": "Proof", "chief-scientist": "Chief Scientist", "lead": "Steward"}
SETTLE = 60          # s a mail must sit before we wake
MIN_GAP = 1800       # s minimum between wakes per bot
LIVE_MAX_AGE = 90    # s


def pid_exists(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def is_live(md, now, hbdir=HBDIR):
    """True only for 'pid epoch' content, existing pid, epoch < 90 s old."""
    if md == "lead":
        return False
    try:
        parts = open(os.path.join(hbdir, md + ".hb")).read().split()
        if len(parts) != 2:
            return False
        pid, epoch = int(parts[0]), int(parts[1])
    except (OSError, ValueError):
        return False
    if pid <= 0 or not (0 <= now - epoch < LIVE_MAX_AGE):
        return False
    return pid_exists(pid)


def newest(md, mailroot=MAILROOT):
    m = 0.0
    try:
        for e in os.scandir(os.path.join(mailroot, md, "new")):
            if e.is_file():
                m = max(m, e.stat().st_mtime)
    except OSError:
        pass
    return m


def load_state(path):
    try:
        d = json.load(open(path))
        return ({k: float(v) for k, v in d.get("seen", {}).items()},
                {k: float(v) for k, v in d.get("last_wake", {}).items()})
    except (OSError, ValueError, AttributeError):
        return None


def save_state(path, seen, last_wake):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"seen": seen, "last_wake": last_wake}, f)
    os.replace(tmp, path)


class Waiter:
    def __init__(self, post, statefile, mailroot=MAILROOT, hbdir=HBDIR, mapping=MAP, log=lambda m: None):
        self.post, self.statefile, self.mailroot, self.hbdir, self.map, self.log = post, statefile, mailroot, hbdir, mapping, log
        st = load_state(statefile)
        if st is None:  # first ever start: existing mail counts as already seen
            self.seen = {md: newest(md, mailroot) for md in mapping}
            self.last_wake = {}
            save_state(statefile, self.seen, self.last_wake)
        else:
            self.seen, self.last_wake = st
            for md in mapping:
                self.seen.setdefault(md, 0.0)  # unknown maildir: treat all mail as unseen
        self.pend = {}  # md -> first time unseen mail noticed (not persisted: settle restarts)

    def tick(self, now):
        due, snap = [], {}
        for md in self.map:
            cur = newest(md, self.mailroot)
            if cur <= self.seen[md]:
                self.pend.pop(md, None)
                continue
            if is_live(md, now, self.hbdir):
                continue  # bot's own waiter covers it; stays unseen so it is never dropped
            self.pend.setdefault(md, now)
            if now - self.pend[md] >= SETTLE and now - self.last_wake.get(md, 0.0) >= MIN_GAP:
                due.append(md)
                snap[md] = cur
        if not due:
            return None
        code = self.post([self.map[m] for m in due])
        self.log("post %s -> %s" % (",".join(self.map[m] for m in due), code))
        if isinstance(code, int) and 200 <= code < 300:
            for m in due:
                self.seen[m] = snap[m]
                self.last_wake[m] = now
                self.pend.pop(m, None)
            save_state(self.statefile, self.seen, self.last_wake)
        return code


def make_post(key):
    def post(names):
        body = json.dumps({"new_mail": names}).encode()
        t = str(int(time.time()))
        sig = hmac.new(key, t.encode() + b"." + body, hashlib.sha256).hexdigest()
        req = urllib.request.Request(URL, data=body, method="POST", headers={
            "Content-Type": "application/json", "x-crew-signature": "t=%s,v1=%s" % (t, sig)})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except Exception as e:
            return "err %s" % type(e).__name__
    return post


def main():
    os.umask(0o077)
    kf = os.path.join(DIR, "key")
    key = open(kf).read().strip().encode()
    os.remove(kf)

    def log(m):
        with open(os.path.join(DIR, "waiter.log"), "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S %Z ") + m + "\n")
    w = Waiter(make_post(key), os.path.join(DIR, "state.json"), log=log)
    log("start pid %d (v888)" % os.getpid())
    while True:
        with open(os.path.join(DIR, "central.hb"), "w") as f:
            f.write(str(int(time.time())))
        try:
            w.tick(time.time())
        except Exception as e:
            log("tick error %s" % type(e).__name__)
        time.sleep(30)


if __name__ == "__main__":
    main()
