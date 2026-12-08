"""serve.sh forwards a stop to llama-server once, not twice.

start_graph.py stops a node with killpg(SIGTERM), which reaches serve.sh and
its llama-server child together. serve.sh's trap then forwarded a second
SIGTERM, and llama-server answered "Received second interrupt, terminating
immediately" (abort, sometimes a SIGKILL from start_graph). The trap now
forwards only when the server is still running after a short grace.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

FAKE = r'''
import os, signal, sys, time
out = sys.argv[1]
n = 0
def h(sig, frm):
    global n
    n += 1
    with open(out, "w") as f:
        f.write(str(n))
signal.signal(signal.SIGTERM, h)
open(out + ".ready", "w").close()
deadline = None
while True:
    if n and deadline is None:
        deadline = time.monotonic() + 0.3
    if deadline and time.monotonic() > deadline:
        sys.exit(0)
    time.sleep(0.05)
'''


def _harness(tmp_path):
    src = (ROOT / "scripts" / "serve.sh").read_text()
    start = src.index("_srv_pid=\n_forward_stop() {")
    end = src.index("trap '_forward_stop HUP 129' HUP") + len("trap '_forward_stop HUP 129' HUP")
    fake = tmp_path / "fake_server.py"
    fake.write_text(FAKE)
    sh = tmp_path / "serve_stub.sh"
    sh.write_text("set -eu\n%s\n%s %s %s &\n_srv_pid=$!\nwait \"$_srv_pid\" || true\n" % (
        src[start:end], sys.executable, fake, tmp_path / "count"))
    return sh


def _start(tmp_path):
    sh = _harness(tmp_path)
    p = subprocess.Popen(["sh", str(sh)], start_new_session=True)
    for _ in range(200):
        if (tmp_path / "count.ready").exists():
            break
        time.sleep(0.05)
    else:
        p.kill()
        pytest.fail("fake server did not start")
    return p


@pytest.mark.skipif(os.name != "posix", reason="process groups")
def test_group_stop_sends_one_sigterm(tmp_path):
    p = _start(tmp_path)
    t0 = time.monotonic()
    os.killpg(p.pid, signal.SIGTERM)
    rc = p.wait(timeout=15)
    assert rc == 143
    assert (tmp_path / "count").read_text() == "1"
    assert time.monotonic() - t0 < 3.0


@pytest.mark.skipif(os.name != "posix", reason="process groups")
def test_stop_to_shell_alone_is_forwarded_once(tmp_path):
    p = _start(tmp_path)
    os.kill(p.pid, signal.SIGTERM)
    rc = p.wait(timeout=15)
    assert rc == 143
    assert (tmp_path / "count").read_text() == "1"
