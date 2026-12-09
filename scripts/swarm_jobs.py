#!/usr/bin/env python3
"""Queue a job for the swarm workers (not a GitHub issue).

  familia swarm  [--project NAME] PROMPT...   a prompt a worker answers with its local model
  familia remote [--project NAME] COMMAND...  a command a worker runs (workers opt in with
                                              SWARM_JOBS_ALLOW_COMMAND=1 in swarm-pull.conf)
  swarm_jobs.py list                          pending, running, done, failed counts

  familia swarm --to HOST ...                 send the job to a peer worker over ssh (see docs/swarm-job-transport.md)
  familia swarm --to auto --context KEY ...   pick the peer by rendezvous hashing of the namespaced key
  swarm_jobs.py submit --key-id NAME          receiver side: read one job on stdin, enqueue it (forced command)
  swarm_jobs.py nexus-key --pubkey FILE --permitopen HOST:PORT   nexus-only jump key line
  swarm_jobs.py authorized-key --key-id NAME --pubkey FILE [--bin CMD] [--from PATTERNS]   print the locked-down authorized_keys line

One file per job in <jobs dir>/pending; the worker's result appears beside it in
<jobs dir>/done/<id>.result. Jobs dir: SWARM_JOBS_DIR in ~/swarm/swarm-pull.conf
(default ~/swarm/jobs). Project defaults to familia; `any` lets any worker take it.
"""
import hashlib
import json
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
import time
from pathlib import Path


def swarm_home():
    return Path(os.environ.get("SWARM_HOME") or Path.home() / "swarm").expanduser()


def conf_value(key):
    p = swarm_home() / "swarm-pull.conf"
    found = ""
    try:
        if p.is_file() and not p.is_symlink():
            for line in p.read_text().splitlines():
                line = line.strip()
                if line.startswith("export "):
                    line = line[7:].strip()
                if line.startswith(key + "="):
                    found = line[len(key) + 1:].strip().strip("'\"")
    except OSError:
        pass
    return found


def jobs_dir():
    raw = conf_value("SWARM_JOBS_DIR")
    return Path(raw).expanduser() if raw else swarm_home() / "jobs"


def _safe_dir(d):
    """Spool dirs: real directories (no symlinks), owned by us, 0700."""
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = os.lstat(str(d))
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise OSError("unsafe spool dir %s" % d.name)
    if st.st_mode & 0o077:
        os.chmod(str(d), 0o700)
    return d


def _write_new(path, text):
    """Create path whole or not at all: O_EXCL|O_NOFOLLOW temp, fsync, rename in one dir."""
    tmp = path.with_name(".%s.%s.tmp" % (path.name, secrets.token_hex(4)))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(str(tmp), str(path))


def enqueue(kind, text, project="familia", origin=None, extra=None):
    base = jobs_dir()
    _safe_dir(base)
    for sub in ("pending", "running", "done", "failed"):
        _safe_dir(base / sub)
    pend = base / "pending"
    jid = "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))  # server-assigned, never client
    job = {"project": project, "kind": kind, "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "status": "pending", ("prompt" if kind == "prompt" else "command"): text}
    if origin:
        job["origin"] = origin
    job.update(extra or {})
    _write_new(pend / (jid + ".job"), json.dumps(job, indent=2, sort_keys=True) + "\n")
    return jid, base / "done" / (jid + ".result")


# ---- peer transport (docs/swarm-job-transport.md) ---------------------------
PEER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
PROJECT_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
CKEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$")
RID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_PENDING = 200
MAX_STDIN = 65536


class Refused(Exception):
    """code is what the remote submitter sees; detail stays in the local log."""
    def __init__(self, code, detail):
        Exception.__init__(self, detail)
        self.code = code


def _conf_int(key, default):
    try:
        return int(conf_value(key) or default)
    except ValueError:
        return default


def _jlog(key, jid, size, outcome):
    """Local submit log: key id, job id, size, outcome. Never payloads."""
    try:
        base = _safe_dir(jobs_dir())
        fd = os.open(str(base / "submit.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "a") as f:
            f.write("%s key=%s job=%s bytes=%d %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), key, jid or "-", size, outcome))
    except OSError:
        pass


def _rate_ok(key):
    """Token bucket per submitter key id (SWARM_JOBS_BURST, SWARM_JOBS_PER_MIN in swarm-pull.conf)."""
    burst = max(1, _conf_int("SWARM_JOBS_BURST", 10))
    per_min = max(1, _conf_int("SWARM_JOBS_PER_MIN", 10))
    d = _safe_dir(jobs_dir() / ".rate")
    p = d / key
    now = time.time()
    tokens, last = float(burst), now
    try:
        if not p.is_symlink():
            tokens, last = (float(x) for x in p.read_text().split()[:2])
    except (OSError, ValueError):
        pass
    tokens = min(float(burst), tokens + max(0.0, now - last) * per_min / 60.0)
    if tokens < 1.0:
        return False
    _write_new(p, "%f %f\n" % (tokens - 1.0, now))
    return True


def parse_job(raw):
    """Strict schema for a peer job. Raises Refused."""
    if len(raw) > MAX_STDIN:
        raise Refused("bad-request", "job too large")
    try:
        obj = json.loads(raw.decode("utf-8", "strict"))
    except (UnicodeDecodeError, ValueError):
        raise Refused("bad-request", "not UTF-8 JSON")
    if not isinstance(obj, dict) or set(obj) - {"project", "kind", "prompt", "command", "context_key", "request_id"}:
        raise Refused("bad-request", "unexpected fields")
    kind, project = obj.get("kind"), obj.get("project")
    if kind == "command":
        raise Refused("policy", "remote command jobs are not accepted")
    text = obj.get("prompt")
    if kind != "prompt" or not isinstance(text, str) or not text.strip() or len(text) > 8000 or "command" in obj:
        raise Refused("bad-request", "bad kind or text")
    if not isinstance(project, str) or not PROJECT_RE.match(project):
        raise Refused("bad-request", "bad project")
    for k, rx in (("context_key", CKEY_RE), ("request_id", RID_RE)):
        if k in obj and not (isinstance(obj[k], str) and rx.match(obj[k]) and ".." not in obj[k]):
            raise Refused("bad-request", "bad " + k)
    return obj


def submit(args):
    """Receiver. Run by sshd as the forced command baked into one key's line:
        restrict,command="familia-job submit --key-id K" ssh-ed25519 ...
    argv is the only identity; SSH_ORIGINAL_COMMAND and the payload are never
    trusted for it. Reads at most 64 KiB, enqueues one job, never spawns work."""
    if len(args) != 2 or args[0] not in ("--key-id", "--peer") or not PEER_RE.match(args[1]):
        sys.stderr.write("submit: refused: policy\n")
        _jlog("-", None, 0, "refused policy: bad argv")
        return 2
    key = args[1]
    raw = sys.stdin.buffer.read(MAX_STDIN + 1)
    jid = None
    try:
        obj = parse_job(raw)
        base = _safe_dir(jobs_dir())
        pend = _safe_dir(base / "pending")
        rid = obj.get("request_id")
        req = _safe_dir(base / ".req") / ("%s__%s" % (key, rid)) if rid else None
        if req is not None and req.is_file() and not req.is_symlink() and time.time() - req.stat().st_mtime < 86400:
            jid = req.read_text().strip()  # sender retry after a timeout: same job, never run twice
            _jlog(key, jid, len(raw), "dedupe")
            print("queued %s" % jid)
            return 0
        names = [n for n in os.listdir(str(pend)) if n.endswith(".job")]
        if len(names) >= MAX_PENDING:
            raise Refused("busy", "queue full")
        mine = 0
        for n in names:
            try:
                if json.loads((pend / n).read_text()).get("origin") == key:
                    mine += 1
            except (OSError, ValueError):
                pass
        if mine >= max(1, _conf_int("SWARM_JOBS_PER_SUBMITTER", 20)):
            raise Refused("busy", "submitter pending cap")
        if not _rate_ok(key):
            raise Refused("busy", "submitter rate")
        extra = {"tools": "none"}  # remote payload is untrusted model input: never inherits tools
        if obj.get("context_key"):
            extra["context_key"] = "%s/%s" % (key, obj["context_key"])  # namespaced by submitter
        if rid:
            extra["request_id"] = rid
        jid, _result = enqueue("prompt", obj["prompt"], obj["project"], origin=key, extra=extra)
        if req is not None:
            _write_new(req, jid + "\n")
    except Refused as e:
        sys.stderr.write("submit: refused: %s\n" % e.code)
        _jlog(key, jid, len(raw), "refused %s: %s" % (e.code, e))
        return 3 if e.code == "busy" else 2
    except OSError as e:
        sys.stderr.write("submit: refused: busy\n")
        _jlog(key, jid, len(raw), "refused busy: %s" % type(e).__name__)
        return 3
    _jlog(key, jid, len(raw), "queued")
    print("queued %s" % jid)
    return 0


def authorized_key(args):
    """Print the authorized_keys line for one peer's key: forced command only."""
    peer = pub = frm = None
    cmd = "familia-job"
    i = 0
    while i + 1 < len(args):
        k, v = args[i], args[i + 1]
        if k in ("--key-id", "--peer"):
            peer = v
        elif k == "--from":
            frm = v
        elif k == "--pubkey":
            pub = v
        elif k == "--bin":
            cmd = v
        else:
            break
        i += 2
    if not peer or not PEER_RE.match(peer) or not pub or i != len(args):
        sys.stderr.write("usage: authorized-key --key-id NAME --pubkey FILE [--bin CMD] [--from PATTERNS]\n")
        return 2
    key = Path(pub).read_text().strip().splitlines()[0]
    if key.startswith("-----") or not key.split()[0].startswith(("ssh-", "ecdsa-", "sk-")):
        sys.stderr.write("authorized-key: give the PUBLIC key file\n")
        return 2
    if not re.match(r"^[A-Za-z0-9_./-]+$", cmd):
        sys.stderr.write("authorized-key: unsafe --bin\n")
        return 2
    if frm is not None and not re.match(r"^[A-Za-z0-9.:*?!/,-]+$", frm):
        sys.stderr.write("authorized-key: bad --from\n")
        return 2
    # restrict = no pty, no forwarding, no agent, no X11, no ~/.ssh/rc.
    # The key id in command= is the submitter identity (never the payload).
    opts = "restrict" + (',from="%s"' % frm if frm else "")
    print('%s,command="%s submit --key-id %s" %s' % (opts, cmd, peer, key))
    return 0


def nexus_key(args):
    """Print the authorized_keys line for a nexus-only key: no shell, no session
    command, TCP forwarding only to the listed graph hosts' sshd (ProxyJump -W).
    The job account itself is never loosened for jumping."""
    pub, frm, opens = None, None, []
    i = 0
    while i + 1 < len(args):
        k, v = args[i], args[i + 1]
        if k == "--pubkey":
            pub = v
        elif k == "--permitopen":
            opens.append(v)
        elif k == "--from":
            frm = v
        else:
            break
        i += 2
    if not pub or not opens or i != len(args) or not all(re.match(r"^[A-Za-z0-9.\[\]:-]+:[0-9]{1,5}$", o) for o in opens):
        sys.stderr.write("usage: nexus-key --pubkey FILE --permitopen HOST:PORT [--permitopen ...] [--from PATTERNS]\n")
        return 2
    if frm is not None and not re.match(r"^[A-Za-z0-9.:*?!/,-]+$", frm):
        sys.stderr.write("nexus-key: bad --from\n")
        return 2
    key = Path(pub).read_text().strip().splitlines()[0]
    if key.startswith("-----") or not key.split()[0].startswith(("ssh-", "ecdsa-", "sk-")):
        sys.stderr.write("nexus-key: give the PUBLIC key file\n")
        return 2
    opts = ["restrict", "port-forwarding"] + ['permitopen="%s"' % o for o in opens] + ['command="false"']
    if frm:
        opts.insert(1, 'from="%s"' % frm)
    print("%s %s" % (",".join(opts), key))
    return 0


def _graph_cfg(graph):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import hosts_overlay
    import transport_graph as tg
    g = tg.load(graph)
    cfg = dict(g.get("swarm_jobs") or {})
    ov = hosts_overlay.load_overlay(graph_path=graph) or {}
    cfg.update(ov.get("swarm_jobs") or {})
    return g, cfg


def routes(g, cfg, me, to):
    """Ordered list of ProxyJump hosts to try: [None] = direct on the LAN,
    else each nexus host in the graph (at most two), in order."""
    lan = cfg.get("lan") or {}
    if me and lan.get(me) and lan.get(me) == lan.get(to):
        return [None]
    nexus = [n for n in (cfg.get("nexus") or []) if n not in (me, to)][:2]
    return nexus or [None]


def ssh_config(g, cfg, to, via, ctl):
    """Text of a per-user ssh_config: key only, pinned host keys, ControlMaster."""
    ident = os.path.expanduser(cfg.get("identity") or "~/.ssh/familia-job")
    hosts = g.get("hosts") or {}

    def block(alias, name, jump=None):
        h = hosts.get(name) or {}
        for k in ("addr", "user", "port"):
            if not h.get(k) or str(h[k]).startswith(("<", "REPLACE")):
                raise SystemExit("swarm_jobs: host %s has no %s in the graph or overlay" % (name, k))
        out = ["Host %s" % alias, "  HostName %s" % h["addr"], "  User %s" % h["user"], "  Port %s" % h["port"],
               "  HostKeyAlias %s" % name]
        if jump:
            out.append("  ProxyJump %s" % jump)
        return out

    lines = ["Host *", "  IdentityFile %s" % ident, "  IdentitiesOnly yes", "  BatchMode yes",
             "  PasswordAuthentication no", "  KbdInteractiveAuthentication no", "  StrictHostKeyChecking yes",
             "  UserKnownHostsFile %s/known_hosts" % ctl, "  ForwardAgent no", "  ForwardX11 no",
             "  ControlMaster auto", "  ControlPath %s/%%C" % ctl, "  ControlPersist 10m",
             "  ConnectTimeout 10", "  ServerAliveInterval 15", "  ServerAliveCountMax 3", ""]
    if via:
        lines += block("jump-" + via, via) + [""]
    lines += block("target", to, "jump-" + via if via else None)
    return "\n".join(lines) + "\n"


def write_known_hosts(g, cfg, ctl, names):
    keys = cfg.get("host_keys") or {}
    out = []
    for n in names:
        k = keys.get(n)
        if not k:
            raise SystemExit("swarm_jobs: no pinned host key for %s (swarm_jobs.host_keys.%s in the graph)" % (n, n))
        out.append("%s %s" % (n, k))
    p = ctl / "known_hosts"
    p.write_text("\n".join(out) + "\n")
    os.chmod(str(p), 0o600)


# ---- host affinity (#952 K1) -------------------------------------------------
AFFINITY_IDLE_SEC = 900


def hrw_rank(key, hosts):
    """Rendezvous (highest random weight) order of `hosts` for `key`: each
    host scores sha256(host, key); highest first. A join or leave moves only
    the keys whose top host changed, about 1/N of them."""
    def score(h):
        return hashlib.sha256(("%s\n%s" % (h, key)).encode("utf-8")).digest()
    return sorted(set(hosts), key=lambda h: (score(h), h), reverse=True)


def eligible_hosts(cfg, me):
    """Peers that take jobs: swarm_jobs.workers, else every pinned host that is
    not a nexus; never this host."""
    hosts = cfg.get("workers")
    if not hosts:
        nexus = set(cfg.get("nexus") or [])
        hosts = [h for h in (cfg.get("host_keys") or {}) if h not in nexus]
    return sorted(h for h in hosts if h != me and PEER_RE.match(str(h)))


def affinity_order(key, hosts, sticky=None, now=None, idle=AFFINITY_IDLE_SEC):
    """Hosts to try for `key`. A key that last went to a host still in
    `hosts` within `idle` seconds stays there (a key on a fallback host stays
    until idle even if its preferred host returns); else rendezvous order."""
    now = time.time() if now is None else now
    order = hrw_rank(key, hosts)
    last = (sticky or {}).get(key) or {}
    if last.get("host") in order and now - float(last.get("ts") or 0) < idle:
        order.remove(last["host"])
        order.insert(0, last["host"])
    return order


def _affinity_load(path):
    try:
        if path.is_file() and not path.is_symlink():
            obj = json.loads(path.read_text())
            return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def send_auto(cmd, text, project, graph, ckey):
    """--to auto: rendezvous host for <me>/<context key>; fall back down the
    order when a peer is unreachable (not when it refuses)."""
    _g, cfg = _graph_cfg(graph)
    me = cfg.get("me") or os.environ.get("FAMILIA_HOST_ID") or "local"
    if not ckey:
        sys.stderr.write("swarm_jobs: --to auto needs --context KEY\n")
        return 2
    hosts = eligible_hosts(cfg, me)
    if not hosts:
        sys.stderr.write("swarm_jobs: no eligible hosts in swarm_jobs (workers or host_keys)\n")
        return 2
    key = "%s/%s" % (me, ckey)
    base = Path(os.path.expanduser(cfg.get("control_dir") or "~/.ssh/familia-ctl"))
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = base / "affinity.json"
    sticky = _affinity_load(path)
    idle = _conf_int("SWARM_JOBS_AFFINITY_IDLE_SEC", AFFINITY_IDLE_SEC)
    rc = 1
    for host in affinity_order(key, hosts, sticky, idle=idle):
        LAST.pop("unreachable", None)
        rc = send(host, cmd, text, project, graph, ckey)
        if rc == 0:
            now = time.time()
            sticky = {k: v for k, v in sticky.items() if now - float((v or {}).get("ts") or 0) < idle}
            sticky[key] = {"host": host, "ts": now}
            _write_new(path, json.dumps(sticky, sort_keys=True) + "\n")
            return 0
        if not LAST.get("unreachable"):
            break
    return rc


LAST = {}


def send(to, kind, text, project, graph, context_key=None):
    """Sender: submit a job to peer `to` over one multiplexed ssh connection."""
    g, cfg = _graph_cfg(graph)
    me = cfg.get("me") or os.environ.get("FAMILIA_HOST_ID")
    base = Path(os.path.expanduser(cfg.get("control_dir") or "~/.ssh/familia-ctl"))
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(str(base), 0o700)
    job = {"project": project, "kind": kind, ("prompt" if kind == "prompt" else "command"): text,
           "request_id": secrets.token_hex(8)}  # same id on every route: the peer dedupes retries
    if context_key:
        job["context_key"] = context_key
    body = json.dumps(job)
    last = ""
    for via in routes(g, cfg, me, to):
        try:
            write_known_hosts(g, cfg, base, [to] + ([via] if via else []))
            cf = base / ("config-%s-%s" % (to, via or "direct"))
            cf.write_text(ssh_config(g, cfg, to, via, base))
            os.chmod(str(cf), 0o600)
        except SystemExit as e:
            last = str(e)
            continue
        t0 = time.monotonic()
        p = subprocess.run(["ssh", "-T", "-F", str(cf), "target", "submit"], input=body,
                           capture_output=True, text=True, timeout=120)
        ms = int((time.monotonic() - t0) * 1000)
        if p.returncode == 0:
            LAST.update(ms=ms, cf=cf)
            sys.stdout.write(p.stdout)
            print("sent to %s via %s in %d ms" % (to, via or "lan", ms))
            return 0
        last = (p.stderr or "").strip()[-300:]
        if p.returncode != 255:  # the peer answered and refused: do not retry elsewhere
            break
    else:
        LAST["unreachable"] = True  # every route failed to connect; the peer never answered
    sys.stderr.write("swarm_jobs: send to %s failed: %s\n" % (to, last))
    return 1


def smoke(args):
    """smoke --to HOST [--graph G]: close any live master, send a cold then a hot job, print both latencies."""
    to = args[args.index("--to") + 1] if "--to" in args else None
    graph = args[args.index("--graph") + 1] if "--graph" in args else "graph.yaml"
    if not to:
        sys.stderr.write("usage: smoke --to HOST [--graph G]\n")
        return 2
    res = []
    for label in ("cold", "hot"):
        if label == "cold" and LAST.get("cf"):
            subprocess.run(["ssh", "-F", str(LAST["cf"]), "-O", "exit", "target"], capture_output=True)
        if label == "cold":  # also drop a master left by an earlier run
            base = Path(os.path.expanduser(_graph_cfg(graph)[1].get("control_dir") or "~/.ssh/familia-ctl"))
            for cf in base.glob("config-%s-*" % to):
                subprocess.run(["ssh", "-F", str(cf), "-O", "exit", "target"], capture_output=True)
        if send(to, "prompt", "smoke %s" % label, "any", graph) != 0:
            return 1
        res.append((label, LAST["ms"]))
    print("smoke to %s: %s" % (to, ", ".join("%s %d ms" % r for r in res)))
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        sys.stdout.write(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "list":
        base = jobs_dir()
        for sub in ("pending", "running", "done", "failed"):
            d = base / sub
            n = len([x for x in d.glob("*.job")]) if d.is_dir() else 0
            print("%-8s %d" % (sub, n))
        print("jobs dir: %s" % base)
        return 0
    if cmd == "submit":
        return submit(rest)
    if cmd == "smoke":
        return smoke(rest)
    if cmd == "authorized-key":
        return authorized_key(rest)
    if cmd == "nexus-key":
        return nexus_key(rest)
    if cmd not in ("prompt", "command"):
        sys.stderr.write("swarm_jobs: unknown command %s\n" % cmd)
        return 2
    project, to, graph, ckey = "familia", None, "graph.yaml", None
    while rest[:1] in (["--project"], ["--to"], ["--graph"], ["--context"]) and len(rest) >= 2:
        if rest[0] == "--project":
            project = rest[1]
        elif rest[0] == "--context":
            ckey = rest[1]
        elif rest[0] == "--to":
            to = rest[1]
        else:
            graph = rest[1]
        rest = rest[2:]
    text = " ".join(rest).strip()
    if not text:
        sys.stderr.write("swarm_jobs: nothing to queue; give the %s text\n" % cmd)
        return 2
    if to == "auto":
        return send_auto(cmd, text, project, graph, ckey)
    if to:
        return send(to, cmd, text, project, graph, ckey)
    jid, result = enqueue(cmd, text, project)
    print("queued %s (project %s)" % (jid, project))
    print("result will appear at: %s" % result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
