#!/usr/bin/env python3
"""graph_ui.py - look at, check, edit and dry-run a familia graph (CLI + interactive menu).

usage: graph_ui.py COMMAND [GRAPH.yaml] [--json] [options]

  show      ASCII network view: hosts as boxes, nodes inside, router fan-out, ssh links
  validate  same checks as validate_graph.py (default --no-files; --files to check GGUFs)
  hosts     hosts with RAM budget and the nodes placed on each
  nodes     nodes: host, port, model, role, aliases, tool route
  routes    alias -> node -> host, router fan-out (escalates_to), tool routes
  plan      per-host estimated RAM and what start would bring up (no launch)
  start     dry run of start_graph.py --host HOST (default); --launch really starts
            (--launch also needs --host and runs on THIS machine only)
  status    probe /health of nodes declared for --host (default: every host, local binds only)
  stop      list local llama-server processes on declared node ports; --yes sends SIGTERM
  edit      --node N [--host H] [--alias OLD=NEW | --alias-target ALIAS=NODE]; validated before save
            (prints the diff and writes nothing without --write)
  ui        interactive menu (browse, diagram, validate, edit, dry-run start)

GRAPH defaults to graph.yaml. Reuses validate_graph (load/validate/tool_route),
start_graph (local_topology, --dry-run) and familia_yaml (comment-safe edits).
"""
import difflib, json, os, re, signal, sys, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import validate_graph as vg  # noqa: E402
import familia_yaml  # noqa: E402

COMMANDS = ("show", "validate", "hosts", "nodes", "routes", "plan", "start", "status", "stop", "edit", "ui")


# ---------- model ----------
def load(path):
    g = vg.load(str(path)); g["_path"] = str(path); return g

def aliases_by_node(g):
    out = {}
    for a, v in (g.get("aliases") or {}).items():
        targets = v.get("node") if isinstance(v, dict) else v
        if isinstance(targets, dict): targets = targets.get("node")
        for t in targets if isinstance(targets, list) else [targets]:
            if isinstance(t, dict): t = t.get("node")
            if t: out.setdefault(t, []).append(a)
    return out

def routers(g):
    """Nodes that fan out: they escalate to more than one node (or are named/aliased router/chat)."""
    nodes = g.get("nodes") or {}
    return [n for n, d in nodes.items() if len(d.get("escalates_to") or []) > 1 or n == "router"]

def model_label(g, n):
    m = (g.get("models") or {}).get(n.get("model"), {})
    gguf = os.path.basename(str(m.get("gguf", n.get("model", "?"))))
    mm = re.search(r"(\d+(?:\.\d+)?)[Bb](?![a-z])", gguf)
    return (mm.group(1) + "B") if mm else (m.get("role") or "?")

def ssh_links(g):
    return [(k, t.get("from"), t.get("to")) for k, t in (g.get("transports") or {}).items()
            if isinstance(t, dict) and t.get("kind") == "ssh"]

def estimates(g):
    try:
        _, totals = vg.validate(g, check_files=False)
        return dict(totals)
    except Exception:
        return {}

def summary(g):
    al = aliases_by_node(g); est = estimates(g); nodes = g.get("nodes") or {}
    hosts = {}
    for h, d in (g.get("hosts") or {}).items():
        hosts[h] = {"kind": d.get("kind"), "os": d.get("os"), "ram_mib": d.get("ram_mib"),
                    "reserve_ram_mib": d.get("reserve_ram_mib"), "est_mib": round(est.get(h, 0)),
                    "nodes": sorted(n for n, nd in nodes.items() if nd.get("host") == h)}
    nd = {n: {"host": d.get("host"), "port": d.get("port"), "bind": d.get("bind"), "model": d.get("model"),
              "size": model_label(g, d), "role": d.get("role") or vg.node_type(g, n), "status": d.get("status"),
              "aliases": sorted(al.get(n, [])), "escalates_to": d.get("escalates_to") or [],
              "tool_route": vg.tool_route(g, n), "tools": vg.tool_capable(g, n)} for n, d in nodes.items()}
    return {"graph": g.get("_path"), "hosts": hosts, "nodes": nd,
            "gateways": {k: dict(v) for k, v in (g.get("gateways") or {}).items()},
            "aliases": {a: v for a, v in (g.get("aliases") or {}).items()},
            "routers": {r: nodes[r].get("escalates_to") or [] for r in routers(g)},
            "ssh": [{"name": k, "from": f, "to": t} for k, f, t in ssh_links(g)]}


# ---------- render ----------
def box(title, lines, width):
    top = "+-" + title + "-" * max(0, width - len(title) - 1) + "+"
    body = ["| " + l.ljust(width - 1)[: width - 1] + "|" for l in lines]
    return [top] + body + ["+" + "-" * width + "+"]

def render(g):
    s = summary(g)
    gw_by_host = {}
    for k, v in s["gateways"].items(): gw_by_host.setdefault(v.get("host"), []).append((k, v))
    rset = set(s["routers"])
    blocks = []
    order = sorted(s["hosts"], key=lambda h: (-len(s["hosts"][h]["nodes"]), h))
    for h in order:
        hd = s["hosts"][h]
        lines = [f"[gw {k} :{v.get('port')} {v.get('kind', '')}]" for k, v in gw_by_host.get(h, [])]
        for n in sorted(hd["nodes"], key=lambda n: (n not in rset, n)):
            d = s["nodes"][n]
            mark = "*" if n in rset else ("T" if d["tools"] else " ")
            al = ",".join(a for a in d["aliases"] if a != n)
            lines.append(f"{mark} {n:<10} {d['size']:>5} :{d['port']}" + (f" ({al})" if al else ""))
        if not hd["nodes"]: lines.append("(no nodes)")
        budget = (hd["ram_mib"] or 0) - (hd["reserve_ram_mib"] or 0)
        est = f"~{hd['est_mib']}/{budget} MiB est" if hd["est_mib"] else f"budget {budget} MiB, est n/a"
        title = f" {h} {est} "
        blocks.append(box(title, lines, max(34, len(title) + 2, *(len(l) + 2 for l in lines))))
    out = []
    for b in blocks: out += b
    out.append("")
    gw = next(iter(s["gateways"].items()), None)
    if gw:
        out.append(f"client --> gw {gw[0]} ({gw[1].get('host')}:{gw[1].get('port')}) --> aliases --> nodes")
    host_of = {n: d["host"] for n, d in s["nodes"].items()}
    ssh_pairs = {(x["from"], x["to"]) for x in s["ssh"]} | {(x["to"], x["from"]) for x in s["ssh"]}
    for r, targets in s["routers"].items():
        rh = host_of.get(r)
        out.append(f"router fan-out: {r} @{rh}")
        for i, t in enumerate(targets):
            th = host_of.get(t, "?")
            link = "local" if th == rh else ("=ssh=" if (rh, th) in ssh_pairs else "NO LINK")
            out.append(f"  {'`' if i == len(targets) - 1 else '|'}-- {link:<7} --> {t} @{th}")
    if s["ssh"]:
        out.append("ssh links: " + "  ".join(f"{x['from']} ==ssh==> {x['to']}" for x in s["ssh"]))
    tr = [(n, d["tool_route"]) for n, d in s["nodes"].items() if d["tool_route"]]
    if tr: out.append("tool routes: " + "  ".join(f"{a} -> {b}" for a, b in tr))
    out.append("legend: * fans out (escalates_to >1)  T tool-capable  est = validate_graph RAM estimate (needs GGUFs), not measured")
    return "\n".join(out)


def table(rows, cols):
    w = [max(len(c), *(len(str(r.get(c, ""))) for r in rows)) if rows else len(c) for c in cols]
    lines = ["  ".join(c.ljust(x) for c, x in zip(cols, w))]
    for r in rows: lines.append("  ".join(str(r.get(c, "")).ljust(x) for c, x in zip(cols, w)))
    return "\n".join(lines)


# ---------- commands ----------
def cmd_validate(path, files=False, host=None):
    a = ["--graph", str(path)] + ([] if files else ["--no-files"]) + (["--host", host] if host else [])
    return vg.main(a)

def cmd_plan(g):
    import start_graph
    out = {}
    for h in g.get("hosts") or {}:
        try:
            nodes, remote, gws, omitted, _ = start_graph.local_topology(g, h)
            names = [n if isinstance(n, str) else n[0] for n in nodes]
            out[h] = {"local_nodes": sorted(names), "gateways": [x[0] for x in gws], "omitted_aliases": list(omitted)}
        except Exception as e:
            out[h] = {"error": str(e)}
    est = estimates(g)
    for h in out: out[h]["est_mib"] = round(est.get(h, 0))
    return out

def cmd_start(path, host, launch):
    import start_graph
    if launch and not host:
        print("graph start: --launch needs --host HOST (it starts nodes on THIS machine)", file=sys.stderr); return 2
    g = load(path)
    hosts = [host] if host else list(g.get("hosts") or {})
    rc = 0
    for h in hosts:
        print(f"== {h}: {'LAUNCH' if launch else 'dry run'} ==")
        a = ["--graph", str(path), "--host", h] + ([] if launch else ["--dry-run"])
        try: r = start_graph.run(a)
        except SystemExit as e: r = e.code
        r = r or 0
        if r not in (0, 3): rc = r
    return rc

def _probe(bind, port, timeout=0.5):
    host = "127.0.0.1" if bind in (None, "0.0.0.0", "127.0.0.1", "localhost") else bind
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/health", timeout=timeout) as r: return r.status
    except Exception as e:
        return getattr(e, "code", None) or "down"

def cmd_status(g, host=None):
    rows = []
    for n, d in (g.get("nodes") or {}).items():
        if host and d.get("host") != host: continue
        local = d.get("bind") in (None, "127.0.0.1", "localhost", "0.0.0.0")
        st = _probe(d.get("bind"), d.get("port")) if (host and local) else "skip (remote host; pass --host on that machine)"
        rows.append({"node": n, "host": d.get("host"), "port": d.get("port"), "health": st})
    return rows

def _local_servers(ports):
    found = []
    for p in Path("/proc").glob("[0-9]*"):
        try: cmd = (p / "cmdline").read_bytes().split(b"\0")
        except OSError: continue
        argv = [c.decode(errors="replace") for c in cmd if c]
        if not argv or "llama-server" not in os.path.basename(argv[0]): continue
        for i, a in enumerate(argv[:-1]):
            if a == "--port" and argv[i + 1].isdigit() and int(argv[i + 1]) in ports:
                found.append({"pid": int(p.name), "port": int(argv[i + 1])})
    return found

def cmd_stop(g, host, yes):
    if not host:
        print("graph stop: needs --host HOST (only stops processes on this machine)", file=sys.stderr); return 2, []
    ports = {d.get("port") for d in (g.get("nodes") or {}).values() if d.get("host") == host}
    found = _local_servers(ports)
    for f in found:
        if yes:
            os.kill(f["pid"], signal.SIGTERM); f["action"] = "SIGTERM"
        else: f["action"] = "would SIGTERM (pass --yes)"
    return 0, found

def edit_text(text, g, node, host=None, alias=None, alias_target=None):
    """-> new text. Raises ValueError on bad input or if the edited graph does not validate."""
    nodes = g.get("nodes") or {}
    if node not in nodes: raise ValueError(f"no node {node!r}")
    if host:
        if host not in (g.get("hosts") or {}): raise ValueError(f"no host {host!r}; declared: {', '.join(g['hosts'])}")
        text = familia_yaml.set_node_scalar(text, "nodes", node, "host", host)
    if alias:
        old, _, new = alias.partition("=")
        if old not in (g.get("aliases") or {}): raise ValueError(f"no alias {old!r}")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", new or ""): raise ValueError(f"bad alias name {new!r}")
        if new in g["aliases"]: raise ValueError(f"alias {new!r} already exists")
        text, k = _rename_alias(text, old, new)
        if not k: raise ValueError(f"alias {old!r} is not a simple line; edit by hand")
    if alias_target:
        a, _, target = alias_target.partition("=")
        if a not in (g.get("aliases") or {}): raise ValueError(f"no alias {a!r}")
        if target not in nodes: raise ValueError(f"no node {target!r}")
        text = _retarget_alias(text, a, target)
    import yaml
    ng = yaml.safe_load(text); ng["_path"] = g.get("_path")
    errs, _ = vg.validate(ng, check_files=False)
    from transport_graph import validate_transports
    errs = list(errs) + list(validate_transports(ng))
    if errs: raise ValueError("edited graph does not validate:\n  " + "\n  ".join(errs))
    return text

def _alias_span(lines):
    s = next((i for i, l in enumerate(lines) if re.match(r"^aliases:\s*(#.*)?$", l)), None)
    if s is None: raise ValueError("no aliases: section")
    e = s + 1
    while e < len(lines) and (not lines[e] or lines[e][0].isspace() or lines[e].startswith("#")): e += 1
    return s, e

def _rename_alias(text, old, new):
    lines = text.split("\n"); s, e = _alias_span(lines)
    for i in range(s + 1, e):
        m = re.match(rf"^(\s+){re.escape(old)}:(.*)$", lines[i])
        if m: lines[i] = f"{m.group(1)}{new}:{m.group(2)}"; return "\n".join(lines), 1
    return text, 0

def _retarget_alias(text, a, target):
    lines = text.split("\n"); s, e = _alias_span(lines)
    for i in range(s + 1, e):
        m = re.match(rf"^(\s+){re.escape(a)}:\s*\{{(.*)\}}\s*(#.*)?$", lines[i])
        if m:
            body = re.sub(r"\bnode:\s*(\[[^\]]*\]|[^,}]+)", f"node: {target}", m.group(2), count=1)
            lines[i] = f"{m.group(1)}{a}: {{{body}}}" + (f"  {m.group(3)}" if m.group(3) else "")
            return "\n".join(lines)
    raise ValueError(f"alias {a!r} is not a one-line flow mapping; edit by hand")

def diff(a, b, path):
    return "".join(difflib.unified_diff(a.splitlines(True), b.splitlines(True), str(path), str(path) + " (edited)"))


# ---------- interactive ----------
def interactive(path, inp=input, out=print):
    path = Path(path)
    menu = [("1", "network diagram"), ("2", "hosts"), ("3", "nodes"), ("4", "node detail"), ("5", "routes"),
            ("6", "validate"), ("7", "edit node host"), ("8", "rename alias"), ("9", "point alias at node"),
            ("p", "plan (RAM + what starts where)"), ("s", "dry-run start (one host or all)"), ("q", "quit")]
    while True:
        g = load(path); s = summary(g)
        out(f"\nfamilia graph: {path}  ({len(s['hosts'])} hosts, {len(s['nodes'])} nodes)")
        for k, l in menu: out(f"  {k}) {l}")
        try: c = inp("choice> ").strip().lower()
        except EOFError: return 0
        try:
            if c in ("q", "quit", ""): return 0
            elif c == "1": out(render(g))
            elif c == "2": out(table([dict(host=h, **{k: (",".join(v) if isinstance(v, list) else v) for k, v in d.items()}) for h, d in s["hosts"].items()], ["host", "os", "ram_mib", "est_mib", "nodes"]))
            elif c == "3": out(table([dict(node=n, **{k: (",".join(v) if isinstance(v, list) else v) for k, v in d.items()}) for n, d in s["nodes"].items()], ["node", "host", "port", "size", "role", "aliases"]))
            elif c == "4":
                n = inp(f"node ({', '.join(s['nodes'])})> ").strip()
                out(json.dumps(s["nodes"].get(n) or {"error": f"no node {n!r}"}, indent=2, default=str))
                if n in s["nodes"]:
                    try: out("\n".join(vg.explain(g, n)))
                    except Exception: pass
            elif c == "5": out(routes_text(s))
            elif c == "6": cmd_validate(path)
            elif c in ("7", "8", "9"):
                n = inp(f"node ({', '.join(s['nodes'])})> ").strip() if c == "7" else next(iter(s["nodes"]))
                kw = {}
                if c == "7": kw["host"] = inp(f"new host ({', '.join(s['hosts'])})> ").strip()
                if c == "8": kw["alias"] = inp("OLD=NEW alias> ").strip()
                if c == "9": kw["alias_target"] = inp("ALIAS=NODE> ").strip()
                text = path.read_text()
                new = edit_text(text, g, n, **kw)
                out(diff(text, new, path) or "(no change)")
                if new != text and inp("validated OK. save? [y/N]> ").strip().lower() == "y":
                    path.write_text(new); out(f"saved {path}")
                else: out("not saved")
            elif c == "p": out(json.dumps(cmd_plan(g), indent=2))
            elif c == "s":
                h = inp(f"host ({', '.join(s['hosts'])}, blank = all)> ").strip() or None
                cmd_start(path, h, launch=False)
            else: out(f"unknown choice {c!r}")
        except ValueError as e:
            out(f"error: {e}\nnot saved")


def routes_text(s):
    rows = []
    for a, v in s["aliases"].items():
        t = v.get("node") if isinstance(v, dict) else v
        ts = t if isinstance(t, list) else [t]
        names = [x.get("node") if isinstance(x, dict) else x for x in ts]
        rows.append({"alias": a, "node": " > ".join(map(str, names)), "host": " > ".join(str(s["nodes"].get(x, {}).get("host")) for x in names),
                     "gateway": v.get("gateway", "") if isinstance(v, dict) else ""})
    txt = table(rows, ["alias", "node", "host", "gateway"])
    for r, ts in s["routers"].items(): txt += f"\nfan-out {r}: " + ", ".join(ts)
    tr = [f"{n} -> {d['tool_route']}" for n, d in s["nodes"].items() if d["tool_route"]]
    if tr: txt += "\ntool routes: " + ", ".join(tr)
    return txt


# ---------- main ----------
def parse(argv):
    o = {"cmd": None, "graph": None, "json": False, "host": None, "launch": False, "yes": False, "files": False,
         "node": None, "alias": None, "alias_target": None, "write": False, "set_host": None}
    it = iter(argv)
    for x in it:
        if x in ("-h", "--help"): print(__doc__.strip()); raise SystemExit(0)
        elif x == "--json": o["json"] = True
        elif x in ("--launch", "--yes", "--files", "--write"): o[x[2:]] = True
        elif x == "--dry-run": o["launch"] = False
        elif x in ("--host", "--node", "--alias", "--alias-target", "--graph"):
            v = next(it, None)
            if v is None: print(f"graph: {x} needs a value", file=sys.stderr); raise SystemExit(2)
            o[x[2:].replace("-", "_")] = v
        elif o["cmd"] is None and x in COMMANDS: o["cmd"] = x
        elif o["graph"] is None and not x.startswith("-"): o["graph"] = x
        else: print(f"graph: unknown argument {x!r}\n\n{__doc__.strip()}", file=sys.stderr); raise SystemExit(2)
    o["cmd"] = o["cmd"] or "show"
    o["graph"] = Path(o["graph"] or (ROOT / "graph.yaml"))
    return o

def emit(o, data, text):
    print(json.dumps(data, indent=2, default=str) if o["json"] else text)

def main(argv):
    o = parse(argv); p = o["graph"]; c = o["cmd"]
    if not p.is_file(): print(f"graph: ERROR: no such graph {p}", file=sys.stderr); return 1
    if c == "validate": return cmd_validate(p, o["files"], o["host"])
    if c == "start": return cmd_start(p, o["host"], o["launch"])
    if c == "ui": return interactive(p)
    g = load(p); s = summary(g)
    if c == "show": emit(o, s, render(g))
    elif c == "hosts":
        emit(o, s["hosts"], table([{"host": h, **{k: (",".join(v) if isinstance(v, list) else v) for k, v in d.items()}} for h, d in s["hosts"].items()],
                                  ["host", "kind", "os", "ram_mib", "reserve_ram_mib", "est_mib", "nodes"]))
    elif c == "nodes":
        emit(o, s["nodes"], table([{"node": n, **{k: (",".join(map(str, v)) if isinstance(v, list) else v) for k, v in d.items()}} for n, d in s["nodes"].items()],
                                  ["node", "host", "port", "size", "role", "status", "aliases", "tool_route"]))
    elif c == "routes": emit(o, {k: s[k] for k in ("aliases", "routers", "ssh")}, routes_text(s))
    elif c == "plan":
        pl = cmd_plan(g)
        emit(o, pl, "\n".join(f"{h}: ~{d.get('est_mib')} MiB est; would start: {', '.join(d.get('local_nodes', [])) or 'nothing'}"
                              + (f"; gateways: {', '.join(d['gateways'])}" if d.get("gateways") else "") for h, d in pl.items()))
    elif c == "status":
        rows = cmd_status(g, o["host"]); emit(o, rows, table(rows, ["node", "host", "port", "health"]))
    elif c == "stop":
        rc, found = cmd_stop(g, o["host"], o["yes"])
        if rc: return rc
        emit(o, found, table(found, ["pid", "port", "action"]) if found else f"no local llama-server on {o['host']}'s node ports")
    elif c == "edit":
        if not o["node"]: print("graph edit: needs --node NODE", file=sys.stderr); return 2
        text = p.read_text()
        try: new = edit_text(text, g, o["node"], host=o["host"], alias=o["alias"], alias_target=o["alias_target"])
        except (ValueError, KeyError) as e: print(f"graph edit: ERROR: {e}", file=sys.stderr); return 1
        print(diff(text, new, p) or "(no change)")
        if o["write"] and new != text: p.write_text(new); print(f"graph edit: saved {p}")
        elif new != text: print("graph edit: validated OK; dry run, pass --write to save")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
