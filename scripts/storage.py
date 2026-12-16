#!/usr/bin/env python3
"""storage.py: one place that resolves familia's storage roots (~/.config/familia/storage.yaml).

File (pinned, version 1). Roots are ordered by priority; the first match per intent wins:

    version: 1
    roots:
      - path: /HVVRAM                     # absolute, used as is
        for: [models, slots, kv, spill, cache]
      - path: .local/share/familia        # relative: always rooted at the home directory
        for: [all]                        # default fallback, always last

Rules
  * No tilde: a path starting with "~" fails validation with a one-line hint.
  * Intents are a strict list: models, slots, kv, spill, cache (or "all"). Each intent is a
    fixed subdir of the chosen root: <root>/<intent>/, created owner-only (0700).
  * Per intent: walk roots in order; take the first whose `for` covers the intent and whose
    path is on a mounted filesystem, is a directory (or does not exist yet but its parent is
    writable) and is writable. A listed root that is missing or unusable is reported with a
    clear warning and the next root is tried.
  * Missing or empty storage.yaml is valid: only the default fallback .local/share/familia is
    used, and nothing changes for existing layouts unless a caller opts in (has_config()).
  * Tags (free-form lowercase [a-z0-9-]): a graph model entry and a storage root may carry
    `tags: [..]`. For a model's files, the first usable root that covers the intent and shares
    at least one tag with the model wins; if there is none, the normal untagged resolution is
    used, which skips roots that carry tags. So a tagged root serves only models that share one
    of its tags; an untagged root serves every model for the intents it lists.

CLI
  storage.py detect [PATH ...]     candidate fast roots + SSD/HDD/unknown per mounted filesystem
  storage.py resolve [INTENT ...]  resolved dir per intent (default: all intents)
  storage.py setup [--dry-run]     installer step: write storage.yaml once (never overwrites)
"""
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys

INTENTS = ("models", "slots", "kv", "spill", "cache")
DEFAULT_ROOT = ".local/share/familia"
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
PSEUDO_FS = {"proc", "sysfs", "devtmpfs", "devfs", "tmpfs", "cgroup", "cgroup2", "fdescfs", "linprocfs",
             "linsysfs", "overlay", "squashfs", "iso9660", "autofs", "debugfs", "tracefs", "securityfs",
             "pstore", "bpf", "configfs", "fusectl", "mqueue", "hugetlbfs", "ramfs", "efivarfs", "none"}


class StorageError(Exception):
    pass


def home():
    return os.path.expanduser("~")


def config_path(environ=None):
    env = os.environ if environ is None else environ
    base = env.get("XDG_CONFIG_HOME") or os.path.join(home(), ".config")
    return os.path.join(base, "familia", "storage.yaml")


def has_config(path=None):
    p = path or config_path()
    try:
        return os.path.isfile(p) and os.path.getsize(p) > 0
    except OSError:
        return False


def expand(p):
    """Absolute paths as is; relative paths rooted at the home directory; '~' rejected."""
    if not isinstance(p, str) or not p.strip():
        raise StorageError("storage.yaml: root path must be a non-empty string")
    if p.startswith("~"):
        raise StorageError("storage.yaml: path %r starts with '~': drop the '~', relative paths are rooted at the home directory" % p)
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(home(), p))


def check_tags(tags, where):
    errs = []
    if tags is None:
        return errs
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        return ["%s: tags must be a list of lowercase [a-z0-9-] strings" % where]
    for t in tags:
        if not TAG_RE.match(t):
            errs.append("%s: invalid tag %r (lowercase letters, digits and '-')" % (where, t))
    if len(set(tags)) != len(tags):
        errs.append("%s: duplicate tags" % where)
    return errs


def parse(data):
    """Validate a loaded storage.yaml mapping. Returns (roots, errors)."""
    errs = []
    if data is None:
        return [], errs
    if not isinstance(data, dict):
        return [], ["storage.yaml: top level must be a mapping"]
    for k in data:
        if k not in ("version", "roots"):
            errs.append("storage.yaml: unknown key %r (allowed: version, roots)" % k)
    if data.get("version") != 1:
        errs.append("storage.yaml: version: expected 1, got %r" % data.get("version"))
    roots = data.get("roots") or []
    if not isinstance(roots, list):
        return [], errs + ["storage.yaml: roots must be a list"]
    out = []
    for i, r in enumerate(roots):
        w = "storage.yaml: roots[%d]" % i
        if not isinstance(r, dict):
            errs.append("%s: must be a mapping with path and for" % w)
            continue
        for k in r:
            if k not in ("path", "for", "tags"):
                errs.append("%s: unknown key %r (allowed: path, for, tags)" % (w, k))
        try:
            path = expand(r.get("path"))
        except StorageError as e:
            errs.append("%s: %s" % (w, e))
            path = None
        intents = r.get("for")
        if isinstance(intents, str):
            intents = [intents]
        if not isinstance(intents, list) or not intents:
            errs.append("%s: for must list intents from %s or 'all'" % (w, list(INTENTS)))
            intents = []
        for it in intents:
            if it != "all" and it not in INTENTS:
                errs.append("%s: unknown intent %r (allowed: %s, all)" % (w, it, ", ".join(INTENTS)))
        errs += check_tags(r.get("tags"), w)
        out.append({"path": path, "raw": r.get("path"), "for": list(intents), "tags": list(r.get("tags") or [])})
    return out, errs


def load(path=None):
    """Returns (roots, errors, present). Missing or empty file: ([], [], False)."""
    p = path or config_path()
    if not has_config(p):
        return [], [], False
    import yaml
    try:
        with open(p, encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as e:
        return [], ["storage.yaml: %s: %s" % (p, e)], True
    roots, errs = parse(data)
    return roots, errs, True


def default_roots(create=True):
    d = expand(DEFAULT_ROOT)
    if create and not os.path.isdir(d) and os.access(home(), os.W_OK):
        _mkdir700(d)  # the built-in fallback lives under home and may be created
    return [{"path": d, "raw": DEFAULT_ROOT, "for": ["all"], "tags": []}]


# ---------------------------------------------------------------- mount / usability
def _mounts():
    """List of (mountpoint, fstype, source)."""
    out = []
    if os.path.exists("/proc/self/mountinfo"):
        with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if "-" not in parts:
                    continue
                sep = parts.index("-")
                mp = parts[4].encode().decode("unicode_escape")
                out.append((mp, parts[sep + 1], parts[sep + 2] if len(parts) > sep + 2 else ""))
        return out
    try:
        txt = subprocess.run(["mount"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return out
    for line in txt.splitlines():
        m = re.match(r"^(\S+) on (.+) \(([^,)]+)", line)
        if m:
            out.append((m.group(2), m.group(3), m.group(1)))
    return out


def mount_of(path):
    """(mountpoint, fstype, source) of the filesystem holding path (nearest existing ancestor)."""
    p = os.path.abspath(path)
    while not os.path.exists(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    try:
        dev = os.stat(p).st_dev
    except OSError:
        return None
    best = None
    for mp, fst, src in _mounts():
        try:
            if os.stat(mp).st_dev == dev and (best is None or len(mp) > len(best[0])):
                best = (mp, fst, src)
        except OSError:
            continue
    return best


def usable(path):
    """(ok, reason). Mounted filesystem, a directory (or creatable), writable."""
    if not os.path.lexists(path):
        if os.path.abspath(path) == os.path.abspath(expand(DEFAULT_ROOT)):
            return True, "default fallback (created on first use)"
        return False, "missing (not mounted or not created)"
    if not os.path.isdir(path):
        return False, "not a directory"
    if not os.access(path, os.W_OK | os.X_OK):
        return False, "not writable"
    m = mount_of(path)
    if m and m[1] in ("proc", "sysfs", "devfs", "devtmpfs"):
        return False, "on a %s filesystem" % m[1]
    return True, "ok"


def _mkdir700(d):
    if os.path.isdir(d):
        return
    old = os.umask(0o077)
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
    finally:
        os.umask(old)


# ---------------------------------------------------------------- resolution
def resolve(intent, model_tags=None, roots=None, warn=None, create=True):
    """Directory for intent (<root>/<intent>). Returns (dir, notes)."""
    if intent not in INTENTS:
        raise StorageError("unknown intent %r (allowed: %s)" % (intent, ", ".join(INTENTS)))
    notes = []
    if roots is None:
        roots, errs, present = load()
        notes += errs
        if errs:  # invalid file: ignore its roots, use the default fallback
            roots = []
        roots = list(roots) + default_roots(create)
    mtags = set(model_tags or [])
    passes = []
    if mtags:
        passes.append("tagged")
    passes.append("untagged")
    for phase in passes:
        for r in roots:
            if r["path"] is None:
                continue
            if "all" not in r["for"] and intent not in r["for"]:
                continue
            if phase == "tagged" and not (set(r["tags"]) & mtags):
                continue
            if phase == "untagged" and r["tags"]:
                continue
            ok, why = usable(r["path"])
            if not ok:
                notes.append("storage: root %s (%s) unusable: %s; trying the next root" % (r["raw"], intent, why))
                continue
            d = os.path.join(r["path"], intent)
            if create:
                try:
                    _mkdir700(d)
                except OSError as e:
                    notes.append("storage: cannot create %s: %s; trying the next root" % (d, e))
                    continue
            if warn:
                for n in notes:
                    warn(n)
            return d, notes
    raise StorageError("storage: no usable root for intent %r" % intent)


def node_dirs(graph, node_name, create=False):
    """{intent: dir} for one graph node, using its model's tags."""
    n = graph["nodes"][node_name]
    m = (graph.get("models") or {}).get(n.get("model")) or {}
    tags = m.get("tags") or []
    roots, errs, present = load()
    roots = ([] if errs else list(roots)) + default_roots(create)
    out = {}
    notes = list(errs)
    for it in INTENTS:
        try:
            d, ns = resolve(it, tags, roots=roots, create=create)
            out[it] = d
            notes += [x for x in ns if x not in notes]
        except StorageError as e:
            out[it] = None
            notes.append(str(e))
    return out, notes, present


def dangling_link_error(path):
    """Hard-error text when a model path is a symlink whose target is missing, else None."""
    if os.path.islink(path) and not os.path.exists(path):
        tgt = os.readlink(path)
        return ("%s is a symlink to %s, which is missing (storage root not mounted?). Fix: mount or restore "
                "that storage root, or point the symlink at the file again; storage roots are listed in %s"
                % (path, tgt, config_path()))
    return None


def place_new_download(normal_path, model_tags=None, log=None):
    """For a NEW download whose normal path does not exist: return (write_path, link_path).
    With storage.yaml present and a models root elsewhere, hf-meta downloads are placed under
    <models root>/models/hf-meta/<repo>/<revision>/ and ordinary downloads keep a compact
    mirror below <models root>/models/. link_path is the normal path. Existing files are never
    moved: if normal_path exists, it is returned unchanged."""
    log = log or (lambda s: print(s, file=sys.stderr))
    if os.path.lexists(normal_path) or not has_config():
        return normal_path, None
    try:
        mdir, notes = resolve("models", model_tags, create=True)
    except StorageError as e:
        log(str(e))
        return normal_path, None
    for n in notes:
        log(n)
    ap = os.path.abspath(normal_path)
    h = home()
    marker = os.sep + "hf-meta" + os.sep
    marker_pos = ap.find(marker)
    if marker_pos >= 0:
        rel = ap[marker_pos + 1:]
    else:
        rel = os.path.relpath(ap, h) if ap.startswith(h + os.sep) else os.path.basename(ap)
    if rel.startswith(".."):
        rel = os.path.basename(ap)
    fast = os.path.join(mdir, rel)
    if os.path.abspath(fast) == ap or os.path.abspath(os.path.dirname(normal_path)).startswith(os.path.abspath(mdir) + os.sep):
        return normal_path, None
    _mkdir700(os.path.dirname(fast))
    return fast, normal_path


def link_normal(fast, normal, log=None):
    """Create the symlink normal -> fast. If symlinks are unavailable, report and leave the file at fast."""
    log = log or (lambda s: print(s, file=sys.stderr))
    if not normal or os.path.lexists(normal):
        return normal if normal and os.path.exists(normal) else fast
    os.makedirs(os.path.dirname(normal), exist_ok=True)
    try:
        os.symlink(fast, normal)
        log("storage: %s -> %s" % (normal, fast))
        return normal
    except (OSError, NotImplementedError) as e:
        log("storage: could not symlink %s (%s); the file is at %s" % (normal, e, fast))
        return fast


# ---------------------------------------------------------------- detection
def is_termux():
    return "com.termux" in (os.environ.get("PREFIX") or "") or os.path.isdir("/data/data/com.termux")


def _linux_rotational(src):
    try:
        st = os.stat(src)
    except OSError:
        return "unknown"
    if not stat.S_ISBLK(st.st_mode):
        return "unknown"
    link = "/sys/dev/block/%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev))
    if not os.path.exists(link):
        return "unknown"
    real = os.path.realpath(link)
    disks = set()
    stack = [real]
    seen = set()
    while stack:
        d = stack.pop()
        if d in seen:
            continue
        seen.add(d)
        if os.path.exists(os.path.join(d, "partition")):
            d = os.path.dirname(d)
        slaves = os.path.join(d, "slaves")
        sub = os.listdir(slaves) if os.path.isdir(slaves) else []
        if sub:
            stack += [os.path.join(slaves, s) for s in sub]
            continue
        disks.add(d)
    vals = set()
    for d in disks:
        try:
            with open(os.path.join(d, "queue", "rotational")) as fh:
                vals.add(fh.read().strip())
        except OSError:
            vals.add("?")
    if vals == {"0"}:
        return "ssd"
    if vals == {"1"}:
        return "hdd"
    return "unknown"


_freebsd_disks = None


def _freebsd_disk_kinds():
    global _freebsd_disks
    if _freebsd_disks is not None:
        return _freebsd_disks
    kinds = {}
    try:
        txt = subprocess.run(["geom", "disk", "list"], capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        txt = ""
    cur = None
    for line in txt.splitlines():
        m = re.match(r"^Geom name:\s*(\S+)", line)
        if m:
            cur = m.group(1)
            kinds[cur] = "unknown"
            continue
        m = re.match(r"^\s*rotationrate:\s*(\S+)", line)
        if m and cur:
            v = m.group(1)
            kinds[cur] = "ssd" if v == "0" else ("hdd" if v.isdigit() else "unknown")
    _freebsd_disks = kinds
    return kinds


def _freebsd_rotational(src, fstype):
    kinds = _freebsd_disk_kinds()
    devs = []
    if fstype == "zfs" or (src and "/" in src and not src.startswith("/dev/")):
        pool = src.split("/")[0]
        try:
            txt = subprocess.run(["zpool", "status", "-P", pool], capture_output=True, text=True, timeout=15).stdout
        except (OSError, subprocess.SubprocessError):
            txt = ""
        for line in txt.splitlines():
            m = re.match(r"^\s+(/dev/\S+|\b(?:ada|da|nda|nvd|vtbd|mmcsd|ada)\S*)\s+ONLINE", line)
            if m:
                devs.append(m.group(1))
    elif src:
        devs.append(src)
    labels = {}
    if any(d.startswith("/dev/gpt") or d.startswith("gpt/") for d in devs):
        try:
            lt = subprocess.run(["glabel", "status"], capture_output=True, text=True, timeout=15).stdout
        except (OSError, subprocess.SubprocessError):
            lt = ""
        for line in lt.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] != "Name":
                labels[parts[0]] = parts[-1]
    found = set()
    for d in devs:
        key = d[5:] if d.startswith("/dev/") else d
        if key in labels:
            d = labels[key]
        base = os.path.basename(d)
        for disk in sorted(kinds, key=len, reverse=True):
            if base == disk or base.startswith(disk + "p") or base.startswith(disk + "s") or base.startswith(disk):
                found.add(kinds[disk])
                break
    if found == {"ssd"}:
        return "ssd"
    if found == {"hdd"}:
        return "hdd"
    return "unknown"


def media_kind(path):
    """'ssd' (non-rotational), 'hdd' (rotational) or 'unknown'. Android/Termux internal flash = ssd."""
    if is_termux():
        return "ssd"
    m = mount_of(path)
    if not m:
        return "unknown"
    sysname = platform.system()
    if sysname == "Linux":
        if m[1] in PSEUDO_FS:
            return "unknown"
        return _linux_rotational(m[2])
    if sysname == "FreeBSD":
        return _freebsd_rotational(m[2], m[1])
    return "unknown"


def _free_gib(path):
    p = path
    while not os.path.exists(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    try:
        return shutil.disk_usage(p).free / 2**30
    except OSError:
        return 0.0


def candidates(models_dirs=()):
    """Ranked fast-storage roots: existing models dirs on non-rotational filesystems first, then
    other non-rotational top-level mounts with the most free space. Each: dict(path, kind, free_gib, why)."""
    out, seen = [], set()
    for md in models_dirs:
        md = os.path.abspath(os.path.expanduser(md))
        if os.path.isdir(md) and media_kind(md) == "ssd":
            root = os.path.dirname(md) if os.path.basename(md) == "models" else md
            if root not in seen:
                seen.add(root)
                out.append({"path": root, "kind": "ssd", "free_gib": _free_gib(root), "why": "existing models dir on non-rotational storage"})
    mounts = []
    for mp, fst, src in _mounts():
        if fst in PSEUDO_FS or mp in ("/", "/boot", "/boot/efi", "/usr", "/var", "/dev", "/proc", "/sys"):
            if not (platform.system() == "FreeBSD" and mp == "/usr" and fst == "zfs"):
                continue
        if mp.startswith(("/proc", "/sys", "/dev", "/run", "/snap", "/var/lib/docker")):
            continue
        k = media_kind(mp)
        if k != "ssd":
            continue
        if not os.access(mp, os.W_OK):
            continue
        mounts.append((mp, k))
    for mp, k in sorted(mounts, key=lambda x: -_free_gib(x[0])):
        if mp in seen:
            continue
        seen.add(mp)
        root = os.path.join(mp, "familia") if mp != os.sep else "/familia"
        out.append({"path": root, "kind": k, "free_gib": _free_gib(mp), "why": "non-rotational mount %s" % mp})
    return out


def default_models_dirs():
    h = home()
    return [os.path.join(h, ".local", "share", "gguf"), os.path.join(h, ".local", "share", "familia", "models"),
            os.path.join(h, "models"), os.path.join(h, "familia", "models")]


def _display(path):
    h = home()
    return os.path.relpath(path, h) if path.startswith(h + os.sep) else path


def render(roots_raw):
    lines = ["# familia storage roots (pinned format, version 1). First match per intent wins.",
             "# Intents: models, slots, kv, spill, cache, all. Relative paths are rooted at the home directory; no '~'.",
             "version: 1", "roots:"]
    for path, intents in roots_raw:
        lines.append("  - path: %s" % json.dumps(path))
        lines.append("    for: [%s]" % ", ".join(intents))
    return "\n".join(lines) + "\n"


def _ask(prompt):
    try:
        tty = open("/dev/tty", "r+", encoding="utf-8", errors="replace")
    except OSError:
        return None
    try:
        tty.write(prompt)
        tty.flush()
        line = tty.readline()
        return None if line == "" else line.strip()
    finally:
        tty.close()


def setup(dry_run=False, ask=_ask):
    """Installer step. Never overwrites an existing storage.yaml."""
    cfg = config_path()
    if os.path.lexists(cfg):
        print("storage: %s exists; kept unchanged" % cfg)
        return 0
    models_kind = {d: media_kind(d) for d in default_models_dirs() if os.path.isdir(d)}
    for d, k in models_kind.items():
        if k == "ssd":
            print("storage: models dir %s is on non-rotational (SSD) storage" % d)
    cands = candidates(default_models_dirs())
    top = cands[0]["path"] if cands else None
    chosen = None
    why = ""
    if dry_run:
        print("[dry-run] storage: would offer %s and write %s" % (top or "the default " + DEFAULT_ROOT, cfg))
        return 0
    if top is None:
        why = "no separate non-rotational storage detected"
    else:
        print("storage: fast-storage candidates (non-rotational first):")
        for i, c in enumerate(cands, 1):
            print("  %d. %s  (%s, %.0f GiB free; %s)" % (i, c["path"], c["kind"], c["free_gib"], c["why"]))
        ans = ask("storage: directory for models/slots/kv/spill/cache [%s] (Enter = accept, '-' = default %s): " % (top, DEFAULT_ROOT))
        if ans is None:
            why = "no terminal to answer the storage prompt"
        elif ans == "":
            chosen = top
        elif ans == "-":
            chosen = None
            why = "default chosen"
        elif ans.isdigit() and 1 <= int(ans) <= len(cands):
            chosen = cands[int(ans) - 1]["path"]
        else:
            if ans.startswith("~"):
                print("storage: drop the leading '~'; relative paths are rooted at the home directory. Using the default.")
                why = "invalid '~' path typed"
            else:
                chosen = expand(ans)
    roots = []
    if chosen and os.path.abspath(chosen) != os.path.abspath(expand(DEFAULT_ROOT)):
        roots.append((_display(chosen), list(INTENTS)))
    roots.append((DEFAULT_ROOT, ["all"]))
    _mkdir700(os.path.dirname(cfg))
    fd = os.open(cfg, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(render(roots))
    msg = "storage: wrote %s" % cfg
    if len(roots) == 1:
        msg += " (default fallback %s only%s)" % (DEFAULT_ROOT, "; " + why if why else "")
    print(msg)
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "detect":
        paths = argv[1:] or default_models_dirs() + [expand(DEFAULT_ROOT)]
        seen = set()
        for p in paths:
            ap = os.path.abspath(p if os.path.isabs(p) else expand(p))
            if ap in seen:
                continue
            seen.add(ap)
            m = mount_of(ap)
            print("%s: %s (exists=%s, mount=%s, fstype=%s)" % (ap, media_kind(ap), "yes" if os.path.exists(ap) else "no",
                                                           m[0] if m else "?", m[1] if m else "?"))
        for c in candidates(default_models_dirs()):
            print("candidate: %s (%s, %.0f GiB free; %s)" % (c["path"], c["kind"], c["free_gib"], c["why"]))
        return 0
    if cmd == "resolve":
        intents = argv[1:] or list(INTENTS)
        roots, errs, present = load()
        for e in errs:
            print("storage: ERROR: %s" % e, file=sys.stderr)
        if errs:
            return 1
        print("storage: config %s (%s)" % (config_path(), "present" if present else "missing or empty: default fallback only"))
        for it in intents:
            d, notes = resolve(it, create=False)
            for n in notes:
                print(n, file=sys.stderr)
            print("%s: %s" % (it, d))
        return 0
    if cmd == "setup":
        return setup(dry_run="--dry-run" in argv[1:])
    print("storage.py: unknown command %r" % cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
