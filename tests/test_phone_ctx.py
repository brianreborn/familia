import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import phone_ctx  # noqa: E402


def test_memory_marginal_ok(monkeypatch):
    monkeypatch.delenv("FAMILIA_MEMORY_MARGINAL_OK", raising=False)
    assert phone_ctx.memory_marginal_ok() is False
    monkeypatch.setenv("FAMILIA_MEMORY_MARGINAL_OK", "1")
    assert phone_ctx.memory_marginal_ok() is True
    monkeypatch.setenv("FAMILIA_MEMORY_MARGINAL_OK", "ok")
    assert phone_ctx.memory_marginal_ok() is True


def test_phone_serve_ctx_default_and_override(monkeypatch):
    monkeypatch.delenv("FAMILIA_PHONE_CTX", raising=False)
    assert phone_ctx.phone_serve_ctx() == 65536
    assert phone_ctx.phone_serve_ctx("galaxy1") == 32768
    assert phone_ctx.phone_serve_ctx("galaxy2") == 32768
    assert phone_ctx.phone_serve_ctx("s26") == 32768
    assert phone_ctx.phone_serve_ctx("note9") == 65536
    monkeypatch.setenv("FAMILIA_PHONE_CTX", "128000")
    assert phone_ctx.phone_serve_ctx("s26") == 128000
    monkeypatch.setenv("FAMILIA_PHONE_CTX", "999999")
    assert phone_ctx.phone_serve_ctx() == 128000


def test_phone_serve_parallel_stays_one():
    assert phone_ctx.phone_serve_parallel(1) == 1
    assert phone_ctx.phone_serve_parallel(2) == 1
    assert phone_ctx.phone_serve_parallel("2") == 1