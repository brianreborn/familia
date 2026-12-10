#!/usr/bin/env python3
"""irc_nexus.py: menu-driven IRC topology for the nexus (issue #958), ircd-hybrid only.

Everything runs as your normal user: per-user install, ports above 1024, no sudo,
no setuid, no system service. Configuration lives in files, never in environment
variables:
  ~/.config/familia/irc.yaml          the topology (nodes, hub/leaf links, TLS, channels)
  ~/.config/familia/irc/tls/          keys and certificates (mode 0700; keys 0600)
  ~/.config/familia/irc/secrets.json  link and operator passwords (mode 0600)
  ~/.local/state/familia/irc/NODE/    generated ircd.conf, pid file and logs
Node names are graph.yaml host names; a node's address comes from the hosts overlay
(hosts.local.yaml) unless you set one, else loopback.

Usage:
  irc_nexus.py setup [--nodes A,B] [--hub A] [--defaults]   common path: a few questions
  irc_nexus.py advanced                       every other option, as a menu
  irc_nexus.py show                           the topology (no secrets)
  irc_nexus.py set KEY VALUE                  e.g. set tls.mode local-ca, set nodes.B.client_port 16697
  irc_nexus.py certs [--renew]                create TLS keys/certificates (pinned by fingerprint)
  irc_nexus.py conf [--node N] [--stdout]     write ircd.conf for a node
  irc_nexus.py start|stop|status [--node N]   run ircd as you (systemd --user unit if present)
  irc_nexus.py service [--node N]             write a systemd --user unit (no root)
  irc_nexus.py pair-hook [--json] [--write]   where router pair mode posts its transcript
                                              (--write stores it in irc.yaml as pair.endpoint)
Common options: --config FILE (default above), --graph FILE (host names to offer).
"""
import argparse
import hashlib
import json
import os
import secrets as _secrets
import shutil
import signal
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import familia_yaml  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLER = os.path.join(ROOT, "install", "lib", "ircd-hybrid.sh")

DEFAULTS = {
    "version": 1,
    "network": "familia",
    "prefix": "",
    "tls": {"mode": "self-signed", "clients": "required", "links": "required", "days": 825},
    "channels": ["#familia", "#pair"],
    "operator": {"name": "familia-op"},
    "bots": ["writer", "reviewer"],
    "pair": {"channel": "#pair", "writer": "writer", "reviewer": "reviewer", "transcript": True},
    "nodes": [],
}
NODE_DEFAULTS = {"role": "leaf", "client_port": 6697, "link_port": 7000, "addr": "", "uplinks": []}
MIN_PORT = 1025


# ---------------------------------------------------------------- paths
def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")


def state_home():
    return os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")


def default_config():
    return os.path.join(config_home(), "familia", "irc.yaml")


def irc_dir(cfg_path):
    return os.path.join(os.path.dirname(os.path.abspath(cfg_path)), "irc")


def tls_dir(cfg_path):
    return os.path.join(irc_dir(cfg_path), "tls")


def node_state(node):
    return os.path.join(state_home(), "familia", "irc", node)


# ---------------------------------------------------------------- yaml out
def _scalar(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    s = str(v)
    return json.dumps(s) if (not s or s[0] in "#&*!|>'\"%@`[]{},-?:" or ": " in s or " #" in s
                            or s.lower() in ("true", "false", "yes", "no", "null", "~")
                            or s.replace(".", "", 1).isdigit()
                            or (s[0].isdigit() and all(c in "0123456789abcdefABCDEF" for c in s))) else s


def dump_yaml(obj, ind=0):
    pad = "  " * ind
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)) and v:
                out.append("%s%s:" % (pad, k))
                out.append(dump_yaml(v, ind + 1))
            else:
                out.append("%s%s: %s" % (pad, k, "[]" if v == [] else "{}" if v == {} else _scalar(v)))
    else:
        for v in obj:
            if isinstance(v, dict):
                first = True
                for k, vv in v.items():
                    lead = "%s- " % pad if first else "%s  " % pad
                    first = False
                    if isinstance(vv, list):
                        out.append("%s%s: [%s]" % (lead, k, ", ".join(_scalar(x) for x in vv)))
                    else:
                        out.append("%s%s: %s" % (lead, k, _scalar(vv)))
            else:
                out.append("%s- %s" % (pad, _scalar(v)))
    return "\n".join(out)


# ---------------------------------------------------------------- config
def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(base.get(k), dict) and isinstance(v, dict) else v
    return out


def load(cfg_path):
    data = familia_yaml.load(cfg_path) if os.path.exists(cfg_path) else {}
    cfg = _merge(DEFAULTS, data or {})
    cfg["nodes"] = [_merge(dict({"name": n.get("name", "")}, **NODE_DEFAULTS), n)
                    for n in cfg.get("nodes") or []]
    for n in cfg["nodes"]:
        if isinstance(n.get("uplinks"), str):
            n["uplinks"] = [u for u in n["uplinks"].split(",") if u]
    return cfg


def save(cfg, cfg_path):
    os.makedirs(os.path.dirname(os.path.abspath(cfg_path)), mode=0o700, exist_ok=True)
    text = ("# familia IRC topology (issue #958). Edit with: ./familia irc setup | advanced | set\n"
            + dump_yaml(cfg) + "\n")
    tmp = cfg_path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, cfg_path)


def validate(cfg):
    errs = []
    names = [n["name"] for n in cfg["nodes"]]
    if not names:
        errs.append("no nodes; run: ./familia irc setup")
    if len(set(names)) != len(names):
        errs.append("duplicate node names")
    if names and not any(n["role"] == "hub" for n in cfg["nodes"]):
        errs.append("no hub; set one node's role to hub")
    seen = {}
    ov = overlay_hosts()
    for n in cfg["nodes"]:
        if n["role"] not in ("hub", "leaf"):
            errs.append("%s: role must be hub or leaf" % n["name"])
        for key in ("client_port", "link_port"):
            p = int(n[key])
            if not MIN_PORT <= p <= 65535:
                errs.append("%s: %s must be 1025-65535 (no privileged ports)" % (n["name"], key))
            where = (addr_of(n, ov), p)
            if where in seen:
                errs.append("%s: %s clashes with %s" % (n["name"], key, seen[where]))
            seen[where] = n["name"]
        for u in n.get("uplinks") or []:
            if u not in names:
                errs.append("%s: uplink %s is not a node" % (n["name"], u))
    if cfg["tls"]["mode"] not in ("self-signed", "local-ca"):
        errs.append("tls.mode must be self-signed or local-ca")
    for k in ("clients", "links"):
        if cfg["tls"][k] not in ("required", "optional"):
            errs.append("tls.%s must be required or optional" % k)
    return errs


def node(cfg, name):
    for n in cfg["nodes"]:
        if n["name"] == name:
            return n
    raise SystemExit("irc: no node named %r (nodes: %s)" % (name, ", ".join(x["name"] for x in cfg["nodes"])))


def server_name(cfg, n):
    return "%s.%s" % (n["name"], cfg["network"])


def sid(name, taken=()):
    alnum = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    h = int(hashlib.sha256(name.encode()).hexdigest(), 16)
    for i in range(36 * 36 * 10):
        v = h + i
        s = str(v % 10) + alnum[(v // 10) % 36] + alnum[(v // 360) % 36]
        if s not in taken:
            return s
    raise SystemExit("irc: ran out of server ids")


def links(cfg):
    """Pairs (a, b) to link: each leaf to its uplinks (default: every hub), hubs to each other."""
    hubs = [n["name"] for n in cfg["nodes"] if n["role"] == "hub"]
    pairs = []
    for i, a in enumerate(hubs):
        for b in hubs[i + 1:]:
            pairs.append((a, b))
    for n in cfg["nodes"]:
        if n["role"] == "leaf":
            for u in (n.get("uplinks") or hubs):
                pairs.append((n["name"], u))
    return pairs


def addr_of(n, overlay):
    return n.get("addr") or (overlay.get(n["name"]) or {}).get("addr") or "127.0.0.1"


def overlay_hosts():
    """hosts: from the hosts overlay (hosts.local.yaml), or {} when there is none."""
    try:
        import hosts_overlay  # noqa: PLC0415
        return (hosts_overlay.load_overlay() or {}).get("hosts") or {}
    except Exception:  # noqa: BLE001
        return {}


def graph_hosts(graph):
    try:
        return list((familia_yaml.load(graph) or {}).get("hosts") or {})
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------- secrets / TLS
def secrets_path(cfg_path):
    return os.path.join(irc_dir(cfg_path), "secrets.json")


def load_secrets(cfg_path):
    p = secrets_path(cfg_path)
    if os.path.exists(p):
        with open(p) as fh:
            return json.load(fh)
    return {}


def private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def save_secrets(cfg_path, data):
    private_dir(irc_dir(cfg_path))
    p = secrets_path(cfg_path)
    fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
    os.replace(p + ".tmp", p)


def ensure_secrets(cfg, cfg_path):
    s = load_secrets(cfg_path)
    changed = False
    lk = s.setdefault("links", {})
    for a, b in links(cfg):
        key = "|".join(sorted((a, b)))
        if key not in lk:
            lk[key] = _secrets.token_hex(24)
            changed = True
    for k in ("operator", "bots"):
        if k not in s:
            s[k] = _secrets.token_urlsafe(18)
            if k == "operator":
                s.pop("operator_hash", None)
            changed = True
    if changed:
        save_secrets(cfg_path, s)
    return s


def _openssl(*args):
    exe = shutil.which("openssl")
    if not exe:
        raise SystemExit("irc: openssl is missing (needed for TLS keys and the operator hash)")
    r = subprocess.run([exe] + list(args), capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("irc: openssl %s failed: %s" % (args[0], r.stderr.strip().splitlines()[-1:]))
    return r.stdout


def make_certs(cfg, cfg_path, renew=False):
    d = tls_dir(cfg_path)
    private_dir(irc_dir(cfg_path))
    private_dir(d)
    old = os.umask(0o077)
    try:
        days = str(cfg["tls"].get("days", 825))
        ca_key, ca_crt = os.path.join(d, "ca.key"), os.path.join(d, "ca.crt")
        if cfg["tls"]["mode"] == "local-ca" and (renew or not os.path.exists(ca_crt)):
            _openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072", "-out", ca_key)
            _openssl("req", "-x509", "-new", "-key", ca_key, "-days", days, "-subj",
                     "/CN=%s local CA" % cfg["network"], "-out", ca_crt)
        for n in cfg["nodes"]:
            key = os.path.join(d, n["name"] + ".key")
            crt = os.path.join(d, n["name"] + ".crt")
            if os.path.exists(crt) and not renew:
                continue
            cn = "/CN=" + server_name(cfg, n)
            _openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", key)
            if cfg["tls"]["mode"] == "local-ca":
                csr = os.path.join(d, n["name"] + ".csr")
                _openssl("req", "-new", "-key", key, "-subj", cn, "-out", csr)
                _openssl("x509", "-req", "-in", csr, "-CA", ca_crt, "-CAkey", ca_key,
                         "-CAcreateserial", "-days", days, "-out", crt)
                os.unlink(csr)
            else:
                _openssl("req", "-x509", "-new", "-key", key, "-days", days, "-subj", cn, "-out", crt)
    finally:
        os.umask(old)


def fingerprint(cfg_path, name):
    crt = os.path.join(tls_dir(cfg_path), name + ".crt")
    out = _openssl("x509", "-in", crt, "-noout", "-fingerprint", "-sha256")
    return out.strip().split("=", 1)[1].replace(":", "").upper()


def oper_hash(cfg_path, password):
    """crypt(3) SHA-512 hash of the operator password, made once and kept beside it."""
    s = load_secrets(cfg_path)
    if s.get("operator_hash"):
        return s["operator_hash"]
    r = subprocess.run([shutil.which("openssl") or "openssl", "passwd", "-6", "-stdin"],
                       input=password + "\n", capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("irc: openssl passwd -6 failed")
    s["operator_hash"] = r.stdout.strip()
    save_secrets(cfg_path, s)
    return s["operator_hash"]


# ---------------------------------------------------------------- ircd.conf
def render_conf(cfg, cfg_path, name, prefix):
    errs = validate(cfg)
    if errs:
        raise SystemExit("irc: config problems:\n  " + "\n  ".join(errs))
    me = node(cfg, name)
    s = ensure_secrets(cfg, cfg_path)
    ov = overlay_hosts()
    taken, sids = set(), {}
    for n in cfg["nodes"]:
        sids[n["name"]] = n.get("sid") or sid(n["name"], taken)
        taken.add(sids[n["name"]])
    d = tls_dir(cfg_path)
    q = json.dumps
    cl_tls = "tls, " if cfg["tls"]["clients"] == "required" else ""
    ln_tls = "tls, " if cfg["tls"]["links"] == "required" else ""
    st = node_state(name)
    out = [
        "/* Generated by familia irc (scripts/irc_nexus.py); edit irc.yaml, not this file. */",
        ".include %s;" % q(os.path.join(prefix, "etc", "reference.modules.conf")),
        "serverinfo {",
        "  name = %s;" % q(server_name(cfg, me)),
        "  sid = %s;" % q(sids[name]),
        "  description = %s;" % q("familia nexus " + me["role"]),
        "  network_name = %s;" % q(cfg["network"]),
        "  network_description = %s;" % q("familia nexus chat"),
        "  hub = %s;" % ("yes" if me["role"] == "hub" else "no"),
        "  rsa_private_key_file = %s;" % q(os.path.join(d, name + ".key")),
        "  tls_certificate_file = %s;" % q(os.path.join(d, name + ".crt")),
        "  tls_message_digest_algorithm = \"sha256\";",
        "};",
        "admin { name = %s; description = \"familia\"; email = \"<nobody@localhost>\"; };"
        % q(cfg["operator"]["name"]),
        "class { name = \"users\"; ping_time = 90 seconds; number_per_ip_local = 16;"
        " number_per_ip_global = 64; max_number = 200; sendq = 100 kbytes; };",
        "class { name = \"bots\"; ping_time = 90 seconds; number_per_ip_local = 32;"
        " number_per_ip_global = 128; max_number = 64; sendq = 1 megabyte; };",
        "class { name = \"opers\"; ping_time = 90 seconds; number_per_ip_local = 8; max_number = 16;"
        " sendq = 1 megabyte; };",
        "class { name = \"server\"; ping_time = 90 seconds; connectfreq = 30 seconds;"
        " max_number = 16; sendq = 4 megabytes; };",
        "listen {",
        "  flags = %sclient;" % cl_tls,
        "  host = %s;" % q(me.get("bind") or addr_of(me, ov)),
        "  port = %d;" % int(me["client_port"]),
        "  flags = %sserver;" % ln_tls,
        "  host = %s;" % q(me.get("bind") or addr_of(me, ov)),
        "  port = %d;" % int(me["link_port"]),
        "};",
        "auth { user = \"*@*\"; password = %s; class = \"bots\";"
        " flags = need_password, can_flood, exceed_limit; };" % q(s["bots"]),
        "auth { user = \"*@*\"; class = \"users\"; };",
        "operator {",
        "  name = %s;" % q(cfg["operator"]["name"]),
        "  user = \"*@*\";",
        "  password = %s;" % q(oper_hash(cfg_path, s["operator"])),
        "  encrypted = yes;",
        "  tls_connection_required = %s;" % ("yes" if cfg["tls"]["clients"] == "required" else "no"),
        "  class = \"opers\";",
        "  umodes = locops, servnotice, wallop;",
        "  flags = admin, connect, connect:remote, die, globops, kill, kill:remote, rehash, squit,"
        " squit:remote, unkline, unxline, unresv, kline, xline, resv;",
        "};",
    ]
    for a, b in links(cfg):
        if name not in (a, b):
            continue
        peer = node(cfg, b if name == a else a)
        # The leaf dials its uplink; between hubs the alphabetically first one dials.
        dial = (me["role"] == "leaf") or (me["role"] == "hub" and peer["role"] == "hub" and name < peer["name"])
        pw = s["links"]["|".join(sorted((a, b)))]
        flags = [f for f in (("autoconn" if dial else ""), ("tls" if cfg["tls"]["links"] == "required" else "")) if f]
        out += [
            "connect {",
            "  name = %s;" % q(server_name(cfg, peer)),
            "  host = %s;" % q(addr_of(peer, ov)),
            "  port = %d;" % int(peer["link_port"]),
            "  send_password = %s;" % q(pw),
            "  accept_password = %s;" % q(pw),
            "  encrypted = no;",
        ]
        if peer["role"] == "hub":
            out.append("  hub_mask = \"*\";")
        out += [
            "  class = \"server\";",
            "  tls_certificate_fingerprint = %s;" % q(fingerprint(cfg_path, peer["name"])),
        ]
        if flags:
            out.append("  flags = %s;" % ", ".join(flags))
        out.append("};")
    out += [
        "channel { disable_fake_channels = yes; max_channels = 50; };",
        "serverhide { hide_servers = no; };",
        "general { throttle_time = 0; throttle_count = 100; ping_cookie = no; disable_auth = yes;"
        " cycle_on_host_change = no; };",
        "log { use_logging = yes; file { type = user; name = %s; size = 2 megabytes; }; };"
        % q(os.path.join(st, "ircd.log")),
        "",
    ]
    return "\n".join(out)


def write_conf(cfg, cfg_path, name):
    prefix = ircd_prefix(cfg)
    text = render_conf(cfg, cfg_path, name, prefix or "/nonexistent")
    st = node_state(name)
    os.makedirs(st, mode=0o700, exist_ok=True)
    os.chmod(st, 0o700)
    p = os.path.join(st, "ircd.conf")
    fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(p + ".tmp", p)
    return p


# ---------------------------------------------------------------- run
def ircd_path(cfg=None):
    pre = (cfg or {}).get("prefix") or ""
    extra = ["--prefix", os.path.expanduser(pre)] if pre else []
    r = subprocess.run(["sh", INSTALLER, "--where"] + extra, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def ircd_prefix(cfg=None):
    exe = ircd_path(cfg)
    return os.path.dirname(os.path.dirname(exe)) if exe else ""


def local_node(cfg, wanted=None):
    if wanted:
        return wanted
    import socket  # noqa: PLC0415
    host = socket.gethostname().split(".")[0]
    for n in cfg["nodes"]:
        if n["name"] == host:
            return host
    if len(cfg["nodes"]) == 1:
        return cfg["nodes"][0]["name"]
    raise SystemExit("irc: which node is this host? pass --node (nodes: %s)"
                     % ", ".join(n["name"] for n in cfg["nodes"]))


def pid_of(name):
    p = os.path.join(node_state(name), "ircd.pid")
    try:
        with open(p) as fh:
            pid = int(fh.read().split()[0])
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError, IndexError):
        return 0


def ircd_cmd(name, exe, foreground=False):
    st = node_state(name)
    cmd = [exe, "-c", os.path.join(st, "ircd.conf"), "-p", os.path.join(st, "ircd.pid"),
           "-l", os.path.join(st, "ircd.log"), "-k", os.path.join(st, "kline.db"),
           "-d", os.path.join(st, "dline.db"), "-x", os.path.join(st, "xline.db"),
           "-r", os.path.join(st, "resv.db")]
    return cmd + (["-f"] if foreground else [])


def cmd_start(cfg, cfg_path, name):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise SystemExit("irc: refusing to run ircd as root; run as your normal user")
    if pid_of(name):
        print("irc: %s already running (pid %d)" % (name, pid_of(name)))
        return 0
    exe = ircd_path(cfg)
    if not exe:
        raise SystemExit("irc: ircd-hybrid is not installed; run: ./familia irc install")
    make_certs(cfg, cfg_path)
    write_conf(cfg, cfg_path, name)
    unit = "familia-irc-%s.service" % name
    if os.path.exists(os.path.join(config_home(), "systemd", "user", unit)) and shutil.which("systemctl"):
        return subprocess.call(["systemctl", "--user", "start", unit])
    # ircd detaches on its own; nice keeps it out of the way of model serving.
    pre = ["nice", "-n", "5"] if shutil.which("nice") else []
    rc = subprocess.call(pre + ircd_cmd(name, exe), cwd=os.path.dirname(os.path.dirname(exe)))
    if rc == 0:
        print("irc: started %s" % name)
    return rc


def cmd_stop(name):
    unit = "familia-irc-%s.service" % name
    if os.path.exists(os.path.join(config_home(), "systemd", "user", unit)) and shutil.which("systemctl"):
        subprocess.call(["systemctl", "--user", "stop", unit])
    pid = pid_of(name)
    if pid:
        os.kill(pid, signal.SIGTERM)
        print("irc: stopped %s (pid %d)" % (name, pid))
    else:
        print("irc: %s is not running" % name)
    return 0


def cmd_service(cfg, cfg_path, name):
    exe = ircd_path(cfg)
    if not exe:
        raise SystemExit("irc: ircd-hybrid is not installed; run: ./familia irc install")
    make_certs(cfg, cfg_path)
    write_conf(cfg, cfg_path, name)
    d = os.path.join(config_home(), "systemd", "user")
    os.makedirs(d, exist_ok=True)
    unit = os.path.join(d, "familia-irc-%s.service" % name)
    with open(unit, "w") as fh:
        fh.write("[Unit]\nDescription=familia nexus IRC (%s)\n\n[Service]\nType=simple\n"
                 "WorkingDirectory=%s\nExecStart=%s\nNice=5\nRestart=on-failure\n\n"
                 "[Install]\nWantedBy=default.target\n"
                 % (name, os.path.dirname(os.path.dirname(exe)), " ".join(ircd_cmd(name, exe, True))))
    print("irc: wrote %s" % unit)
    print("     enable it: systemctl --user daemon-reload && systemctl --user enable --now %s"
          % os.path.basename(unit))
    print("     no systemd: ./familia irc start (ircd runs as you; add it to cron @reboot or Termux:Boot)")
    return 0


# ---------------------------------------------------------------- pair hook
def pair_transcript(cfg_path=None, node_name=None):
    """Hook for the router's pair mode: where to post the writer/reviewer transcript.

    Returns None when IRC is not configured or the transcript is off. Otherwise a dict
    with host, port, tls, server fingerprint, channel and the two nicks, plus the path
    of the file holding the bot password (never the password itself).
    """
    cfg_path = cfg_path or default_config()
    if not os.path.exists(cfg_path):
        return None
    cfg = load(cfg_path)
    pair = cfg.get("pair") or {}
    if not pair.get("transcript") or not cfg["nodes"]:
        return None
    try:
        name = local_node(cfg, node_name)
    except SystemExit:
        name = cfg["nodes"][0]["name"]
    n = node(cfg, name)
    try:
        fp = fingerprint(cfg_path, name)
    except SystemExit:
        fp = ""
    return {
        "host": addr_of(n, overlay_hosts()), "port": int(n["client_port"]),
        "tls": cfg["tls"]["clients"] == "required", "fingerprint": fp,
        "channel": pair.get("channel", "#pair"),
        "writer": pair.get("writer", "writer"), "reviewer": pair.get("reviewer", "reviewer"),
        "password_file": secrets_path(cfg_path), "password_key": "bots",
    }


# ---------------------------------------------------------------- menus
def ask(prompt, default=""):
    if not sys.stdin.isatty():
        return default
    try:
        a = input("%s [%s]: " % (prompt, default) if default != "" else "%s: " % prompt).strip()
    except EOFError:
        return default
    return a or default


def summary(cfg, cfg_path):
    ov = overlay_hosts()
    print("network %s; TLS %s (clients %s, links %s); config %s"
          % (cfg["network"], cfg["tls"]["mode"], cfg["tls"]["clients"], cfg["tls"]["links"], cfg_path))
    for n in cfg["nodes"]:
        up = n.get("uplinks") or ([h["name"] for h in cfg["nodes"] if h["role"] == "hub"]
                                  if n["role"] == "leaf" else [])
        print("  %-14s %-4s client %-5s link %-5s at %s%s" % (
            n["name"], n["role"], n["client_port"], n["link_port"],
            "overlay" if not n.get("addr") and n["name"] in ov else (n.get("addr") or "loopback"),
            ("  uplinks " + ",".join(up)) if up else ""))
    print("  channels %s; pair transcript %s on %s; operator %s; bots %s" % (
        ",".join(cfg["channels"]), "on" if cfg["pair"].get("transcript") else "off",
        cfg["pair"]["channel"], cfg["operator"]["name"], ",".join(cfg["bots"])))
    for e in validate(cfg):
        print("  problem: " + e)


def cmd_setup(args, cfg_path):
    cfg = load(cfg_path)
    offered = graph_hosts(args.graph)
    cur = ",".join(n["name"] for n in cfg["nodes"])
    if offered and not args.defaults:
        print("graph hosts: " + ", ".join(offered))
    import socket  # noqa: PLC0415
    default_nodes = args.nodes or cur or socket.gethostname().split(".")[0]
    names = [x.strip() for x in (default_nodes if args.defaults else ask(
        "1/3 Which nodes run IRC (comma list)", default_nodes)).split(",") if x.strip()]
    hubs_default = args.hub or ",".join(names[:2] if len(names) > 2 else names[:1])
    hubs = [x.strip() for x in (hubs_default if args.defaults else ask(
        "2/3 Hub node(s) (others become leaves linked to every hub)", hubs_default)).split(",") if x.strip()]
    mode = cfg["tls"]["mode"] if args.defaults else ask(
        "3/3 TLS certificates: self-signed (pinned) or local-ca", cfg["tls"]["mode"])
    old = {n["name"]: n for n in cfg["nodes"]}
    cfg["nodes"] = []
    for nm in names:
        n = _merge(dict({"name": nm}, **NODE_DEFAULTS), old.get(nm, {}))
        n["role"] = "hub" if nm in hubs else "leaf"
        cfg["nodes"].append(n)
    cfg["tls"]["mode"] = mode
    spread_ports(cfg)
    errs = validate(cfg)
    if errs:
        raise SystemExit("irc: " + "; ".join(errs))
    save(cfg, cfg_path)
    make_certs(cfg, cfg_path)
    ensure_secrets(cfg, cfg_path)
    summary(cfg, cfg_path)
    print("next: ./familia irc install, then ./familia irc start (advanced: ./familia irc advanced)")
    return 0


def spread_ports(cfg):
    """Nodes that share an address (e.g. two on loopback) get the next free ports."""
    ov, used = overlay_hosts(), set()
    for n in cfg["nodes"]:
        a = addr_of(n, ov)
        for key in ("client_port", "link_port"):
            while (a, int(n[key])) in used:
                n[key] = int(n[key]) + 1
            used.add((a, int(n[key])))


ADV = [
    ("network", "network name"),
    ("prefix", "ircd-hybrid install prefix (empty: ~/.local/opt/ircd-hybrid/VERSION)"),
    ("channels", "channels (comma list)"),
    ("tls.mode", "TLS certificates: self-signed or local-ca"),
    ("tls.clients", "client TLS: required or optional"),
    ("tls.links", "server-link TLS: required or optional"),
    ("operator.name", "operator name"),
    ("bots", "bot nicks (comma list)"),
    ("pair.channel", "pair-programming transcript channel"),
    ("pair.transcript", "pair transcript on/off (true/false)"),
]


def set_key(cfg, key, value):
    parts = key.split(".")
    if parts[0] == "nodes" and len(parts) == 3:
        n = node(cfg, parts[1])
        f = parts[2]
        if f not in NODE_DEFAULTS and f not in ("sid", "bind"):
            raise SystemExit("irc: unknown node field %r" % f)
        n[f] = (int(value) if f.endswith("_port") else
                [u for u in value.split(",") if u] if f == "uplinks" else value)
        return
    if key in ("channels", "bots"):
        cfg[key] = [c.strip() for c in value.split(",") if c.strip()]
        return
    if key == "pair.transcript":
        cfg["pair"]["transcript"] = value.lower() in ("1", "true", "yes", "on")
        return
    if key == "tls.days":
        cfg["tls"]["days"] = int(value)
        return
    if len(parts) == 1 and key in ("network", "prefix"):
        cfg[key] = value
        return
    if len(parts) == 2 and parts[0] in ("tls", "operator", "pair") and parts[1] in cfg[parts[0]]:
        cfg[parts[0]][parts[1]] = value
        return
    raise SystemExit("irc: unknown key %r" % key)


def cmd_advanced(cfg_path):
    cfg = load(cfg_path)
    while True:
        summary(cfg, cfg_path)
        items = ADV + [("nodes.%s.%s" % (n["name"], f), "%s: %s" % (n["name"], f))
                       for n in cfg["nodes"] for f in ("role", "client_port", "link_port", "addr", "uplinks")]
        for i, (_, label) in enumerate(items, 1):
            print("  %2d) %s" % (i, label))
        print("   r) renew TLS certificates   s) save and exit   q) quit without saving")
        c = ask("choice", "s")
        if c == "q":
            return 0
        if c == "s":
            errs = validate(cfg)
            if errs:
                print("fix first: " + "; ".join(errs))
                continue
            save(cfg, cfg_path)
            make_certs(cfg, cfg_path)
            ensure_secrets(cfg, cfg_path)
            print("saved " + cfg_path)
            return 0
        if c == "r":
            make_certs(cfg, cfg_path, renew=True)
            continue
        if c.isdigit() and 1 <= int(c) <= len(items):
            key = items[int(c) - 1][0]
            set_key(cfg, key, ask(key, ""))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="familia irc", description=__doc__.split("\n")[0])
    ap.add_argument("--config", default=None)
    ap.add_argument("--graph", default=os.path.join(ROOT, "graph.yaml"))
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("setup")
    p.add_argument("--nodes")
    p.add_argument("--hub")
    p.add_argument("--defaults", action="store_true", help="take the defaults; ask nothing")
    sub.add_parser("advanced")
    sub.add_parser("show")
    p = sub.add_parser("set")
    p.add_argument("key")
    p.add_argument("value")
    p = sub.add_parser("certs")
    p.add_argument("--renew", action="store_true")
    for c in ("conf", "start", "stop", "status", "service"):
        p = sub.add_parser(c)
        p.add_argument("--node")
        if c == "conf":
            p.add_argument("--stdout", action="store_true")
    p = sub.add_parser("pair-hook")
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", action="store_true", help="store the endpoint in irc.yaml (pair.endpoint)")
    p.add_argument("--node")
    a = ap.parse_args(argv)
    cfg_path = a.config or default_config()
    if not a.cmd:
        ap.print_help()
        return 0
    if a.cmd == "setup":
        return cmd_setup(a, cfg_path)
    if a.cmd == "advanced":
        return cmd_advanced(cfg_path)
    cfg = load(cfg_path)
    if a.cmd == "show":
        summary(cfg, cfg_path)
        return 0
    if a.cmd == "set":
        set_key(cfg, a.key, a.value)
        errs = validate(cfg)
        if errs:
            raise SystemExit("irc: " + "; ".join(errs))
        save(cfg, cfg_path)
        return 0
    if a.cmd == "certs":
        make_certs(cfg, cfg_path, renew=a.renew)
        print("irc: certificates in %s" % tls_dir(cfg_path))
        return 0
    if a.cmd == "pair-hook":
        h = pair_transcript(cfg_path, a.node)
        if a.write and h:
            cfg["pair"]["endpoint"] = {"node": a.node or local_node(cfg), "host": h["host"],
                                       "port": h["port"], "tls": h["tls"], "fingerprint": h["fingerprint"]}
            save(cfg, cfg_path)
        print(json.dumps(h, indent=1) if a.json else (h and "%s %s" % (h["channel"], h["port"])) or "off")
        return 0
    name = local_node(cfg, a.node)
    if a.cmd == "conf":
        make_certs(cfg, cfg_path)
        if a.stdout:
            sys.stdout.write(render_conf(cfg, cfg_path, name, ircd_prefix(cfg) or "/nonexistent"))
        else:
            print(write_conf(cfg, cfg_path, name))
        return 0
    if a.cmd == "start":
        return cmd_start(cfg, cfg_path, name)
    if a.cmd == "stop":
        return cmd_stop(name)
    if a.cmd == "service":
        return cmd_service(cfg, cfg_path, name)
    if a.cmd == "status":
        pid = pid_of(name)
        print("irc: %s %s" % (name, ("running (pid %d)" % pid) if pid else "stopped"))
        return 0 if pid else 3
    return 2


if __name__ == "__main__":
    sys.exit(main())
