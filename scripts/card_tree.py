#!/usr/bin/env python3
"""card_tree.py: walk a Hugging Face model's whole card tree (stdlib only).

  card_tree.py REPO[@REV]            walk and print the summary (JSON with --json)
  card_tree.py REPO[@REV] --record DIR   also save the API replies and small card files as
                                     fixtures (DIR/ORG--NAME/REV/...), for tests

Follows base_model / base_model_relation (quantized, finetune, adapter, merge) from the model
up to the root, every hop pinned to a commit sha, with a cycle guard and a depth limit.
From each hop's card (README, front matter), generation_config.json, config.json and
tokenizer_config.json it collects license, sampling, chat template, context, architecture,
minimum llama.cpp build and companion files (PLE/n-gram table, mmproj, LoRA, MTP, shards).
The nearest (most derived) card wins; ancestors only fill gaps; every field records the
repo@rev that supplied it. add_model.py stores the result as the entry's "card_tree" and
check_cmdline() compares the cards' llama.cpp example command lines with the argv familia
generates (validate_graph.py --args). Network failures become warnings, never crashes.
"""
import html, json, os, re, shlex, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
MAX_DEPTH = 8
SMALL = ("README.md", "config.json", "generation_config.json", "tokenizer_config.json")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
RELATIONS = ("quantized", "finetune", "adapter", "merge")


def repo_id(v):
    """'org/name' from a repo id or huggingface.co URL; None otherwise."""
    if not isinstance(v, str):
        return None
    m = re.match(r"^(?:https?://huggingface\.co/)?([\w.-]+/[\w.-]+?)/?$", v.strip())
    return m.group(1) if m else None


# ---------------------------------------------------------------- sources
class LiveSource:
    """Hugging Face over HTTPS (hf_fetch, pinned)."""
    def __init__(self):
        import hf_fetch
        self.hf = hf_fetch

    def get(self, repo, rev):
        info = self.hf.repo_info(repo, rev or "main")        # HFError on failure
        sha = info["sha"]
        files = {}
        have = {s["rfilename"] for s in info.get("siblings", [])}
        for fn in SMALL:
            if fn in have:
                try:
                    with self.hf._request(self.hf.resolve_url(repo, sha, fn), timeout=30) as r:
                        files[fn] = r.read(2_000_000).decode("utf-8", "replace")
                except Exception as e:                       # a missing small file is not fatal
                    files[fn] = None
                    info.setdefault("_warnings", []).append("%s: %s" % (fn, e))
        return {"repo": repo, "revision": sha, "api": info, "files": files}


def save_fixture(root, got):
    """Write one hop as DIR/ORG--NAME/REV/{api.json, small card files}."""
    d = os.path.join(root, got["repo"].replace("/", "--"), got["revision"])
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "api.json"), "w", encoding="utf-8") as f:
        json.dump(got["api"], f, indent=1, sort_keys=True)
    for fn, t in got["files"].items():
        if t is not None:
            with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
                f.write(t)


class SnapshotSource:
    """The local hf-meta cache (hf_fetch.snapshot layout, written by --fetch / model_db)."""
    def __init__(self, root=None):
        if root is None:
            import hf_fetch
            root = hf_fetch.meta_root()
        self.root = root

    def get(self, repo, rev):
        base = os.path.join(self.root, repo.replace("/", "--"))
        if not os.path.isdir(base):
            raise OSError("%s not in the local hf-meta cache" % repo)
        revs = sorted(os.listdir(base))
        if rev and SHA_RE.match(rev) and rev not in revs:
            raise OSError("%s@%s not in the local hf-meta cache" % (repo, rev[:7]))
        pick = rev if rev in revs else revs[-1]
        d = os.path.join(base, pick)
        with open(os.path.join(d, "snapshot.json"), encoding="utf-8") as f:
            sj = json.load(f)
        sib = []
        for fn, v in sorted(sj.get("files", {}).items()):
            row = {"rfilename": fn, "size": v.get("size")}
            if v.get("sha256") and v.get("lfs"):
                row["lfs"] = {"sha256": v["sha256"], "size": v.get("size")}
            sib.append(row)
        info = {"id": sj.get("api_id") or repo, "sha": sj.get("revision") or pick, "cardData": sj.get("card_data"),
                "gguf": sj.get("gguf"), "siblings": sib, "tags": sj.get("tags"), "library_name": sj.get("library_name")}
        files = {}
        for fn in SMALL:
            p = os.path.join(d, fn)
            if os.path.isfile(p):
                with open(p, encoding="utf-8", errors="replace") as f:
                    files[fn] = f.read()
        return {"repo": repo, "revision": info["sha"], "api": info, "files": files, "cache": True}


class AutoSource:
    """Pinned sha: cache then network. main/None: network then cache (with a warning)."""
    def __init__(self, live=None, cache=None):
        self.live, self.cache = live or LiveSource(), cache or SnapshotSource()

    def get(self, repo, rev):
        order = (self.cache, self.live) if rev and SHA_RE.match(rev) else (self.live, self.cache)
        err = None
        for src in order:
            try:
                got = src.get(repo, rev)
                if src is self.cache and not (rev and SHA_RE.match(rev)):
                    got["api"].setdefault("_warnings", []).append("%s: network unavailable (%s); used the local cache" % (repo, err))
                return got
            except Exception as e:
                err = e if err is None else "%s; %s" % (err, e)
        raise OSError(str(err))


class FixtureSource:
    """Recorded replies: DIR/ORG--NAME/REV/{api.json,README.md,...}; REV may be any (first dir wins)."""
    def __init__(self, root):
        self.root = root

    def get(self, repo, rev):
        base = os.path.join(self.root, repo.replace("/", "--"))
        if not os.path.isdir(base):
            raise OSError("no fixture for %s" % repo)
        revs = sorted(os.listdir(base))
        pick = rev if rev in revs else revs[0]
        d = os.path.join(base, pick)
        with open(os.path.join(d, "api.json"), encoding="utf-8") as f:
            info = json.load(f)
        files = {}
        for fn in SMALL:
            p = os.path.join(d, fn)
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    files[fn] = f.read()
        return {"repo": repo, "revision": info.get("sha") or pick, "api": info, "files": files}


# ---------------------------------------------------------------- one hop
def _jload(t):
    try:
        return json.loads(t) if t else None
    except ValueError:
        return None


def _as_list(v):
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]


def _hop(got, relation, depth, parent):
    import add_model as am
    api, files = got["api"], got["files"]
    where = "%s@%s" % (got["repo"], got["revision"][:7])
    readme = files.get("README.md") or ""
    fm, body, first = am.split_card(readme) if readme else ({}, "", 1)
    cd = api.get("cardData") or {}
    scan = am.scan_card_body(body, first, "README.md@" + got["revision"][:7]) if body else None
    if scan is not None:        # cards written as HTML keep their examples in <pre> blocks, not fences
        for pm in re.finditer(r"(?is)<pre[^>]*>(.*?)</pre>", body):
            ln = first + body.count("\n", 0, pm.start())
            txt = html.unescape(re.sub(r"(?s)<[^>]+>", "", pm.group(1)))
            scan["commands"] += am._commands_in_block(txt.splitlines(), ln, "README.md@" + got["revision"][:7])
    gen = _jload(files.get("generation_config.json"))
    cfg = _jload(files.get("config.json"))
    tok = _jload(files.get("tokenizer_config.json"))
    sib = {s["rfilename"]: s for s in api.get("siblings", [])}
    lic = {k: (cd.get(k) if cd.get(k) is not None else fm.get(k)) for k in ("license", "license_name", "license_link")}
    sampling, ssrc = {}, None
    for s in (scan or {}).get("sets", []):
        if s["kind"] == "recommended" and len(s["params"]) >= len(sampling):
            sampling, ssrc = dict(s["params"]), s["source"]
    if not sampling and gen:
        sampling = am.gen_config_params(gen)
        ssrc = "generation_config.json@" + got["revision"][:7] if sampling else None
    tmpl = None
    if tok and tok.get("chat_template"):
        tmpl = "tokenizer_config.json chat_template (%d chars)" % len(str(tok["chat_template"]))
    elif "chat_template.jinja" in sib:
        tmpl = "chat_template.jinja"
    arch = None
    if isinstance(cfg, dict):
        arch = {"model_type": cfg.get("model_type"), "architectures": cfg.get("architectures")}
        ctx = cfg.get("max_position_embeddings") or (cfg.get("text_config") or {}).get("max_position_embeddings")
    else:
        ctx = None
    gg = api.get("gguf") or {}
    if gg.get("architecture"):
        arch = dict(arch or {}, gguf_architecture=gg["architecture"])
    ctx = ctx or gg.get("context_length") or (scan or {}).get("ctx")
    rel = cd.get("base_model_relation") or fm.get("base_model_relation") or relation
    bases = [repo_id(b) for b in _as_list(cd.get("base_model") or fm.get("base_model"))]
    if not any(bases) and readme:
        m = re.search(r"(?i)(?:quantized|quantised|finetuned|fine-tuned) (?:version )?(?:of|from) \[?([\w.-]+/[\w.-]+)\]?", readme)
        bases = [m.group(1)] if m else []
    cmds = [dict(c, repo=where) for c in (scan or {}).get("commands", [])][:40]
    return {"repo": got["repo"], "revision": got["revision"], "depth": depth, "via": parent, "relation": rel,
            "bases": [b for b in bases if b], "license": {k: v for k, v in lic.items() if v},
            "sampling": sampling or None, "sampling_source": ssrc, "chat_template": tmpl,
            "thinking_notes": [n["text"][:200] for n in (scan or {}).get("notes", [])
                               if re.search(r"(?i)think|reasoning", n["text"])][:4],
            "ctx": ctx, "arch": arch, "min_llama_cpp": _min_build(readme, where),
            "commands": cmds,
            "companions": _companions(api, readme, where), "readme_len": len(readme),
            "warnings": api.get("_warnings", []), "_where": where}


BUILD_RES = (re.compile(r"(?i)llama\.cpp[^\n]{0,80}?\b(?:build\s*)?(b\d{4,6})\b"),
             re.compile(r"(?i)\b(b\d{4,6})\b[^\n]{0,40}(?:or newer|or later|and newer|\+)"),
             re.compile(r"(?i)(?:requires?|needs?|minimum|>=)[^\n]{0,40}?\b(b\d{4,6})\b"))


def _min_build(text, where):
    best = None
    for rx in BUILD_RES:
        for m in rx.finditer(text or ""):
            n = int(m.group(1)[1:])
            if best is None or n > best[0]:
                best = (n, "b%d" % n, where)
    return {"build": best[1], "source": best[2]} if best else None


COMPANION_RES = (("ple", re.compile(r"(?i)(?:^|[-_./])(ple|ngram|n-gram|per[-_]layer)")),
                 ("mmproj", re.compile(r"(?i)mmproj")), ("lora", re.compile(r"(?i)lora")),
                 ("mtp", re.compile(r"(?i)(?:^|[-_./])mtp")))
SPLIT_RE = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$")


def _comp_row(kind, name, s, where, how):
    lfs = s.get("lfs") or {}
    return {"kind": kind, "file": name, "bytes": s.get("size") or lfs.get("size"), "sha256": lfs.get("sha256"),
            "found": how, "source": where}


def _companions(api, readme, where):
    out, sib = [], api.get("siblings", [])
    for s in sib:
        n = s["rfilename"]
        m = SPLIT_RE.match(n)
        if m and m.group(2) != "00001":
            out.append(_comp_row("shard", n, s, where, "split shard"))
            continue
        base = os.path.basename(n)
        if m:
            continue
        for kind, rx in COMPANION_RES:
            if rx.search(base) and (n.endswith((".gguf", ".patch", ".bin", ".safetensors", ".json")) or kind == "lora"):
                out.append(_comp_row(kind, n, s, where, "repo file"))
                break
    seen = set()
    for m in re.finditer(r"huggingface\.co/([\w.-]+/[\w.-]+)", readme or ""):
        line = readme[max(0, readme.rfind("\n", 0, m.start())):readme.find("\n", m.end())]
        for kind, rx in COMPANION_RES:
            if rx.search(line) and (kind, m.group(1)) not in seen and m.group(1) != api.get("id"):
                seen.add((kind, m.group(1)))
                out.append({"kind": kind, "repo": m.group(1), "found": "card link", "source": where,
                            "context": line.strip()[:160]})
    names = {x["rfilename"] for x in sib}
    for m in re.finditer(r"([\w.-]+-(0000[2-9])-of-(\d{5})\.gguf)", readme or ""):
        n = m.group(1)
        if n in names or any(c.get("file") == n for c in out):
            continue
        near = readme[max(0, m.start() - 160):m.end() + 160]
        gb = re.search(r"(\d+(?:\.\d+)?)\s*GB", near)
        out.append({"kind": "ple" if "--ple" in readme else "shard", "file": n, "found": "card text (not in this repo)",
                    "bytes_approx": int(float(gb.group(1)) * 1e9) if gb else None, "source": where})
    if re.search(r"--ple\b", readme or "") and not any(c["kind"] == "ple" for c in out):
        out.append({"kind": "ple", "found": "card mentions --ple", "source": where})
    return out


# ---------------------------------------------------------------- the walk
def walk(repo, rev=None, source=None, max_depth=MAX_DEPTH):
    """-> {"chain": [hop, ...] nearest first, "warnings": [...]}. Never raises on network trouble."""
    source = source or AutoSource()
    chain, warnings, seen = [], [], set()
    queue = [(repo, rev, None, "model", 0)]
    while queue:
        r, v, parent, rel, depth = queue.pop(0)
        if r in seen:
            warnings.append("cycle: %s already visited (reached again from %s); not followed" % (r, parent))
            continue
        seen.add(r)
        if depth > max_depth:
            warnings.append("depth limit %d reached at %s; ancestors above it not followed" % (max_depth, r))
            continue
        try:
            got = source.get(r, v)
        except Exception as e:
            warnings.append("%s%s: card not read (%s)" % (r, "@" + v[:7] if v else "", e))
            continue
        hop = _hop(got, rel, depth, parent)
        warnings += hop.pop("warnings")
        chain.append(hop)
        for b in hop["bases"]:
            queue.append((b, None, r, hop["relation"] or "base", depth + 1))
    if not chain:
        warnings.append("card tree: nothing could be read for %s" % repo)
    return {"chain": chain, "warnings": warnings}


def resolve(tree):
    """Nearest card wins, ancestors fill gaps; every value keeps its repo@rev."""
    chain = tree["chain"]
    fields = {}

    def put(name, hops_val):
        for hop in chain:
            v = hops_val(hop)
            if v not in (None, {}, [], ""):
                fields[name] = {"value": v, "source": hop["_where"]}
                return
    put("sampling", lambda h: h["sampling"])
    put("chat_template", lambda h: h["chat_template"])
    put("ctx", lambda h: h["ctx"])
    put("arch", lambda h: h["arch"])
    put("min_llama_cpp", lambda h: h["min_llama_cpp"] and h["min_llama_cpp"]["build"])
    put("thinking_notes", lambda h: h["thinking_notes"])
    sampling = {}
    for hop in reversed(chain):           # per-parameter: ancestors first, nearer cards overwrite
        for k, v in (hop["sampling"] or {}).items():
            sampling[k] = {"value": v, "source": hop["sampling_source"] or hop["_where"]}
    if sampling:
        fields["sampling_by_param"] = sampling
    comps, seen = [], set()
    for hop in chain:
        for c in hop["companions"]:
            key = (c["kind"], c.get("file") or c.get("repo"))
            if key not in seen:
                seen.add(key)
                comps.append(c)
    required = []
    if any(c["kind"] == "ple" for c in comps):
        required.append({"kind": "ple", "why": "the card names a per-layer/n-gram table loaded with --ple"})
    if any(c["kind"] == "shard" for c in comps):
        required.append({"kind": "shards", "why": "split GGUF: every shard must sit next to shard 1"})
    return {"chain": [dict({k: h[k] for k in ("repo", "revision", "relation", "depth", "via")}, license=h["license"])
                      for h in chain],
            "root": chain[-1]["repo"] if chain else None, "fields": fields,
            "companions": comps, "required": required, "warnings": tree["warnings"],
            "commands": [c for h in chain for c in h["commands"]]}


# ---------------------------------------------------------------- command-line check
CANON = {"--temperature": "--temp", "--repetition-penalty": "--repeat-penalty", "--flash-attn": "-fa",
         "--ctx-size": "-c", "--n-gpu-layers": "-ngl", "--gpu-layers": "-ngl", "--threads": "-t",
         "--override-tensor": "-ot", "--model": "-m", "--parallel": "-np", "--cache-type-k": "-ctk",
         "--cache-type-v": "-ctv", "--batch-size": "-b", "--ubatch-size": "-ub", "--hf-repo": "-hf",
         "--model-draft": "-md", "--split-mode": "-sm", "--main-gpu": "-mg", "--tensor-split": "-ts",
         "--no-mmap": "--no-mmap", "--n-predict": "-n", "--alias": "-a", "--prompt": "-p", "--file": "-f",
         "--threads-batch": "-tb", "--chat-template-kwargs": "--chat-template-kwargs", "--jinja": "--jinja",
         "--device": "-dev", "--system-prompt": "-sys", "--conversation": "-cnv", "--interactive": "-i"}
HOST = {"-m", "-hf", "-hff", "--hf-file", "--host", "--port", "-ngl", "-t", "-tb", "-sm", "-mg", "-ts", "-dev",
        "--mlock", "--no-mmap", "--mmap", "-a", "--api-key", "--api-key-file", "-p", "-f", "-n", "-cnv", "-i", "-sys",
        "--log-file", "--log-disable", "--log-colors", "--verbose", "-v", "--no-warmup", "--numa", "-b", "-ub",
        "--ssl-key-file", "--ssl-cert-file", "-md", "-ngld", "--no-display-prompt", "--simple-io", "-st", "-r",
        "--threads-http", "--no-op-offload", "-lm", "--prio", "--cpu-mask", "--cpu-range", "-fit", "--fit",
        "-kvu", "--kv-unified", "--cache-ram", "--slot-save-path", "--metrics", "--slots", "--no-webui", "-cb",
        "-np", "-dio", "--direct-io", "--no-direct-io", "--no-mmproj-offload", "--context-shift"}
IMPORTANT = {"--ple", "-ot", "--jinja", "--temp", "--top-p", "--top-k", "--min-p", "--repeat-penalty",
             "--presence-penalty", "--frequency-penalty", "--repeat-last-n", "--dry-multiplier", "-fa", "-c",
             "--chat-template", "--chat-template-file",
             "--chat-template-kwargs",
             "--rope-scaling", "--rope-scale", "--yarn-orig-ctx", "--rope-freq-base", "--swa-full",
             "--override-kv", "--cpu-moe", "--n-cpu-moe", "-cmoe", "-ncmoe", "--grammar", "--samplers", "--xtc-probability"}
IMPORTANT_PREFIX = ("--spec-", "--draft")
PATHY = {"--ple", "--mmproj", "--lora", "--lora-scaled", "-md"}
TOOLS = ("llama-server", "llama-cli", "llama-mtmd-cli", "llama-perplexity", "llama-run", "llama-bench")
NOVAL = {"--jinja", "--swa-full", "--no-mmap", "--mlock", "-cnv", "-i", "--cpu-moe", "-cmoe", "--no-warmup", "-v",
         "--verbose", "--metrics", "--no-webui", "--context-shift", "--no-context-shift", "-kvu", "--simple-io",
         "--no-display-prompt", "-cb", "--direct-io", "--no-direct-io", "--mmap", "--flash-attn-off"}


def parse_flags(cmd):
    """{canonical flag: value|True} from one command line string; None if not a llama.cpp tool."""
    try:
        t = shlex.split(cmd)
    except ValueError:
        t = cmd.split()
    t = [x for x in t if x not in ("\\", "&")]
    i = next((k for k, x in enumerate(t) if os.path.basename(x) in TOOLS), None)
    if i is None:
        return None
    out, t = {}, t[i + 1:]
    k = 0
    while k < len(t):
        x = t[k]
        k += 1
        if not x.startswith("-") or re.fullmatch(r"-\d+(\.\d+)?", x):
            continue
        if "=" in x and x.startswith("--"):
            x, v = x.split("=", 1)
        else:
            v = True
            if x not in NOVAL and k < len(t) and (not t[k].startswith("-") or re.fullmatch(r"-\d+(\.\d+)?", t[k])):
                v, k = t[k], k + 1
        out.setdefault(CANON.get(x, x), v)
    return out


def _same(a, b, flag=None):
    if flag in PATHY and a is not True and b is not True:
        a, b = os.path.basename(str(a)), os.path.basename(str(b))
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        pass
    if a is True or b is True:
        return a is True and b is True
    return re.sub(r"\s+", "", str(a)).lower() == re.sub(r"\s+", "", str(b)).lower()


def check_cmdline(commands, argv):
    """Compare card example commands (nearest card first; each flag is judged by the nearest
    card that shows it) with the argv familia generates. -> dict of lists."""
    mine = parse_flags("llama-server " + " ".join(shlex.quote(a) for a in argv[1:] if True)) if argv else {}
    ref = {}
    for c in commands:
        fl = parse_flags(c["command"])
        if fl is None:
            continue
        for k, v in fl.items():
            ref.setdefault(k, (v, c.get("source"), c.get("repo")))
    res = {"missing": [], "missing_minor": [], "differs": [], "satisfied": [], "host": [], "commands_seen": len(commands)}
    for k, (v, src, repo) in sorted(ref.items()):
        row = {"flag": k, "card_value": None if v is True else v, "source": "%s (%s)" % (src, repo)}
        if k in HOST:
            res["host"].append(row)
        elif k in mine:
            if _same(v, mine[k], k):
                res["satisfied"].append(row)
            else:
                res["differs"].append(dict(row, ours=None if mine[k] is True else mine[k]))
        else:
            res["missing" if k in IMPORTANT or k.startswith(IMPORTANT_PREFIX) else "missing_minor"].append(row)
    return res


def entry_record(res):
    """Compact form stored in the manifest entry ("card_tree")."""
    comps = [{k: v for k, v in c.items() if k != "context"} for c in res["companions"]]
    return {"chain": res["chain"], "root": res["root"],
            "fields": {k: v for k, v in res["fields"].items() if k != "thinking_notes"},
            "required": res["required"], "companions": comps[:40],
            "min_llama_cpp": (res["fields"].get("min_llama_cpp") or {}).get("value"),
            "warnings": res["warnings"] or None, "by": "scripts/card_tree.py"}


def format_check(res):
    out = ["command-line check (card examples vs generated args): %d example command(s)" % res["commands_seen"]]
    for title, key in (("MISSING (important)", "missing"), ("differs", "differs"), ("missing (minor)", "missing_minor"),
                       ("intentionally host-specific", "host"), ("satisfied", "satisfied")):
        rows = res[key]
        if rows:
            out.append("  %s: %s" % (title, ", ".join(
                "%s%s" % (r["flag"], "" if r["card_value"] is None else " " + str(r["card_value"]) +
                          (" (ours %s)" % r["ours"] if key == "differs" else "")) for r in rows)))
    return out


def summary(res):
    out = ["card tree: " + " -> ".join("%s@%s (%s)" % (h["repo"], h["revision"][:7], h["license"].get("license", "?"))
                                       for h in res["chain"])]
    for k, v in res["fields"].items():
        if k != "sampling_by_param":
            out.append("  %-14s %s   [%s]" % (k, json.dumps(v["value"])[:110], v["source"]))
    for c in res["companions"]:
        out.append("  companion %-7s %s %s%s" % (c["kind"], c.get("file") or c.get("repo"),
                   "%d bytes " % c["bytes"] if c.get("bytes") else "", "sha256 " + c["sha256"][:12] if c.get("sha256") else ""))
    for r in res["required"]:
        out.append("  REQUIRES %s: %s" % (r["kind"], r["why"]))
    for w in res["warnings"]:
        out.append("  warning: " + w)
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("spec", help="ORG/NAME[@REV]")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fixtures", help="read recorded replies from DIR instead of the network")
    ap.add_argument("--record", help="save every card read as a fixture under DIR")
    ap.add_argument("--args-file", help="file with the generated argv (validate_graph.py --args NODE output) to check")
    a = ap.parse_args(argv)
    repo, _, rev = a.spec.partition("@")
    src = FixtureSource(a.fixtures) if a.fixtures else AutoSource()
    if a.record:
        inner = src
        class Rec:
            def get(self, r, v):
                g = inner.get(r, v)
                save_fixture(a.record, g)
                return g
        src = Rec()
    res = resolve(walk(repo, rev or None, src))
    chk = None
    if a.args_file:
        with open(a.args_file, encoding="utf-8") as f:
            chk = check_cmdline(res["commands"], shlex.split(f.read()))
    if a.json:
        print(json.dumps(dict(res, check=chk), indent=1))
    else:
        print("\n".join(summary(res) + (format_check(chk) if chk else [])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
