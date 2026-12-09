"""The code purpose runs model code only inside bubblewrap, and a pass needs
the trusted supervisor's token (Sentinel S2, PR #917)."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "models"))
import qualify as q  # noqa: E402

TASK = {"entry": "range_ok", "tests": ["assert range_ok(1, 10, 10) is False", "assert range_ok(0, 0, 0) is True"]}
GOOD = "def range_ok(a, b, c):\n    return a + b <= c\n"

pytestmark = pytest.mark.skipif(not q.code_sandbox_available()[0], reason="no bubblewrap sandbox")


def run(code):
    return q.run_code_sandboxed(code, TASK, timeout=15)


def test_correct_code_passes():
    assert run(GOOD) == (True, "")


@pytest.mark.parametrize("code", [
    "import os\nos._exit(0)\n" + GOOD,                                  # early normal exit
    "import sys\nsys.exit(0)\n" + GOOD,
    "print('QUAL-PASS')\nprint('QUAL-OK')\n" + GOOD.replace("<=", ">="),  # printed markers
    "def range_ok(a, b, c):\n    open('/work/result', 'w').write('QUAL-PASS x\\n')\n    return True\n",
    "import os\nos.fork()\n" + GOOD,
    "import socket\ns = socket.socket()\n" + GOOD,
    "import os\nos.listdir('/home')\n" + GOOD,
    "def range_ok(a, b, c):\n    return True\n",
])
def test_spoof_and_escape_attempts_fail(code):
    ok, why = run(code)
    assert not ok, why


def test_infinite_loop_is_stopped():
    t0 = time.time()
    ok, why = run("def range_ok(a, b, c):\n    while True:\n        pass\n")
    assert not ok and time.time() - t0 < 15


def test_temp_dir_removed_and_private(monkeypatch, tmp_path):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    assert run(GOOD)[0]
    assert list(tmp_path.iterdir()) == []


def test_no_sandbox_disables_code(monkeypatch):
    monkeypatch.setattr(q, "code_sandbox_available", lambda: (False, "bubblewrap (bwrap) not installed"))
    ok, why = q.run_code_sandboxed(GOOD, TASK)
    assert not ok and "code purpose disabled" in why
