#!/usr/bin/env python3
"""Queue a job for the swarm workers (not a GitHub issue).

  familia swarm  [--project NAME] PROMPT...   a prompt a worker answers with its local model
  familia remote [--project NAME] COMMAND...  a command a worker runs (workers opt in with
                                              SWARM_JOBS_ALLOW_COMMAND=1 in swarm-pull.conf)
  swarm_jobs.py list                          pending, running, done, failed counts

  familia swarm --to HOST ...                 send the job to a peer worker over ssh (see docs/swarm-job-transport.md)
  swarm_jobs.py submit [--peer NAME]          receiver side: read one job on stdin, enqueue it (forced command)
  swarm_jobs.py authorized-key --peer NAME --pubkey FILE [--bin CMD]   print the locked-down authorized_keys line

One file per job in <jobs dir>/pending; the worker's result appears beside it in
<jobs dir>/done/<id>.result. Jobs dir: SWARM_JOBS_DIR in ~/swarm/swarm-pull.conf
(default ~/swarm/jobs). Project defaults to familia; `any` lets any worker take it.
"""
import json
import os
import re
import secrets
import shlex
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


def enqueue(kind, text, project="familia", origin=None):
    base = jobs_dir()
    pend = base / "pending"
    for sub in ("pending", "running", "done", "failed"):
        (base / sub).mkdir(parents=True, exist_ok=True, mode=0o700)
    jid = "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))
    job = {"project": project, "kind": kind, "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "status": "pending", ("prompt" if kind == "prompt" else "command"): text}
    if origin:
        job["origin"] = origin
    tmp = pend / (".%s.tmp" % jid)
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(job, indent=2, sort_keys=True) + "\n")
    os.replace(str(tmp), str(pend / (jid + ".job")))  # appears whole or not at all
    return jid, base / "done" / (jid + ".result")


# ---- peer transport (docs/swarm-job-transport.md) ---------------------------
PEER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
PROJECT_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
MAX_PENDING = 200


def submit(args):
    """Receiver. Run by sshd as the forced command: reads one job on stdin and
    only enqueues it. SSH_ORIGINAL_COMMAND is never run or parsed."""
    peer = None
    if args[:1] == ["--peer"] and len(args) >= 2:
        peer = args[1]
        if not PEER_RE.match(peer):
            sys.stderr.write("submit: bad peer name\n")
            return 2
    raw = sys.stdin.read(65537)
    try:
        if len(raw) > 65536:
            raise ValueError("job too large")
        obj = json.loads(raw)
        if not isinstance(obj, dict) or set(obj) - {"project", "kind", "prompt", "command"}:
            raise ValueError("unexpected fields")
        kind, project = obj.get("kind"), obj.get("project")
        field = {"prompt": "prompt", "command": "command"}.get(kind)
        text = obj.get(field) if field else None
        if not field or not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ValueError("bad kind or text")
        if not isinstance(project, str) or not PROJECT_RE.match(project):
            raise ValueError("bad project")
    except ValueError as e:
        sys.stderr.write("submit: refused: %s\n" % e)
        return 2
    pend = jobs_dir() / "pending"
    pend.mkdir(parents=True, exist_ok=True, mode=0o700)
    if len(list(pend.glob("*.job"))) >= MAX_PENDING:
        sys.stderr.write("submit: refused: queue full\n")
        return 3
    jid, result = enqueue(kind, text, project, origin=peer)
    print("queued %s" % jid)
    print("result: %s" % result)
    return 0


def authorized_key(args):
    """Print the authorized_keys line for one peer's key: forced command only."""
    peer = pub = None
    cmd = "familia-job"
    i = 0
    while i + 1 < len(args):
        k, v = args[i], args[i + 1]
        if k == "--peer":
            peer = v
        elif k == "--pubkey":
            pub = v
        elif k == "--bin":
            cmd = v
        else:
            break
        i += 2
    if not peer or not PEER_RE.match(peer) or not pub or i != len(args):
        sys.stderr.write("usage: authorized-key --peer NAME --pubkey FILE [--bin CMD]\n")
        return 2
    key = Path(pub).read_text().strip().splitlines()[0]
    if key.startswith("-----") or not key.split()[0].startswith(("ssh-", "ecdsa-", "sk-")):
        sys.stderr.write("authorized-key: give the PUBLIC key file\n")
        return 2
    if not re.match(r"^[A-Za-z0-9_./-]+$", cmd):
        sys.stderr.write("authorized-key: unsafe --bin\n")
        return 2
    # restrict = no pty, no forwarding, no agent, no X11, no ~/.ssh/rc
    print('restrict,command="%s submit --peer %s" %s' % (cmd, peer, key))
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
             "  ConnectTimeout 10", "  ServerAliveInterval 30", ""]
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


LAST = {}


def send(to, kind, text, project, graph):
    """Sender: submit a job to peer `to` over one multiplexed ssh connection."""
    g, cfg = _graph_cfg(graph)
    me = cfg.get("me") or os.environ.get("FAMILIA_HOST_ID")
    base = Path(os.path.expanduser(cfg.get("control_dir") or "~/.ssh/familia-ctl"))
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(str(base), 0o700)
    body = json.dumps({"project": project, "kind": kind, ("prompt" if kind == "prompt" else "command"): text})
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
    if cmd not in ("prompt", "command"):
        sys.stderr.write("swarm_jobs: unknown command %s\n" % cmd)
        return 2
    project, to, graph = "familia", None, "graph.yaml"
    while rest[:1] in (["--project"], ["--to"], ["--graph"]) and len(rest) >= 2:
        if rest[0] == "--project":
            project = rest[1]
        elif rest[0] == "--to":
            to = rest[1]
        else:
            graph = rest[1]
        rest = rest[2:]
    text = " ".join(rest).strip()
    if not text:
        sys.stderr.write("swarm_jobs: nothing to queue; give the %s text\n" % cmd)
        return 2
    if to:
        return send(to, cmd, text, project, graph)
    jid, result = enqueue(cmd, text, project)
    print("queued %s (project %s)" % (jid, project))
    print("result will appear at: %s" % result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
