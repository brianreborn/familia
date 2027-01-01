"""Guards for the main install path (2026-12-08): preflight, runtime check,
non-checkout prefix refusal, and the post-install self-test."""
import http.server
import json
import os
import subprocess
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "install", "lib")
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def sh(script, *args, env=None, **kw):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["sh", script, *args], capture_output=True, text=True, env=e, timeout=60, **kw)


def test_preflight_names_every_missing_tool_and_the_fix(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    for tool in ("dirname", "uname", "awk", "df", "sed", "grep", "cat", "locale"):
        src = subprocess.run(["sh", "-c", "command -v " + tool], capture_output=True, text=True).stdout.strip()
        if src:
            os.symlink(src, fake / tool)
    shell = subprocess.run(["sh", "-c", "command -v sh"], capture_output=True, text=True).stdout.strip()
    r = subprocess.run([shell, os.path.join(LIB, "preflight.sh"), str(tmp_path / "prefix")],
                       capture_output=True, text=True, env=dict(os.environ, PATH=str(fake)), timeout=60)
    assert r.returncode == 1, r.stderr
    assert "missing tools: git tar python3 curl" in r.stderr, r.stderr
    assert "fix: " in r.stderr


def test_preflight_refuses_too_little_disk_and_fixes_a_c_locale(tmp_path):
    r = sh(os.path.join(LIB, "preflight.sh"), str(tmp_path / "a b" / "familia"),
           env={"FAMILIA_MIN_DISK_MB": "999999999", "LANG": "C", "LC_ALL": ""})
    assert r.returncode == 1
    assert "need 999999999 MB" in r.stderr
    assert "locale was 'C'" in r.stderr


def _fake_llama(tmp_path, version):
    exe = tmp_path / "llama-server"
    exe.write_text("#!/bin/sh\necho 'version: %s (build 0, commit unknown)'\n" % version)
    exe.chmod(0o755)
    return str(exe)


def test_runtime_check_refuses_package_1_0_0_and_accepts_1_1_1(tmp_path):
    bad = tmp_path / "bad"
    good = tmp_path / "good"
    bad.mkdir()
    good.mkdir()
    r = sh(os.path.join(LIB, "llama-runtime.sh"), _fake_llama(bad, "1.0.0"), env={"AUTO_DEPS": "0"})
    assert r.returncode == 2, r.stderr
    assert "1.0.0 is too old" in r.stderr
    r = sh(os.path.join(LIB, "llama-runtime.sh"), _fake_llama(good, "1.1.1"))
    assert r.returncode == 0, r.stderr


def test_install_refuses_a_non_empty_prefix_that_is_not_a_checkout(tmp_path):
    prefix = tmp_path / "my data"
    prefix.mkdir()
    (prefix / "keep.txt").write_text("mine")
    r = sh(os.path.join(ROOT, "install.sh"), "--no-start",
           env={"INSTALL_PREFIX": str(prefix), "INSTALL_ACK": "yes", "FAMILIA_MIN_DISK_MB": "1"},
           stdin=subprocess.DEVNULL)
    assert r.returncode == 1
    assert "is not empty and is not a familia checkout" in r.stderr
    assert (prefix / "keep.txt").read_text() == "mine"


class _Fake(http.server.BaseHTTPRequestHandler):
    reply = "Paris"

    def log_message(self, *a):
        pass

    def _send(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"data": [{"id": "general"}]})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._send({"choices": [{"message": {"content": type(self).reply}, "finish_reason": "stop"}]})


def _selftest(tmp_path, reply):
    _Fake.reply = reply
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path), FAMILIA_PORT=str(port), PORT=str(port))
        keydir = tmp_path / "familia" / "instances" / str(port)
        keydir.mkdir(parents=True)
        (keydir / "api-keys").write_text("test-key-not-secret\n")
        os.chmod(keydir / "api-keys", 0o600)
        return subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "selftest.py"), "--wait", "5"],
                              capture_output=True, text=True, env=env, timeout=60)
    finally:
        srv.shutdown()


def test_selftest_passes_a_real_answer_and_fails_an_empty_one(tmp_path):
    ok = _selftest(tmp_path / "ok", "Paris")
    assert ok.returncode == 0, ok.stderr
    assert "OK: model general answered 'Paris'" in ok.stderr
    empty = _selftest(tmp_path / "empty", "")
    assert empty.returncode == 1, empty.stderr
    assert "gave no real answer" in empty.stderr


def test_second_install_keeps_the_other_checkouts_command(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "familia").write_text("#!/bin/sh\n")
    (other / "familia").chmod(0o755)
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    shim = bin_dir / "familia"
    text = "#!/bin/sh\nexec '%s/familia' \"$@\"\n" % other
    shim.write_text(text)
    r = sh(os.path.join(ROOT, "scripts", "install-cli.sh"), env={"HOME": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    assert "kept" in r.stdout + r.stderr
    assert shim.read_text() == text
