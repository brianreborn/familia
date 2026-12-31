#!/usr/bin/env python3
"""sync_pins.py: bring every pinned part in pins.txt to its pinned revision, all together.

Every familia script that updates or runs pinned parts (code-bootstraps-llama.cpp, green-roomz,
green-agentz, ...) calls this first, so a nested checkout can never lag behind pins.txt.
Adding or fetching a model does not call it.

Usage:
  scripts/sync_pins.py [--dry-run] [--auto] [--quiet] [--license-gate enforce|warn|off]
  scripts/sync_pins.py --update [--branch BRANCH] [--dry-run]
  scripts/sync_pins.py --branch BRANCH        switch/track origin/BRANCH, then sync
  scripts/sync_pins.py --check             exit 0 if every part is at its pin, 1 if not; changes nothing
  scripts/sync_pins.py --install-hooks     sync after every `git pull` of familia itself
Options:
  --dry-run, -n    show what would move, be cloned or fetched; change nothing, use no network
  --auto           used by scripts: silent when everything is in sync; skipped when
                   FAMILIA_SYNC_DONE is this checkout (an outer script already synced)
  --quiet, -q      print only problems
  --license-gate   after a part was cloned or moved: enforce (default) runs scripts/licenses.py
                   gate when the licenses changed; warn only says so; off skips it
  --branch BRANCH  fetch and switch to origin/BRANCH (tracking it) before syncing its pins.txt
  --root DIR       familia checkout to sync (default: the one this script is in)
Example:
  scripts/sync_pins.py --dry-run
How it works: a part whose HEAD already is its pin costs one small file read (no git, no
network). Otherwise every part is checked first; nothing moves if any part has
commits that are on no branch, or if a missing pin cannot be fetched. Local edits never
block: they are stashed (git stash push --include-untracked, named "familia-sync ..."), the
part is moved, and the stash is popped. If the pop clashes, the edits stay in the stash and
one line says how to restore them (--force does the same; --no-stash refuses instead). Then all
parts are checked out to their pins, each HEAD is verified, and a failure puts back the
ones already moved. Nothing is ever force-pushed, reset or cleaned.
Engine pins (llama-server__*) are synced when they are checked out already or asked for by
an ENGINE_* setting. FAMILIA_SYNC=0 skips syncing (a note is printed). Linked git worktrees
(`.git` is a file) skip automatic sync by default — hooks and `--auto` print how to sync
(FAMILIA_SYNC=1 or `./familia sync`); an explicit sync still runs. Primary checkouts
keep the previous default.
Exit codes: 0 in sync; 1 could not sync (nothing changed); 2 usage; 3 refused (local
changes); 4 synced, but the licenses changed and are not accepted yet.
Stdlib only. Docs: MANUAL.md (Keeping the pinned parts in sync).
"""
import os
import re
import shutil
import subprocess
import tempfile
import time
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HEX = re.compile(r"[0-9a-f]{7,40}")
HOOK_MARK = "# familia: sync pinned parts (scripts/sync_pins.py --install-hooks)"
# Repo-binding vars set by git for hooks. If they leak into child `git -C <pin>`
# calls, -C is ignored and pin checkouts move *familia* HEAD (#111).
_GIT_REPO_ENV = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_PREFIX",
)


def git_env(base=None):
    """Env for child git: no hook/repo bindings, never prompts."""
    env = dict(base if base is not None else os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    for k in _GIT_REPO_ENV:
        env.pop(k, None)
    return env


def say(msg, out=sys.stderr):
    print("familia sync: " + msg, file=out)


AUTOSTASH = True  # local edits never block a sync: stash, move, pop (familia #181 U10)


def stash_push(path, name, want):
    """Stash local edits (tracked + untracked) under a named stash; return its commit or None."""
    msg = "familia-sync %s before %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), short(want))
    r = git(path, "stash", "push", "--include-untracked", "-m", msg)
    if r.returncode:
        raise RuntimeError("could not save local changes in %s: %s" % (name, (r.stderr or r.stdout).strip()))
    sha = git(path, "rev-parse", "-q", "--verify", "refs/stash").stdout.strip()
    return sha or None


def stash_pop(path, name, sha):
    """Put the stashed edits back. On conflict keep them in the stash and leave the pin checked out."""
    if not sha:
        return True
    r = git(path, "stash", "pop", "--index")
    if r.returncode:
        r = git(path, "stash", "pop")
    if r.returncode == 0:
        return True
    # Conflict: the stash is still there (git keeps it when pop fails). Put the tracked files back
    # to the pin; the edits stay safe in the stash. No reset --hard, nothing is cleaned.
    git(path, "checkout", "-q", "-f", "HEAD", "--", ".")
    git(path, "reset", "-q")  # unstage only
    ref = "stash@{0}"
    for line in git(path, "stash", "list", "--format=%gd %H").stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == sha:
            ref = parts[0]
    say("your local changes in %s clash with the update; they are saved in git stash %s (%s). "
        "Restore them with: git -C %s stash pop %s" % (name, ref, short(sha), path, ref))
    return False


def git(path, *args, check=False):
    r = subprocess.run(["git", "-C", path] + list(args), capture_output=True, text=True, env=git_env())
    if check and r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(args), (r.stderr or r.stdout).strip()))
    return r


def short(s):
    return s[:7] if s and HEX.fullmatch(s) else (s or "-")


def read_pins(root):
    pins = []
    path = os.path.join(root, "pins.txt")
    if not os.path.isfile(path):
        return pins
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            cols = line.split("\t")
            if cols[0] in ("node", "transport") or len(cols) < 3:
                continue
            name, rev, url = cols[0].strip(), cols[1].strip(), cols[2].strip()
            role = cols[3].strip() if len(cols) > 3 else ""
            if name and rev and url:
                pins.append({"name": name, "rev": rev, "url": url,
                             "engine": name.startswith("llama-server__") or name == "runtime",
                             "ondemand": "ondemand" in role.lower()})
    return pins


def requested_engines(root):
    """Engine names asked for by ENGINE_* in the environment or the launcher settings."""
    vals = {v for k, v in os.environ.items() if k.startswith("ENGINE_")}
    env = os.path.join(root, "code-bootstraps-llama.cpp", ".cache", "panel.env")
    try:
        with open(env, encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"\s*(?:export\s+)?ENGINE_\w+=(.*)", line)
                if m:
                    vals.add(m.group(1).strip().strip("'\""))
    except OSError:
        pass
    return vals


def git_dir(path):
    d = os.path.join(path, ".git")
    if os.path.isfile(d):  # worktree or submodule: "gitdir: ..."
        try:
            with open(d, encoding="utf-8") as fh:
                m = re.match(r"gitdir:\s*(.+)", fh.read().strip())
            if m:
                g = m.group(1)
                return g if os.path.isabs(g) else os.path.normpath(os.path.join(path, g))
        except OSError:
            return None
    return d if os.path.isdir(d) else None


def is_linked_worktree(root):
    """True when root is a linked `git worktree` (or similar): `.git` is a gitdir file.

    Primary checkouts have a `.git/` directory. Linked worktrees are where
    `git worktree add` lands; auto pin-sync there is slow and usually unwanted (#108).
    """
    return os.path.isfile(os.path.join(root, ".git"))


def is_safe_pin_placeholder(path):
    """True for an empty dir or unpopulated gitlink left by a plain `git clone`.

    pins.txt owns these checkouts (not submodules). A leftover 160000 gitlink
    makes `git clone` create an empty directory; treating that as refuse forced
    every fresh install to fail until the user moved it aside by hand.
    Non-empty non-git paths are still refused so local work is never discarded.
    """
    if os.path.islink(path):
        return False
    if not os.path.isdir(path):
        return False
    try:
        names = os.listdir(path)
    except OSError:
        return False
    if not names:
        return True
    # Broken submodule placeholder: only a .git file/dir that does not resolve.
    if names == [".git"] and not git_dir(path):
        return True
    return False


def fast_head(path):
    """HEAD without running git when it is a detached commit (the normal state of a pin)."""
    g = git_dir(path)
    if not g:
        return None
    try:
        with open(os.path.join(g, "HEAD"), encoding="utf-8") as fh:
            h = fh.read().strip()
    except OSError:
        return None
    return h if re.fullmatch(r"[0-9a-f]{40}", h) else None


def head(path):
    return fast_head(path) or (git(path, "rev-parse", "-q", "--verify", "HEAD").stdout.strip() or None)


def resolve(path, rev):
    """The full commit for rev if this checkout already has it, else None."""
    cands = [rev + "^{commit}"] if HEX.fullmatch(rev) else \
        ["refs/remotes/origin/%s^{commit}" % rev, "refs/tags/%s^{commit}" % rev, rev + "^{commit}"]
    for c in cands:
        r = git(path, "rev-parse", "-q", "--verify", c)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return None


def plan(root, pins, engines, *, include_ondemand=False):
    out = []
    for p in pins:
        c = dict(p, path=os.path.join(root, p["name"]), have=None, want=None, state=None, note="")
        out.append(c)
        if p.get("ondemand") and not include_ondemand:
            c["state"], c["note"] = "skip", (
                "on-demand pin (install when needed: python3 scripts/agent_reach.py install "
                "or: python3 scripts/sync_pins.py --pin %s)" % p["name"])
            continue
        exists = os.path.lexists(c["path"])
        if c["engine"] and not exists and p["name"].replace("llama-server__", "", 1) not in engines:
            c["state"], c["note"] = "skip", "engine pin not in use (asked for by an ENGINE_* setting)"
            continue
        if not exists:
            sib = os.path.join(root, "..", p["name"])
            if git_dir(sib):
                c["state"], c["sibling"] = "link", os.path.normpath(sib)
                c["path"] = c["sibling"]
            else:
                c["state"] = "clone"
                continue
        if not git_dir(c["path"]):
            if is_safe_pin_placeholder(c["path"]):
                # Empty/unpopulated leftover (often a gitlink from .gitmodules):
                # remove it under apply() and clone the pin like a missing path.
                c["state"] = "clone"
                c["replace_placeholder"] = True
                c["note"] = "empty or unpopulated pin placeholder; will replace with a real checkout"
                continue
            c["state"], c["note"] = "refuse", (
                "%s exists but is not a git checkout; move it aside "
                "(e.g. mv %s %s.bak), then run: ./familia sync. "
                "If this was left by a leftover git submodule/gitlink, "
                "familia pins are not submodules — see pins.txt."
                % (c["path"], c["path"], c["path"])
            )
            continue
        c["have"] = head(c["path"])
        if HEX.fullmatch(p["rev"]) and c["have"] and c["have"].startswith(p["rev"]):
            c["want"] = c["have"]
            c["state"] = c["state"] or "ok"
            continue
        c["want"] = resolve(c["path"], p["rev"])
        if c["want"] and c["want"] == c["have"]:
            c["state"] = c["state"] or "ok"
            continue
        c["state"] = "move" if c["want"] else "fetch"
        # Submodule state is ignored: our own llama.cpp patches live there (familia #181 U10).
        dirty = git(c["path"], "status", "--porcelain", "--ignore-submodules=all").stdout.strip()
        if dirty:
            n = len(dirty.splitlines())
            if AUTOSTASH:
                c["stash"] = n
            else:
                c["state"], c["note"] = "refuse", ("%d local change%s in %s (--no-stash given); commit or stash "
                                                   "them, or sync without --no-stash"
                                                   % (n, "" if n == 1 else "s", c["path"]))
                continue
        if c["have"] and git(c["path"], "symbolic-ref", "-q", "HEAD").returncode:
            on_ref = git(c["path"], "for-each-ref", "--count=1", "--contains", c["have"], "--format=x",
                         "refs/heads", "refs/remotes", "refs/tags").stdout.strip()
            if not on_ref:
                c["state"], c["note"] = "refuse", ("HEAD %s of %s is on no branch; save it first "
                                                   "(git -C %s branch keep-%s)" % (short(c["have"]), c["path"],
                                                                                   c["path"], short(c["have"])))
    return out


def describe(c):
    n, have, pin = c["name"], short(c["have"]), short(c["rev"])
    s = c["state"]
    if s == "ok":
        return "%-30s %s  in sync" % (n, have)
    if s == "skip":
        return "%-30s -        not synced: %s" % (n, c["note"])
    if s == "clone":
        if c.get("replace_placeholder"):
            return "%-30s placeholder -> %s  replace empty dir, clone %s" % (n, pin, c["url"])
        return "%-30s missing -> %s  clone %s" % (n, pin, c["url"])
    if s == "link":
        return "%-30s use sibling %s (%s -> %s)" % (n, c["sibling"], have, pin)
    if s == "move":
        return "%-30s %s -> %s  checkout (commit is here; no network)" % (n, have, pin)
    if s == "fetch":
        return "%-30s %s -> %s  fetch the pin from %s, then checkout" % (n, have, pin, c["url"])
    return "%-30s %s  REFUSED: %s" % (n, have, c["note"])


def fetch(path, url, rev):
    for args in (["fetch", "-q", "--no-tags", url, rev], ["fetch", "-q", url, "+refs/heads/*:refs/remotes/origin/*"]):
        if git(path, *args).returncode == 0:
            want = resolve(path, rev)
            if not want and not HEX.fullmatch(rev):
                fh = git(path, "rev-parse", "-q", "--verify", "FETCH_HEAD^{commit}").stdout.strip()
                want = fh or None
            if want:
                return want
    return None


class Lock:
    def __init__(self, root):
        d = os.path.join(root, ".cache")
        os.makedirs(d, exist_ok=True)
        self.fh = open(os.path.join(d, "sync.lock"), "a+")

    def __enter__(self):
        try:
            import fcntl
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        except ImportError:  # Windows
            import msvcrt
            self.fh.seek(0)
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_LOCK, 1)
        return self

    def __exit__(self, *a):
        self.fh.close()


def apply(root, comps, quiet):
    todo = [c for c in comps if c["state"] in ("clone", "link", "move", "fetch")]
    # Phase 1: get every missing commit; nothing is checked out yet.
    temps = []
    try:
        for c in todo:
            if c["state"] == "clone":
                tmp = tempfile.mkdtemp(prefix=os.path.basename(c["path"]) + ".sync-tmp-",
                                       dir=os.path.dirname(c["path"]))
                temps.append(tmp)
                say("cloning %s from %s" % (c["name"], c["url"]))
                result = git(root, "clone", "-q", "--no-checkout", c["url"], tmp)
                if result.returncode:
                    raise RuntimeError("could not clone %s from %s: %s" %
                                       (c["name"], c["url"], (result.stderr or result.stdout).strip()))
                c["work"] = tmp
                c["want"] = resolve(tmp, c["rev"]) or fetch(tmp, c["url"], c["rev"])
            else:
                c["work"] = c["path"]
                if not c["want"]:
                    if not quiet:
                        say("fetching pin %s@%s" % (c["name"], short(c["rev"])))
                    c["want"] = fetch(c["path"], c["url"], c["rev"])
            if not c["want"]:
                raise RuntimeError("pin %s@%s is not in %s (network down, or the commit is gone)"
                                   % (c["name"], c["rev"], c["url"]))
    except (RuntimeError, OSError) as e:
        for t in temps:
            shutil.rmtree(t, ignore_errors=True)
        say("FAILED: %s. Nothing was changed." % e)
        return 1
    # Phase 2: check out every pin; put back the ones already moved if any fails.
    done = []
    try:
        for c in todo:
            if c.get("stash") and c["state"] in ("move", "fetch"):
                c["stash_sha"] = stash_push(c["work"], c["name"], c["want"])
                if not quiet:
                    say("saved %d local change(s) in %s to the stash; putting them back after the move"
                        % (c["stash"], c["name"]))
            r = git(c["work"], "-c", "advice.detachedHead=false", "checkout", "-q", c["want"])
            now = head(c["work"])
            if r.returncode or now != c["want"]:
                raise RuntimeError("checkout of %s@%s failed: %s" % (c["name"], short(c["want"]),
                                                                    (r.stderr or "HEAD did not move").strip()))
            done.append(c)
        for c in todo:
            if c["state"] == "clone":
                if c.get("replace_placeholder") and os.path.lexists(c["path"]):
                    if os.path.isdir(c["path"]) and not os.path.islink(c["path"]):
                        shutil.rmtree(c["path"])
                    else:
                        os.unlink(c["path"])
                os.rename(c["work"], c["path"])
            elif c["state"] == "link":
                os.symlink(c["sibling"], os.path.join(root, c["name"]))
    except (RuntimeError, OSError) as e:
        for c in done:
            if c["state"] in ("move", "fetch", "link") and c["have"]:
                git(c["work"], "-c", "advice.detachedHead=false", "checkout", "-q", c["have"])
        for c in todo:
            if c.get("stash_sha"):
                stash_pop(c["work"], c["name"], c["stash_sha"])
        for t in temps:
            shutil.rmtree(t, ignore_errors=True)
        say("FAILED: %s. Parts already moved were put back." % e)
        return 1
    for c in todo:
        if c.get("stash_sha"):
            if stash_pop(c["work"], c["name"], c["stash_sha"]) and not quiet:
                say("your local changes in %s are back in place" % c["name"])
    for c in todo:
        verb = {"clone": "cloned", "link": "linked sibling", "move": "moved", "fetch": "fetched and moved"}[c["state"]]
        if c["state"] == "clone" and c.get("replace_placeholder"):
            verb = "replaced placeholder and cloned"
        say("%s %s %s -> %s" % (verb, c["name"], short(c["have"]), short(c["want"])))
    return 0


def license_gate(root, mode):
    lic = os.path.join(root, "scripts", "licenses.py")
    if mode == "off" or not os.path.isfile(lic):
        return 0
    if subprocess.run([sys.executable, lic, "check", "--quiet"], cwd=root).returncode == 0:
        return 0
    if mode == "warn":
        say("note: the licenses of your selection changed or are not accepted yet; "
            "review them before running anything: python3 scripts/licenses.py review")
        return 0
    say("a part brought in new or changed licenses; reviewing them (docs/licenses.md)")
    if subprocess.run([sys.executable, lic, "gate"], cwd=root).returncode:
        say("the parts are synced, but their licenses are not accepted; nothing should run until you "
            "review them: python3 scripts/licenses.py review")
        return 4
    return 0


def install_hooks(root):
    # Hooks are shared across worktrees; install into the common git dir.
    g = git_dir(root)
    if not g:
        say("%s is not a git checkout; no hooks installed" % root)
        return 1
    common = g
    cd = os.path.join(g, "commondir")
    if os.path.isfile(cd):
        try:
            with open(cd, encoding="utf-8") as fh:
                rel = fh.read().strip()
            if rel:
                common = os.path.normpath(os.path.join(g, rel))
        except OSError:
            pass
    hooks = os.path.join(common, "hooks")
    os.makedirs(hooks, exist_ok=True)
    # post-checkout gets prev_head new_head flag(1=branch,0=file). File checkouts
    # must not sync: with a leaked GIT_DIR they used to move familia HEAD through
    # each pin (#111). Linked worktrees skip auto-sync by default (#108/#111);
    # opt in with FAMILIA_SYNC=1 or run ./familia sync.
    body = ("#!/bin/sh\n%s\n# After git pull / merge / rebase of familia: pins.txt may have changed.\n"
            "[ \"${FAMILIA_SYNC:-1}\" = 0 ] && exit 0\n"
            "# post-checkout only: skip file checkouts (3rd arg is 0). File checkouts\n"
            "# used to fire sync with a leaked GIT_DIR and move familia HEAD (#111).\n"
            "case \"$0\" in\n"
            "  */post-checkout)\n"
            "    [ \"$3\" = \"1\" ] || exit 0\n"
            "    ;;\n"
            "esac\n"
            "# Resolve root while hook GIT_DIR is still set, then drop repo bindings\n"
            "# so child git -C <pin> cannot operate on familia itself (#111).\n"
            "root=$(git rev-parse --show-toplevel) || exit 0\n"
            "unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY \\\n"
            "  GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR GIT_PREFIX\n"
            "# Linked worktrees (git worktree add): skip pin sync by default (#108).\n"
            "# Opt in: FAMILIA_SYNC=1, or sync explicitly: ./familia sync\n"
            "if [ -f \"$root/.git\" ]; then\n"
            "  case \"${FAMILIA_SYNC-}\" in\n"
            "    1) ;;\n"
            "    *) echo \"familia: linked worktree — skipped pin sync "
            "(set FAMILIA_SYNC=1 or run: ./familia sync)\" >&2; exit 0 ;;\n"
            "  esac\n"
            "fi\n"
            "[ -f \"$root/scripts/sync_pins.py\" ] || exit 0\n"
            "PY=${PYTHON:-python3}; command -v \"$PY\" >/dev/null 2>&1 || PY=python\n"
            "\"$PY\" \"$root/scripts/sync_pins.py\" --root \"$root\" --quiet --license-gate warn || "
            "echo 'familia: the pinned parts are NOT in sync; see above, then run: ./familia sync' >&2\n"
            "exit 0\n" % HOOK_MARK)
    rc = 0
    for name in ("post-merge", "post-rewrite", "post-checkout"):
        p = os.path.join(hooks, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8", errors="replace") as fh:
                if HOOK_MARK not in fh.read():
                    say("left your own %s hook alone; add this line to it: python3 scripts/sync_pins.py --quiet" % p)
                    rc = 0
                    continue
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body)
        os.chmod(p, 0o755)
    return rc


def do_update(root, rest, dry, branch=None):
    """Update familia itself (fast-forward only), then sync with the selected branch's pins.txt."""
    if branch and git(root, "check-ref-format", "--branch", branch).returncode:
        say("invalid branch name %r" % branch)
        return 2
    if dry:
        if branch:
            print("familia update: dry run; would fetch origin/%s, switch this checkout to track it, "
                  "fast-forward only, then sync the pins" % branch)
        else:
            print("familia update: dry run; would run: git -C %s pull --ff-only --autostash, then sync the pins" % root)
        print("familia update: the pins as they are now (pins.txt can change with the pull):")
        return main(rest)
    before = git(root, "rev-parse", "HEAD").stdout.strip()
    if branch:
        r = subprocess.run(["git", "-C", root, "fetch", "origin",
                            "+refs/heads/%s:refs/remotes/origin/%s" % (branch, branch)], env=git_env())
        if r.returncode:
            say("could not fetch origin/%s; nothing was synced. See: git -C %s status" % (branch, root))
            return 1
        exists = git(root, "show-ref", "--verify", "--quiet", "refs/heads/" + branch).returncode == 0
        if exists:
            r = subprocess.run(["git", "-C", root, "switch", branch], env=git_env())
        else:
            r = subprocess.run(["git", "-C", root, "switch", "--track", "-c", branch,
                                "origin/" + branch], env=git_env())
        if r.returncode:
            say("could not switch to %s (check for local changes or branch conflicts); nothing was synced. "
                "See: git -C %s status" % (branch, root))
            return 1
        r = subprocess.run(["git", "-C", root, "branch", "--set-upstream-to=origin/" + branch, branch],
                           env=git_env())
        if r.returncode:
            say("could not set %s to track origin/%s; nothing was synced" % (branch, branch))
            return 1
        r = subprocess.run(["git", "-C", root, "merge", "--ff-only", "--autostash", "origin/" + branch], env=git_env())
    else:
        r = subprocess.run(["git", "-C", root, "pull", "--ff-only", "--autostash"], env=git_env())
    if r.returncode:
        say("git update failed (local commits or changes may prevent a fast-forward); nothing was synced. "
            "See: git -C %s status" % root)
        return 1
    after = git(root, "rev-parse", "HEAD").stdout.strip()
    if before != after:
        say("familia %s -> %s" % (short(before), short(after)))
    # Run the sync from the updated checkout: sync_pins.py itself may have changed.
    env = git_env()
    env.pop("FAMILIA_SYNC_DONE", None)
    return subprocess.run([sys.executable, os.path.join(root, "scripts", "sync_pins.py"), "--root", root] + rest,
                          env=env).returncode


def main(argv):
    global AUTOSTASH
    root = os.path.dirname(HERE)
    dry = auto = quiet = hooks = check = update = False
    branch = None
    gate = "enforce"
    pin_names = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--help"):
            print(__doc__.strip())
            return 0
        elif a in ("--dry-run", "-n"):
            dry = True
        elif a in ("--force", "--stash"):
            AUTOSTASH = True
        elif a == "--no-stash":
            AUTOSTASH = False
        elif a == "--auto":
            auto = True
        elif a in ("--quiet", "-q"):
            quiet = True
        elif a == "--install-hooks":
            hooks = True
        elif a == "--check":
            check = True
        elif a == "--update":
            update = True
        elif a == "--branch" and i + 1 < len(argv):
            i += 1
            branch = argv[i]
        elif a in ("--license-gate", "--root") and i + 1 < len(argv):
            i += 1
            if a == "--root":
                root = os.path.abspath(argv[i])
            else:
                gate = argv[i]
        elif a.startswith("--license-gate="):
            gate = a.split("=", 1)[1]
        elif a.startswith("--root="):
            root = os.path.abspath(a.split("=", 1)[1])
        elif a == "--pin" and i + 1 < len(argv):
            i += 1
            pin_names.append(argv[i])
        elif a.startswith("--pin="):
            pin_names.append(a.split("=", 1)[1])
        else:
            say("unknown option '%s'. Try: scripts/sync_pins.py --help" % a)
            return 2
        i += 1
    if gate not in ("enforce", "warn", "off"):
        say("--license-gate takes enforce, warn or off")
        return 2
    if hooks:
        return install_hooks(root)
    if update or branch is not None:
        rest = []
        i = 0
        while i < len(argv):
            if argv[i] == "--branch":
                i += 2
                continue
            if argv[i] != "--update":
                rest.append(argv[i])
            i += 1
        return do_update(root, rest, dry, branch)
    if os.environ.get("FAMILIA_SYNC", "1") == "0":
        say("skipped (FAMILIA_SYNC=0); the pinned parts may be behind pins.txt")
        return 0
    # Linked worktrees: automatic sync is opt-in (FAMILIA_SYNC=1). Explicit
    # `./familia sync` / scripts/sync_pins.py without --auto still runs (#108).
    if auto and is_linked_worktree(root) and os.environ.get("FAMILIA_SYNC") != "1":
        say("linked worktree — skipped pin sync (set FAMILIA_SYNC=1 or run: ./familia sync)")
        return 0
    if auto and os.path.normcase(os.environ.get("FAMILIA_SYNC_DONE", "")) == os.path.normcase(root):
        return 0
    all_pins = read_pins(root)
    if pin_names:
        want = set(pin_names)
        pins = [p for p in all_pins if p["name"] in want]
        missing = want - {p["name"] for p in pins}
        if missing:
            say("unknown --pin name(s): %s (see pins.txt)" % ", ".join(sorted(missing)))
            return 2
    else:
        pins = all_pins
    try:
        return run(root, argv, pins=pins, dry=dry, auto=auto, quiet=quiet, check=check, gate=gate,
                   include_ondemand=bool(pin_names))
    except FileNotFoundError:
        say("git is needed to sync the pinned parts (Debian/Ubuntu: sudo apt install git; Termux: pkg install git; "
            "Windows: https://git-scm.com). Nothing was changed.")
        return 1


def run(root, argv, pins, dry, auto, quiet, check, gate, include_ondemand=False):
    comps = plan(root, pins, requested_engines(root), include_ondemand=include_ondemand)
    changes = [c for c in comps if c["state"] not in ("ok", "skip")]
    if check:
        for c in changes if not quiet else ():
            say(describe(c))
        return 1 if changes else 0
    if dry:
        print("familia sync: dry run; nothing changes (pins.txt in %s)" % root)
        for c in comps:
            print("  " + describe(c))
        n = {s: sum(1 for c in comps if c["state"] == s) for s in ("ok", "move", "fetch", "clone", "link", "refuse")}
        if n["refuse"]:
            print("familia sync: would REFUSE (nothing would move): %d part(s) need you first" % n["refuse"])
            return 3
        print("familia sync: would move %d, fetch %d, clone %d, link %d; %d already in sync."
              % (n["move"], n["fetch"], n["clone"], n["link"], n["ok"]))
        return 0
    if not changes:
        if not (auto or quiet):
            say("all %d pinned parts are at their pins" % sum(1 for c in comps if c["state"] == "ok"))
        return 0
    refused = [c for c in changes if c["state"] == "refuse"]
    if refused:
        for c in refused:
            say("REFUSED %s: %s" % (c["name"], c["note"]))
        say("nothing was moved (the parts are kept in step together). Then run: ./familia sync")
        return 3
    with Lock(root):
        comps = plan(root, pins, requested_engines(root))  # again, under the lock
        if any(c["state"] == "refuse" for c in comps):
            return main(argv)
        rc = apply(root, comps, quiet)
    if rc:
        return rc
    if any(c["state"] not in ("ok", "skip") for c in comps):
        return license_gate(root, gate)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
