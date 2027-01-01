#!/usr/bin/env python3
"""KV handoff, phase 1 (familia #319, #536): move one llama-server slot's KV cache from a small-ctx
node to a large-ctx node that runs the identical model, so the receiver does not re-prefill the text.

Only stock llama-server features (verified at b12844, tools/server):
  --slot-save-path DIR
  POST /slots/{id}?action=save|restore|erase   {"filename": NAME}

Whole slot files are copied as they are; nothing is converted. The header is a sidecar
NAME.kvh.json written by export and checked by import, so the checks do not depend on how the
file travelled (copy, bt, or rsync --inplace). The rsync path sends NAME.commit.json last
(turn counter + file digest); an import with a commit file only proceeds on a match.

Header fields: model_sha256, model_version, quant, cache_type_k, cache_type_v, backend, repack,
turn, file_sha256 (digest of the whole KV file), n_saved.
  refuse on mismatch:  model_sha256, model_version, quant, cache_type_k, cache_type_v
  warn and proceed:    backend, repack
Any refusal means the caller keeps the PR 1 behavior (same-node sliding window).

Mapper hook: a non-identical pair is offered to MAPPER(header, local, kv_file) which may return the
path of a converted slot file. The default returns None (refuse). No mapper is implemented here;
cross-model mapping is future work.

Optional guards (off by default): require_receiver (header must name this receiver) and
wipe_after (erase the source slot after a successful handoff).
"""
import hashlib, json, logging, os, re, secrets, shutil, subprocess, sys, urllib.request
from dataclasses import dataclass, field

log = logging.getLogger("familia.kv_handoff")
MAGIC = "familia-kv-header-1"
HARD = ("model_sha256", "model_version", "quant", "cache_type_k", "cache_type_v")
SOFT = ("backend", "repack")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")


@dataclass
class Options:
    check_turn: bool = True          # on by default
    check_pair: bool = True          # on by default
    require_commit: bool = False     # the rsync path sets it; a commit file that exists is always checked
    require_receiver: bool = False   # optional, default off
    wipe_after: bool = False         # optional, default off


@dataclass
class Result:
    ok: bool
    reason: str = ""
    warnings: list = field(default_factory=list)
    fallback: str = ""               # "sliding_window" on refusal
    header: dict = None
    n_restored: int = None


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def ensure_private_dir(d):
    """Slot dirs are 0700."""
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def new_name():
    return "kv-" + secrets.token_hex(8) + ".bin"


def _check_name(name):
    if not NAME_RE.match(name or "") or ".." in name:
        raise ValueError(f"unsafe slot file name {name!r}")


def identity(model_path, model_version, quant, cache_type_k="f16", cache_type_v="f16", backend="cpu", repack="none"):
    """What this node's KV depends on. model_sha256 is the digest of the GGUF itself."""
    return {"model_sha256": sha256_file(model_path), "model_version": str(model_version), "quant": str(quant),
            "cache_type_k": cache_type_k, "cache_type_v": cache_type_v, "backend": backend, "repack": repack}


def _http(url, body):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"{}")


def _write_private(path, obj):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=1)


def header_path(d, name): return os.path.join(d, name + ".kvh.json")
def commit_path(d, name): return os.path.join(d, name + ".commit.json")


def export_slot(src_url, src_dir, ident, turn, slot=0, name=None, receiver=None):
    """Save slot to src_dir/name and write its header. Returns (name, header)."""
    name = name or new_name(); _check_name(name)
    ensure_private_dir(src_dir)
    r = _http(f"{src_url.rstrip('/')}/slots/{int(slot)}?action=save", {"filename": name})
    f = os.path.join(src_dir, name)
    os.chmod(f, 0o600)
    hdr = dict(ident, magic=MAGIC, turn=int(turn), file_sha256=sha256_file(f), n_saved=r.get("n_saved"))
    if receiver:
        hdr["receiver"] = receiver
    _write_private(header_path(src_dir, name), hdr)
    return name, hdr


def write_commit(d, name, hdr):
    _check_name(name)
    """Sent after the file and header have arrived (rsync --inplace may expose a partial file)."""
    _write_private(commit_path(d, name), {"turn": hdr["turn"], "file_sha256": hdr["file_sha256"]})


def transfer(src_dir, dst_dir, name, via="local", dest=None, tracker=None):
    """Move file and header. via: local (copy), rsync (--inplace, then the commit file), bt."""
    _check_name(name)
    ensure_private_dir(dst_dir) if via == "local" else None
    files = [name, name + ".kvh.json"]
    if via == "local":
        for n in files:
            shutil.copyfile(os.path.join(src_dir, n), os.path.join(dst_dir, n)); os.chmod(os.path.join(dst_dir, n), 0o600)
    elif via == "rsync":
        tgt = (dest + ":" if dest else "") + dst_dir.rstrip("/") + "/"
        subprocess.run(["rsync", "--inplace", "--chmod=F600"] + [os.path.join(src_dir, n) for n in files] + [tgt], check=True)
    elif via == "bt":
        bt = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bt")
        for n in files:
            src, dst = os.path.join(src_dir, n), os.path.join(dst_dir, n)
            tor = src + ".torrent"
            subprocess.run([sys.executable, os.path.join(bt, "mktorrent.py"), src, tracker, tor], check=True)
            seed = subprocess.Popen(["sh", os.path.join(bt, "seed.sh"), tor, src])
            try: subprocess.run(["sh", os.path.join(bt, "fetch.sh"), tor, dst], check=True)
            finally: seed.terminate()
    else:
        raise ValueError(f"unknown transport {via!r}")


def default_mapper(header, local, kv_file):
    """No mapper is implemented: a non-identical pair is refused."""
    return None


MAPPER = default_mapper


def set_mapper(fn):
    global MAPPER
    MAPPER = fn or default_mapper


def _refuse(reason, warnings=()):
    log.warning("kv handoff refused: %s", reason)
    return Result(False, reason, list(warnings), "sliding_window")


def import_slot(dst_url, dst_dir, name, local, slot=0, expected_turn=None, last_turn=None,
                opts=None, receiver_name=None):
    """Verify header (+ commit) and restore into dst slot. local = identity() of the receiver."""
    opts = opts or Options()
    try:
        _check_name(name)
        hdr = json.load(open(header_path(dst_dir, name)))
        kv_file = os.path.join(dst_dir, name)
        digest = sha256_file(kv_file)
    except (OSError, ValueError) as e:
        return _refuse(f"header or file unreadable: {e}")
    if not isinstance(hdr, dict) or hdr.get("magic") != MAGIC:
        return _refuse("not a familia KV header")
    if digest != hdr.get("file_sha256"):
        return _refuse("digest mismatch: file does not match its header")
    cp = commit_path(dst_dir, name)
    if os.path.exists(cp) or opts.require_commit:
        try:
            c = json.load(open(cp))
        except (OSError, ValueError):
            return _refuse("commit file missing or unreadable")
        if c.get("file_sha256") != digest or c.get("turn") != hdr.get("turn"):
            return _refuse("commit file does not match the header (turn counter or digest)")
    if opts.check_turn:
        t = hdr.get("turn")
        if not isinstance(t, int):
            return _refuse("header has no turn counter")
        if expected_turn is not None and t != expected_turn:
            return _refuse(f"turn counter {t} != expected {expected_turn}")
        if last_turn is not None and t <= last_turn:
            return _refuse(f"stale handoff: turn {t} <= last imported {last_turn}")
    warnings = []
    if opts.check_pair:
        bad = [k for k in HARD if hdr.get(k) != local.get(k)]
        for k in SOFT:
            if hdr.get(k) != local.get(k):
                w = f"{k} differs ({hdr.get(k)!r} vs {local.get(k)!r}); proceeding"
                log.warning("kv handoff: %s", w); warnings.append(w)
        if bad:
            mapped = MAPPER(hdr, local, kv_file)
            if not mapped:
                return _refuse("non-identical model pair (" + ", ".join(
                    f"{k}: {hdr.get(k)!r} != {local.get(k)!r}" for k in bad) + "); no mapper", warnings)
            name = os.path.basename(mapped); _check_name(name)
    if opts.require_receiver and hdr.get("receiver") != receiver_name:
        return _refuse(f"header names receiver {hdr.get('receiver')!r}, not {receiver_name!r}", warnings)
    try:
        r = _http(f"{dst_url.rstrip('/')}/slots/{int(slot)}?action=restore", {"filename": name})
    except OSError as e:
        return _refuse(f"restore failed: {e}", warnings)
    if r.get("n_restored") != hdr.get("n_saved"):
        return _refuse(f"restored {r.get('n_restored')} tokens, header says {hdr.get('n_saved')}", warnings)
    return Result(True, "", warnings, "", hdr, r.get("n_restored"))


def handoff(src, dst, turn, via="local", opts=None, last_turn=None, receiver_name=None):
    """src/dst: {"url","slot_dir","slot","identity"}. Export, transfer, commit, import; optional wipe."""
    opts = opts or Options()
    name, hdr = export_slot(src["url"], src["slot_dir"], src["identity"], turn, src.get("slot", 0),
                            receiver=receiver_name if opts.require_receiver else None)
    transfer(src["slot_dir"], dst["slot_dir"], name, via, dest=dst.get("ssh"), tracker=dst.get("tracker"))
    if via == "rsync":
        write_commit(src["slot_dir"], name, hdr)
        subprocess.run(["rsync", "--inplace", "--chmod=F600", commit_path(src["slot_dir"], name),
                        (dst.get("ssh") + ":" if dst.get("ssh") else "") + dst["slot_dir"].rstrip("/") + "/"], check=True)
        opts = Options(**dict(opts.__dict__, require_commit=True))
    res = import_slot(dst["url"], dst["slot_dir"], name, dst["identity"], dst.get("slot", 0),
                      expected_turn=turn, last_turn=last_turn, opts=opts, receiver_name=receiver_name)
    if res.ok and opts.wipe_after:
        try: _http(f"{src['url'].rstrip('/')}/slots/{int(src.get('slot', 0))}?action=erase", {})
        except OSError as e: res.warnings.append(f"wipe failed: {e}")
    return res
