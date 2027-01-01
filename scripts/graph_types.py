"""Typed schema for the familia declarative graph (graph.yaml, version 2).

Every section of graph.yaml is a *type* registered in TYPES.  A type is a
field spec (required fields, no defaults) plus an optional cross-check
function.  Adding a refined or new type = one TYPES entry + one checker.
See docs/graph-types.md.
"""
import ipaddress
import os
import re
import sys
from box_archetypes import HOST_KINDS, OBSOLETE_HOST_KINDS  # noqa: E402

# ---- field specs -----------------------------------------------------------
class F:
    """Field spec. kind: str|int|bool|enum|ref|refs|map|list|sha."""
    def __init__(self, kind, *, ref=None, choices=None, min=None, optional=False, nullable=False):
        self.kind, self.ref, self.choices, self.min = kind, ref, choices, min
        self.optional, self.nullable = optional, nullable

def req(kind, **kw): return F(kind, **kw)
def opt(kind, **kw): return F(kind, optional=True, **kw)

SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def check_field(g, sec, name, key, spec, val, errs):
    where = f"{sec}.{name}.{key}"
    if val is None:
        if not spec.nullable: errs.append(f"{where}: must not be null")
        return
    k = spec.kind
    if k == "int":
        if not isinstance(val, int) or isinstance(val, bool): errs.append(f"{where}: expected integer, got {val!r}")
        elif spec.min is not None and val < spec.min: errs.append(f"{where}: {val} < minimum {spec.min}")
    elif k == "str":
        if not isinstance(val, str) or not val: errs.append(f"{where}: expected non-empty string, got {val!r}")
    elif k == "bool":
        if not isinstance(val, bool): errs.append(f"{where}: expected true/false, got {val!r}")
    elif k == "enum":
        if sec == "hosts" and key == "kind" and val in OBSOLETE_HOST_KINDS:
            errs.append(f"{where}: {val!r} {OBSOLETE_HOST_KINDS[val]}")
        elif isinstance(val, (list, dict, set)) or val not in spec.choices:
            errs.append(f"{where}: {val!r} not one of {sorted(spec.choices)}")
    elif k == "sha":
        if val != "unmeasured" and not (isinstance(val, str) and SHA_RE.match(val)):
            errs.append(f"{where}: expected 64 lowercase hex chars or the literal 'unmeasured', got {val!r}")
    elif k == "list":
        if not isinstance(val, list) or not val or not all(isinstance(x, str) and x for x in val):
            errs.append(f"{where}: expected non-empty list of strings")
    elif k == "ref":
        if not isinstance(val, str): errs.append(f"{where}: expected a {spec.ref} name, got {val!r}")
        elif val not in (g.get(spec.ref) or {}): errs.append(f"{where}: no such {spec.ref} entry {val!r}")
    elif k == "noderefs":   # one name, or a non-empty fallback list of names (aliases.node)
        vals = [val] if isinstance(val, str) else val
        if not isinstance(vals, list) or not vals or not all(isinstance(v, str) for v in vals):
            errs.append(f"{where}: expected a {spec.ref} name or a non-empty list of {spec.ref} names, got {val!r}"); return
        if len(set(vals)) != len(vals): errs.append(f"{where}: duplicate entries")
        for v in vals:
            if v not in (g.get(spec.ref) or {}): errs.append(f"{where}: no such {spec.ref} entry {v!r}")
    elif k == "refs":
        if not isinstance(val, list) or not val or not all(isinstance(v, str) for v in val):
            errs.append(f"{where}: expected non-empty list of {spec.ref} names"); return
        if len(set(map(str, val))) != len(val): errs.append(f"{where}: duplicate entries")
        for v in val:
            if v not in (g.get(spec.ref) or {}): errs.append(f"{where}: no such {spec.ref} entry {v!r}")
    elif k == "any":
        pass
    elif k == "num":
        if not isinstance(val, (int, float)) or isinstance(val, bool): errs.append(f"{where}: expected number, got {val!r}")
    elif k == "strlist":
        if not isinstance(val, list) or not all(isinstance(x, str) and x for x in val): errs.append(f"{where}: expected list of strings (may be empty)")
    elif k == "gpus":
        if not isinstance(val, list): errs.append(f"{where}: expected list of GPUs ([] if none known)")
    elif k == "map":
        if not isinstance(val, dict) or not val: errs.append(f"{where}: expected non-empty mapping")
    else:
        raise AssertionError(k)

# ---- cross-checks ----------------------------------------------------------
def lookup(g, sec, key):
    """Entry `key` of section `sec`, or None (also for malformed, unhashable keys)."""
    return (g.get(sec) or {}).get(key) if isinstance(key, str) else None

# Model classes (#199): primary = heavyweight work models (share the swap pool, count toward the resident
# limit; the default, so a graph without the key behaves as before). sidecar = small router/tuner/embedder/
# classifier models: always resident, their own small RAM budget, never counted as primaries.
MODEL_CLASSES = ("primary", "sidecar")
DEFAULT_MODEL_CLASS = "primary"
DEFAULT_SIDECAR_RAM_MIB = 1024   # ~2 small Q4 models (<=1B) plus KV; override per host or by env
SIDECAR_BUDGET_ENV = "FAMILIA_SIDECAR_BUDGET_MIB"


def model_class(g, node):
    """'primary' or 'sidecar' for graph node `node` (its model's `class`; absent = primary)."""
    n = lookup(g, "nodes", node) or {}
    m = lookup(g, "models", n.get("model")) or {}
    c = m.get("class", DEFAULT_MODEL_CLASS)
    return c if c in MODEL_CLASSES else DEFAULT_MODEL_CLASS


def sidecar_budget_mib(host, env=None):
    """Sidecar RAM budget (MiB) for a host entry: hosts.<h>.sidecar_ram_mib, else FAMILIA_SIDECAR_BUDGET_MIB,
    else DEFAULT_SIDECAR_RAM_MIB."""
    v = (host or {}).get("sidecar_ram_mib")
    if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
        return v
    raw = (os.environ if env is None else env).get(SIDECAR_BUDGET_ENV)
    try:
        if raw not in (None, "") and int(raw) >= 0:
            return int(raw)
    except ValueError:
        pass
    return DEFAULT_SIDECAR_RAM_MIB


HOST_FACTS = ("os", "cpu", "threads", "ram_mib", "gpus", "reserve_ram_mib")
GPU_BACKENDS = {"cuda", "cuda-sm11-ptx", "vulkan", "sycl", "metal", "opencl", "rocm", "auto", "none"}  # auto=prefer GPU when measured; none only if truly unusable
GPU_KEYS = {"vendor", "model", "vram_mib", "backend", "backend_status", "compute_capability", "driver", "measured", "notes"}
GPU_REQUIRED = ("vendor", "model", "vram_mib", "backend", "backend_status", "measured")
WINDOWS_KEYS = ("repo_path", "models_path", "runtime_path", "startup", "wake")
WINDOWS_STARTUP = {"scheduled-task", "start.bat", "service", "manual", "tbd"}
WINDOWS_OPT_KEYS = ("start_script", "task_name", "autostart", "avx_required")  # #17

def check_host(g, name, h, errs):
    if h.get("measured") is True:
        for k in HOST_FACTS:
            if k not in h: errs.append(f"hosts.{name}: measured host missing required '{k}'")
        if h.get("kind") == "unknown": errs.append(f"hosts.{name}: measured host cannot have kind 'unknown'")
        if "reported" in h: errs.append(f"hosts.{name}: 'reported' is only for unmeasured hosts")
        if isinstance(h.get("ram_mib"), int) and isinstance(h.get("reserve_ram_mib"), int) and h["reserve_ram_mib"] >= h["ram_mib"]:
            errs.append(f"hosts.{name}: reserve_ram_mib >= ram_mib leaves nothing for nodes")
    elif h.get("measured") is False:
        for k in ("threads", "ram_mib", "vram_mib", "reserve_ram_mib"):
            if k in h: errs.append(f"hosts.{name}: '{k}' given but measured is false; record only measured facts (set measured: true)")
        rep = h.get("reported")
        if rep is not None and not (isinstance(rep, dict) and isinstance(rep.get("source"), str)):
            errs.append(f"hosts.{name}.reported: must be a mapping with a 'source' (where the unmeasured facts came from)")
    check_gpus(name, h, errs)
    win = h.get("windows")
    if h.get("os") == "windows" and not isinstance(win, dict):
        errs.append(f"hosts.{name}: os windows requires a 'windows' block ({', '.join(WINDOWS_KEYS)}; TBD allowed)")
    if win is not None:
        if h.get("os") != "windows": errs.append(f"hosts.{name}: 'windows' block requires os: windows")
        elif isinstance(win, dict):
            for k in WINDOWS_KEYS:
                if k not in win: errs.append(f"hosts.{name}.windows: missing required '{k}' (use TBD/tbd if unknown)")
            for k in win:
                if k not in WINDOWS_KEYS + WINDOWS_OPT_KEYS: errs.append(f"hosts.{name}.windows: unknown field {k!r}")
            if "startup" in win and win["startup"] not in WINDOWS_STARTUP:
                errs.append(f"hosts.{name}.windows.startup: {win['startup']!r} not one of {sorted(WINDOWS_STARTUP)}")
            for k in ("autostart", "avx_required"):
                if k in win and not isinstance(win[k], bool): errs.append(f"hosts.{name}.windows.{k}: expected true/false")
            st = win.get("startup")
            if st in ("start.bat", "scheduled-task") and not win.get("start_script"):
                errs.append(f"hosts.{name}.windows: startup {st} needs start_script")
            if st == "scheduled-task" and not win.get("task_name"):
                errs.append(f"hosts.{name}.windows: startup scheduled-task needs task_name")
            if win.get("autostart") is True and st != "scheduled-task":
                errs.append(f"hosts.{name}.windows: autostart true needs startup scheduled-task (opt-in via install-task.ps1 -Install)")

def check_gpus(name, h, errs):
    gpus = h.get("gpus")
    if not isinstance(gpus, list): return
    for i, gp in enumerate(gpus):
        w = f"hosts.{name}.gpus[{i}]"
        if not isinstance(gp, dict): errs.append(f"{w}: expected mapping"); continue
        for k in GPU_REQUIRED:
            if k not in gp: errs.append(f"{w}: missing required '{k}' (null allowed where unknown)")
        for k in gp:
            if k not in GPU_KEYS: errs.append(f"{w}: unknown field {k!r}")
        if gp.get("backend") not in GPU_BACKENDS: errs.append(f"{w}.backend: {gp.get('backend')!r} not one of {sorted(GPU_BACKENDS)}")
        if gp.get("backend_status") not in ("verified", "tbd", "unsupported"):
            errs.append(f"{w}.backend_status: {gp.get('backend_status')!r} not one of ['tbd', 'unsupported', 'verified']")
        if not isinstance(gp.get("measured"), bool): errs.append(f"{w}.measured: expected true/false")
        v = gp.get("vram_mib")
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
            errs.append(f"{w}.vram_mib: expected integer >= 0 or null")
        if gp.get("measured") is not True:
            if v is not None: errs.append(f"{w}: vram_mib {v} given but measured is false; leave null until measured")
            if gp.get("backend_status") == "verified": errs.append(f"{w}: backend_status verified requires measured: true")
        elif v is None:
            errs.append(f"{w}: measured GPU needs vram_mib (0 for shared-memory iGPUs)")

def check_transport(g, name, t, errs):
    if t.get("kind") == "local" and t.get("from") != t.get("to"):
        errs.append(f"transports.{name}: kind local requires from == to")
    if t.get("kind") != "local" and t.get("from") == t.get("to"):
        errs.append(f"transports.{name}: kind {t.get('kind')} links a host to itself; use kind local")

def check_runtime(g, name, r, errs):
    kind = r.get("kind")
    if kind == "llama-server":
        c = r.get("commit")
        # A git sha records the known source baseline, not an exact-version ceiling.
        if isinstance(c, str) and not re.match(r"^([0-9a-f]{7,40}|pkg:[a-z0-9][a-z0-9.+-]*=[0-9][A-Za-z0-9.+~-]*)$", c):
            errs.append(f"runtimes.{name}: commit {c!r} is not a git sha (a branch name is not a pin)")
        min_build = r.get("min_build")
        if min_build is not None and (not isinstance(min_build, int) or isinstance(min_build, bool) or min_build < 1):
            errs.append(f"runtimes.{name}.min_build: expected a positive build number")
        if isinstance(c, str) and c.startswith("pkg:") and min_build is not None:
            errs.append(f"runtimes.{name}: min_build is for source builds, not a package version pin")
    b = r.get("backends")
    if isinstance(b, list):
        bad = [x for x in b if x not in (GPU_BACKENDS | {"cpu"}) - {"none", "auto"}]
        if bad: errs.append(f"runtimes.{name}.backends: unknown {bad} (allowed: cpu + {sorted(GPU_BACKENDS - {'none', 'auto'})})")
        if "cpu" not in b: errs.append(f"runtimes.{name}.backends: must include cpu")
    st = r.get("spec_types")
    if isinstance(st, list):
        bad = [x for x in st if x not in SPEC_TYPES]
        if bad: errs.append(f"runtimes.{name}.spec_types: unknown {bad}")
    if kind in ALTERNATE_ENGINE_KINDS:
        adapter = r.get("adapter")
        if not isinstance(adapter, str) or not adapter:
            errs.append(f"runtimes.{name}: alternate engine kind {kind!r} requires a non-empty adapter")
        protocols = r.get("protocols")
        if not isinstance(protocols, list) or not protocols:
            errs.append(f"runtimes.{name}: alternate engine kind {kind!r} requires protocols")

def slot_ctx(n):
    return n["ctx"] // n["parallel"] if isinstance(n.get("ctx"), int) and isinstance(n.get("parallel"), int) and n["parallel"] > 0 else None

_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                 *(f"{p}{i}" for p in ("COM", "LPT") for i in (*"123456789", "\u00b9", "\u00b2", "\u00b3"))}

def windows_unsafe_name(name):
    """Node names become file names (slots/<node>, serve-<node>.log); Windows refuses reserved
    device names (CON, NUL.txt, ...) and names ending in a dot or space."""
    s = str(name)
    return s != s.rstrip(" .") or s.split(".")[0].rstrip(" ").upper() in _WIN_RESERVED

TEXT_ROLE_VIEWS = {"chat", "general", "coder", "reasoning"}

# Flags the graph already sets itself; models.<name>.extra_args may not repeat them (fail closed).
EXTRA_ARGS_OWNED = {
    "model": ("-m", "--model", "-mu", "--model-url", "-hf", "-hfr", "--hf-repo", "-hff", "--hf-file", "--docker-repo"),
    "bind": ("--host",),
    "port": ("--port",),
    "api_key": ("--api-key", "--api-key-file"),
    "tools": ("--tools", "--no-tools", "--tools-runtime", "--agent", "--ui-mcp-proxy", "--webui-mcp-proxy",
              "--allow-unauthenticated-tools"),
    "lora": ("--lora", "--lora-scaled", "--lora-init-without-apply"),
    "ple": ("--ple",),
    "ctx": ("-c", "--ctx-size"),
    "sampling": ("--temp", "--temperature", "--top-p", "--top-k", "--min-p", "--repeat-penalty", "--presence-penalty",
                 "--frequency-penalty", "--xtc-probability", "--xtc-threshold", "--typical", "--typical-p", "--tfs",
                 "--tfs-z", "--top-nsigma", "--top-n-sigma", "--mirostat", "--mirostat-lr", "--mirostat-ent",
                 "--dynatemp-range", "--dynatemp-exponent", "--samplers", "--sampler-seq", "--seed", "-s"),
}


def extra_args_owner(arg):
    """Owner name if `arg` (a flag token, possibly --flag=value) is a flag the graph owns, else None."""
    flag = arg.split("=", 1)[0] if arg.startswith("-") else None
    if not flag:
        return None
    for owner, flags in EXTRA_ARGS_OWNED.items():
        if flag in flags:
            return owner
    return None


def check_extra_args(name, m, errs):
    """models.<name>.extra_args: list of strings; flags the graph owns are refused."""
    extra = m.get("extra_args")
    if extra is None:
        return
    if not isinstance(extra, list) or not extra or not all(isinstance(x, str) and x for x in extra):
        errs.append(f"models.{name}.extra_args: expected a non-empty list of strings"); return
    for i, x in enumerate(extra):
        owner = extra_args_owner(x)
        if owner:
            errs.append(f"models.{name}.extra_args[{i}]: {x.split('=', 1)[0]} is owned by the graph ({owner}); "
                        "remove it from extra_args and set it through the graph")
        if "\n" in x or "\0" in x:
            errs.append(f"models.{name}.extra_args[{i}]: newline or NUL in an argument")


def check_loras(name, m, errs):
    """models.<name>.loras: list of {path, sha256?, scale?} LoRA adapters (llama-server --lora / --lora-scaled)."""
    loras = m.get("loras")
    if loras is None:
        return
    if not isinstance(loras, list) or not loras:
        errs.append(f"models.{name}.loras: expected a non-empty list of {{path, sha256?, scale?}}"); return
    for i, l in enumerate(loras):
        where = f"models.{name}.loras[{i}]"
        if not isinstance(l, dict) or not isinstance(l.get("path"), str) or not l["path"]:
            errs.append(f"{where}: expected a mapping with a non-empty path"); continue
        for k in l:
            if k not in ("path", "sha256", "scale"): errs.append(f"{where}.{k}: unknown key (path, sha256, scale)")
        sha = l.get("sha256")
        if sha is not None and not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
            errs.append(f"{where}.sha256: expected 64 lowercase hex characters")
        sc = l.get("scale")
        if sc is not None:
            if not isinstance(sc, (int, float)) or isinstance(sc, bool) or sc != sc:
                errs.append(f"{where}.scale: expected a number")
            elif sc != 1 and any(c in l["path"] for c in ":,"):
                errs.append(f"{where}.path: a scaled LoRA path cannot contain ':' or ',' (llama-server FNAME:SCALE syntax)")


def check_model(g, name, m, errs):
    if "mmproj_sha256" in m and "mmproj" not in m:
        errs.append(f"models.{name}.mmproj_sha256: requires mmproj")
    if "ple_sha256" in m and "ple" not in m:
        errs.append(f"models.{name}.ple_sha256: requires ple")
    check_loras(name, m, errs)
    check_extra_args(name, m, errs)
    if "tags" in m:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import storage
        errs += storage.check_tags(m.get("tags"), f"models.{name}")
    pick = m.get("fetch_pick")
    if pick is not None and (not isinstance(pick, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", pick)):
        errs.append(f"models.{name}.fetch_pick: expected a lowercase model-pick name")
    text_roles = m.get("text_roles")
    if text_roles is None:
        return
    if not isinstance(text_roles, list) or not all(isinstance(role, str) for role in text_roles):
        errs.append(f"models.{name}.text_roles: expected a list of string role names")
        return
    invalid = sorted(set(text_roles) - TEXT_ROLE_VIEWS)
    if invalid:
        errs.append(f"models.{name}.text_roles: unknown text-role view(s) {invalid}")
    if len(text_roles) != len(set(text_roles)):
        errs.append(f"models.{name}.text_roles: duplicate text-role views")

def check_node(g, name, n, errs):
    if windows_unsafe_name(name):
        errs.append(f"nodes.{name}: name is not a valid Windows file name (reserved device name or trailing dot/space)")
    h, r, m = lookup(g, "hosts", n.get("host")), lookup(g, "runtimes", n.get("runtime")), lookup(g, "models", n.get("model"))
    planned = n.get("status") == "planned"
    if h is not None and h.get("measured") is not True and not planned and h.get("allow_unmeasured_placement") is not True:
        errs.append(f"nodes.{name}: host {n['host']!r} is not measured; unmeasured hosts are excluded from placement")
    if r is not None and not planned and n.get("host") not in (r.get("hosts") or []):
        errs.append(f"nodes.{name}: runtime {n['runtime']!r} is not installed on host {n.get('host')!r} (runtime hosts: {r.get('hosts')})")
    # Design law: optional node.role should match models[model].role (chat view of a
    # coder-weight may set role: chat explicitly — allowed when roles differ).
    if n.get("role") and m is not None and m.get("role") and n.get("role") != m.get("role"):
        text_roles = m.get("text_roles") if isinstance(m.get("text_roles"), list) else []
        # chat/general views of coder weights are intentional (removed-large-chat / phone general)
        allowed = (
            (n.get("role") in ("chat", "general") and m.get("role") == "coder")
            or (n.get("role") == "general" and m.get("role") == "chat")
            or (n.get("role") in TEXT_ROLE_VIEWS and m.get("role") in TEXT_ROLE_VIEWS
                and n.get("role") in text_roles)
            # guardian/defender is the public node flavor; catalog weights may still say pentest
            or (n.get("role") in ("guardian", "defender") and m.get("role") in ("pentest", "guardian"))
            or (n.get("role") == "pentest" and m.get("role") == "guardian")
        )
        if not allowed:
            errs.append(
                f"nodes.{name}: role {n['role']!r} != models.{n.get('model')}.role {m.get('role')!r}"
            )
    if r is not None and m is not None and not planned:
        arch = m.get("arch")
        supported = list(r.get("supported_archs") or [])
        # llama.cpp flag tables list both; named large model GGUFs report general.architecture=llama
        aliases = {"llama": "large-model", "large-model": "llama"}
        ok = arch in supported or aliases.get(arch) in supported
        if not ok:
            errs.append(f"nodes.{name}: model {n['model']!r} arch {arch!r} not in runtime {n['runtime']!r} "
                        f"(build {r.get('build')}) supported_archs {supported}; upgrade the runtime pin, do not drop the model")
    if r is not None and m is not None:
        mq, rq = m.get("quant"), r.get("quants")
        if mq and mq not in (rq or []):
            errs.append(f"nodes.{name}: runtime {n['runtime']!r} does not declare quants: [{mq}]; llama.cpp cannot load LittleBit files")
        elif not mq and rq:
            errs.append(f"nodes.{name}: runtime {n['runtime']!r} only serves quants {rq}; model {n['model']!r} declares no quant")
    if isinstance(n.get("ctx"), int) and isinstance(n.get("parallel"), int) and n["parallel"] > 0 and n["ctx"] % n["parallel"]:
        errs.append(f"nodes.{name}: ctx {n['ctx']} not divisible by parallel {n['parallel']}")
    s = slot_ctx(n)
    if m is not None and s is not None and isinstance(m.get("trained_ctx"), int) and s > m["trained_ctx"]:
        errs.append(f"nodes.{name}: per-slot ctx {s} exceeds model trained_ctx {m['trained_ctx']} (no inflation)")
    check_offload(name, n, h, r, errs)
    from escalation import check_node_escalation  # docs/escalation.md
    check_node_escalation(g, name, n, errs)
    for other, o in (g.get("nodes") or {}).items():
        if other < name and "planned" not in (o.get("status"), n.get("status")) and o.get("host") == n.get("host") and o.get("port") == n.get("port"):
            errs.append(f"nodes.{name}: port {n.get('port')} on host {n.get('host')!r} also used by node {other!r}")

    tr = n.get("tool_route")
    if tr is not None:
        w = f"nodes.{name}.tool_route"
        from validate_graph import normalize_role as _norm_role
        _t = _norm_role(n.get("role") or (m or {}).get("role"))
        nodes = g.get("nodes") or {}
        tn = nodes.get(tr) if isinstance(tr, str) else None
        if _t in ("guardian", "pentest", "defender"):
            errs.append(f"{w}: not allowed for {_t} nodes; tools follow the pentest policy mode")
        elif tr == name:
            errs.append(f"{w}: cannot route to itself")
        elif isinstance(tn, dict):
            tm = (g.get("models") or {}).get(tn.get("model")) or {}
            if _norm_role(tn.get("role") or tm.get("role")) in ("guardian", "pentest", "defender"):
                errs.append(f"{w}: target {tr!r} is a fail-closed TYPE")
            elif tn.get("tool_route"):
                errs.append(f"{w}: target {tr!r} is itself routed (one hop only)")

    if n.get("agent_loop") is not None:
        import tool_loop
        import validate_graph
        where = f"nodes.{name}.agent_loop"
        try:
            loop = tool_loop.parse_config(where, n["agent_loop"])
        except ValueError as exc:
            errs.append(str(exc))
        else:
            if loop:
                if not validate_graph._loopback(n.get("bind", "")) or n.get("embeddings"):
                    errs.append(f"{where}: requires a loopback chat node")
                grant = validate_graph.tool_policy(g, name)
                if grant != "all" and not set(loop["allow"]).issubset(grant):
                    errs.append(f"{where}: allow exceeds the node's server_tools grant")
    st = n.get("server_tools")
    if st is not None:
        w = f"nodes.{name}.server_tools"
        # Guardian/pentest/defender tools are governed by the pentest mode ladder, not by a
        # node override; a server_tools override here would bypass it (docs/config/pentest-policy.md).
        from validate_graph import normalize_role as _norm_role, _loopback as _is_loopback
        _type = _norm_role(n.get("role") or (m or {}).get("role"))
        opt_out = st in ([], "none", False)  # explicit opt-out: no --tools flag (CFG-SPEC-TOOLS-006)
        if opt_out:
            pass
        elif _type in ("guardian", "pentest", "defender"):
            errs.append(f"{w}: not allowed for {_type} nodes; tools follow the pentest policy mode "
                        f"(docs/config/pentest-policy.md), not a node override")
        elif st == "all":
            pass
        elif isinstance(st, list) and st and all(isinstance(x, str) and x for x in st):
            for t in st:
                if t == "all":
                    errs.append(f"{w}: use server_tools: all (scalar), not inside a list")
                elif t not in SERVER_TOOL_NAMES:
                    errs.append(f"{w}: unknown tool {t!r}; known: {list(SERVER_TOOL_NAMES)} or all")
        else:
            errs.append(f"{w}: expected 'all', [] / none / false (opt-out), or a list of tool names {list(SERVER_TOOL_NAMES)}")
        bind = n.get("bind") or ""
        if not opt_out and not _is_loopback(bind) and n.get("allow_unauthenticated_tools") is not True:
            errs.append(f"{w}: non-loopback bind {bind!r} requires allow_unauthenticated_tools: true")

# llama-server built-in tools (--tools); llama-ui /tools is 403 without these (M0 tools regression).
SERVER_TOOL_NAMES = (
    "read_file", "file_glob_search", "grep_search",
    "exec_shell_command", "write_file", "edit_file", "get_info",
)

SPLIT_MODES = {"none", "layer", "row", "tensor"}  # llama-server -sm (b11374/b11539 --help)

def check_offload(name, n, h, r, errs):
    o = n.get("offload")
    if not isinstance(o, dict): return
    w = f"nodes.{name}.offload"
    for k in ("backend", "ngl", "split", "main_gpu"):
        if k not in o: errs.append(f"{w}: missing required '{k}' (no defaults)")
    for k in o:
        if k not in ("backend", "ngl", "split", "main_gpu", "vram_reserve_mib"): errs.append(f"{w}: unknown field {k!r}")
    be, ngl, mg = o.get("backend"), o.get("ngl"), o.get("main_gpu")
    if be not in GPU_BACKENDS | {"cpu"} or be in ("none", "auto"): errs.append(f"{w}.backend: {be!r} must be cpu or one of {sorted(GPU_BACKENDS - {'none', 'auto'})}")
    if o.get("split") not in SPLIT_MODES: errs.append(f"{w}.split: {o.get('split')!r} not one of {sorted(SPLIT_MODES)}")
    if not isinstance(ngl, int) or isinstance(ngl, bool) or ngl < 0: errs.append(f"{w}.ngl: expected integer >= 0"); return
    if not isinstance(mg, int) or isinstance(mg, bool) or mg < 0: errs.append(f"{w}.main_gpu: expected integer >= 0"); return
    if be == "cpu":
        if ngl: errs.append(f"{w}: backend cpu requires ngl 0")
        return
    if r is not None and be not in (r.get("backends") or []):
        errs.append(f"{w}: backend {be!r} not in runtime {n.get('runtime')!r} backends {r.get('backends')}")
    if ngl == 0 or n.get("status") == "planned": return
    declared_gpus = (h or {}).get("gpus")
    if declared_gpus is None:
        errs.append(f"{w}: GPU inventory on host {n.get('host')!r} is unknown; measure it before enabling offload")
        return
    gpus = declared_gpus
    if mg >= len(gpus): errs.append(f"{w}: main_gpu {mg} but host {n.get('host')!r} declares {len(gpus)} GPU(s)"); return
    gp = gpus[mg]
    if gp.get("backend") != be: errs.append(f"{w}: backend {be!r} but GPU {mg} backend is {gp.get('backend')!r}")
    if gp.get("measured") is not True or gp.get("backend_status") != "verified":
        errs.append(f"{w}: ngl {ngl} on unmeasured/unverified GPU {mg} ({gp.get('model')}); measure it and set backend_status verified first")
    elif gp.get("vram_mib") == 0 and gp.get("vendor") not in ("intel", "qualcomm", "arm", "apple", "samsung"):
        errs.append(f"{w}: ngl {ngl} but GPU {mg} has vram_mib 0")

ALTERNATE_ENGINE_KINDS = {
    "mlc-llm", "executorch", "vllm", "sglang", "tensorrt-llm",
    "onnx-genai", "mnn", "ncnn", "candle",
}

SPEC_TYPES = {"draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash", "draft-dflash2", "draft-dspark",
              "ngram-simple", "ngram-map-k", "ngram-map-k4v", "ngram-mod", "ngram-cache"}

def check_speculative(g, name, sp, errs):
    w = f"speculative.{name}"
    t = lookup(g, "nodes", sp.get("target"))
    rt = lookup(g, "runtimes", t.get("runtime")) if t else None
    st = sp.get("spec_type")
    mode = sp.get("mode")
    if mode == "draft":
        for k in ("draft", "draft_max", "draft_min", "p_min"):
            if k not in sp: errs.append(f"{w}: mode draft requires '{k}'")
        if st is not None and not str(st).startswith("draft-"): errs.append(f"{w}: mode draft needs a draft-* spec_type, got {st!r}")
        d = lookup(g, "models", sp.get("draft"))
        tm = lookup(g, "models", t.get("model")) if t else None
        if d is not None and tm is not None and d is tm: errs.append(f"{w}: draft model is the target model")
        if st == "draft-dflash2":
            if d is not None and d.get("arch") not in (None, "dflash"):
                errs.append(f"{w}: draft-dflash2 requires draft arch dflash, got {d.get('arch')!r}")
            if tm is not None and tm.get("arch") not in (None, "lfm3"):
                errs.append(f"{w}: draft-dflash2 requires target arch lfm3, got {tm.get('arch')!r}")
        dm, dn = sp.get("draft_max"), sp.get("draft_min")
        if isinstance(dm, int) and isinstance(dn, int) and dn > dm: errs.append(f"{w}: draft_min {dn} > draft_max {dm}")
        p = sp.get("p_min")
        if p is not None and not (isinstance(p, (int, float)) and not isinstance(p, bool) and 0 <= p <= 1):
            errs.append(f"{w}.p_min: expected 0..1, got {p!r}")
    elif mode == "ngram":
        for k in ("draft", "draft_ctx", "draft_kv_type", "draft_ngl"):
            if k in sp: errs.append(f"{w}: '{k}' only applies to mode draft")
        if not (isinstance(st, str) and st.startswith("ngram-")): errs.append(f"{w}: mode ngram needs an ngram-* spec_type, got {st!r}")
    elif mode == "mtp":
        for k in ("draft", "draft_ctx", "draft_kv_type", "draft_ngl"):
            if k in sp: errs.append(f"{w}: '{k}' only applies to mode draft")
        if not (isinstance(st, str) and st == "draft-mtp"): errs.append(f"{w}: mode mtp needs spec_type draft-mtp, got {st!r}")
    eff = st or ("draft-simple" if mode == "draft" else None)
    if rt is not None and eff and eff not in (rt.get("spec_types") or []):
        errs.append(f"{w}: runtime {t.get('runtime')!r} does not list spec_type {eff!r} (spec_types {rt.get('spec_types')}); TBD until verified")
    others = [o for o, x in (g.get("speculative") or {}).items() if x.get("target") == sp.get("target") and x.get("status") == "active" and o != name]
    if sp.get("status") == "active" and others: errs.append(f"{w}: target {sp.get('target')!r} already has active speculative {others}")

def check_augmentation(g, name, a, errs):
    """A process in front of one node. Kind-specific rules live in scripts/augmentations/<kind>."""
    w = f"augmentations.{name}"
    t = lookup(g, "nodes", a.get("target"))
    if t is None:
        return
    if a.get("port") == t.get("port"):
        errs.append(f"{w}: listen port {a.get('port')} is the target node's port")
    kind = a.get("kind")
    if a.get("status") == "active" and isinstance(kind, str):
        script = os.path.join(os.path.dirname(__file__), "augmentations", kind)
        if not os.path.isfile(script):
            errs.append(f"{w}: no scripts/augmentations/{kind} for active kind")
    if kind == "callo" and a.get("status") != "planned" and isinstance(t.get("parallel"), int):
        s = a.get("settings") if isinstance(a.get("settings"), dict) else {}
        slots = s.get("s1_slots", 1)
        if isinstance(slots, int) and not isinstance(slots, bool) and slots >= t["parallel"]:
            errs.append(f"{w}: s1_slots {slots} must be below the target's parallel {t['parallel']}")
        tb = s.get("think_budget", 0)
        if isinstance(tb, bool) or not isinstance(tb, int) or tb < 0:
            errs.append(f"{w}: think_budget must be an integer >= 0")

def alias_nodes(a):
    """Node names of an alias in fallback order: `node: x` -> [x]; `node: [x, y]` -> [x, y]."""
    v = (a or {}).get("node") if isinstance(a, dict) else None
    if isinstance(v, str): return [v]
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def alias_primary(a):
    """First node of an alias (what single-node consumers read), or None."""
    ns = alias_nodes(a)
    return ns[0] if ns else None


def gateway_bind_error(bind):
    """Reason `gateways.<g>.bind` is unusable, or None. A bind is a literal IPv4/IPv6 address
    or exactly "localhost": no hostnames (a bind must not depend on DNS), no brackets, no
    whitespace, no host:port."""
    if not isinstance(bind, str):
        return None  # the schema's type check reports a non-string
    if bind != bind.strip() or any(c.isspace() for c in bind) or not bind:
        return "must not be empty or contain whitespace"
    if bind in ("localhost",):
        return None
    if "[" in bind or "]" in bind:
        return "give the bare IPv6 literal without brackets"
    import ipaddress
    try:
        ipaddress.ip_address(bind)
    except ValueError:
        return 'expected a literal IPv4/IPv6 address or "localhost" (no hostnames, no host:port)'
    return None


def check_gateway(g, name, gw, errs):
    why = gateway_bind_error(gw.get("bind")) if "bind" in gw else None
    if why:
        errs.append(f"gateways.{name}.bind: {gw.get('bind')!r} {why}")


def check_alias(g, name, a, errs):
    gw = lookup(g, "gateways", a.get("gateway"))
    members = [(n, lookup(g, "nodes", n)) for n in alias_nodes(a)]
    for n, nd in members:
        if gw and nd and gw.get("host") != nd.get("host"):
            if not any(t.get("kind") != "local" and {t.get("from"), t.get("to")} == {gw.get("host"), nd.get("host")}
                       for t in (g.get("transports") or {}).values()):
                errs.append(f"aliases.{name}: gateway host {gw.get('host')!r} has no transport to node host {nd.get('host')!r}")
    if len(members) > 1:   # CFG-SPEC-ALIAS-002: one kind per alias
        kinds = {bool(nd.get("embeddings")) for _, nd in members if nd}
        if len(kinds) > 1: errs.append(f"aliases.{name}: fallback list mixes embedding and chat nodes")

AGENT_ROLES = ("main", "auxiliary")

MCP_KEYS = {"command", "args", "url", "env_from", "headers_from", "tools", "enabled", "notes"}
ENV_NAME_RE = __import__("re").compile(r"^[A-Za-z_][A-Za-z0-9_]*$")  # POSIX env var names, any case (e.g. http_proxy) (CFG-CRED)

def check_agent_mcp(name, mcp, errs):
    for srv, c in (mcp or {}).items():
        where = f"agents.{name}.mcp.{srv}"
        if not isinstance(c, dict): errs.append(f"{where}: must be a map"); continue
        for k in c:
            if k not in MCP_KEYS: errs.append(f"{where}: unknown key {k!r} (allowed: {sorted(MCP_KEYS)}; "
                                              "secrets go in env_from/headers_from by env var name)")
        if bool(c.get("command")) == bool(c.get("url")): errs.append(f"{where}: exactly one of command or url")
        if "args" in c and not (isinstance(c["args"], list) and all(isinstance(x, str) for x in c["args"])):
            errs.append(f"{where}.args: list of strings")
        for k in ("env_from", "headers_from"):
            v = c.get(k)
            if v is None: continue
            items = v.values() if isinstance(v, dict) else v if isinstance(v, list) else None
            if items is None or not all(isinstance(x, str) and ENV_NAME_RE.match(x) for x in items):
                errs.append(f"{where}.{k}: env var names only (list, or map header -> env var name)")

def check_agent(g, name, a, errs):
    if "mcp" in a: check_agent_mcp(name, a.get("mcp"), errs)
    al = a.get("aliases")
    if not isinstance(al, dict): return
    for role in al:
        if role not in AGENT_ROLES: errs.append(f"agents.{name}.aliases: unknown role {role!r} (roles: {list(AGENT_ROLES)})")
    for role in AGENT_ROLES:
        if role not in al: errs.append(f"agents.{name}.aliases: missing required role '{role}' (no defaults)")
    for role, target in al.items():
        if isinstance(target, list):
            errs.append(f"agents.{name}.aliases.{role}: exactly one alias per role, got a list"); continue
        alias = lookup(g, "aliases", target)
        if alias is None: errs.append(f"agents.{name}.aliases.{role}: no such alias {target!r}"); continue
        node = lookup(g, "nodes", alias_primary(alias))
        s = slot_ctx(node) if node else None
        if s is None: continue
        if isinstance(a.get("min_ctx"), int) and s < a["min_ctx"]:
            errs.append(f"agents.{name}.aliases.{role}: alias {target!r} per-slot ctx {s} < agent min_ctx {a['min_ctx']}")
        if role == "main" and isinstance(a.get("context_length"), int) and a["context_length"] != s:
            errs.append(f"agents.{name}: context_length {a['context_length']} != alias {target!r} per-slot ctx {s} "
                        "(larger makes llama.cpp silently truncate; smaller wastes the window)")

def check_agency(g, name, a, errs):
    labels = a.get("labels") or []
    for label, agent in (a.get("assignments") or {}).items():
        if not isinstance(label, str) or label not in labels: errs.append(f"agencies.{name}.assignments: label {label!r} not in labels")
        if lookup(g, "agents", agent) is None: errs.append(f"agencies.{name}.assignments.{label}: no such agent {agent!r}")
    if isinstance(a.get("repo"), str) and not re.match(r"^[\w.-]+/[\w.-]+$", a["repo"]):
        errs.append(f"agencies.{name}.repo: expected owner/name, got {a['repo']!r}")

def check_reach(g, name, r, errs):
    """Agent-Reach (and future reach bundles): repo owner/name, agents non-empty."""
    repo = r.get("repo")
    if not isinstance(repo, str) or "/" not in repo or repo.count("/") != 1:
        errs.append(f"reaches.{name}: repo must look like owner/name, got {repo!r}")
    agents = r.get("agents")
    if not isinstance(agents, list) or not agents:
        errs.append(f"reaches.{name}: agents must be a non-empty list")


def check_council(g, name, c, errs):
    m = len(c.get("agents") or [])
    if c.get("mode") == "quorum":
        q = c.get("quorum")
        if not isinstance(q, int) or isinstance(q, bool): errs.append(f"councils.{name}: mode quorum requires integer 'quorum' (N of M)")
        elif not 1 <= q <= m: errs.append(f"councils.{name}: quorum {q} must be between 1 and {m} (number of agents)")
    elif c.get("mode") == "cascade" and "quorum" in c:
        errs.append(f"councils.{name}: 'quorum' only applies to mode quorum")


# Authorized testing of the owner's fleet only. Not attack tooling.
# Automated tests are launch-only: validate → start → healthcheck → stop.
# Never run live scans, exploits, network probes, or attack procedures in tests.
PENTEST_NETWORK_EXEC_TOOLS = frozenset({
    "network", "exec", "shell", "ssh", "nmap", "curl", "http", "https",
    "scan", "probe", "subprocess", "run_command", "tcp_connect", "udp_send",
    "nc", "netcat", "wget", "fetch",
})

def _scope_target_ok(s, hosts):
    """Host name in the graph, CIDR/IP, or http(s)/ssh URL."""
    if not isinstance(s, str) or not s:
        return False
    if s in hosts:
        return True
    try:
        ipaddress.ip_network(s, strict=False)
        return True
    except ValueError:
        pass
    return s.startswith(("http://", "https://", "ssh://"))

def check_pentest(g, name, p, errs):
    """Guardian/defender node: operator-authorized owned-fleet testing. Seatbelts by default."""
    w = f"pentests.{name}"
    # Seatbelt default: launch_test_only true (automation dual-disable). Operator may
    # widen to false only with confirm + non-empty owned scope — never a silent open gate.
    if "launch_test_only" not in p:
        errs.append(f"{w}: launch_test_only required (default seatbelt: true)")
    elif p.get("launch_test_only") is not True:
        if p.get("requires_operator_confirm") is not True:
            errs.append(f"{w}: launch_test_only false needs requires_operator_confirm: true "
                        "(seatbelt widen is operator-gated)")
        scope0 = p.get("scope") if isinstance(p.get("scope"), dict) else {}
        allow0 = scope0.get("allow") if isinstance(scope0.get("allow"), list) else []
        if not allow0:
            errs.append(f"{w}: launch_test_only false needs non-empty scope.allow "
                        "(owned-fleet allowlist; default-deny appliances)")
    scope = p.get("scope")
    if not isinstance(scope, dict):
        errs.append(f"{w}.scope: expected mapping with allow and deny")
        scope = {}
    else:
        for k in ("allow", "deny"):
            if k not in scope:
                errs.append(f"{w}.scope: missing required '{k}' (empty list = nothing allowed)")
        for k in scope:
            if k not in ("allow", "deny"):
                errs.append(f"{w}.scope: unknown field {k!r}")
    allow, deny = scope.get("allow"), scope.get("deny")
    if not isinstance(allow, list) or not all(isinstance(x, str) and x for x in allow):
        errs.append(f"{w}.scope.allow: expected list of strings (may be empty = nothing allowed)")
        allow = []
    if not isinstance(deny, list) or not all(isinstance(x, str) and x for x in deny):
        errs.append(f"{w}.scope.deny: expected list of strings (may be empty)")
        deny = []
    hosts = g.get("hosts") or {}
    for t in allow + deny:
        if not _scope_target_ok(t, hosts):
            errs.append(f"{w}.scope: target {t!r} is not a graph host name, CIDR/IP, or URL "
                        "(http://, https://, or ssh://)")
    overlap = sorted(set(allow) & set(deny))
    if overlap:
        errs.append(f"{w}.scope: targets in both allow and deny: {overlap}")
    tools = p.get("tools")
    if not isinstance(tools, dict):
        errs.append(f"{w}.tools: expected mapping with allow")
        tool_allow = []
    else:
        if "allow" not in tools:
            errs.append(f"{w}.tools: missing required 'allow' (empty list = no tools)")
        for k in tools:
            if k not in ("allow",):
                errs.append(f"{w}.tools: unknown field {k!r}")
        tool_allow = tools.get("allow")
        if not isinstance(tool_allow, list) or not all(isinstance(x, str) and x for x in tool_allow):
            errs.append(f"{w}.tools.allow: expected list of tool name strings (may be empty); no wildcards")
            tool_allow = []
        for t in tool_allow:
            if any(c in t for c in "*?[]") or t.lower() in ("*", "all", "any"):
                errs.append(f"{w}.tools.allow: wildcard {t!r} rejected; list tools by exact name")
    needs = [t for t in tool_allow
             if t in PENTEST_NETWORK_EXEC_TOOLS or t.split(".", 1)[0] in PENTEST_NETWORK_EXEC_TOOLS]
    if needs and not allow:
        errs.append(f"{w}: tools {needs} need network/exec scope but scope.allow is empty")
    if p.get("status") == "active":
        if not allow:
            errs.append(f"{w}: status active requires non-empty scope.allow "
                        "(empty = nothing allowed; refuse to launch)")
        if p.get("requires_operator_confirm") is not True:
            errs.append(f"{w}: status active requires requires_operator_confirm: true "
                        "(operator-authorized testing of owned systems only)")
        node = lookup(g, "nodes", p.get("node"))
        if node is not None:
            m = lookup(g, "models", node.get("model"))
            if m is not None and m.get("role") not in ("pentest", "guardian"):
                errs.append(f"{w}: active guardian/pentest node {p.get('node')!r} model role is "
                            f"{m.get('role')!r}; expected role pentest or guardian")

def check_kv_channel(g, name, c, errs):
    """C2C stage 1 (#22): slot KV file shipped between same-model nodes. Both ends must match
    model (same entry => same sha256), runtime build, per-slot ctx and kv_type."""
    a, b = lookup(g, "nodes", c.get("from")), lookup(g, "nodes", c.get("to"))
    if a is None or b is None: return
    w = f"kv_channels.{name}"
    if c.get("from") == c.get("to"): errs.append(f"{w}: from and to are the same node")
    if c.get("status") == "planned": return   # like planned nodes: schema-checked only
    ma, mb = lookup(g, "models", a.get("model")), lookup(g, "models", b.get("model"))
    if ma is not None and mb is not None:
        if ma.get("sha256") != mb.get("sha256"): errs.append(f"{w}: model sha256 differs ({ma.get('sha256')} vs {mb.get('sha256')})")
        elif ma.get("sha256") == "unmeasured" and c.get("status") != "planned":
            errs.append(f"{w}: model sha256 unmeasured; a non-planned kv channel needs a measured sha256 on both ends")
    ra, rb = lookup(g, "runtimes", a.get("runtime")), lookup(g, "runtimes", b.get("runtime"))
    if ra is not None and rb is not None and (ra.get("build"), ra.get("commit")) != (rb.get("build"), rb.get("commit")):
        errs.append(f"{w}: runtime build differs ({ra.get('build')} vs {rb.get('build')}); slot files are build-specific")
    if slot_ctx(a) != slot_ctx(b): errs.append(f"{w}: per-slot ctx differs ({slot_ctx(a)} vs {slot_ctx(b)})")
    if a.get("kv_type") != b.get("kv_type"): errs.append(f"{w}: kv_type differs ({a.get('kv_type')} vs {b.get('kv_type')})")

OPTION_ROLES = {"chat", "coder", "reasoning", "embed", "vision", "diffusion", "pentest", "guardian", "decision", "stt", "tts"}
LEGACY_GPU_BACKEND_PREFIX = "cuda-sm11"  # always-on legacy GPU role (feat/qodesh-legacy-gpu): a capability, not a host name


def has_legacy_gpu(g, host):
    """True when graph host `host` declares a gpus entry with a cuda-sm11* backend."""
    h = (g.get("hosts") or {}).get(host) or {}
    return any(str((x or {}).get("backend") or "").startswith(LEGACY_GPU_BACKEND_PREFIX) for x in h.get("gpus") or [])


def check_option(g, name, o, errs):
    """Unplaced model options: a catalog, never placed. Nothing here is read by placement."""
    w = f"options.{name}"
    if o.get("unverified") is not True and not o.get("hf_repo"):
        errs.append(f"{w}: verified option needs hf_repo (otherwise keep unverified: true)")
    if o.get("gpu_candidate") is not None:
        if o.get("role") != "decision": errs.append(f"{w}: gpu_candidate is only for role decision (always-on GPU role, #24)")
        gh = o.get("gpu_host")
        if o.get("gpu_candidate") is True and not has_legacy_gpu(g, gh):
            errs.append(f"{w}: gpu_candidate true needs gpu_host to be a host with a {LEGACY_GPU_BACKEND_PREFIX}* gpu backend")
    for h in o.get("candidate_hosts") or []:
        if h not in (g.get("hosts") or {}): errs.append(f"{w}.candidate_hosts: no such host {h!r}")
    for n, nd in (g.get("models") or {}).items():
        if n == name: errs.append(f"{w}: same name as a placed model entry; promote by moving it to models, not both")

def check_system_agent(g, name, e, errs):
    from system_agents import check_entry as f; f(g, name, e, errs)

def check_harness(g, name, h, errs):
    """Target harness descriptor (docs/harness2.md); checks live in scripts/self_improve.py."""
    from self_improve import check_harness as f; f(g, name, h, errs)

def check_self_improve(g, name, s, errs):
    from self_improve import check_self_improve as f; f(g, name, s, errs)

# ---- registry --------------------------------------------------------------
class T:
    def __init__(self, fields, check=None, experimental=False, doc=""):
        self.fields, self.check, self.experimental, self.doc = fields, check, experimental, doc

TYPES = {
    "hosts": T({"kind": req("enum", choices=HOST_KINDS),
                "measured": req("bool"), "os": opt("str"), "cpu": opt("str"), "threads": opt("int", min=1),
                "ram_mib": opt("int", min=1), "gpus": req("gpus", nullable=True),
                "reserve_ram_mib": opt("int", min=0), "notes": opt("str"), "reported": opt("any"),
                # Declared small-install placement on a host whose inventory is only reported.
                "allow_unmeasured_placement": opt("bool"),
                "sidecar_ram_mib": opt("int", min=0),  # RAM budget for class: sidecar models on this host (default 1024)
                "windows": opt("any"),
                # OS hostnames that map to this graph host (select_host / start.sh); not DNS
                "local_names": opt("strlist"),
                # canonical fleet host ID <label>-<fp8> (registry/fleet-hosts.yaml, scripts/fleet/hostid.py);
                # the hosts.<key> name is a label. alias_of: legacy key for the same physical device.
                "host_id": opt("str"), "alias_of": opt("ref", ref="hosts"),
                # reachability for meshes (transport PoC, #22); key-only, never a password
                "addr": opt("str"), "user": opt("str"), "port": opt("int", min=1)}, check_host,
               doc="physical/dedicated form-factor box (see box_archetypes.HOST_KINDS); not virtualization"),
    "transports": T({"kind": req("enum", choices={"local", "ssh", "nfs", "rsync", "bittorrent", "zfs"}),
                     "from": req("ref", ref="hosts"), "to": req("ref", ref="hosts")}, check_transport, doc="host-to-host link"),
    # Multi-member transports (ssh nexus hub, private bittorrent swarm). Point-to-point
    # links stay in transports:. Detailed checks live in scripts/transport_graph.py.
    "meshes": T({"type": req("enum", choices={"ssh", "bittorrent"}), "members": req("refs", ref="hosts"),
                 "hub": opt("str"), "root": opt("str"), "identity": opt("str"), "host_key_policy": opt("str"),
                 "tracker": opt("str"), "bind": opt("str"), "port": opt("int", min=1), "private": opt("bool"),
                 "client": opt("str")}, doc="multi-member transport (ssh nexus / bittorrent swarm)"),
    "networks": T({"stability": opt("enum", choices={"permanent", "mobile", "ephemeral"}),
                   "members": opt("strlist"), "meshes": opt("strlist"), "ouis": opt("strlist"),
                   "prefix": opt("str"), "dn": opt("any")},
                  doc="network identity and reachability metadata (see hosts_overlay.py)"),
    "runtimes": T({"kind": req("enum", choices={"llama-server", "drex-dlm", "sm11-legacy", "reference"} | ALTERNATE_ENGINE_KINDS), "build": req("str"), "commit": req("str"),
                   "min_build": opt("int", min=1),
                   "hosts": req("refs", ref="hosts"), "supported_archs": req("list"),
                   "backends": req("list"), "spec_types": req("strlist"), "bin": opt("str"),
                   "quants": opt("strlist"), "adapter": opt("str"), "protocols": opt("strlist"),
                   "model_formats": opt("strlist"), "modalities": opt("strlist"),
                   "health_path": opt("str")}, check_runtime, doc="inference engine build"),
    "models": T({"gguf": req("str"), "sha256": req("sha"), "arch": req("str"), "trained_ctx": req("int", min=1),
                "role": req("enum", choices={"chat", "coder", "decision", "reasoning", "embed", "vision", "omni", "diffusion", "pentest", "guardian", "draft"}),
                 "derived_from": opt("any"),
                 "mmproj": opt("str"), "mmproj_sha256": opt("sha"), "fetch_pick": opt("str"),
                 # per-layer embedding (n-gram) table passed as --ple PATH (Qwen4 GSQ-RCO / UD shard 2); optional
                 "ple": opt("str"), "ple_sha256": opt("sha"),
                 # any number of LoRA adapters: [{path, sha256?, scale?}] -> --lora PATH / --lora-scaled PATH:SCALE
                 "loras": opt("any"),
                 # extra llama-server arguments appended in order: list of strings (e.g. ["-ot", "per_layer_token_embd=CPU"])
                 "extra_args": opt("strlist"),
                 # model database entry (registry/models/<db>.json, docs/model-database.md, #51)
                 "db": opt("str"), "notes": opt("str"), "tool_calls": opt("bool"),  # model can emit tool calls (CFG-SPEC-TOOLS-007)
                 "quant": opt("enum", choices={"littlebit"}),
                 "class": opt("enum", choices=set(MODEL_CLASSES)),  # primary (default) | sidecar: see MODEL_CLASSES
                 "text_roles": opt("strlist"),
                 # free-form lowercase [a-z0-9-] tags matched against storage.yaml root tags (scripts/storage.py)
                 "tags": opt("strlist")}, check_model, doc="weights file"),  # derived_from: written by scripts/scale_down.py
    "nodes": T({"model": req("ref", ref="models"), "host": req("ref", ref="hosts"), "runtime": req("ref", ref="runtimes"),
                "ctx": req("int", min=1), "parallel": req("int", min=1),
                "kv_type": req("enum", choices={"f16", "bf16", "q8_0", "q4_0", "f32"}), "flash_attn": req("bool"),
                "offload": req("any"), "bind": req("str"), "port": req("int", min=1),
                "cache_ram_mib": req("int", min=0), "status": req("enum", choices={"active", "planned", "experimental"}),
                "embeddings": opt("bool"), "threads": opt("int", min=1), "scale_down": opt("any"),
                "load_mode": opt("enum", choices={"auto", "mmap", "none"}),
                "context_shift": opt("any"),  # false | true | N: --context-shift --keep N (every non-embedding node defaults on)
                "slot_save": opt("bool"),  # --slot-save-path (~/.cache/familia/slots/<node> or spill_path) (#85)
                "spill_path": opt("str"),  # SSD VVRAM spill dir → --slot-save-path (docs/vvram-ssd/LAYER.md)
                "swap_budget_mib": opt("int", min=0),  # ops gate with validate_graph --check-swap
                "selection": opt("enum", choices={"default", "fallback"}), "note": opt("str"),
                # heavyweight escalation (docs/escalation.md); checked in escalation.check_node_escalation
                "escalates_to": opt("list"), "escalation": opt("any"),
                # model-card launch defaults (#51, docs/model-database.md): card_set picks one of the
                # card's recommended sampling sets; sampling overrides single values; every value that
                # contradicts the card (ctx, sampling keys, a non-default card_set) needs override_reasons.<key>
                "card_set": opt("str"), "sampling": opt("map"), "override_reasons": opt("map"),
                # llama-server --tools (llama-ui Server Tools / agentic); "all" or list of SERVER_TOOL_NAMES
                "server_tools": opt("any"), "agent_loop": opt("map"), "allow_unauthenticated_tools": opt("bool"),
                # capability-based tools default (CFG-SPEC-TOOLS-007..010, docs/config/routing-spec.md)
                "tool_capable": opt("bool"), "tool_route": opt("ref", ref="nodes"),
                # type/role the node provides (coder|chat|embed|…). Design law: type implies
                # capability; placement is host:. Prefer type-named keys in private host graphs.
                "role": opt("enum", choices={"chat", "coder", "decision", "reasoning", "embed", "vision", "omni", "diffusion", "pentest", "guardian", "general"}),
                "batch": opt("int", min=1), "ubatch": opt("int", min=1),
                # resident (default): familia start launches it. on-demand: installed and routable,
                # launched by the router when a request selects it, swapping out sibling primaries.
                "residency": opt("enum", choices={"resident", "on-demand"})},
               check_node, doc="model instance on host+runtime"),
    "speculative": T({"experimental": req("bool"), "status": req("enum", choices={"planned", "experimental", "active"}),
                      "mode": req("enum", choices={"draft", "ngram", "mtp"}), "target": req("ref", ref="nodes"),
                      "spec_type": opt("enum", choices=SPEC_TYPES), "draft": opt("ref", ref="models"),
                      "draft_max": opt("int", min=1), "draft_min": opt("int", min=0), "p_min": opt("num"),
                      "draft_ctx": opt("int", min=1), "draft_kv_type": opt("enum", choices={"f16", "bf16", "q8_0", "q4_0", "f32"}),
                      "draft_ngl": opt("int", min=0), "notes": opt("str")},
                     check_speculative, experimental=True,
                     doc="edge draft->target (same vocab) or model-free n-gram lookup decoding"),
    "augmentations": T({"experimental": req("bool"),
                        "status": req("enum", choices={"planned", "active"}),
                        "kind": req("str"), "target": req("ref", ref="nodes"),
                        "bind": req("str"), "port": req("int", min=1),
                        "settings": opt("map"), "note": opt("str")},
                       check_augmentation, experimental=True,
                       doc="process in front of a node; kind selects scripts/augmentations/<kind>"),
    "gateways": T({"kind": req("enum", choices={"green-roomz"}), "host": req("ref", ref="hosts"),
                   "port": req("int", min=1), "router": opt("bool"), "bind": opt("str"),
                   "root_ui": opt("enum", choices={"unicorn", "llama-ui", "hermes"})}, check_gateway,
                  doc="Green RoomZ public listener with a private graph adapter. root_ui defaults to unicorn. "
                      "The legacy router flag no longer selects a different public listener."),
    "aliases": T({"node": req("noderefs", ref="nodes"), "gateway": req("ref", ref="gateways"), "remote": opt("bool")}, check_alias,
                 doc="route name -> exactly one node"),
    "agents": T({"kind": req("enum", choices={"hermes-agent"}), "host": req("ref", ref="hosts"),
                 "prompt_profile": opt("enum", choices={"auto", "lean", "full"}),  # #85
                 "min_ctx": req("int", min=1), "context_length": req("int", min=1), "aliases": req("map"),
                 # bundled skills (skills/catalog.json, scripts/skills.py, docs/skills.md)
                 "skills": opt("strlist"),
                 # portable Hermes plugins under ~/.hermes/plugins (docs/hermes-plugins.md, #92)
                 "plugins": opt("strlist"),
                 # MCP servers rendered into HERMES_HOME mcp_servers (docs/hermes-mcp.md); secrets only
                 # by env var name (env_from), never literal values in graph.yaml
                 "mcp": opt("map"),
                 # opt-in bridge: the routed node's llama-server Server Tools as one stdio MCP server
                 # (docs/hermes-mcp.md); loopback only, key read from the key file at call time
                 "server_tools_mcp": opt("bool")},
                check_agent, doc="agent process"),
    "fleets": T({"repo": req("str"), "agents": req("refs", ref="agents")}, doc="green-agentz agent group"),
    "agencies": T({"repo": req("str"), "labels": req("list"), "assignments": req("map")}, check_agency,
                  doc="GitHub-style issue workflow (not the retired green-agency repo)"),
    "rooms": T({"experimental": req("bool"), "gateway": req("ref", ref="gateways"), "agents": req("refs", ref="agents")},
               experimental=True, doc="shared conversation space"),
    "swarms": T({"experimental": req("bool"), "rooms": req("refs", ref="rooms")}, experimental=True, doc="set of rooms"),
    "stores": T({"experimental": req("bool"), "kind": req("enum", choices={"fs", "sqlite", "git"}),
                 "host": req("ref", ref="hosts"), "path": req("str")}, experimental=True, doc="persistent state"),
    "reaches": T({"experimental": req("bool"), "repo": req("str"), "agents": req("refs", ref="agents")},
                 check_reach, experimental=True, doc="agent-reach tool bundle"),
    "councils": T({"experimental": req("bool"), "mode": req("enum", choices={"quorum", "cascade"}),
                   "agents": req("refs", ref="agents"), "quorum": opt("int")}, check_council, experimental=True,
                  doc="multi-agent decision (quorum N-of-M or ordered cascade)"),
    "pentests": T({"name": req("str"),
                   "node": req("ref", ref="nodes"),
                   "agent": req("ref", ref="agents"),
                   "scope": req("any"),
                   "tools": req("any"),
                   "report_to": req("ref", ref="agencies"),
                   "requires_operator_confirm": req("bool"),
                   "launch_test_only": req("bool"),
                   "status": req("enum", choices={"planned", "active"}),
                   "notes": opt("str"),
                   "skills": opt("strlist")},   # never tool-adding skills (scripts/skills.py)
                  check_pentest,
                  doc="authorized testing of the owner's fleet (launch-test only in automation; not attack tooling)"),
    "kv_channels": T({"experimental": req("bool"), "status": req("enum", choices={"planned", "experimental", "active"}),
                      "from": req("ref", ref="nodes"), "to": req("ref", ref="nodes"),
                      "via": req("enum", choices={"local", "nexus", "bt"}), "transport": opt("str"),
                      "slot": opt("int", min=0), "notes": opt("str")},
                     check_kv_channel, experimental=True,
                     doc="C2C stage 1 edge: llama-server slot save/restore file shipped between same-model nodes (#22)"),

    # Nexus chat (#958, docs/irc-nexus.md): where router pair mode posts its transcript.
    # Host and port stay private (irc.yaml pair.endpoint and the hosts overlay).
    "chats": T({"experimental": req("bool"), "via": req("enum", choices={"irc"}), "config": req("str"),
                "channel": req("str"), "notes": opt("str")},
               experimental=True, doc="chat channel endpoint (IRC) for transcripts, e.g. router pair mode"),

    # Self-improving harness layer (docs/harness2.md, #65). Independent of any agent kind:
    # a descriptor names one harness's prompt/guardrails/memory/skills files (nothing else is
    # editable) and a loopback node; self_improve entries point an optimizer at descriptors.
    "harnesses": T({"kind": req("enum", choices={"files"}), "root": req("str"), "prompt": req("str"),
                    "guardrails": opt("str"), "memory": opt("str"), "skills": opt("str"),
                    "node": req("ref", ref="nodes"), "agent": opt("ref", ref="agents"), "notes": opt("str")},
                   check_harness, doc="target harness descriptor: prompt/guardrails/memory/skills paths + local endpoint"),
    "self_improve": T({"experimental": req("bool"), "engine": req("enum", choices={"harness2"}),
                       "mode": req("enum", choices={"off", "propose", "apply"}), "targets": req("refs", ref="harnesses"),
                       "k": req("int", min=1), "recursion": req("enum", choices={"parallel", "sequential"}),
                       "tasks": req("str"), "max_tasks": opt("int", min=1), "notes": opt("str")},
                      check_self_improve, experimental=True,
                      doc="Harness² optimizer setting over harness descriptors (off by default; pentest agents excluded)"),

    # Phone system agents (#80, docs/system-agents.md): Bixby / Gemini reached through Shizuku
    # (no root). Off by default: absent or status off. Pentest roles never get them.
    "system_agents": T({"kind": req("enum", choices={"system-agent"}), "provider": req("enum", choices={"bixby", "gemini"}),
                        "backend": req("enum", choices={"app", "nano"}), "host": req("ref", ref="hosts"),
                        "transport": req("enum", choices={"shizuku"}), "cloud": req("bool"),
                        "consent": req("enum", choices={"ask"}), "status": req("enum", choices={"off", "planned", "active"}),
                        "experimental": req("bool"), "agents": opt("refs", ref="agents"), "notes": opt("str")},
                       check_system_agent, experimental=True,
                       doc="phone assistant (Bixby/Gemini) via Shizuku; cloud calls need consent; never for pentests"),

    "options": T({"role": req("enum", choices=OPTION_ROLES), "unverified": req("bool"), "sources": req("list"),
                  "hf_repo": opt("str", nullable=True), "size_note": opt("str"), "placement_note": opt("str"),
                  "candidate_hosts": opt("strlist"), "gpu_candidate": opt("bool"), "gpu_host": opt("str"),
                  "runtime_note": opt("str"), "notes": opt("str"),
                  # registry/models/<db>.json pointer (#51); same field as models.db (#136/#140)
                  "db": opt("str")},
                 check_option, doc="unplaced model option (catalog only; never placed or RAM-counted)"),
}
REQUIRED_SECTIONS = ("hosts", "runtimes", "models", "nodes", "gateways", "aliases", "agents")

def check_skills(g, errs):
    """skills: lists under agents/pentests must name catalog entries; pentests never get tool-adding skills."""
    if not any(isinstance(a, dict) and "skills" in a for sec in ("agents", "pentests") for a in (g.get(sec) or {}).values()):
        return
    try:
        import skills as _skills
    except Exception as e:  # noqa: BLE001
        errs.append(f"skills: cannot load scripts/skills.py to check skills lists ({e})"); return
    errs.extend(_skills.check_graph_skills(g))

def validate_types(g):
    errs = []
    if not isinstance(g, dict): return ["graph: top level must be a mapping"]
    if g.get("version") != 2: errs.append(f"version: expected 2 (typed schema), got {g.get('version')!r}")
    for sec in g:
        if sec != "version" and not str(sec).startswith("_") and sec not in TYPES: errs.append(f"{sec}: unknown section (registered types: {sorted(TYPES)})")
    for sec in REQUIRED_SECTIONS:
        if not g.get(sec): errs.append(f"{sec}: required section missing or empty")
    for sec, t in TYPES.items():
        items = g.get(sec) or {}
        if not isinstance(items, dict): errs.append(f"{sec}: expected mapping of name -> {sec[:-1]}"); continue
        for name, item in items.items():
            if not isinstance(item, dict): errs.append(f"{sec}.{name}: expected mapping"); continue
            for key in item:
                if key not in t.fields: errs.append(f"{sec}.{name}: unknown field {key!r}")
            for key, spec in t.fields.items():
                if key not in item:
                    if not spec.optional: errs.append(f"{sec}.{name}: missing required '{key}' (no defaults)")
                    continue
                check_field(g, sec, name, key, spec, item[key], errs)
            if t.experimental and item.get("experimental") is not True:
                errs.append(f"{sec}.{name}: experimental type; set 'experimental: true' to acknowledge")
            if t.check: t.check(g, name, item, errs)
    check_skills(g, errs)
    if g.get("system_agents"):
        from system_agents import check_graph as _sa_check
        errs.extend(_sa_check(g))
    return errs
