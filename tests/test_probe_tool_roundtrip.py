"""The protocol probe verifies both legs without executing a host tool."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import probe_tool_roundtrip as probe  # noqa: E402


def test_result_leg_disables_further_calls_and_allows_completion(monkeypatch, tmp_path):
    key = tmp_path / "api-keys"
    key.write_text("test-only-key\n")
    seen = []

    def fake_completion(_url, _key, body, _timeout):
        seen.append(json.loads(json.dumps(body)))
        if len(seen) == 1:
            return {"choices": [{"finish_reason": "tool_calls", "message": {
                "tool_calls": [{"id": "call-1", "type": "function", "function": {
                    "name": "familia_probe", "arguments": "{}"}}]}}]}
        receipt = json.loads(body["messages"][-1]["content"])["receipt"]
        return {"choices": [{"finish_reason": "stop", "message": {"content": receipt}}]}

    monkeypatch.setattr(probe, "completion", fake_completion)
    code, report = probe.run("http://127.0.0.1:18080", "coder", key, 10)
    assert code == 0 and report["status"] == "pass"
    assert seen[0]["tool_choice"] == "required"
    assert seen[1]["tool_choice"] == "none" and seen[1]["max_tokens"] == 512


# --- Sentinel N5 (#788): the key never follows a redirect or crosses cleartext off-host ---

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest


@pytest.mark.parametrize("url", ["http://gateway.example:9940", "http://192.0.2.7:9940/v1", "http://[2001:db8::1]:9940",
                                 "http://127.example:9940", "http://localhost.:9940"])
def test_plain_http_to_a_non_loopback_host_is_refused_before_the_key_is_read(url, tmp_path):
    missing = tmp_path / "never-read"            # a refusal must not even look for the key
    with pytest.raises(ValueError, match="plain http to a non-loopback host"):
        probe.run(url, "coder", missing, 5)
    assert not missing.exists()


@pytest.mark.parametrize("url", ["http://127.0.0.1:9940", "http://localhost:9940/v1", "http://[::1]:9940",
                                 "https://gateway.example:9940", "https://192.0.2.7/v1"])
def test_loopback_http_and_https_anywhere_are_accepted(url):
    assert probe.endpoint(url)[0].endswith("/v1/chat/completions")


def test_cleartext_off_host_needs_the_explicit_flag():
    assert probe.endpoint("http://192.0.2.7:9940", allow_cleartext=True)[0].startswith("http://192.0.2.7")
    assert probe.main(["--base-url", "http://192.0.2.7:9940", "--model", "m", "--timeout", "1"]) == 3


def test_redirects_are_not_followed_and_the_key_is_not_resent():
    seen = {"target": [], "origin": 0}

    class Target(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            seen["target"].append(self.headers.get("Authorization"))
            self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")

    tgt = HTTPServer(("127.0.0.1", 0), Target)
    threading.Thread(target=tgt.serve_forever, daemon=True).start()
    target_url = f"http://127.0.0.1:{tgt.server_address[1]}/v1/chat/completions"

    class Origin(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            seen["origin"] += 1
            self.send_response(307); self.send_header("Location", target_url); self.send_header("Content-Length", "0")
            self.end_headers()

    org = HTTPServer(("127.0.0.1", 0), Origin)
    threading.Thread(target=org.serve_forever, daemon=True).start()
    try:
        import urllib.error
        with pytest.raises(urllib.error.HTTPError) as e:
            probe.completion(f"http://127.0.0.1:{org.server_address[1]}/v1/chat/completions", "secret-key", {"m": 1}, 5)
        assert e.value.code == 307
        assert seen["origin"] == 1 and seen["target"] == []     # the redirect target saw nothing
    finally:
        org.shutdown(); tgt.shutdown(); org.server_close(); tgt.server_close()


def test_main_reports_a_redirect_as_an_http_status_not_a_key_leak(monkeypatch, tmp_path, capsys):
    import urllib.error
    key = tmp_path / "k"; key.write_text("k\n")

    def redirect(*_a, **_k):
        raise urllib.error.HTTPError("http://127.0.0.1:1/", 302, "Found", {}, None)
    monkeypatch.setattr(probe, "completion", redirect)
    assert probe.main(["--base-url", "http://127.0.0.1:18080", "--model", "m", "--api-key-file", str(key)]) == 3
    out = json.loads(capsys.readouterr().out)
    assert out["http_status"] == 302 and "k" not in out.get("error_type", "")
