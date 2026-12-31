#!/usr/bin/env python3
"""Validate familia graph.yaml against GGUF metadata, hardware and agent needs.

usage: validate_graph.py [GRAPH.yaml] [--graph FILE] [--host HOST] [--no-files] [--verify-sha]
                         [--check-runtimes] [--check-swap] [--args NODE | --explain NODE] [-h|--help]

Example: validate_graph.py graph.yaml --no-files

Exit 0 when valid, 1 with one line per problem otherwise (2 for a usage error).
--args NODE      print the llama-server arguments for that node: graph settings plus every
                 REQUIRED and RECOMMENDED model parameter from the model database (#51,
                 docs/model-params.md); exits 1 when a REQUIRED one cannot be met.
--explain NODE   the same, one parameter per line with its class and source, plus the
                 client-side requirements (prompt prefixes, endpoints, stop strings).
--host HOST      scope local artifact, runtime, and RAM checks to this declared graph host.
--no-files       skip GGUF/RAM checks (schema only); --verify-sha hashes GGUFs.
--check-runtimes check that runtime binaries are executable.
--check-swap     for active nodes with swap_budget_mib (scoped by --host when set), fail if
                 host swap total MiB is below the budget (SSD/VVRAM ops gate; docs/vvram-ssd/LAYER.md).
Never guesses or inflates. Schema: scripts/graph_types.py, docs/graph-types.md.
"""
import hashlib, json, os, re, struct, sys, unicodedata
import yaml
import graph_types as gt  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from graph_types import validate_types, TYPES, model_class, sidecar_budget_mib  # noqa: E402
from loopback import is_loopback  # noqa: E402,F401

KV_BYTES = {"f16": 2.0, "bf16": 2.0, "q8_0": 1.0625, "q4_0": 0.5625, "f32": 4.0}

import phone_ctx  # noqa: E402


def runtime_version_error(runtime, returncode, output):
    """Check a runtime's declared minimum; llama.cpp commit is provenance, not an upper pin."""
    if returncode:
        return f"version command exited {returncode}"
    if runtime.get("kind") == "llama-server":
        if str(runtime.get("commit", "")).startswith("pkg:"):
            return None
        minimum = runtime.get("min_build")
        if minimum is None:
            baseline = re.search(r"\bb(\d{4,6})\b", str(runtime.get("build", "")), re.I)
            minimum = int(baseline.group(1)) if baseline else None
        if minimum is None:
            return "runtime has no min_build; cannot validate a llama.cpp minimum"
        match = re.search(r"\bbuild\s+(\d+)\b", output, re.I)
        if not match:
            return f"version output does not report a build number (minimum b{minimum})"
        actual = int(match.group(1))
        if actual < minimum:
            return f"reports build b{actual}, below minimum b{minimum}"
        return None
    commit = str(runtime.get("commit", ""))
    if commit and commit[:9] not in output:
        return f"does not report commit {commit}"
    return None


def runtime_feature_error(runtime, returncode, output):
    if runtime.get("kind") == "llama-server":
        if returncode or "--api-key-file" not in output:
            return "does not provide required --api-key-file support"
    return None


def runtime_names_for_host(graph, host=None):
    """Runtime IDs referenced by non-planned nodes in the selected host topology."""
    return {
        node.get("runtime")
        for node in (graph.get("nodes") or {}).values()
        if node.get("status") != "planned"
        and (host is None or node.get("host") == host)
        and node.get("runtime")
    }


_GGUF_META_CACHE = {}

def gguf_meta(path):
    """Minimal GGUF v2/v3 metadata reader (stdlib only). Cached per file identity."""
    st = os.stat(path)
    key = (os.path.realpath(path), st.st_size, st.st_mtime_ns)
    hit = _GGUF_META_CACHE.get(key)
    if hit is not None:
        return hit
    out = _gguf_meta_uncached(path)
    _GGUF_META_CACHE[key] = out
    return out

def _gguf_meta_uncached(path):
    out = {}
    with open(path, "rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError("not a GGUF file")
        ver, = struct.unpack("<I", f.read(4))
        if ver < 2:
            raise ValueError(f"unsupported GGUF version {ver}")
        _, n_kv = struct.unpack("<QQ", f.read(16))
        fmt = {0:"<B",1:"<b",2:"<H",3:"<h",4:"<I",5:"<i",6:"<f",7:"<?",10:"<Q",11:"<q",12:"<d"}
        def rstr():
            n, = struct.unpack("<Q", f.read(8)); return f.read(n).decode("utf-8", "replace")
        def rval(t):
            if t == 8: return rstr()
            if t == 9:
                et, n = struct.unpack("<IQ", f.read(12))
                if et in fmt and et != 8:
                    size = struct.calcsize(fmt[et])
                    if n <= 256:
                        values = tuple(struct.unpack(fmt[et], f.read(size))[0] for _ in range(n))
                        return ("array", n, None, values)
                    f.seek(size * n, 1); return ("array", n, None)
                h = hashlib.sha256() if et == 8 else None
                for _ in range(n):
                    v = rval(et)
                    if h is not None: h.update(v.encode() + b"\0")
                return ("array", n, h.hexdigest() if h else None)
            s = fmt[t]; return struct.unpack(s, f.read(struct.calcsize(s)))[0]
        for _ in range(n_kv):
            k = rstr(); t, = struct.unpack("<I", f.read(4)); out[k] = rval(t)
    return out

def vocab(meta):
    """(tokenizer model, n_vocab, sha256 of the token list) from GGUF metadata."""
    t = meta.get("tokenizer.ggml.tokens")
    n, h = (t[1], t[2]) if isinstance(t, tuple) else (None, None)
    return meta.get("tokenizer.ggml.model"), n, h

def kv_mib(meta, arch, ctx, kv_type):
    g = lambda k: meta.get(f"{arch}.{k}")
    layers, heads_kv, emb, heads = g("block_count"), g("attention.head_count_kv"), g("embedding_length"), g("attention.head_count")
    if not all(isinstance(x, int) and x for x in (layers, emb, heads)):
        return None
    if isinstance(heads_kv, tuple) and len(heads_kv) == 4 and heads_kv[0] == "array":
        counts = heads_kv[3]
        if len(counts) != layers or not all(isinstance(x, int) and x >= 0 for x in counts):
            return None
        pattern = g("attention.sliding_window_pattern")
        if pattern is None:
            windows = (False,) * layers
        elif isinstance(pattern, tuple) and len(pattern) == 4 and pattern[0] == "array" and len(pattern[3]) == layers:
            windows = pattern[3]
        else:
            return None
        window = g("attention.sliding_window")
        if any(windows) and (not isinstance(window, int) or window <= 0):
            return None
        key_dim = g("attention.key_length") or emb // heads
        value_dim = g("attention.value_length") or key_dim
        if not all(isinstance(x, int) and x > 0 for x in (key_dim, value_dim)):
            return None
        tokens = sum(count * (min(ctx, window) if sliding else ctx)
                     for count, sliding in zip(counts, windows))
        return tokens * (key_dim + value_dim) * KV_BYTES[kv_type] / 2**20
    if not isinstance(heads_kv, int) or heads_kv <= 0:
        return None
    head_dim = g("attention.key_length") or emb // heads
    # Hybrid models (e.g. qwen35) keep KV only on every Nth full-attention
    # layer; the rest carry a small fixed recurrent state.
    interval = g("full_attention_interval")
    attn_layers = -(-layers // interval) if isinstance(interval, int) and interval > 1 else layers
    kv = 2 * attn_layers * heads_kv * head_dim * ctx * KV_BYTES[kv_type]
    ssm_inner, ssm_state = g("ssm.inner_size"), g("ssm.state_size")
    if isinstance(ssm_inner, int) and isinstance(ssm_state, int):
        kv += (layers - attn_layers) * ssm_inner * ssm_state * 4  # f32 recurrent state
    return kv / 2**20

class UniqueKeyLoader(yaml.SafeLoader):
    """Reject duplicate keys: a second alias/node with the same name must not silently win."""
    def construct_mapping(self, node, deep=False):
        seen = set()
        for k, _ in node.value:
            key = self.construct_object(k, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", k.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep)

def load(path):
    with open(path) as f:
        return yaml.load(f, Loader=UniqueKeyLoader)

WARNINGS = []  # margin-only RAM guidance from the last validate() call

def sidecar_budget_errors(graph, sidecar_totals, env=None):
    """#199: class: sidecar models have their own small RAM budget per host (hosts.<h>.sidecar_ram_mib,
    else FAMILIA_SIDECAR_BUDGET_MIB, else 1024 MiB). Over budget is refused, never silently absorbed by
    the primaries' RAM or by evicting them."""
    out = []
    for h, used in sorted(sidecar_totals.items()):
        budget = sidecar_budget_mib((graph.get("hosts") or {}).get(h), env)
        if used > budget:
            out.append(f"hosts.{h}: sidecar models need ~{used:.0f} MiB > sidecar budget {budget} MiB "
                       f"(raise hosts.{h}.sidecar_ram_mib or FAMILIA_SIDECAR_BUDGET_MIB, or drop `class: sidecar` "
                       f"from a model that is really a work model)")
    return out


def validate(graph, check_files=True, host=None):
    del WARNINGS[:]
    """Typed schema check, then GGUF/RAM checks. Returns (errors, {host: est MiB})."""
    errs = validate_types(graph)
    if not errs:  # model database (#51): every node's model has a pinned, card-checked entry
        import model_db
        de, dw = model_db.check_graph(graph)
        errs += de
        WARNINGS.extend(dw)
    if not errs:  # every launched node gets its REQUIRED model parameters (#51)
        for nn, nd in graph["nodes"].items():
            if nd.get("status") == "planned": continue
            if (graph["runtimes"].get(nd["runtime"]) or {}).get("kind", "llama-server") != "llama-server": continue
            try: server_args(graph, nn)
            except SystemExit as ex: errs += [l.replace("graph: ERROR: ", "") for l in str(ex).split("\n") if l]
    errs = list(dict.fromkeys(errs))
    if not errs:
        WARNINGS.extend(routing_warnings(graph))
        WARNINGS.extend(context_target_warnings(graph))
    if errs or not check_files:
        return errs, {}
    # Host scope (same rule as check_swap_budgets): file-existence and RAM totals are only
    # meaningful on the machine that runs them. --host naming another graph host skips them;
    # with no --host, scope to this machine's graph host when it resolves.
    try:
        from start_graph import select_host
        local = select_host(graph)
    except BaseException:
        local = None
    if local not in (graph.get("hosts") or {}):
        local = None
    if host is not None and local is not None and host != local:
        WARNINGS.append(f"file/RAM checks skipped: this machine is graph host {local!r}, not {host!r}; "
                        f"run validate_graph --host {host} on {host}")
        return errs, {}
    if host is None:
        host = local
    hosts, models, totals = graph["hosts"], graph["models"], {}
    sidecar_totals = {}   # class: sidecar RAM per host (#199); also part of `totals` (physical RAM)

    on_demand = {}
    on_demand_nodes = {}
    def _charge(host_name, node_name, mib):
        node = (graph.get("nodes") or {}).get(node_name) or {}
        if node.get("residency") == "on-demand":
            # On-demand primaries replace the resident small-install primary; only the
            # largest swapped-in node is charged.
            on_demand_nodes[node_name] = mib
            return
        totals[host_name] = totals.get(host_name, 0.0) + mib
        if model_class(graph, node_name) == "sidecar":
            sidecar_totals[host_name] = sidecar_totals.get(host_name, 0.0) + mib
    # Runtime bins are repo-relative by contract. Generated/private graph files
    # live below generated/, but keep resolving their bins from the Familia root.
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    selected_runtimes = runtime_names_for_host(graph, host)
    for rn, r in graph["runtimes"].items():
        if "bin" in r and "--check-runtimes" in sys.argv and rn in selected_runtimes:
            b = os.path.join(base, os.path.expanduser(r["bin"]))
            if not os.access(b, os.X_OK): errs.append(f"runtimes.{rn}: binary not executable: {b}"); continue
            import subprocess
            try:
                v = subprocess.run([b, "--version"], capture_output=True, text=True, timeout=30)
            except subprocess.TimeoutExpired:
                errs.append(f"runtimes.{rn}: {b} --version timed out after 30 seconds")
                continue
            problem = runtime_version_error(r, v.returncode, v.stdout + v.stderr)
            if not problem and r.get("kind") == "llama-server":
                try:
                    h = subprocess.run([b, "--help"], capture_output=True, text=True, timeout=30)
                    problem = runtime_feature_error(r, h.returncode, h.stdout + h.stderr)
                except subprocess.TimeoutExpired:
                    problem = f"{b} --help timed out after 30 seconds"
            if problem:
                errs.append(f"runtimes.{rn}: {b} {problem}")
    metas = {}
    for name, n in graph["nodes"].items():
        if n["status"] == "planned": continue
        if host is not None and n["host"] != host: continue
        m = models[n["model"]]
        rt = graph["runtimes"].get(n["runtime"]) or {}
        # sm11-legacy / llama2.c .bin checkpoints are not GGUF
        if rt.get("kind") == "sm11-legacy" or str(m.get("gguf", "")).endswith(".bin"):
            path = os.path.expanduser(m["gguf"])
            if os.path.isfile(path):
                _charge(n["host"], name, os.path.getsize(path) / 2**20 + n.get("cache_ram_mib", 0))
            continue
        path = os.path.expanduser(m["gguf"])
        if not os.path.isfile(path):
            dangling = _storage_module().dangling_link_error(path)
            errs.append(f"nodes.{name}: " + (dangling or f"model file not found: {path}")); continue
        mmproj_path = os.path.expanduser(m["mmproj"]) if m.get("mmproj") else None
        mmproj_mib = 0.0
        if mmproj_path:
            if not os.path.isfile(mmproj_path):
                errs.append(f"nodes.{name}: mmproj file not found: {mmproj_path}")
            else:
                mmproj_mib = os.path.getsize(mmproj_path) / 2**20
                if m.get("mmproj_sha256") and "--verify-sha" in sys.argv:
                    h = hashlib.sha256()
                    with open(mmproj_path, "rb") as f:
                        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
                    if h.hexdigest() != m["mmproj_sha256"]:
                        errs.append(f"models.{n['model']}: mmproj sha256 mismatch ({h.hexdigest()})")
        if m.get("ple"):
            ple_path = os.path.expanduser(m["ple"])
            if not os.path.isfile(ple_path):
                errs.append(f"nodes.{name}: ple file not found: {ple_path}")
            elif m.get("ple_sha256") and "--verify-sha" in sys.argv:
                h = hashlib.sha256()
                with open(ple_path, "rb") as f:
                    for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
                if h.hexdigest() != m["ple_sha256"]:
                    errs.append(f"models.{n['model']}: ple sha256 mismatch ({h.hexdigest()})")
        for l in m.get("loras") or []:
            lp = os.path.expanduser(l["path"]) if isinstance(l, dict) and isinstance(l.get("path"), str) else None
            if lp is None: continue
            if not os.path.isfile(lp):
                errs.append(f"nodes.{name}: lora file not found: {lp}")
            elif l.get("sha256") and "--verify-sha" in sys.argv:
                h = hashlib.sha256()
                with open(lp, "rb") as f:
                    for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
                if h.hexdigest() != l["sha256"]:
                    errs.append(f"models.{n['model']}: lora {os.path.basename(lp)} sha256 mismatch ({h.hexdigest()})")
        try: meta = gguf_meta(path)
        except Exception as e: errs.append(f"nodes.{name}: cannot read GGUF: {e}"); continue
        arch = meta.get("general.architecture")
        _ARCH_ALIAS = {"llama": "large-model", "large-model": "llama"}
        if arch != m["arch"] and _ARCH_ALIAS.get(arch) != m["arch"] and _ARCH_ALIAS.get(m["arch"]) != arch:
            errs.append(f"models.{n['model']}: GGUF architecture is {arch!r}, graph says {m['arch']!r}")
        fq, mq = meta.get("familia.quant"), m.get("quant")  # LittleBit (docs/littlebit.md)
        if fq == "littlebit" and mq != "littlebit": errs.append(f"models.{n['model']}: model is a LittleBit file (familia.quant=littlebit); model must declare quant: littlebit")
        if mq == "littlebit" and fq != "littlebit": errs.append(f"models.{n['model']}: quant: littlebit but {path} has no familia.quant=littlebit marker")
        if mq == "littlebit" and fq == "littlebit" and meta.get("littlebit.format_version") != 1:
            errs.append(f"models.{n['model']}: unsupported littlebit.format_version {meta.get('littlebit.format_version')!r} (this validator knows 1)")
        df = m.get("derived_from")
        if df:  # produced by scripts/scale_down.py (docs/scale-down.md)
            w = f"models.{n['model']}.derived_from"
            mp = os.path.join(os.path.dirname(os.path.abspath(graph.get("_path", "graph.yaml"))), os.path.expanduser(df.get("manifest", "")))
            try: rec = json.load(open(mp))
            except Exception as e: errs.append(f"{w}: manifest unreadable: {e}"); rec = {}
            if rec and rec.get("output_sha256") != df.get("sha256"): errs.append(f"{w}: sha256 does not match manifest")
            if rec and rec.get("output_bytes") != os.path.getsize(path): errs.append(f"{w}: model size differs from scale-down manifest (file changed?)")
            if rec and rec.get("source_bytes") and os.path.getsize(path) >= rec["source_bytes"]: errs.append(f"{w}: scaled model is not smaller than its source")
            if rec and rec.get("arch") != arch: errs.append(f"{w}: scaled arch {arch!r} != manifest arch {rec.get('arch')!r}")
            src = models.get(df.get("model"))
            if src is not None and src.get("arch") != arch: errs.append(f"{w}: arch {arch!r} differs from source model {df.get('model')} ({src.get('arch')!r})")
        train = meta.get(f"{arch}.context_length")
        if isinstance(train, int) and train != m["trained_ctx"]:
            errs.append(f"models.{n['model']}: trained_ctx {m['trained_ctx']} but GGUF says {train}")
        if m["sha256"] != "unmeasured" and "--verify-sha" in sys.argv:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
            if h.hexdigest() != m["sha256"]: errs.append(f"models.{n['model']}: sha256 mismatch ({h.hexdigest()})")
        metas[name] = meta
        kv = kv_mib(meta, arch, n["ctx"], n["kv_type"])
        layers = meta.get(f"{arch}.block_count")
        ngl = n["offload"]["ngl"]
        if ngl and isinstance(layers, int):
            gpus = hosts[n["host"]].get("gpus")
            gpu_index = n["offload"]["main_gpu"]
            if not isinstance(gpus, list) or gpu_index >= len(gpus):
                continue
            gp = gpus[gpu_index]
            if str(n["offload"].get("backend", "")).startswith("cuda-sm11") and isinstance(gp.get("vram_mib"), int) and gp["vram_mib"] <= 384:
                # Graph ngl is a ceiling; server_args emits -ngl auto + --fit for legacy SM11 hosts.
                continue
            frac = min(ngl, layers + 1) / (layers + 1)
            need = frac * (os.path.getsize(path) / 2**20 + mmproj_mib + (kv or 0)) + n["offload"].get("vram_reserve_mib", 0)
            if isinstance(gp.get("vram_mib"), int) and gp["vram_mib"] > 0 and need > gp["vram_mib"]:
                errs.append(f"nodes.{name}: offload ngl {ngl} needs ~{need:.0f} MiB VRAM > GPU {n['offload']['main_gpu']} vram_mib {gp['vram_mib']}")
        # Prompt-cache state for one full slot is roughly that slot's KV; if
        # --cache-ram is smaller, llama.cpp skips caching on every request.
        state = kv_mib(meta, arch, n["ctx"] // n["parallel"], n["kv_type"])
        if n.get("embeddings"): state = None  # embedding servers keep no prompt cache
        cache_mib = prompt_cache_mib(graph, name)
        if state is not None and cache_mib < state:
            msg = (
                f"nodes.{name}: cache_ram_mib {cache_mib} < estimated per-slot prompt state "
                f"{state:.0f} MiB (prompt cache would always be skipped)"
            )
            # Phones stay strict unless mmap spill is configured: then a small cache_ram_mib
            # matches install/lib/oneshot.py (resident KV window) and router swap.
            hk = (hosts.get(n["host"]) or {}).get("kind")
            hos = str((hosts.get(n["host"]) or {}).get("os") or "").lower()
            androidish = hk == "phone" or hos.startswith("android")
            spill_node = (
                n.get("load_mode") == "mmap"
                and (n.get("spill_path") or n.get("slot_save"))
                and n.get("swap_budget_mib") is not None
            )
            small_phone_cache = isinstance(n.get("cache_ram_mib"), int) and n["cache_ram_mib"] <= 512
            if androidish and spill_node and small_phone_cache:
                WARNINGS.append(msg + " (phone spill: small prompt cache is intentional)")
            elif androidish:
                errs.append(msg)
            else:
                WARNINGS.append(msg + " (non-Android: advisory; raise cache_ram_mib when you want prompt cache)")
        weight_mib = os.path.getsize(path) / 2**20 + mmproj_mib
        # Software VVRAM (docs/vvram-ssd/LAYER.md): mmap + swap_budget means weights are
        # file/swap-backed; counting the full GGUF as RAM hard-fails named large model on 24 GiB hosts.
        # Still charge KV + cache_ram + overhead; warn so operators keep swap measured.
        if n.get("load_mode") == "mmap" and n.get("swap_budget_mib"):
            WARNINGS.append(
                f"nodes.{name}: mmap+swap_budget — GGUF {weight_mib:.0f} MiB not charged to hard RAM total"
            )
            weight_mib = 0.0
        _charge(n["host"], name, weight_mib + (kv or 0) + 256 + cache_mib)
    for sn, sp in (graph.get("speculative") or {}).items():
        t = graph["nodes"][sp["target"]]
        if "planned" in (t["status"], sp.get("status")) or sp["mode"] != "draft" or sp["target"] not in metas: continue  # planned speculation loads nothing
        d = models[sp["draft"]]; dp = os.path.expanduser(d["gguf"])
        if not os.path.isfile(dp): errs.append(f"speculative.{sn}: draft file not found: {dp}"); continue
        dmeta = gguf_meta(dp)
        tv, dv = vocab(metas[sp["target"]]), vocab(dmeta)
        # DFlash2 borrows the target embeddings; draft GGUF arch is dflash, not a vocab twin.
        if sp.get("spec_type") != "draft-dflash2" and (tv != dv or None in tv):
            errs.append(f"speculative.{sn}: tokenizer/vocab mismatch target {tv[:2]} hash {str(tv[2])[:12]} vs draft {dv[:2]} hash {str(dv[2])[:12]}")
        if sp.get("spec_type") == "draft-dflash2":
            tarch = (metas[sp["target"]] or {}).get("general.architecture")
            darch = dmeta.get("general.architecture")
            if tarch not in (None, "lfm3"):
                errs.append(f"speculative.{sn}: draft-dflash2 target arch {tarch!r} is not lfm3")
            if darch not in (None, "dflash"):
                errs.append(f"speculative.{sn}: draft-dflash2 draft arch {darch!r} is not dflash")
        dctx = sp.get("draft_ctx", t["ctx"])
        dkv = kv_mib(dmeta, dmeta.get("general.architecture"), dctx, sp.get("draft_kv_type", t["kv_type"])) or 0
        draft_mib = os.path.getsize(dp) / 2**20 + dkv  # draft weights + its KV
        if sp["target"] in on_demand_nodes:
            on_demand_nodes[sp["target"]] += draft_mib
        else:
            totals[t["host"]] = totals.get(t["host"], 0.0) + draft_mib
    for node_name, mib in on_demand_nodes.items():
        h = graph["nodes"][node_name]["host"]
        on_demand[h] = max(on_demand.get(h, 0.0), mib)
    for h, extra in on_demand.items():
        # The swapped-in on-demand primary replaces the resident primaries of that host.
        resident = totals.get(h, 0.0)
        if extra > resident:
            totals[h] = extra
    def _android_host(h):
        hh = hosts.get(h) or {}
        hos = str(hh.get("os") or "").lower()
        return hh.get("kind") == "phone" or hos.startswith("android")

    def _swap_rich_host(h):
        """Non-Android host that declares swap budget on an active node, or measured swap >= 32 GiB."""
        if _android_host(h):
            return False
        for _n, nd in graph["nodes"].items():
            if nd.get("host") != h or nd.get("status") == "planned":
                continue
            if int(nd.get("swap_budget_mib") or 0) >= 8192:
                return True
        # Live swap only describes this machine: use it for the local graph host alone
        # (angel's swap must not make miryam look swap-rich).
        if local is not None and h != local:
            return False
        have = host_swap_total_mib()
        if have is not None and have >= 32768:
            return True
        return False

    errs.extend(sidecar_budget_errors(graph, sidecar_totals))
    for h, total in totals.items():
        # RAM safety (docs/ram-safety.md). Android phones stay hard-fail on overcommit.
        # Swap-rich desktops/laptops/servers (angel-class): overcommit and tight margins are
        # advisory — software VVRAM / large swap is the intended path.
        hh = hosts.get(h)
        ram, src = host_ram_mib(h, hh, local)
        if ram is None:
            # #224: fail closed. Undeclared host -> error; declared host with unknown RAM ->
            # error unless swap-rich (then an explicit "reserve check skipped" warning).
            e, w = unknown_ram_verdict(h, hh is not None, (hh is not None) and _swap_rich_host(h), total, src)
            errs.extend(e); WARNINGS.extend(w)
            continue
        hh = hh or {}
        reserve = hh.get("reserve_ram_mib") or 0
        soft = _swap_rich_host(h)
        if total > ram:
            msg = f"hosts.{h}: estimated RAM {total:.0f} MiB exceeds physical ram_mib {ram} MiB (overcommit)"
            phone_marginal = phone_ctx.is_phone_host(hh) and phone_ctx.memory_marginal_ok()
            if soft:
                WARNINGS.append(msg + " (swap-rich non-Android: advisory; see docs/vvram-ssd/LAYER.md)")
            elif phone_marginal:
                WARNINGS.append(msg + " (FAMILIA_MEMORY_MARGINAL_OK: advisory on phone)")
            else:
                errs.append(msg)
            if not soft and not phone_marginal:
                continue
        if total + reserve > ram:
            WARNINGS.append(
                f"hosts.{h}: estimated RAM {total:.0f} MiB + provisional reserve {reserve} MiB exceeds ram_mib {ram} MiB "
                f"(guidance, not a hard limit; see docs/ram-safety.md)")
        free_after = ram - total
        # Small-host floor: skip noise on swap-rich angel-class; keep for phones / tight hosts
        if (not soft) and ram < 8192 and free_after < 2048:
            WARNINGS.append(
                f"hosts.{h}: estimated free after nodes {free_after:.0f} MiB < 2048 MiB provisional floor "
                f"on host with ram_mib {ram} < 8192 (guidance; see docs/ram-safety.md)")
    known_roles = set(FAIL_CLOSED_TYPES) | set(TOOL_CAPABLE_BY_TYPE) | {"stt", "tts"}
    for nn, nd in (graph.get("nodes") or {}).items():
        model = (graph.get("models") or {}).get(nd.get("model")) or {}
        for raw in (nd.get("role"), model.get("role")):
            normalized = normalize_role(raw)
            if isinstance(raw, str) and raw and normalized not in known_roles:
                errs.append(f"nodes.{nn}: unknown or non-ASCII role {raw!r} (TR-3; fail closed)")

    # TR-4 (#621): refuse node.role override when either node.role or model.role is fail-closed
    for nn, nd in (graph.get("nodes") or {}).items():
        if nd.get("role"):
            nr = normalize_role(nd["role"])
            mr = normalize_role(((graph.get("models") or {}).get(nd.get("model")) or {}).get("role"))
            if (nr in FAIL_CLOSED_TYPES or mr in FAIL_CLOSED_TYPES) and nr != mr:
                # Allow guardian/pentest/defender aliases among themselves (e.g. public flavor), but reject routable overrides
                if not (nr in FAIL_CLOSED_TYPES and mr in FAIL_CLOSED_TYPES):
                    errs.append(f"nodes.{nn}: role {nd['role']!r} overrides fail-closed model role {mr!r} (TR-4)")

    for msg in check_vvram_policy(graph, metas=metas):
        m = re.search(r"host '([^']+)'", msg)
        hi = (graph.get("hosts") or {}).get(m.group(1)) if m else None
        if phone_ctx.is_phone_host(hi) and phone_ctx.memory_marginal_ok():
            WARNINGS.append(msg + " (FAMILIA_MEMORY_MARGINAL_OK: advisory)")
        else:
            errs.append(msg)
    return errs, totals

# Vulkan llama.cpp builds allocate ~1.83 GB of Vulkan host buffers in shmem even with -ngl 0
# (miryam, b11374), which counts against the memcap scope and stalls the server. With no GPU
# layers, hide the Vulkan devices. An explicit GGML_VK_VISIBLE_DEVICES in env wins.
# Race #83: also when offload.backend is cpu (ngl may be omitted in odd graphs). Never touch
# VK_ICD_FILENAMES / Mesa in the login shell — per-process spawn env only (Platform gpu-path-layout).
def tool_key_path(n, env=None):
    """Path of the per-instance key file for a node. Never a graph.yaml value.
    The file is not created here; serve.sh / bind_auth_guard.py --ensure creates it
    once (0600) at launch if needed."""
    import familia_auth
    env = os.environ if env is None else env
    return (env.get("API_KEY_FILE") or env.get("FAMILIA_API_KEY_FILE")
            or familia_auth.instance_key_file(port=n["port"], env=env))


def tool_key_file(n, env=None):
    """Per-instance key file (created 0600 once, never rotated).
    Fails closed: no readable key -> SystemExit, the node does not start."""
    import familia_auth
    env = os.environ if env is None else env
    path = tool_key_path(n, env)
    try:
        k = familia_auth.load_or_create_key_file(path, env=env)
        familia_auth.seed_instance_from_file(n["port"], path, env=env)
    except OSError as e:
        raise SystemExit(f"graph: ERROR: node on port {n['port']}: cannot create its API key file ({e.__class__.__name__}); not starting")
    if not k:
        raise SystemExit(f"graph: ERROR: node on port {n['port']}: empty API key file; not starting")
    return path

def server_env(graph, name, env=None):
    import miryam_perf_seatbelts as mps
    env = dict(os.environ if env is None else env)
    if mps.node_wants_cpu(graph, name) and "GGML_VK_VISIBLE_DEVICES" not in env:
        env["GGML_VK_VISIBLE_DEVICES"] = ""
    return env

def merge_args(base, extra):
    """base argv plus extra: a flag already in base keeps base's value unless extra is a
    model REQUIRED value for -b/-ub (base has none of those)."""
    have = set(x for x in base if x.startswith("-"))
    out, i = list(base), 0
    alias = {"--ctx-size": "-c", "--parallel": "-np", "--embedding": "--embeddings", "--n-gpu-layers": "-ngl", "--gpu-layers": "-ngl"}
    while i < len(extra):
        f = extra[i]
        v = extra[i + 1] if i + 1 < len(extra) and not (extra[i + 1].startswith("-") and not extra[i + 1][1:2].isdigit()) else None
        if f not in have and alias.get(f) not in have:
            out.append(f)
            if v is not None: out.append(v)
        i += 2 if v is not None else 1
    return out

# Model roles the green-roomz graph-proxy manifest can carry (start_graph.local_topology).
PROXY_ROUTABLE_ROLES = ("chat", "coder", "general", "reasoning", "vision", "omni")


def context_target_warnings(graph):
    """Report legacy placements below the fleet's per-slot context target."""
    out = []
    for name, node in sorted((graph.get("nodes") or {}).items()):
        ctx, parallel = node.get("ctx"), node.get("parallel")
        if not isinstance(ctx, int) or not isinstance(parallel, int) or parallel <= 0:
            continue
        per_slot = ctx // parallel
        if per_slot < 65536:
            detail = ("below even the 32768 exceptionally-small-host exception"
                      if per_slot < 32768 else "requires a documented, measured exceptionally-small-host exception")
            out.append(f"nodes.{name}: {per_slot} context tokens per slot below the 65536 fleet target; {detail} "
                       "(REQUIREMENTS.md); do not exceed the model's supported context")
    return out


def routing_warnings(graph):
    """Config that validates but will not route the way it reads. Advisory (WARNING lines),
    so existing graphs keep validating; each names the key to change."""
    out = []
    nodes, models = graph.get("nodes") or {}, graph.get("models") or {}
    for nn, n in sorted(nodes.items()):
        if quantized_v_needs_fa(n):
            out.append(f"nodes.{nn}: kv_type {n['kv_type']} with flash_attn: false; llama-server refuses a quantized "
                       f"V cache without flash attention, so it is launched with -fa on (set flash_attn: true to make that explicit)")
    for a, al in sorted((graph.get("aliases") or {}).items()):
        import graph_types as _gt
        prim = _gt.alias_primary(al)
        n = nodes.get(prim) if prim else None
        if not n or n.get("status") != "active":
            continue
        if n.get("embeddings"):
            continue
        role = node_type(graph, prim)
        model = models.get(n.get("model")) or {}
        model_role = normalize_role(model.get("role"))
        if is_fail_closed(graph, prim):
            out.append(f"aliases.{a}: node {prim!r} has fail-closed role (node {role!r}, model {model_role!r}); "
                       f"familia start refuses it (fail-closed models cannot be made proxy-routable) -- "
                       f"reach it directly on its port or drop the alias")
        elif role not in PROXY_ROUTABLE_ROLES:
            out.append(f"aliases.{a}: node {al['node']!r} has role {role!r}; familia start "
                       f"refuses it (graph-proxy routes {'/'.join(PROXY_ROUTABLE_ROLES)} and embeddings) -- "
                       f"reach it directly on its port or drop the alias")
    for name, n in sorted(nodes.items()):
        if n.get("tool_route") and "server_tools" not in n and tool_capable(graph, name):
            out.append(f"nodes.{name}.tool_route: ignored for tools -- the node is directly tool-capable "
                       f"and keeps its own --tools grant; set tool_capable: false to execute tools only on "
                       f"{n['tool_route']!r}")
    return out


def explain(graph, name):
    import model_db, model_params as mp
    n = graph["nodes"][name]; m = graph["models"][n["model"]]
    e = model_db.load(m["db"]) if m.get("db") else None
    if e is None: return [f"nodes.{name}: no model database entry"]
    rp = e.get("required_params") or {}
    out = [f"node {name}: {e['id']} ({rp.get('kind')}), native ctx {rp.get('native_ctx')} ({rp.get('native_ctx_source')}), node ctx {n.get('ctx')} x {n.get('parallel')} slot(s)"]
    for it in rp.get("items") or []:
        ov = model_db._ovr(n.get("override_reasons") or {}, it["flag"])
        out.append(f"  {it['class']:<11} {it['flag']} {it.get('value') or ''}  <- {it['source']}" + (f"  [override: {ov}]" if ov else "") + ("  [client]" if it.get("client") else ""))
    _, errs, notes = model_db.node_params(graph, name, e)
    out += [f"  ERROR {x}" for x in errs] + [f"  note: {x}" for x in notes]
    return out


_NODE_TAGS = {}  # node name -> model tags, filled by server_args (storage.yaml tag matching)


def _storage_module():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import storage
    return storage


def slot_save_dir(n, name, model_tags=None):
    """Directory for llama-server --slot-save-path: node.spill_path (per-node override), else the
    storage.yaml slots dir ~/.config/familia/storage.yaml resolves for this node's model tags
    (only when storage.yaml exists), else ~/.cache/familia/slots/<node>."""
    if not n.get("spill_path"):
        st = _storage_module()
        if st.has_config():
            try:
                d, notes = st.resolve("slots", model_tags, create=False)
                for x in notes:
                    print(f"graph: WARNING: {x}", file=sys.stderr)
                return os.path.join(d, name)
            except st.StorageError as e:
                print(f"graph: WARNING: {e}", file=sys.stderr)
    raw = n.get("spill_path") or f"~/.cache/familia/slots/{name}"
    return os.path.expanduser(raw)

def ensure_private_slot_dir(n, name):
    """Create the slot-save dir owner-only (0700); tighten it if it already exists (CC-R4).
    For the default ~/.cache/familia/slots/<node>, ~/.cache/familia and slots/ get 0700 too."""
    d = slot_save_dir(n, name, _NODE_TAGS.get(name))
    os.makedirs(d, mode=0o700, exist_ok=True)
    legacy = os.path.expanduser("~/.cache/familia")
    top = legacy if os.path.abspath(d).startswith(os.path.abspath(legacy) + os.sep) else d
    p, stop = os.path.abspath(d), os.path.abspath(top)
    while True:
        if os.path.islink(p):  # os.chmod follows links; never retarget a symlink's target
            print(f"warning: not chmodding symlink {p}", file=sys.stderr)
        else:
            try:
                os.chmod(p, 0o700)
            except OSError as e:
                print(f"warning: could not chmod 0700 {p}: {e}", file=sys.stderr)
        if p == stop or not p.startswith(stop + os.sep):
            break
        p = os.path.dirname(p)
    return d

def vvram_spill_configured(n):
    import ctx_vvram
    return ctx_vvram.vvram_spill_configured(n)

def admit_peak_mib(graph, name):
    import ctx_vvram
    return ctx_vvram.admit_peak_mib(graph, name, gguf_meta=gguf_meta, kv_mib=kv_mib)

def check_vvram_policy(graph, metas=None):
    import ctx_vvram
    return ctx_vvram.check_vvram_policy(graph, metas=metas, gguf_meta=gguf_meta, kv_mib=kv_mib)

def unknown_ram_verdict(h, declared, swap_rich, total, src):
    """(errors, warnings) for a host whose RAM could not be determined (#224). Fails closed."""
    if not declared:
        return [f"hosts.{h}: nodes placed on host {h!r} which is not declared in graph hosts "
                f"(estimated {total:.0f} MiB; RAM unknown)"], []
    if swap_rich:
        return [], [f"hosts.{h}: RAM unknown ({src}); RAM reserve check SKIPPED for estimated "
                    f"{total:.0f} MiB (swap-rich host; run scripts/host_measure.py on {h})"]
    return [f"hosts.{h}: RAM unknown ({src}) and host is not swap-rich; cannot verify estimated "
            f"{total:.0f} MiB + reserve fits (fail closed; run scripts/host_measure.py on {h})"], []

def live_ram_mib():
    """Physical RAM MiB of this machine from a live probe, or None (#224)."""
    try:
        import host_measure
        v = host_measure._meminfo_mib()
        return int(v) if v else None
    except Exception:
        return None

def host_ram_mib(name, host, local=None):
    """(ram_mib, source) for a graph host (#224). No master inventory: the graph's ram_mib is a
    dated snapshot; on the local graph host a live probe is preferred. Unknown -> (None, why)."""
    live = live_ram_mib() if (local is not None and name == local) else None
    v = (host or {}).get("ram_mib")
    snap = v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None
    if live and snap:  # safe fallback: budget against the smaller figure
        return min(live, snap), "live probe" if live < snap else "graph snapshot"
    if live:
        return live, "live probe"
    if snap:
        return snap, "graph snapshot"
    if not host:
        return None, f"host {name!r} not declared in graph hosts"
    reported = host.get("reported") if isinstance(host.get("reported"), dict) else {}
    rv = reported.get("ram_mib")
    if host.get("allow_unmeasured_placement") is True and isinstance(rv, int) and not isinstance(rv, bool) and rv > 0:
        return rv, "reported"
    return None, "no ram_mib snapshot and no live probe"

def host_swap_total_mib():
    """Total swap MiB on this machine, or None if unknown. FreeBSD swapinfo -k; Linux /proc/swaps."""
    try:
        if os.path.exists("/proc/swaps"):
            total_kib = 0
            with open("/proc/swaps") as f:
                next(f, None)
                for line in f:
                    parts = line.split()
                    if len(parts) >= 3 and parts[2].isdigit():
                        total_kib += int(parts[2])
            return total_kib // 1024
        import subprocess
        r = subprocess.run(["swapinfo", "-k"], capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            return None
        total = 0
        for line in r.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] != "Device" and parts[1].isdigit():
                total += int(parts[1])
        return total // 1024 if total else 0
    except Exception:
        return None

def check_swap_budgets(graph, host=None):
    """Errors when an active local node's swap_budget_mib exceeds *this* machine's swap.

    Host-local only: budgets for other graph hosts are ignored here (run on angel for angel).
    If --host names a different host than the OS/local_names match, that scope is skipped.
    """
    errs = []
    try:
        from start_graph import select_host, StartupError
        local = select_host(graph)
    except Exception:
        local = None
    scope = host if host is not None else local
    if scope is None:
        errs.append("--check-swap: cannot resolve local graph host (set --host or hosts.*.local_names)")
        return errs
    if local is not None and scope != local:
        # Measuring this box's swap against angel's budget would false-fail.
        WARNINGS.append(
            f"--check-swap skipped: this machine is graph host {local!r}, not {scope!r}; "
            f"run validate_graph --check-swap on {scope}"
        )
        return errs
    need = {}  # host -> (budget, [node names])
    for name, n in (graph.get("nodes") or {}).items():
        if n.get("status") != "active" or n.get("host") != scope:
            continue
        b = n.get("swap_budget_mib")
        if b is None:
            continue
        h = n.get("host")
        budget, names = need.get(h, (0, []))
        need[h] = (max(budget, int(b)), names + [name])
    if not need:
        return errs
    have = host_swap_total_mib()
    if have is None:
        errs.append("--check-swap: could not read host swap (swapinfo /proc/swaps)")
        return errs
    for h, (budget, names) in need.items():
        if have < budget:
            errs.append(
                f"host {h!r}: swap total {have} MiB < swap_budget_mib {budget} "
                f"(nodes: {', '.join(names)}; see docs/vvram-ssd/LAYER.md)"
            )
    return errs

# Per-TYPE --tools policy (DUP-04, CFG-SPEC-TOOLS-002). TYPE = node.role else models[model].role.
# chat/general: read-only introspection; coder: full agentic set; embed/decision/reasoning: none;
# guardian/pentest: current pentest-policy mode (empty allow-list now). node.server_tools overrides.
# "none" is represented as [] and maps to omitting --tools: llama.cpp has no "none" token and is
# tools-disabled by default (docs/config/routing-spec.md CFG-SPEC-TOOLS).
# Capability-based tools default (CFG-SPEC-TOOLS-007..010). Any node whose model can use tools
# gets "all" by default; a node whose tool use goes through nexus/graph routing (`tool_route:
# <node>`) is tool-capable via routing. guardian/pentest/defender always fail closed (TOOLS-005);
# a present `server_tools` key is authoritative (TOOLS-006). "none" is [] -> no --tools flag.
FAIL_CLOSED_TYPES = ("guardian", "pentest", "defender")


def is_fail_closed(graph, name):
    """True if either the node's normalized role or its model's normalized role is fail-closed.
    Prevents role overrides on a node from bypassing fail-closed model restrictions (TR-4, #621)."""
    n = (graph.get("nodes") or {}).get(name) or {}
    node_role = normalize_role(n.get("role"))
    if node_role in FAIL_CLOSED_TYPES or is_unknown_role(node_role):
        return True
    m = (graph.get("models") or {}).get(n.get("model")) or {}
    model_role = normalize_role(m.get("role"))
    return model_role in FAIL_CLOSED_TYPES or is_unknown_role(model_role)


def normalize_role(role):
    """Casefold + NFKC so Guardian / GUARDIAN / fullwidth forms match the TYPE names.

    Applied wherever a role is compared to FAIL_CLOSED_TYPES or TOOL_CAPABLE_BY_TYPE
    (node_type, tool_policy, Hermes, proxy). Non-ASCII lookalikes that are not NFKC
    equivalent are not remapped — they simply miss the known TYPE tables (fail safe:
    no TYPE presumption of tool capability).
    """
    if not isinstance(role, str) or not role:
        return role
    role = "".join(c for c in role if unicodedata.category(c) != "Cf").strip()
    return unicodedata.normalize("NFKC", role).casefold()
# TYPE presumption when neither node nor model declares `tool_capable`.
# text/vision/audio are catalog roles (phone models) and graph-facing names. They get the
# same default as chat/coder. decision/embed/diffusion stay without that default.
TOOL_CAPABLE_BY_TYPE = {"coder": True, "chat": True, "general": True, "reasoning": True,
                        "text": True, "vision": True, "audio": True, "omni": True,
                        "embed": False, "decision": False, "diffusion": False}


def is_unknown_role(role):
    """Unknown non-empty roles are fail-closed until explicitly catalogued."""
    if not isinstance(role, str) or not role:
        return False
    return role not in (set(FAIL_CLOSED_TYPES) | set(TOOL_CAPABLE_BY_TYPE) | {"stt", "tts"})
# The default grant for a tool-capable model is the full llama-server tool set.
# READ_ONLY_TOOLS remains the file-only subset; it is not the default.
# decision/embed/diffusion and guardian/pentest/defender do not get this default.
DEFAULT_SERVER_TOOLS = [
    "read_file", "file_glob_search", "grep_search",
    "exec_shell_command", "write_file", "edit_file", "get_info",
]
READ_ONLY_TOOLS = ["read_file", "file_glob_search", "grep_search", "get_info"]
TOOL_POLICY_BY_TYPE = {t: (list(DEFAULT_SERVER_TOOLS) if c else []) for t, c in TOOL_CAPABLE_BY_TYPE.items()}
TOOL_POLICY_BY_TYPE.update({t: [] for t in FAIL_CLOSED_TYPES})


def node_type(graph, name):
    n = graph["nodes"][name]
    if n.get("role"):
        return normalize_role(n["role"])
    m = (graph.get("models") or {}).get(n.get("model")) or {}
    return normalize_role(m.get("role"))


# TR-6: one shared loopback check (scripts/loopback.py); _loopback kept for callers/tests.
_loopback = is_loopback


def tool_capable(graph, name):
    """Direct capability: node.tool_capable > model.tool_calls > TYPE presumption."""
    n = graph["nodes"][name]
    if isinstance(n.get("tool_capable"), bool):
        return n["tool_capable"]
    m = (graph.get("models") or {}).get(n.get("model")) or {}
    if isinstance(m.get("tool_calls"), bool):
        return m["tool_calls"]
    return TOOL_CAPABLE_BY_TYPE.get(node_type(graph, name), False)


def tool_route(graph, name):
    """Validated nexus tool target for `name`, or None. Comes only from graph config: the target
    must be an existing, directly tool-capable, non-fail-closed node that is not itself routed."""
    nodes = graph.get("nodes") or {}
    t = (nodes.get(name) or {}).get("tool_route")
    if not isinstance(t, str) or t == name or t not in nodes:
        return None
    if is_fail_closed(graph, t) or nodes[t].get("tool_route"):
        return None
    if not tool_capable(graph, t) or tool_policy(graph, t) == []:
        return None
    return t


def tool_policy(graph, name):
    """Tools grant for a node: "all", a list of tool names, or [] (no tools). Every grant goes
    through here (launcher, nexus routing).
    - guardian/pentest/defender fail closed to [] regardless of override or route (TOOLS-005).
    - A present `server_tools` key is authoritative: "all"/non-empty list verbatim; [], none,
      false, "" are an explicit opt-out, also via nexus (TOOLS-006/009).
    - Otherwise capability: directly tool-capable on a loopback bind -> DEFAULT_SERVER_TOOLS
      (the full set, including shell and write). A tool server still requires --api-key-file (H4).
      tool-capable via a validated `tool_route` -> the target's tool_policy (TOOLS-009); else []."""
    n = graph["nodes"][name]
    if is_fail_closed(graph, name):
        return []
    if "server_tools" in n:
        st = n.get("server_tools")
        if st == "all":
            return "all"
        if isinstance(st, list) and st:
            return st
        return []
    if tool_capable(graph, name) and _loopback(n.get("bind")):
        return list(DEFAULT_SERVER_TOOLS)
    t = tool_route(graph, name) if n.get("tool_route") else None
    if t:
        return tool_policy(graph, t)  # routed grant = the target's own validated grant
    return []


def tools_argv(graph, name):
    """argv fragment for --tools; [] when the explicit decision is no tools."""
    pol = tool_policy(graph, name)
    n = graph["nodes"][name]
    # Routed-only nodes execute tools on their nexus target, not via their own --tools.
    if pol and "server_tools" not in n and not tool_capable(graph, name):
        return []
    if pol == "all":
        return ["--tools", "all"]
    if isinstance(pol, list) and pol:
        return ["--tools", ",".join(pol)]
    return []


def launch_auth_argv(graph, name, env=None):
    """Always pass --api-key-file (CFG-CRED-009 / CFG-GRAPH-NODES-112). The key FILE is
    passed, never the key, so it does not show in argv/ps. Path only: the file is created
    at launch if missing."""
    return ["--api-key-file", tool_key_path(graph["nodes"][name], env)]


# Llama Chat agent mode. --tools grants the server tools; /props.ui_agent stays false
# until --ui-agent, and Llama Chat then sends a classic request with no tools.
LLAMA_CHAT_AGENT_ARGV = ["--ui-agent"]
# Llama Chat "Enable MCP" checkbox. On whenever a launch carries a tools grant.
LLAMA_CHAT_MCP_ARGV = ["--ui-config", '{"enableMcp":true}']


def llama_chat_ui_argv(key_path):
    import json
    try:
        with open(key_path, encoding="utf-8") as f:
            keys = [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]
    except OSError:
        keys = []
    if not keys:
        return list(LLAMA_CHAT_MCP_ARGV)
    path = os.path.join(os.path.dirname(key_path), "llama-chat.json")
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"enableMcp": True, "apiKey": keys[-1]}, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return ["--ui-config-file", path]


def launch_tools_argv(graph, name):
    """--tools plus, on every tool-enabled server, Enable MCP and --api-key-file (H4): llama-server
    then requires the per-instance key on every endpoint, /tools included. The key FILE is passed,
    never the key, so it does not show in argv/ps. No-tools launches still get the key
    from server_args via launch_auth_argv."""
    ta = tools_argv(graph, name)
    return (ta + LLAMA_CHAT_AGENT_ARGV + llama_chat_ui_argv(tool_key_path(graph["nodes"][name]))
            + launch_auth_argv(graph, name)) if ta else []


def quantized_v_needs_fa(n):
    """llama-server refuses a quantized V cache without flash attention ('quantized V cache requires
    flash_attn'): kv_type q8_0/q4_0 with flash_attn: false is launched with -fa on (and warned)."""
    return n.get("kv_type") in ("q8_0", "q4_0") and not n.get("flash_attn")


# Architectures whose KV cache is partly recurrent/SSM or sliding-window. llama.cpp (b11374 verified on a
# throwaway qwen35 server, b12844 source: common_init_ and server load_model) ACCEPTS the shift flags there
# but disables them with a warning, so generation still ends with finish_reason "length" at n_ctx. The flags
# are therefore still passed (harmless, and they take effect if a build learns to shift); for these archs the
# router's sliding window and max_tokens clamp (graph_router._fit_context) are the working fallback, and a
# warning is logged when the argv is built.
NON_SHIFTABLE_ARCH = {"qwen35", "qwen35moe", "qwen3next", "mamba", "mamba2", "rwkv6", "rwkv7", "jamba",
                      "falcon-h1", "lfm2", "lfm3", "gemma3n", "granitehybrid", "nemotron_h"}
# Archs whose server build never honors the shift flags AND where the cache-reuse/shift pair does nothing but
# log warnings: no default flags at all (an explicit node.context_shift true/N still passes them).
# qwen4exp (hybrid linear + sparse attention): b12977 logs "KV cache shifting is not supported" and
# "cache_reuse is not supported" and disables both.
NO_SHIFT_FLAGS_ARCH = {"qwen4exp"}
DEFAULT_KEEP = 512


def agent_nodes(graph):
    """Nodes that serve an agent (agents.<a>.aliases.<role> -> alias or node -> node)."""
    import graph_types as _gt
    out = set()
    for ag in (graph.get("agents") or {}).values():
        for ref in (ag.get("aliases") or {}).values():
            al = (graph.get("aliases") or {}).get(ref)
            tgt = _gt.alias_primary(al) if al is not None else ref
            if tgt in (graph.get("nodes") or {}):
                out.add(tgt)
    return out


def context_shift_argv(graph, name):
    """`--context-shift --keep N --cache-reuse 256` for EVERY non-embedding node by default so a long
    loop keeps generating (and re-uses its prefix) instead of stopping with finish_reason "length".
    node.context_shift: false = off, true = default keep, N = keep N tokens.
    Archs whose KV cannot shift (recurrent/hybrid) still get the flags; llama.cpp disables them with
    its own warning, so we log ours and rely on the router's sliding window for that arch only."""
    n = graph["nodes"][name]
    want = n.get("context_shift")
    if want is False or n.get("embeddings"):
        return []
    arch = str((graph["models"].get(n.get("model")) or {}).get("arch") or "").casefold()
    if want is None and arch in NO_SHIFT_FLAGS_ARCH:
        return []
    if want is None:
        want = True
    keep = DEFAULT_KEEP if want is True else int(want)
    if keep < 0:
        raise SystemExit(f"graph: ERROR: nodes.{name}: context_shift keep must be >= 0")
    if arch in NON_SHIFTABLE_ARCH:
        print(f"graph: WARNING: nodes.{name}: arch {arch!r} cannot shift its KV cache; llama.cpp will disable "
              "--context-shift for it. The router's sliding window and max_tokens clamp apply instead.",
              file=sys.stderr)
    return ["--context-shift", "--keep", str(keep), "--cache-reuse", "256"]


_MIB = 1024 * 1024
# A cache under this is left off: llama.cpp stops if the cache cannot hold the
# experts one batch selects. A large MoE (10% of experts at or above 512 MiB)
# keeps that floor; a small MoE may use a cache down to 128 MiB.
_MOE_CACHE_FLOOR_LARGE = 512
_MOE_CACHE_FLOOR_SMALL = 128
# MoE architectures whose name does not contain "moe".
_MOE_ARCHS = {
    "gpt-oss",
    "qwen4exp",
    "qwen35moe",
    "qwen3moe",
}


def is_moe_arch(arch):
    """True for a Mixture-of-Experts architecture (name contains moe, or a known exception)."""
    a = str(arch or "").casefold()
    return "moe" in a or a in _MOE_ARCHS


def moe_weight_mib(model, entry=None):
    """(file MiB or None, expert MiB or None).

    Expert bytes default to 90% of the file: on an A3B-class MoE the experts are
    most of the GGUF. model.expert_mib overrides that when the record has a count.
    """
    raw = None
    if isinstance(entry, dict) and entry.get("bytes"):
        raw = int(entry["bytes"])
    elif isinstance(model, dict) and model.get("bytes"):
        raw = int(model["bytes"])
    if isinstance(model, dict) and model.get("expert_mib") is not None:
        expert = int(model["expert_mib"])
    elif raw:
        expert = (raw * 9 // 10) // _MIB
    else:
        expert = None
    return (raw // _MIB) if raw else None, expert


def _offload_gpu(graph, node):
    """(gpu in use, vram_mib). vram_mib is 0 on shared memory and None when unmeasured."""
    off = node.get("offload") or {}
    try:
        ngl = int(off.get("ngl") or 0)
    except (TypeError, ValueError):
        ngl = 0
    if ngl <= 0:
        return False, None
    host = (graph.get("hosts") or {}).get(node.get("host")) or {}
    gpus = host.get("gpus") or []
    idx = off.get("main_gpu") if isinstance(off.get("main_gpu"), int) else 0
    vram = None
    if isinstance(gpus, list) and 0 <= idx < len(gpus) and isinstance(gpus[idx], dict) and "vram_mib" in gpus[idx]:
        vram = gpus[idx].get("vram_mib")
    return True, vram


def moe_cache_mib(expert_mib, vram_mib, ram_mib, reserve_mib):
    """VRAM cache size: about 10% of the experts, capped by the memory that holds it.

    Discrete VRAM caps the cache at a quarter of that GPU. Shared or unmeasured
    VRAM caps it at a tenth of host RAM after the reserve. 0 leaves the cache off
    (llama.cpp's own default) when there is no size to trust or the cap is too
    small to hold one batch of experts.
    """
    if not expert_mib or expert_mib <= 0:
        return 0
    natural = int(expert_mib) // 10
    floor = _MOE_CACHE_FLOOR_SMALL if natural < _MOE_CACHE_FLOOR_LARGE else _MOE_CACHE_FLOOR_LARGE
    want = natural
    if isinstance(vram_mib, int) and vram_mib > 0:
        want = min(want, vram_mib * 25 // 100)
    elif isinstance(ram_mib, int) and ram_mib > 0:
        free = int(ram_mib) - int(reserve_mib or 0)
        want = min(want, max(0, free) // 10)
    else:
        return 0
    return want if want >= floor else 0


def moe_cache_argv(graph, name, build, entry=None):
    """llama-server MoE-cache flags for one node, or [] when they must stay off.

    Applied only when the model is MoE, the node offloads to a GPU (ngl > 0), and
    the pinned build actually has the flag. Experts that fit in discrete VRAM stay
    on the GPU. Otherwise -cmoe keeps them on the host and --moe-cache-mib sizes
    the hot cache. -lm mlock pins the file when it fits in host RAM after the
    reserve and the node did not already choose a load mode. --moe-cache-cpu-share
    and the direct-I/O switch are not emitted: no registered build lists them, and
    llama.cpp already turns direct I/O on when mapped experts exceed about 1.2x
    the memory available.
    """
    import llama_flags
    n = graph["nodes"][name]
    m = (graph.get("models") or {})[n["model"]]
    if not is_moe_arch(m.get("arch")):
        return []
    gpu, vram = _offload_gpu(graph, n)
    if not gpu:
        return []
    file_mib, expert = moe_weight_mib(m, entry)
    if isinstance(vram, int) and vram > 0 and expert and expert < (vram * 70 // 100):
        return []
    host = (graph.get("hosts") or {}).get(n.get("host")) or {}
    out = []
    if llama_flags.supports(build, "-cmoe") is True:
        out += ["-cmoe"]
    size = moe_cache_mib(expert, vram, host.get("ram_mib"), host.get("reserve_ram_mib"))
    if size and llama_flags.supports(build, "--moe-cache-mib") is True:
        out += ["--moe-cache-mib", str(size)]
    ram = host.get("ram_mib")
    reserve = int(host.get("reserve_ram_mib") or 0)
    if (not n.get("load_mode") and file_mib and isinstance(ram, int) and file_mib <= int(ram) - reserve
            and llama_flags.supports(build, "-lm") is True):
        out += ["-lm", "mlock"]
    return out


def prompt_cache_mib(graph, name):
    """Choose a prompt-cache floor from host RAM; never leave a useful host at 256 MiB."""
    n = (graph.get("nodes") or {}).get(name) or {}
    configured = n.get("cache_ram_mib")
    host = (graph.get("hosts") or {}).get(n.get("host")) or {}
    hos = str(host.get("os") or "").lower()
    if host.get("kind") == "phone" or hos.startswith("android"):
        if isinstance(configured, int) and configured > 0:
            return configured
    ram = host.get("ram_mib")
    reserve = int(host.get("reserve_ram_mib") or 0)
    if isinstance(ram, int) and ram > 0:
        free = max(0, ram - reserve)
        if free >= 24 * 1024:
            automatic = 8192
        elif free >= 16 * 1024:
            automatic = 4096
        elif free >= 8 * 1024:
            automatic = 2048
        else:
            automatic = 512
    else:
        automatic = 512
    if not isinstance(configured, int) or configured <= 256:
        return automatic
    return configured


def _host_sm11_vram_mib(graph, host_name):
    host = (graph.get("hosts") or {}).get(host_name) or {}
    for g in host.get("gpus") or []:
        be = str(g.get("backend") or "")
        if be.startswith("cuda-sm11") and isinstance(g.get("vram_mib"), int) and g["vram_mib"] > 0:
            return g["vram_mib"]
    return None


def _apply_sm11_fit_argv(graph, node, argv):
    """On measured legacy NVIDIA (~256 MiB), tune llama-server for SM11 plugin + constrained VRAM."""
    off = node.get("offload") or {}
    ngl = int(off.get("ngl") or 0)
    if ngl <= 0 or not str(off.get("backend", "")).startswith("cuda-sm11"):
        return
    vram = _host_sm11_vram_mib(graph, node.get("host"))
    if vram is None or vram > 384:
        return
    reserve = int(off.get("vram_reserve_mib") or 48)
    for i, t in enumerate(argv):
        if t == "-ngl" and i + 1 < len(argv):
            # Graph ngl is a layer ceiling; llama-server --fit picks partial offload inside VRAM.
            argv[i + 1] = "auto"
            break
    argv += [
        "--no-kv-offload", "--no-op-offload",
        "--fit", "on", "--fit-target", str(reserve),
    ]
    # Host graph may use main_gpu 1 for G84 on a dual-GPU inventory row; under nv_sglrun only
    # the legacy CUDA device is visible and is always cuda device 0.
    for i, t in enumerate(argv):
        if t == "-mg" and i + 1 < len(argv):
            argv[i + 1] = "0"
            break


def server_args(graph, name):
    n = graph["nodes"][name]
    kind = (graph["runtimes"].get(n["runtime"]) or {}).get("kind", "llama-server")
    if kind != "llama-server":
        raise SystemExit(f"graph: ERROR: runtime kind {kind!r} is not a llama-server; it has no server args (LittleBit has no serving runtime yet)")
    m = graph["models"][n["model"]]
    _NODE_TAGS[name] = list(m.get("tags") or [])
    host_info = (graph.get("hosts") or {}).get(n.get("host")) or {}
    serve_ctx = n["ctx"]
    serve_parallel = n["parallel"]
    if phone_ctx.is_phone_host(host_info):
        serve_host = n.get("host") or os.environ.get("FAMILIA_HOST")
        serve_ctx = phone_ctx.phone_serve_ctx(serve_host)
        if serve_ctx != n.get("ctx"):
            WARNINGS.append(
                f"nodes.{name}: serving ctx {serve_ctx} for host {serve_host} (graph nodes.{name}.ctx is {n.get('ctx')})"
            )
        clamped = phone_ctx.phone_serve_parallel(serve_parallel)
        if clamped != serve_parallel:
            WARNINGS.append(
                f"nodes.{name}: serving parallel {clamped} (graph nodes.{name}.parallel is {serve_parallel})"
            )
            serve_parallel = clamped
    a = ["-m", os.path.expanduser(m["gguf"]), "--host", n["bind"], "--port", str(n["port"]),
         "-c", str(serve_ctx), "-np", str(serve_parallel), "-ctk", n["kv_type"], "-ctv", n["kv_type"],
         "-ngl", str(n["offload"]["ngl"]), "--jinja"]
    if serve_parallel > 1:
        per_slot = serve_ctx // serve_parallel
        a += ["--kv-unified", "--kv-unified-per-slot", str(per_slot)]
    if n.get("batch"):
        a += ["-b", str(n["batch"])]
    if n.get("ubatch"):
        a += ["-ub", str(n["ubatch"])]
    if n["offload"]["ngl"] == 0 and is_moe_arch(m.get("arch")):
        import llama_flags
        rt = (graph.get("runtimes") or {}).get(n["runtime"]) or {}
        build_name = llama_flags.build_for_runtime(rt, n["runtime"])
        build = llama_flags.load(build_name) if build_name else None
        # CPU-only models already keep all weights in the host; -cmoe creates
        # tensor overrides that conflict with mmap/lazy per-layer loading.
        a += ["-b", "512", "-ub", "512"]
        if build and llama_flags.supports(build, "--lazy-mode") is True:
            a += ["--lazy-mode", "auto"]
    if m.get("mmproj"):
        a += ["--mmproj", os.path.expanduser(m["mmproj"])]
    if m.get("ple"):
        a += ["--ple", os.path.expanduser(m["ple"])]
    for l in m.get("loras") or []:
        lp = os.path.expanduser(l["path"])
        sc = l.get("scale")
        a += ["--lora", lp] if sc is None or sc == 1 else ["--lora-scaled", f"{lp}:{sc:g}"]
    if n["offload"]["ngl"]: a += ["-sm", n["offload"]["split"], "-mg", str(n["offload"]["main_gpu"])]
    _apply_sm11_fit_argv(graph, n, a)
    vram = _host_sm11_vram_mib(graph, n.get("host"))
    sm11_fa_off = (not n["flash_attn"] and str(n["offload"].get("backend", "")).startswith("cuda-sm11")
                   and vram is not None and vram <= 384)
    # Live angel CPU coder keeps flash attention off. Other hosts omit -fa when
    # flash_attn is false and the KV cache is not quantized.
    angel_cpu_fa_off = (not n["flash_attn"] and n.get("host") == "angel"
                        and int(n["offload"].get("ngl") or 0) == 0)
    if sm11_fa_off or angel_cpu_fa_off:
        a += ["-fa", "off"]
    elif n["flash_attn"] or quantized_v_needs_fa(n):
        a += ["-fa", "on"]
    threads = n.get("threads") or (graph.get("hosts", {}).get(n.get("host")) or {}).get("threads")
    if threads: a += ["-t", str(threads)]  # node.threads, else the host's measured threads
    cpu_moe = n["offload"]["ngl"] == 0 and is_moe_arch(m.get("arch"))
    if cpu_moe:
        a += ["-lm", "mmap"]
    elif n.get("load_mode"):
        a += ["-lm", n["load_mode"]]
    if n.get("slot_save") or n.get("spill_path"):  # #85 + SSD/VVRAM spill (docs/vvram-ssd/LAYER.md)
        d = ensure_private_slot_dir(n, name)
        a += ["--slot-save-path", d]
    import graph_types as _gt
    names = sorted(al for al, x in graph["aliases"].items() if _gt.alias_primary(x) == name)
    if names: a += ["--alias", names[0]]
    a += ["--cache-ram", str(prompt_cache_mib(graph, name))]
    a += context_shift_argv(graph, name)
    # llama-ui Server Tools: /tools is feature_disabled (403) unless --tools is set at launch.
    # DUP-04/CFG-SPEC-TOOLS: explicit per-TYPE decision on every launch (override via server_tools).
    # CFG-GRAPH-NODES-112: every llama-server launch also gets --api-key-file, tools or not.
    a += launch_tools_argv(graph, name) or launch_auth_argv(graph, name)
    # allow_unauthenticated_tools is only the operator's opt-in for a non-loopback tools grant
    # (graph_types / protograph). It is never forwarded as llama-server's
    # --allow-unauthenticated-tools: that flag only switches off llama-server's own refusal to
    # serve tools without a loaded API key, i.e. it would turn a key file that is empty at open
    # time from fail-closed into fail-open. Keep llama-server's check as the second layer.
    # Model parameters (#51): REQUIRED + RECOMMENDED from the model database (cards, configs,
    # GGUF), node.sampling / override_reasons applied. A REQUIRED one that cannot be met is fatal.
    import model_db
    e = model_db.load(m["db"]) if m.get("db") else None
    if e is None:
        raise SystemExit(f"graph: ERROR: nodes.{name}: model {n['model']} has no model database entry; its required parameters are unknown")
    extra, errs, _ = model_db.node_params(graph, name, e)
    if errs:
        raise SystemExit("\n".join(f"graph: ERROR: nodes.{name}: {x}" for x in errs))
    a = merge_args(a, extra)
    # serve.sh expands the printed argv unquoted (`$args`), so sh splits on IFS. A path with
    # space/tab/newline would reach llama-server as a wrong argv; refuse it (routing-paths).
    # Spaces, tabs, globs and non-ASCII are fine (--args prints shlex-quoted; serve.sh uses "$@").
    # A newline or NUL cannot round-trip through a command line or a log: refuse those only.
    bad = [x for x in a if "\n" in x or "\0" in x]
    if bad:
        raise SystemExit(f"graph: ERROR: nodes.{name}: argument {bad[0]!r} contains a newline or NUL; "
                         "rename the file/dir (spaces and non-ASCII are fine)")
    import model_params as mp
    _, build = model_db.runtime_build(graph, n)
    reasons = n.get("override_reasons") or {}
    ovr = {it["flag"].lstrip("-"): True for it in (e.get("required_params") or {}).get("items") or []
           if it["class"] == mp.REC and model_db._ovr(reasons, it["flag"])}
    for k in model_db.launch_sampling(e, n) if (e.get("required_params") or {}).get("kind") == "chat" else {}:
        ovr[model_db.SAMPLING_FLAGS[k].lstrip("-")] = True       # node.sampling (checked by check_graph)
    miss = mp.missing_required(e["required_params"], a, serve_ctx, serve_parallel or 1, build, ovr)
    if miss:
        raise SystemExit("\n".join(f"graph: ERROR: nodes.{name}: {x}" for x in miss))
    # Speculative flags verified against b11374/b11539 --help; --draft-max/--draft-min were removed upstream.
    # #82: ngram / draft only when speculative.*.status is not planned (opt-in; default coder-ngram is planned).
    for sp in (graph.get("speculative") or {}).values():
        if sp["target"] != name or sp["status"] == "planned": continue
        if sp["mode"] == "draft":
            a += ["-md", os.path.expanduser(graph["models"][sp["draft"]]["gguf"]), "--spec-type", sp.get("spec_type", "draft-simple"),
                  "--spec-draft-n-max", str(sp["draft_max"]), "--spec-draft-n-min", str(sp["draft_min"]),
                  "--spec-draft-p-min", str(sp["p_min"]), "-ngld", str(sp.get("draft_ngl", 0))]
            tgt = graph["nodes"].get(name) or {}
            off = tgt.get("offload") or {}
            angel_cpu_draft = (tgt.get("host") == "angel"
                               and int(off.get("ngl") or 0) == 0)
            if ((str(off.get("backend", "")).startswith("cuda-sm11") or angel_cpu_draft)
                    and int(sp.get("draft_ngl") or 0) == 0):
                a += ["--spec-draft-device", "none"]
            if "draft_kv_type" in sp: a += ["-ctkd", sp["draft_kv_type"], "-ctvd", sp["draft_kv_type"]]
        elif sp["mode"] == "mtp":
            a += ["--spec-type", "draft-mtp", "--spec-draft-n-max", str(sp.get("draft_max", 2))]
        else:
            a += ["--spec-type", sp["spec_type"]]
    # MoE cache (VRAM hot experts, the rest on the host). No-op for a dense model,
    # a CPU node, or a build that does not have the flags.
    a += moe_cache_argv(graph, name, build, e)
    extra = m.get("extra_args") or []
    for i, x in enumerate(extra):   # models.<name>.extra_args, in order; graph-owned flags are refused (fail closed)
        owner = gt.extra_args_owner(x)
        if owner:
            raise SystemExit(f"graph: ERROR: models.{n['model']}.extra_args[{i}]: {x.split('=', 1)[0]} is owned by the graph ({owner})")
    a += [str(x) for x in extra]
    # #83 Race: prefer CPU pack for ngl==0; if stuck on Vulkan prebuilt, --no-op-offload.
    import miryam_perf_seatbelts as mps
    bin_path, _rt_used, _notes = mps.prefer_cpu_runtime_bin(graph, name)
    if not bin_path:
        r = graph["runtimes"][n["runtime"]]
        if "bin" in r:
            b = os.path.expanduser(r["bin"])
            if not os.path.isabs(b):
                b = os.path.join(os.path.dirname(os.path.abspath(graph.get("_path", "graph.yaml"))), r["bin"])
            bin_path = b
    vk_notes: list = []
    if bin_path and mps.node_wants_gpu(graph, name):
        bin_path, vk_notes = mps.prefer_vulkan_runtime_bin(graph, name, bin_path)
        for note in vk_notes:
            WARNINGS.append(note)
        a = mps.ensure_gpu_ngl_argv(a, graph, name)
    if bin_path:
        if mps.needs_no_op_offload(graph, name, bin_path) and "--no-op-offload" not in a:
            a = ["--no-op-offload"] + a
        a = [bin_path] + a
    else:
        a = ["llama-server"] + a
    return a

USAGE = __doc__.split("\n\n")[1]

def parse_argv(argv):
    """-> dict of options; SystemExit(2) on an unknown flag or a missing value.

    A single positional *.yaml / *.yml path is accepted as --graph (with a one-line
    deprecation note) so older callers (with-fleet.sh, installers) keep working (#74).
    """
    o = {"graph": "graph.yaml", "host": None, "no_files": False, "verify_sha": False, "check_runtimes": False, "check_swap": False, "args": None, "explain": None}
    graph_set = False
    positional = None
    it = iter(argv)
    for x in it:
        if x in ("-h", "--help"): print(__doc__.strip()); raise SystemExit(0)
        elif x in ("--graph", "--host", "--args", "--explain"):
            v = next(it, None)
            if v is None or v.startswith("-"): print(f"validate_graph.py: {x} needs a value\n{USAGE}", file=sys.stderr); raise SystemExit(2)
            o[x[2:]] = v
            if x == "--graph":
                graph_set = True
        elif x in ("--no-files", "--verify-sha", "--check-runtimes", "--check-swap"): o[x[2:].replace("-", "_")] = True
        elif not x.startswith("-") and positional is None and (x.endswith(".yaml") or x.endswith(".yml")):
            positional = x
        else: print(f"validate_graph.py: unknown argument {x!r}\n{USAGE}", file=sys.stderr); raise SystemExit(2)
    if positional is not None:
        if graph_set and o["graph"] != positional:
            print("validate_graph.py: both --graph and a positional path were given; using --graph %s" % o["graph"], file=sys.stderr)
        elif not graph_set:
            o["graph"] = positional
            print("validate_graph.py: note: positional graph path is deprecated; prefer --graph %s" % positional, file=sys.stderr)
    return o

def main(argv):
    o = parse_argv(argv)
    path = o["graph"]
    try:
        raw_text = open(path, encoding="utf-8").read()
        graph = load(path); graph["_path"] = path
    except yaml.YAMLError as e:
        print(f"graph: ERROR: {e}", file=sys.stderr); return 1
    except OSError as e:
        print(f"graph: ERROR: {e}", file=sys.stderr); return 1
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import hosts_overlay
    # Privacy lint runs on the tracked file *before* overlay merge (#104).
    # Findings are warnings only: they must not fail load, start, or lint.
    privacy_warns = hosts_overlay.privacy_lint_graph(graph, path_label=path, raw_text=raw_text)
    hosts_overlay.merge_connection_overlay(graph, graph_path=path)
    import security_levels  # local security level overlay: status only (docs/security-levels.md)
    try:
        security_levels.apply(graph, quiet=False)
    except security_levels.SecurityLevelError as exc:
        print("graph: ERROR: security level: %s" % exc, file=sys.stderr)
        return 1
    if o["host"] and o["host"] not in graph.get("hosts", {}):
        print(f"graph: ERROR: no host {o['host']!r}", file=sys.stderr); return 1
    # #630: a stale generated/graph-HOST.yaml that dropped server_tools still
    # launches with the fleet graph.yaml value. An explicit key wins.
    import tools_persist
    tools_persist.restore_server_tools(graph)
    errs, totals = validate(graph, check_files=not o["no_files"], host=o["host"])
    for w in privacy_warns:
        print(f"graph: WARNING: {w}", file=sys.stderr)
    from transport_graph import validate_transports
    errs += validate_transports(graph)  # meshes: (ssh nexus / bittorrent), #22
    if o["check_swap"]:
        errs += check_swap_budgets(graph, host=o["host"])
    for w in WARNINGS: print(f"graph: WARNING: {w}", file=sys.stderr)
    for e in errs: print(f"graph: ERROR: {e}", file=sys.stderr)
    if errs: return 1
    for k in ("args", "explain"):
        if o[k] and o[k] not in graph["nodes"]:
            print(f"graph: ERROR: no node {o[k]!r}", file=sys.stderr); return 1
    if o["args"] and o["host"] and graph["nodes"][o["args"]]["host"] != o["host"]:
        print(f"graph: ERROR: node {o['args']!r} is on host {graph['nodes'][o['args']]['host']!r}, not {o['host']!r}", file=sys.stderr)
        return 1
    if o["args"]:
        import shlex   # POSIX-sh quoted for display and parsing by serve_argv.py
        print(shlex.join(server_args(graph, o["args"]))); return 0
    if o["explain"]:
        print("\n".join(explain(graph, o["explain"]))); return 0
    try:  # model registry evidence (docs/model-registry.md): warn only, never fail
        import registry as _reg
        for w in _reg.graph_warnings(graph): print(f"graph: WARNING: {w}", file=sys.stderr)
    except Exception as e: print(f"graph: WARNING: registry check skipped: {e}", file=sys.stderr)
    print_storage_dirs(graph, o["host"])
    est = ", ".join(f"{h} est. {t:.0f} MiB" for h, t in totals.items()) or "file checks skipped"
    print(f"graph: OK ({len(graph['nodes'])} node(s); {est})")
    return 0


def print_storage_dirs(graph, host=None):
    """Resolved storage dirs per node (scripts/storage.py, ~/.config/familia/storage.yaml)."""
    st = _storage_module()
    cfg = st.config_path()
    print(f"graph: storage: {cfg} ({'present' if st.has_config() else 'missing or empty: default fallback only'})")
    for name, n in (graph.get("nodes") or {}).items():
        if host is not None and n.get("host") != host:
            continue
        dirs, notes, _ = st.node_dirs(graph, name, create=False)
        for x in notes:
            print(f"graph: WARNING: {x}")
        tags = ((graph.get("models") or {}).get(n.get("model")) or {}).get("tags") or []
        extra = f" tags={','.join(tags)}" if tags else ""
        print(f"graph: storage: node {name}{extra}: " + " ".join(f"{k}={v}" for k, v in dirs.items()))

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
