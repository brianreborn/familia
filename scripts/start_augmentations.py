#!/usr/bin/env python3
"""Start active augmentations whose target is this node. Kind scripts live in scripts/augmentations/."""
import json, os, signal, subprocess, sys, time, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_graph as vg  # noqa: E402

def _health(url, key):
    req = urllib.request.Request(url)
    if key:
        req.add_header("Authorization", "Bearer " + key)
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            return 200 <= r.status < 300
    except Exception:
        return False

def main():
    node, here = sys.argv[1], Path(sys.argv[2])
    graph = os.environ.get("FAMILIA_GRAPH") or str(here / "graph.yaml")
    g = vg.load(graph)
    n = g["nodes"][node]
    m = g["models"][n["model"]]
    key_file = Path.home() / ".config/familia/instances" / str(n["port"]) / "api-keys"
    key = ""
    if key_file.is_file():
        lines = [ln.strip() for ln in key_file.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
        key = lines[-1] if lines else ""
    upstream = f"http://{n['bind']}:{n['port']}"
    deadline = time.time() + 600
    while time.time() < deadline and not _health(upstream + "/health", key):
        time.sleep(2)
    if not _health(upstream + "/health", key):
        print(f"augmentations: {node} did not become healthy", file=sys.stderr)
        return 1
    kids = []
    def stop(*_):
        for p in kids:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                pass
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    for name, a in (g.get("augmentations") or {}).items():
        if a.get("target") != node or a.get("status") != "active":
            continue
        script = here / "scripts" / "augmentations" / a["kind"]
        env = os.environ.copy()
        env.update({
            "FAMILIA_UPSTREAM": upstream,
            "FAMILIA_BIND": str(a["bind"]),
            "FAMILIA_PORT": str(a["port"]),
            "FAMILIA_GGUF": os.path.expanduser(m["gguf"]),
            "FAMILIA_API_KEY_FILE": str(key_file),
            "FAMILIA_PARALLEL": str(n["parallel"]),
            "FAMILIA_SETTINGS": json.dumps(a.get("settings") or {}),
            "FAMILIA_NAME": name,
        })
        log = Path(os.environ.get("FAMILIA_LOG_DIR", Path.home() / ".cache/familia/logs"))
        log.mkdir(parents=True, exist_ok=True)
        fh = open(log / f"augment-{name}.log", "w")
        kids.append(subprocess.Popen(["sh", str(script)], env=env, stdout=fh, stderr=subprocess.STDOUT,
                                     start_new_session=True))
        print(f"augmentations: started {name} ({a['kind']}) on {a['bind']}:{a['port']}")
    if not kids:
        return 0
    while True:
        for p in kids:
            if p.poll() is not None:
                print(f"augmentations: a child exited {p.returncode}", file=sys.stderr)
                stop()
        time.sleep(2)

if __name__ == "__main__":
    raise SystemExit(main())
