"""Start plus one prompt must reach the model (2026-12-08 main-runs-model).

1. proto_chat picked the system prompt by graph lookup of the server's model
   id. llama-server names its model by GGUF path, which matches no node, so
   the 8192 default chose the full prompt and a 2048-ctx node answered 400
   ("request exceeds the available context size"). protograph now asks the
   running server's /props for its ctx first.
2. familia-menu.sh exec_line fed its python launcher through a stdin heredoc
   and then execvp'd the command, so `./familia proto-chat` (and every raw
   command) started with an exhausted stdin and read no prompt at all.
"""
import io
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import familia_auth  # noqa: E402
import protograph  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_open(payload, seen):
    def opener(url, *a, **kw):
        seen.append(url)
        if isinstance(payload, Exception):
            raise payload
        return _Resp(json.dumps(payload).encode())
    return opener


def test_ctx_from_server_reads_props(monkeypatch):
    seen = []
    monkeypatch.setattr(familia_auth, "open_url",
                        _fake_open({"default_generation_settings": {"n_ctx": 2048}}, seen))
    assert protograph.ctx_from_server("http://127.0.0.1:1/") == 2048
    assert seen == ["http://127.0.0.1:1/props"]


def test_ctx_from_server_none_on_error_or_bad_value(monkeypatch):
    monkeypatch.setattr(familia_auth, "open_url", _fake_open(OSError("down"), []))
    assert protograph.ctx_from_server("http://127.0.0.1:1") is None
    for bad in ({}, {"default_generation_settings": {"n_ctx": 0}},
                {"default_generation_settings": {"n_ctx": True}},
                {"default_generation_settings": {"n_ctx": "2048"}}, []):
        monkeypatch.setattr(familia_auth, "open_url", _fake_open(bad, []))
        assert protograph.ctx_from_server("http://127.0.0.1:1") is None
    assert protograph.ctx_from_server("") is None


def test_print_prompt_uses_server_ctx_before_model(monkeypatch, capsys, tmp_path):
    ctx_file = tmp_path / "ctx"
    monkeypatch.setenv("FAMILIA_PROTO_CTX_FILE", str(ctx_file))
    monkeypatch.setattr(protograph, "ctx_from_server", lambda url: 2048)
    rc = protograph.main(["--print-prompt", "--url", "http://127.0.0.1:1",
                          "--model", "/models/Some-Model-Q4_0.gguf"])
    assert rc == 0
    assert ctx_file.read_text().strip() == "2048"
    text = capsys.readouterr().out
    greeting = protograph._greeting_text(None)
    assert protograph._fits(text, greeting, 2048)


def test_proto_chat_passes_url_to_prompt_selection():
    src = (ROOT / "scripts" / "proto_chat.sh").read_text()
    assert '--print-prompt --url "${URL:-}" --model "$2"' in src


def test_exec_line_keeps_stdin(tmp_path):
    """exec_line must hand the command the caller's stdin, not a spent heredoc."""
    menu = (ROOT / "familia-menu.sh").read_text()
    start = menu.index("exec_line() {")
    end = menu.index("\n}\n", start) + 3
    script = tmp_path / "t.sh"
    script.write_text("PY=%s\n%s\nexec_line \"cat\"\n" % (sys.executable, menu[start:end]))
    out = subprocess.run(["bash", str(script)], input="hello-stdin\n", capture_output=True,
                         text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert out.stdout == "hello-stdin\n"
