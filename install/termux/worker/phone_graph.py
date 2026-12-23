#!/usr/bin/env python3
"""Write one phone worker role as a one-node familia graph, so scripts/start_graph.py is the only
thing that builds the llama-server command line (the serve scripts keep only env, nice and exec).

usage: phone_graph.py --repo DIR --out FILE --role NAME --model GGUF --port N --ctx N --ngl N
          --bin LLAMA_SERVER --key CATALOG_KEY [--mmproj GGUF] [--flags "FLAGS"]

--flags is the catalog flag string the worker used to pass (models.tsv launch flags, tier profile):
temp/top-p/top-k/min-p/repeat/presence/frequency penalties become node.sampling, -ctk/-ctv the
kv type, -t the threads, --tools is carried as written (a list -> server_tools list, "all" -> all, none -> opt-out); every other flag
(-b, -ub, --reasoning, --repeat-last-n, ...) goes to models.<name>.extra_args. Nothing is dropped.
Prints the host name to give start_graph.py (--host).
"""
import argparse
import os
import shlex
import sys

import yaml

SAMPLING = {"--temp": "temp", "--top-p": "top-p", "--top-k": "top-k", "--min-p": "min-p",
            "--repeat-penalty": "repeat-penalty", "--presence-penalty": "presence-penalty",
            "--frequency-penalty": "frequency-penalty"}
HOST = "phone"
# catalog key -> model database entry (registry/models). A key with no entry has no graph yet:
# exit 3, and the serve script falls back to its legacy command line with a deprecation notice.
DB = {"lfm3": "AtomicChat--LFM3-1.7B-Uncensored-GGUF--LFM3-1.7B-Uncensored-AD-Q4_K_M",
      "lfm3coder": "AtomicChat--LFM3-1.7B-Uncensored-GGUF--LFM3-1.7B-Uncensored-AD-Q4_K_M",
      "lfm3chat": "AtomicChat--LFM3-1.7B-Uncensored-GGUF--LFM3-1.7B-Uncensored-AD-Q4_K_M",
      "lfm3vl": "LiquidAI--LFM3-VL-2B-GGUF--LFM3-VL-2B-Q4_K_M",
      "lfm3omni": "LiquidAI--LFM3-Omni-2B-GGUF--LFM3-Omni-2B-Q4_K_M",
      "lfm3audio": "LiquidAI--LFM3-Audio-2B-GGUF--LFM3-Audio-2B-Q4_K_M"}
ROLE = {"lfm3": "coder", "lfm3coder": "coder", "lfm3chat": "chat", "lfm3vl": "vision",
        "lfm3omni": "omni", "lfm3audio": "omni", "minicpm5": "chat"}
CODER_CARD = "General (chat, tool use, agents, coding"
CHAT_CARD = "Math & STEM (math, science"
GPU = {"vendor": "arm", "model": "phone GPU (Vulkan)", "vram_mib": 0, "backend": "vulkan", "backend_status": "verified",
       "driver": "system Vulkan", "compute_capability": None, "measured": True}


def mem_mib():
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 4096


def num(v):
    try:
        f = float(v)
        return int(f) if f == int(f) and "." not in v else f
    except ValueError:
        return v


def parse_flags(text):
    t = shlex.split(text or "")
    out = {"sampling": {}, "extra": [], "threads": None, "kv": None, "tools": None}
    i = 0
    while i < len(t):
        a = t[i]
        nxt = t[i + 1] if i + 1 < len(t) else None
        has_val = nxt is not None and not (nxt.startswith("-") and len(nxt) > 1 and not nxt[1].isdigit())
        if a == "--jinja":
            i += 1
        elif a in SAMPLING and has_val:
            out["sampling"][SAMPLING[a]] = num(nxt); i += 2
        elif a in ("-ctk", "-ctv") and has_val:
            out["kv"] = nxt; i += 2
        elif a in ("-t", "--threads") and has_val:
            out["threads"] = int(nxt); i += 2
        elif a == "--tools" and has_val:
            out["tools"] = nxt; i += 2
        elif a in ("-c", "--ctx-size", "-np", "--parallel", "-ngl", "--alias", "--host", "--port") and has_val:
            i += 2  # graph-owned; the role's own values are passed as options
        else:
            out["extra"].append(a)
            if has_val and not nxt.startswith("-"):
                out["extra"].append(nxt); i += 2
            else:
                i += 1
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--role", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--mmproj", default="")
    ap.add_argument("--key", required=True)
    ap.add_argument("--arch", default="lfm3")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--ctx", type=int, required=True)
    ap.add_argument("--ngl", type=int, default=0)
    ap.add_argument("--bin", required=True)
    ap.add_argument("--flags", default="")
    ap.add_argument("--draft", default="", help="DFlash2 draft GGUF for an LFM3 coder or chat serve")
    a = ap.parse_args(argv)
    a.db = DB.get(a.key, "")
    if not a.db or not os.path.isfile(os.path.join(os.path.abspath(a.repo), "registry", "models", a.db + ".json")):
        sys.stderr.write("phone_graph: no model database entry for key %s\n" % a.key)
        return 3
    repo = os.path.abspath(a.repo)
    with open(os.path.join(repo, "generated", "graph-minimal.yaml"), encoding="utf-8") as fh:
        g = yaml.safe_load(fh)
    f = parse_flags(a.flags)
    ram = mem_mib()
    host = dict(g["hosts"]["local"])
    host.update({"kind": "phone", "os": "android", "cpu": "phone", "threads": f["threads"] or 2, "ram_mib": ram,
                 "reserve_ram_mib": min(1024, ram // 4), "gpus": [GPU] if a.ngl else []})
    rt = dict(next(iter(g["runtimes"].values())))
    rt.update({"hosts": [HOST], "bin": a.bin, "supported_archs": sorted(set(rt["supported_archs"]) | {a.arch, "llama"})})
    rt["backends"] = sorted(set(rt["backends"]) | {"vulkan", "cpu"})
    mname = "%s-model" % a.role
    trained = max(a.ctx, 4096)
    if a.db:
        sys.path.insert(0, os.path.join(repo, "scripts"))
        import model_db
        ent = model_db.load(a.db) or {}
        trained = int((ent.get("required_params") or {}).get("native_ctx") or trained)
        a.arch = ent.get("arch") or a.arch
    role = ROLE.get(a.key, "chat")
    model = {"gguf": a.model, "sha256": "unmeasured", "arch": a.arch, "trained_ctx": trained, "role": role}
    if role == "coder":
        model["role"] = "chat"
        model["text_roles"] = ["general", "coder"]
    if a.db:
        model["db"] = a.db
    if a.mmproj:
        model["mmproj"] = a.mmproj
    if f["extra"]:
        model["extra_args"] = f["extra"]
    node = {"model": mname, "host": HOST, "runtime": next(iter(g["runtimes"])), "ctx": a.ctx, "parallel": 1,
            "role": role,
            "kv_type": f["kv"] or "f16", "flash_attn": False,
            "offload": {"backend": "vulkan" if a.ngl else "cpu", "ngl": a.ngl, "split": "none", "main_gpu": 0},
            "bind": "127.0.0.1", "port": a.port, "cache_ram_mib": 1536, "status": "active",
            "load_mode": "mmap", "slot_save": True,
            "spill_path": os.path.expanduser("~/.cache/familia/spill/%s" % a.role),
            "swap_budget_mib": 4096,
            "context_shift": False, "threads": f["threads"] or 2}
    node["override_reasons"] = {"ctx": "128000 is the LFM3 serving maximum"}
    if f["sampling"]:
        node["sampling"] = f["sampling"]
        for k in f["sampling"]:
            node["override_reasons"][k] = "phone worker catalog sampler (models.tsv)"
    if f["tools"] is not None:
        t = f["tools"].strip()
        if t.lower() == "all":
            node["server_tools"] = "all"
        elif t.lower() in ("", "none", "off", "false", "0"):
            node["server_tools"] = "none"
        else:
            node["server_tools"] = [x for x in t.split(",") if x]
    if role == "coder":
        node["card_set"] = CODER_CARD
    elif role == "chat" and a.key in ("lfm3", "lfm3chat"):
        node["card_set"] = CHAT_CARD
        node["override_reasons"]["card_set"] = "chat/general LFM3 uses the card Math & STEM sampling"
    nname = a.role
    g["hosts"] = {HOST: host}
    g["runtimes"] = {next(iter(g["runtimes"])): rt}
    g["models"] = {mname: model}
    g["nodes"] = {nname: node}
    g["aliases"] = {a.role: {"gateway": "roomz", "node": nname}}
    draft = None
    if a.draft and a.key in ("lfm3", "lfm3coder", "lfm3chat"):
        draft = {
            "gguf": a.draft,
            "sha256": "1cc8d1243dbf03d7c3e11e29293f809db664dc3f54724a3561e2c30373569204",
            "arch": "dflash",
            "trained_ctx": 128000,
            "role": "draft",
            "class": "sidecar",
            "db": "LiquidAI--LFM3-1.7B-DFlash2-GGUF--LFM3-1.7B-DFlash2-Q4_K_M",
        }
        g["models"]["lfm3-dflash2-q4km"] = draft
        rt["supported_archs"] = sorted(set(rt.get("supported_archs") or []) | {"dflash"})
        rt["spec_types"] = sorted(set(rt.get("spec_types") or []) | {"draft-dflash2"})
    gateways = g.get("gateways") or {}
    gw = gateways.get("roomz") or next(iter(gateways.values()), {"kind": "green-roomz", "port": 18100})
    g["gateways"] = {"roomz": dict(gw, host=HOST)}
    for ag in g["agents"].values():
        ag["host"] = HOST
        ag["aliases"] = {"main": a.role, "auxiliary": a.role}
        ag["context_length"] = a.ctx
        ag["min_ctx"] = min(ag.get("min_ctx", a.ctx), a.ctx)
    for sec in ("transports", "meshes", "speculative", "pentests", "fleets", "agencies", "kv_channels", "harnesses",
                "self_improve", "rooms", "reaches", "councils", "swarms", "stores"):
        g.pop(sec, None) if not g.get(sec) else g.__setitem__(sec, type(g[sec])())
    if draft is not None:
        g["speculative"] = {
            "lfm3-dflash2": {
                "experimental": True,
                "status": "experimental",
                "mode": "draft",
                "target": nname,
                "spec_type": "draft-dflash2",
                "draft": "lfm3-dflash2-q4km",
                "draft_max": 15,
                "draft_min": 0,
                "p_min": 0.0,
                "draft_ngl": 0,
            }
        }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    tmp = a.out + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# Written by install/termux/worker/phone_graph.py (role %s); regenerated at every start.\n" % a.role)
        yaml.safe_dump(g, fh, sort_keys=False)
    os.replace(tmp, a.out)
    print(HOST)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
