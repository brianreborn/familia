"""Opt-in supervisor for the swarm loop's local model server (#889 follow-up)."""
import os
import socket
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "swarm" / "swarm-model-server.sh"
UNIT = ROOT / "packaging" / "systemd-user" / "familia-swarm-model.service"


def _env(tmp_path, **kw):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SWARM_")}
    gguf = tmp_path / "m.gguf"
    gguf.write_bytes(b"GGUF")
    key = tmp_path / "key"
    key.write_text("k\n")
    key.chmod(0o600)
    fake = tmp_path / "llama-server"
    fake.write_text("#!/bin/sh\necho run >> %s\nexit 3\n" % (tmp_path / "runs"))
    fake.chmod(0o700)
    env.update(HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / "cfg"),
               SWARM_MODEL_GGUF=str(gguf), SWARM_LLAMA_SERVER=str(fake),
               SWARM_MODEL_KEY_FILE=str(key), SWARM_MODEL_PORT=str(_free_port()))
    env.update(kw)
    return env


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _run(env, *args, timeout=30):
    return subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True,
                          timeout=timeout)


def test_dry_run_is_loopback_cpu_with_key(tmp_path):
    env = _env(tmp_path)
    r = _run(env, "--dry-run")
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "--host 127.0.0.1" in out and "-ngl 0" in out
    assert "--api-key-file " + env["SWARM_MODEL_KEY_FILE"] in out
    assert not (tmp_path / "runs").exists()


def test_env_file_is_parsed_not_sourced(tmp_path):
    env = _env(tmp_path)
    port = env.pop("SWARM_MODEL_PORT")
    cfg = tmp_path / "cfg" / "familia"
    cfg.mkdir(parents=True)
    marker = tmp_path / "pwned"
    (cfg / "swarm-model.env").write_text(
        "SWARM_MODEL_PORT=%s\ntouch %s\nOTHER=$(touch %s)\n" % (port, marker, marker))
    r = _run(env, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "--port %s " % port in r.stdout
    assert not marker.exists()


def test_missing_key_refused(tmp_path):
    env = _env(tmp_path)
    env.pop("SWARM_MODEL_KEY_FILE")
    r = _run(env, "--dry-run")
    assert r.returncode == 2
    assert "SWARM_MODEL_KEY_FILE" in r.stderr


def test_world_readable_key_refused(tmp_path):
    env = _env(tmp_path)
    Path(env["SWARM_MODEL_KEY_FILE"]).chmod(0o644)
    r = _run(env, "--once")
    assert r.returncode == 77
    assert not (tmp_path / "runs").exists()


def test_loop_restarts_then_gives_up(tmp_path):
    env = _env(tmp_path, SWARM_MODEL_RESTART_MAX="2", SWARM_MODEL_BACKOFF_MAX="1")
    r = _run(env, timeout=60)
    assert r.returncode == 1
    assert (tmp_path / "runs").read_text().count("run") == 3
    assert "restart 1" in r.stderr and "giving up" in r.stderr


def test_once_refuses_a_held_port(tmp_path):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        env = _env(tmp_path, SWARM_MODEL_PORT=str(s.getsockname()[1]))
        r = _run(env, "--once")
    finally:
        s.close()
    assert r.returncode == 75
    assert "already held" in r.stderr
    assert not (tmp_path / "runs").exists()


def test_unit_is_user_level_and_opt_in():
    text = UNIT.read_text()
    assert "ExecStart=/bin/sh scripts/swarm/swarm-model-server.sh --once" in text
    assert "Restart=on-failure" in text
    assert "OPT-IN" in text and "sudo" in text
    assert "User=" not in text
    assert os.access(SCRIPT, os.X_OK)
    assert stat.S_IMODE(SCRIPT.stat().st_mode) & 0o002 == 0


def test_flags_come_from_the_serving_profile(tmp_path):
    import json
    import sys
    sys.path.insert(0, str(ROOT / "scripts" / "models"))
    import qualify
    env = _env(tmp_path)
    r = _run(env, "--dry-run")
    assert r.returncode == 0, r.stderr
    prof = qualify.serving_profile("pr-review", "box", qualify.DEFAULT_SERVING)["server_args"]
    assert " ".join(prof) in r.stdout
    assert json.loads(qualify.DEFAULT_SERVING.read_text())["profiles"]["pr-review"]


def test_old_ctx_threads_env_refused(tmp_path):
    r = _run(_env(tmp_path, SWARM_MODEL_CTX="16384"), "--dry-run")
    assert r.returncode == 2 and "config/model-serving.json" in r.stderr


def test_dry_run_uses_the_measured_profile(tmp_path):
    # Box measurement 2026-12-08: -c 8192 -np 1 -t 3 -ngl 0 --reasoning-budget 0.
    r = _run(_env(tmp_path), "--dry-run")
    assert r.returncode == 0, r.stderr
    out = r.stdout.split()
    for flag, val in (("-c", "8192"), ("-np", "1"), ("-t", "3"), ("-ngl", "0"), ("--reasoning-budget", "0")):
        assert out[out.index(flag) + 1] == val, flag
