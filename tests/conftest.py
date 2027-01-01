"""Keep the swarm-pull suite off the live forge.

Any unmocked subprocess, gh invocation, or network call in
test_swarm_pull_*.py raises. A test that needs a command or a socket
mocks that call. The rest of the suite is unchanged.
"""
import os
import socket
import subprocess
import sys
import types
import urllib.request

import pytest

# The legacy menu's top level shows the everyday groups plus More (2026-12-08).
# Suites that walk the full catalog by number start in the full view; the short
# view has its own test (test_menu.py::test_guided_paths_are_visible...), which
# clears this variable.
os.environ.setdefault("FAMILIA_MENU_ALL", "1")


class LiveForgeBlocked(AssertionError):
    """A swarm-pull test tried to leave the process."""


def _swarm_pull_module(request):
    name = getattr(request.module, "__name__", "") or ""
    return name.startswith("test_swarm_pull")


def _blocked_subprocess(*args, **kwargs):
    argv = args[0] if args else kwargs.get("args")
    raise LiveForgeBlocked("unmocked subprocess call: %r" % (argv,))


def _blocked_connect(*args, **kwargs):
    raise LiveForgeBlocked("unmocked socket connect: %r %r" % (args[1:], kwargs))


def _blocked_urlopen(*args, **kwargs):
    raise LiveForgeBlocked("unmocked urlopen: %r" % (args[:1],))


def _blocked_os_system(*args, **kwargs):
    raise LiveForgeBlocked("unmocked os.system call: %r" % (args[:1],))


def _blocked_connect_ex(*args, **kwargs):
    raise LiveForgeBlocked("unmocked socket connect_ex: %r %r" % (args[1:], kwargs))


@pytest.fixture(autouse=True)
def block_live_forge(request, monkeypatch):
    if not _swarm_pull_module(request):
        return
    monkeypatch.setattr(subprocess, "run", _blocked_subprocess)
    monkeypatch.setattr(subprocess, "Popen", _blocked_subprocess)
    monkeypatch.setattr(socket, "create_connection", _blocked_connect)
    monkeypatch.setattr(socket.socket, "connect", _blocked_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked_connect_ex)
    monkeypatch.setattr(os, "system", _blocked_os_system)
    monkeypatch.setattr(urllib.request, "urlopen", _blocked_urlopen)
    # Lease paths fail closed on a model health check (#888). Tests that
    # reach a lease get a one-shot GGUF, which has no listener to probe.
    # Tests of the health check set or unset the model env themselves.
    if not os.environ.get("SWARM_MODEL_URL") and not os.environ.get("SWARM_MODEL_GGUF"):
        monkeypatch.setenv("SWARM_MODEL_GGUF", "/nonexistent/test-model.gguf")
    # Drafting is gated on a qualified model (scripts/models/qualify.py). The
    # suite's models are mocks, so they stand in as qualified; the gate's own
    # tests (test_swarm_pull_model_gate*) run the real check.
    name = getattr(request.module, "__name__", "") or ""
    if not name.startswith("test_swarm_pull_model_gate"):
        monkeypatch.setitem(sys.modules, "familia_model_qualify", types.SimpleNamespace(
            gate_for_env=lambda purpose, env=None: (True, "test suite stand-in")))


@pytest.fixture(autouse=True)
def _no_local_security_level(monkeypatch, tmp_path_factory):
    """A machine's own security preset or tier state must not change test results."""
    base = tmp_path_factory.getbasetemp()
    monkeypatch.delenv("FAMILIA_SECURITY_LEVEL", raising=False)
    monkeypatch.delenv("FAMILIA_NODE_ID", raising=False)
    monkeypatch.delenv("FAMILIA_TIER_CALLER", raising=False)
    monkeypatch.delenv("FAMILIA_FLEET_ADMIN_KEY_FILE", raising=False)
    monkeypatch.setenv("FAMILIA_SECURITY_OVERRIDE", str(base / "no-security.local.yaml"))
    monkeypatch.setenv("FAMILIA_SECURITY_AUDIT", str(base / "security-audit.log"))
    monkeypatch.setenv("FAMILIA_NODE_TIER_STATE", str(base / "node-tiers.json"))
