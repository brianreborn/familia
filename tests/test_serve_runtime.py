"""scripts/serve.sh refuses to start a node whose runtime binary is missing (#84)."""
import json
import os
import shlex
import shutil
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _tree(tmp_path, binpath):
    s = tmp_path / "scripts"
    s.mkdir()
    shutil.copy(os.path.join(ROOT, "scripts", "serve.sh"), s / "serve.sh")
    shutil.copytree(os.path.join(ROOT, "lib"), tmp_path / "lib")
    for _n in ("bind_auth_guard.py", "familia_auth.py", "serve_argv.py"):
        shutil.copy(os.path.join(ROOT, "scripts", _n), s / _n)
    kf = tmp_path / "api-keys"; kf.write_text("k" * 32); kf.chmod(0o600)
    (s / "validate_graph.py").write_text(
        "print(%r)\n" % (binpath + " -m " + str(tmp_path / "m.gguf") + " -ngl 0 --api-key-file " + str(kf)))
    (s / "licenses.py").write_text("")
    (tmp_path / "m.gguf").write_bytes(b"GGUF")
    (tmp_path / "graph.yaml").write_text("")
    return s / "serve.sh"


def test_missing_runtime_is_a_clear_error(tmp_path):
    sh = _tree(tmp_path, str(tmp_path / "no" / "llama-server"))
    p = subprocess.run(["sh", str(sh), "coder"], capture_output=True, text=True,
                       env=dict(os.environ, FAMILIA_MEMCAP="0"), timeout=60)
    assert p.returncode == 1 and "runtime" in p.stderr and "not starting" in p.stderr, p.stderr


def test_present_runtime_is_started(tmp_path):
    b = tmp_path / "rt" / "llama-server"
    b.parent.mkdir()
    b.write_text("#!/bin/sh\necho started\n")
    b.chmod(0o755)
    sh = _tree(tmp_path, str(b))
    p = subprocess.run(["sh", str(sh), "coder"], capture_output=True, text=True,
                       env=dict(os.environ, FAMILIA_MEMCAP="0"), timeout=60)
    assert "started" in p.stdout, (p.stdout, p.stderr)


def test_memcap_preserves_server_arguments(tmp_path):
    b = tmp_path / "rt dir" / "llama-server"
    b.parent.mkdir()
    b.write_text("#!/bin/sh\nexit 0\n")
    b.chmod(0o755)
    sh = _tree(tmp_path, str(b))
    key = tmp_path / "api-keys"
    model = tmp_path / "m.gguf"
    argv = [str(b), "-m", str(model), "-ngl", "0", "--api-key-file", str(key),
            "--alias", "a b; $(not-a-command)"]
    (tmp_path / "scripts" / "validate_graph.py").write_text("print(%r)\n" % shlex.join(argv))
    (tmp_path / "scripts" / "launch_status.py").write_text("raise SystemExit(0)\n")
    stubdir = tmp_path / "stub-bin"
    stubdir.mkdir()
    systemd = stubdir / "systemd-run"
    systemd.write_text("#!/usr/bin/env python3\nimport json, os, sys\n"
                       "json.dump(sys.argv[1:], open(os.environ['STUB_OUT'], 'w'))\n")
    systemd.chmod(0o755)
    output = tmp_path / "systemd.json"
    env = dict(os.environ, PATH=str(stubdir) + os.pathsep + os.environ["PATH"],
               FAMILIA_MEMCAP="1", FAMILIA_MEMMAX="2048M", FAMILIA_MEMHIGH="1800M",
               FAMILIA_GUARD="0", REPACK="on", STUB_OUT=str(output))
    p = subprocess.run(["sh", str(sh), "coder", "--extra", "literal *; x"],
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stderr
    got = json.loads(output.read_text())
    assert got[:3] == ["--user", "--scope", "--quiet"]
    assert got[3].startswith("--unit=familia-coder-")
    assert got[4:8] == ["-p", "MemoryHigh=1800M", "-p", "MemoryMax=2048M"]
    assert got[8:11] == ["--", "sh", "-c"]
    assert got[12:] == ["sh"] + argv + ["--extra", "literal *; x"]


def test_missing_pinned_cpu_runtime_uses_native_build(tmp_path, monkeypatch):
    """A missing llama-b11944 CPU pack falls back to a same-version native build."""
    home = tmp_path / "home"
    native = home / "code-bootstraps-llama.cpp" / "build-linux-x86_64-cpu-b11944" / "bin" / "llama-server"
    native.parent.mkdir(parents=True)
    native.write_text("#!/bin/sh\necho started-native\n")
    native.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    missing = tmp_path / "code-bootstraps-llama.cpp" / "bin" / "llama-b11944-linux-x64-cpu" / "llama-server"
    sh = _tree(tmp_path, str(missing))
    p = subprocess.run(["sh", str(sh), "coder"], capture_output=True, text=True,
                       env=dict(os.environ, FAMILIA_MEMCAP="0", HOME=str(home)), timeout=60)
    assert p.returncode == 0 and "started-native" in p.stdout, (p.stdout, p.stderr)
    assert "using" in p.stderr and str(native) in p.stderr, p.stderr


def test_missing_pinned_cpu_runtime_uses_b12977_prebuilt(tmp_path, monkeypatch):
    """If the native same-version build is absent, use the b12977 CPU prebuilt."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    pre = tmp_path / "code-bootstraps-llama.cpp" / "bin" / "llama-b12977-linux-x64-cpu" / "llama-server"
    pre.parent.mkdir(parents=True)
    pre.write_text("#!/bin/sh\necho started-prebuilt\n")
    pre.chmod(0o755)
    missing = tmp_path / "code-bootstraps-llama.cpp" / "bin" / "llama-b11944-linux-x64-cpu" / "llama-server"
    sh = _tree(tmp_path, str(missing))
    p = subprocess.run(["sh", str(sh), "coder"], capture_output=True, text=True,
                       env=dict(os.environ, FAMILIA_MEMCAP="0", HOME=str(home)), timeout=60)
    assert p.returncode == 0 and "started-prebuilt" in p.stdout, (p.stdout, p.stderr)
    assert "using" in p.stderr and str(pre) in p.stderr, p.stderr

