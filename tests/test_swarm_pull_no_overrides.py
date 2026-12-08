"""swarm-pull must not override the server's sampler or thinking settings."""
import json
import urllib.request

from test_swarm_pull_580_validation import sp


class _Resp:
    def __init__(self, body):
        self._b = body

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_model_http_sends_no_sampler_or_thinking_override(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["body"] = json.loads(req.data.decode())
        return _Resp(json.dumps({"choices": [{"message": {"content": "ok"},
                                              "finish_reason": "stop"}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    for thinking in (False, True):
        text, finish, _n = sp.model_http("http://127.0.0.1:1", "p", 64, thinking=thinking)
        assert (text, finish) == ("ok", "stop")
        body = seen["body"]
        assert set(body) == {"model", "messages", "max_tokens", "tools"}, sorted(body)
        assert [t["function"]["name"] for t in body["tools"]] == list(sp._SERVER_TOOL_NAMES)
        assert "exec_shell_command" in sp._SERVER_TOOL_NAMES
    sp.model_http("http://example.invalid/v1", "p", 64)
    assert "tools" not in seen["body"]


def test_model_cli_passes_no_temp(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_HOME", str(tmp_path))
    monkeypatch.setenv("SWARM_LLAMA_BIN", "/usr/bin/llama-cli")
    (tmp_path / "m.gguf").write_bytes(b"gguf")
    seen = []
    monkeypatch.setattr(sp, "run_cmd", lambda argv, **k: (seen.append(list(argv)) or
                        (0, "ok [end of text]", "eval time = 1.00 ms / 3 runs")))
    sp.model_cli(str(tmp_path / "m.gguf"), "prompt", 64)
    assert seen and all(not a.startswith("--temp") for a in seen[0])
