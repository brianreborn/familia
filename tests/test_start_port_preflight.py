"""start.sh reports a held port on the caller's terminal and exits nonzero.

Before: with DETACH_MODE=nohup/screen/tmux, start.sh detached start_graph.py
and returned 0; "node X port P is already occupied; nothing was started"
appeared only inside the detached log. start.sh now runs
start_graph.py --check-ports first and stops with its exit code (4).
"""
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import start_graph  # noqa: E402


def _held_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    return s, s.getsockname()[1]


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_occupied_ports_names_held_node_and_gateway():
    sock, held = _held_port()
    try:
        free = _free_port()
        graph = {"nodes": {"a": {"bind": "127.0.0.1", "port": held},
                           "b": {"bind": "127.0.0.1", "port": free}}}
        gateways = [("gw", {"port": held, "bind": "127.0.0.1"}, {"x": {"node": "a"}})]
        busy = start_graph.occupied_ports(graph, ["a", "b"], gateways)
        assert f"node a port {held} is already occupied" in busy
        assert not any(m.startswith("node b") for m in busy)
        assert f"gateway gw port {held} is already occupied" in busy
    finally:
        sock.close()


def test_occupied_ports_empty_when_free():
    free = _free_port()
    graph = {"nodes": {"a": {"bind": "127.0.0.1", "port": free}}}
    assert start_graph.occupied_ports(graph, ["a"], []) == []


def test_start_sh_preflights_ports_before_detaching():
    src = (ROOT / "start.sh").read_text()
    pre = src.index('"$GRAPH_START" --check-ports "$@"')
    detach = src.index('DETACH_MODE="${DETACH_MODE:-screen-attached}"\n  LOG_FILE=')
    assert pre < detach
    assert "exit \"$_rc\"" in src[pre:detach]


def test_check_ports_flag_exists():
    src = (ROOT / "scripts" / "start_graph.py").read_text()
    assert '"--check-ports"' in src and "return 4" in src
