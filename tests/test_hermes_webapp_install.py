import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NL = chr(10)


def exe(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(NL.join(lines) + NL if isinstance(lines, list) else lines)
    path.chmod(0o755)
    return path


def load_host_graph():
    spec = importlib.util.spec_from_file_location("host_graph_override", ROOT / "install/lib/host-graph.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def graphs(repo):
    gen = repo / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    for name in ("graph-small.yaml", "graph-angel.yaml"):
        (gen / name).write_text("{}")
    return gen


def test_local_graph_override_precedes_sample(tmp_path):
    mod = load_host_graph()
    gen = graphs(tmp_path)
    assert mod.pick(str(tmp_path), "box") == (str(gen / "graph-small.yaml"), "local")
    local = gen / "graph-local.local.yaml"
    local.write_text("speculative: {}")
    assert mod.pick(str(tmp_path), "box") == (str(local), "local")
    assert mod.pick(str(tmp_path), "") == (str(local), "local")
    assert mod.pick(str(tmp_path), "angel") == (str(gen / "graph-angel.yaml"), "angel")
    (gen / "graph-angel.local.yaml").write_text("{}")
    assert mod.pick(str(tmp_path), "angel") == (str(gen / "graph-angel.local.yaml"), "angel")


def test_regenerated_launcher_keeps_local_override(tmp_path):
    text = (ROOT / "install/unix/install.sh").read_text()
    lines = [l for l in text.splitlines() if "install/lib/host-graph.py" in l and l.strip().startswith("_s=")]
    assert len(lines) == 1
    repo = tmp_path / "repo"
    gen = graphs(repo)
    (repo / "install").mkdir()
    (repo / "install/lib").symlink_to(ROOT / "install/lib")
    (repo / "scripts").symlink_to(ROOT / "scripts")
    (gen / "graph-small.yaml").write_text("speculative: {coder: {status: experimental}}")
    (gen / "graph-local.local.yaml").write_text("speculative: {coder: {status: planned}}")
    generated = subprocess.run(
        ["sh"], input="cat <<EOS" + NL + lines[0] + NL + "EOS" + NL,
        text=True, capture_output=True, check=True,
    ).stdout
    out = tmp_path / "out"
    launcher = exe(tmp_path / "launcher", [
        "set -eu", '_R="$1"', '_O="$2"', "B=llama-server", generated, 'echo "$_s"',
    ])
    env = dict(os.environ, FAMILIA_HOST="box", FAMILIA_CPU_THREADS="8")
    r = subprocess.run(["sh", str(launcher), str(repo), str(out)], text=True, capture_output=True, env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "local"
    assert "graph-local.local.yaml" in (out / "graph-local.yaml").read_text()


FAKE_PY = r'''#!REALPY
import os, sys
if len(sys.argv) > 2 and sys.argv[1] == "-c":
    if "print(sys.executable)" in sys.argv[2]:
        print(sys.argv[0])
        sys.exit(0)
    sys.exit(0 if os.path.exists(os.path.join(os.path.dirname(sys.argv[0]), "ready")) else 1)
if sys.argv[1:2] == ["-"]:
    os.execv(REALPY_Q, [REALPY_Q] + sys.argv[1:])
sys.exit(1)
'''


@pytest.fixture
def setup(tmp_path):
    prefix = tmp_path / "prefix"
    hermes = prefix / "src/hermes-agent"
    (hermes / "gateway").mkdir(parents=True)
    (hermes / "gateway/webapp_listener.py").write_text("")
    (hermes / "apps/desktop/scripts").mkdir(parents=True)
    (hermes / "apps/desktop/scripts/build-webapp.mjs").write_text("")
    (hermes / "uv.lock").write_text("")
    (hermes / "package.json").write_text('{"engines":{"node":">=26"}}')
    bind = tmp_path / "bin"
    bind.mkdir()
    for name in ("sh", "dirname", "basename", "mkdir", "mktemp", "rm", "awk", "cp", "mv", "tar", "cat", "chmod", "gzip", "touch"):
        (bind / name).symlink_to(shutil.which(name))
    log = tmp_path / "log"

    def node_script(version):
        return [
            "#!/bin/sh",
            'case "$*" in',
            '  *productCurrent*) [ -s apps/desktop/dist-webapp/index.html ]; exit $? ;;',
            f'  *build-webapp.mjs*) echo "build {version}" >> "$TEST_LOG"; mkdir -p apps/desktop/dist-webapp; echo ok > apps/desktop/dist-webapp/index.html; exit 0 ;;',
            f"  *) [ {version} -ge 26 ] && exit 0; exit 1 ;;",
            "esac",
        ]

    exe(bind / "node", node_script(24))
    exe(bind / "npm", ["#!/bin/sh", "exit 0"])
    exe(bind / "python3", ["#!/bin/sh", "exit 1"])
    exe(bind / "uname", ["#!/bin/sh", 'case "$1" in -m) echo x86_64;; *) echo Linux;; esac'])
    dist = tmp_path / "dist"
    dist.mkdir()
    n26 = exe(tmp_path / "node26/bin/node", node_script(26))
    npm = exe(n26.parent / "npm", ["#!/bin/sh", "exit 0"])
    archive = dist / "node-v26.0.0-linux-x64.tar.gz"
    with tarfile.open(archive, "w:gz") as t:
        t.add(n26, arcname="node-v26.0.0/bin/node")
        t.add(npm, arcname="node-v26.0.0/bin/npm")
    (dist / "SHASUMS256.txt").write_text(hashlib.sha256(archive.read_bytes()).hexdigest() + "  " + archive.name + NL)
    exe(bind / "curl", [
        "#!/bin/sh",
        "out=; url=",
        'while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift 2;; --retry) shift 2;; -*) shift;; *) url=$1; shift;; esac; done',
        'name=$(basename "$url")',
        'echo "curl $name" >> "$TEST_LOG"',
        'cp "$TEST_DIST/$name" "$out"',
    ])
    fake = tmp_path / "fakepy"
    fake.write_text(FAKE_PY.replace("REALPY_Q", repr(sys.executable)).replace("REALPY", sys.executable))
    exe(bind / "uv", [
        "#!/bin/sh",
        'echo "uv $1" >> "$TEST_LOG"',
        'case "$1" in',
        ' venv) for last; do :; done; mkdir -p "$last/bin"; cp "$TEST_PY" "$last/bin/python"; chmod +x "$last/bin/python";;',
        ' export) while [ $# -gt 0 ]; do if [ "$1" = -o ]; then echo "fastapi==1.0" > "$2"; fi; shift; done;;',
        ' pip) [ -z "$TEST_FAIL_PIP" ] || exit 1; touch .build/familia-venv/bin/ready;;',
        "esac",
    ])
    env = {
        "PATH": str(bind), "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
        "TEST_LOG": str(log), "TEST_DIST": str(dist), "TEST_PY": str(fake),
        "FAMILIA_HERMES_PREFIX": str(prefix), "FAMILIA_NODE_DIST_URL": "https://example.invalid",
    }

    def run(**extra):
        return subprocess.run(
            ["sh", str(ROOT / "scripts/install_graph_hermes.sh"), str(hermes)],
            env={**env, **extra}, text=True, capture_output=True, timeout=30,
        )
    return prefix, hermes, log, dist, run


def test_fresh_install_and_idempotent_rerun(setup):
    prefix, hermes, log, _, run = setup
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (hermes / ".build/familia-python").read_text().strip() == str(hermes / ".build/familia-venv/bin/python")
    assert (prefix / "runtime/node26/bin/node").exists()
    first = log.read_text().splitlines()
    assert "uv venv" in first and "uv export" in first and "build 26" in first
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert log.read_text().splitlines() == first


def test_partial_python_environment_is_retried(setup):
    _, hermes, log, _, run = setup
    assert run(TEST_FAIL_PIP="1").returncode != 0
    assert not (hermes / ".build/familia-python").exists()
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert log.read_text().splitlines().count("uv venv") == 1


def test_bad_node_checksum_is_rejected(setup):
    prefix, hermes, _, dist, run = setup
    (dist / "SHASUMS256.txt").write_text("0" * 64 + "  node-v26.0.0-linux-x64.tar.gz" + NL)
    r = run()
    assert r.returncode != 0
    assert "checksum mismatch" in r.stderr
    assert not (prefix / "runtime/node26").exists()
    assert not (hermes / ".build/familia-python").exists()


@pytest.mark.parametrize("exit_code", [0, 1])
def test_unix_installer_continues_if_hermes_webapp_fails(tmp_path, exit_code):
    text = (ROOT / "install/unix/install.sh").read_text()
    start = text.index("  # Build the browser UI served by Green RoomZ at /hermes.")
    end = text.index("# Generate API key at $KEY_FILE", start)
    block = text[start:end].rsplit("fi", 1)[0]
    repo, prefix, hermes = tmp_path / "repo", tmp_path / "prefix", tmp_path / "hermes"
    exe(repo / "scripts/install_graph_hermes.sh", ["exit " + str(exit_code)])
    (hermes / "gateway").mkdir(parents=True)
    (hermes / "gateway/webapp_listener.py").write_text("")
    script = "set -eu" + NL + 'say() { echo "$*"; }' + NL + block + NL + "echo continued" + NL
    env = dict(os.environ, REPO_DIR=str(repo), PREFIX=str(prefix), HERMES_DIR=str(hermes), PLATFORM="linux", DRY="0")
    r = subprocess.run(["sh"], input=script, env=env, text=True, capture_output=True)
    assert r.returncode == 0, r.stderr
    assert "continued" in r.stdout
    assert ("warning:" in r.stdout) == bool(exit_code)
