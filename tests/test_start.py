"""Launcher tests for explicit GNU screen session modes."""
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
START = os.path.join(ROOT, "start.sh")

# Fake screen: the launch call records its argv and prints a supervisor error (what
# start_graph.py prints before it exits); `screen -ls` lists familia-server only when
# FAKE_SCREEN_ALIVE=1 (the user detached) and nothing when the supervisor exited.
FAKE_SCREEN = r"""#!/bin/sh
if [ "$1" = -ls ]; then
  [ "${FAKE_SCREEN_ALIVE:-0}" = 1 ] && printf '\t12345.familia-server\t(Detached)\n'
  exit 1
fi
printf '%s\n' "$@" > "$SCREEN_CAPTURE"
log=
prev=
for a in "$@"; do
  [ "$prev" = -Logfile ] && log=$a
  prev=$a
done
[ -n "$log" ] && echo 'familia-graph: node box-coder exited with status 1; stopping this graph'"'"'s services' >> "$log"
exit 0
"""


def _run(tmp_path, mode, alive="1"):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    screen = fake_bin / "screen"
    screen.write_text(FAKE_SCREEN, encoding="utf-8")
    screen.chmod(0o755)
    capture = tmp_path / "screen-args"
    log = tmp_path / "graph.log"
    env = dict(os.environ)
    env.update(
        FAMILIA_ACCEPT_LICENSES="yes",
        FAMILIA_SYNC_DONE=ROOT,
        SCREEN_CAPTURE=str(capture),
        FAKE_SCREEN_ALIVE=alive,
        LOG_FILE=str(log),
        DETACH_MODE=mode,
        PATH=f"{fake_bin}:{env['PATH']}",
    )
    result = subprocess.run(
        ["sh", START, "--yes"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result, capture, log


@pytest.mark.parametrize(
    ("mode", "screen_flags", "attached_text"),
    [
        ("screen", ["-h", "10000", "-dmS", "familia-server"], "launching graph topology"),
        ("screen-attached", ["-h", "10000", "-S", "familia-server"], "launching attached graph topology"),
    ],
)
def test_screen_session_mode_is_explicit_and_named(tmp_path, mode, screen_flags, attached_text):
    result, capture, log = _run(tmp_path, mode)

    assert result.returncode == 0, result.stderr
    assert attached_text in result.stderr
    args = capture.read_text(encoding="utf-8").splitlines()
    assert args[: len(screen_flags)] == screen_flags
    # The supervisor's output is logged to LOG_FILE, the path the "logs:" line names.
    rest = args[len(screen_flags):]
    assert rest[:3] == ["-L", "-Logfile", str(log)]
    assert rest[3] == "python3"
    assert rest[4].endswith("scripts/start_graph.py")
    assert "--yes" in args
    assert "familia-server" in result.stderr


def test_screen_attached_reports_a_supervisor_that_exited(tmp_path):
    """famstart printed START_EXIT=0 and '[screen is terminating]' with no graph.log:
    the failure must be logged and the launcher must not report success."""
    result, _, log = _run(tmp_path, "screen-attached", alive="0")

    assert result.returncode == 1, result.stderr
    assert "exited with status 1" in log.read_text(encoding="utf-8")
    assert "graph supervisor in screen session familia-server exited" in result.stderr
    assert "exited with status 1" in result.stderr
