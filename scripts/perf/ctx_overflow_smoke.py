#!/usr/bin/env python3
"""Live smoke for the context-overflow fix: a throwaway llama-server (random port, random key in a
0700 temp dir, killed on exit) behind graph_router.
  usage: ctx_overflow_smoke.py LLAMA_SERVER_BIN MODEL.gguf
Checks: (1) --context-shift lets a 1500-token generation finish in a 1024-token window;
(2) a long multi-turn history (~10K tokens) sent through the router is windowed and completes."""
import json, os, secrets, signal, socket, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import graph_router as gr

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def main(binary, model):
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as d:
        key = secrets.token_hex(16); kf = os.path.join(d, "key"); open(kf, "w").write(key)
        port = free_port()
        proc = subprocess.Popen([binary, "-m", model, "-c", "1024", "-np", "1", "--host", "127.0.0.1", "--port", str(port),
                                 "--context-shift", "--keep", "64", "--cache-reuse", "64", "--api-key-file", kf],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            hdr = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
            for _ in range(120):
                try: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/health"), timeout=2); break
                except Exception: time.sleep(1)
            else: sys.exit("server did not start")
            def post(base, body, h=hdr):
                return urllib.request.urlopen(urllib.request.Request(base + "/v1/chat/completions", json.dumps(body).encode(), h), timeout=600)
            base = f"http://127.0.0.1:{port}"
            chunks = fin = 0
            r = post(base, {"messages": [{"role": "user", "content": "count: " + "one two three " * 150}], "max_tokens": 1500,
                            "stream": True, "ignore_eos": True})
            for line in r:
                if line.startswith(b"data: {"):
                    c = json.loads(line[6:]); chunks += 1; fin = c["choices"][0].get("finish_reason") or fin
            print("shift stream chunks", chunks, "finish", fin); assert chunks >= 1400 and fin == "length"
            cfg = gr.compile_config({"nodes": {"n": {"url": base, "context_tokens": 1024, "key_file": kf}}})
            srv = gr.make_server(cfg, "127.0.0.1", 0, api_key=None); srv.daemon_threads = True
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            rb = f"http://127.0.0.1:{srv.server_address[1]}"
            msgs = [{"role": "system", "content": "Be brief."}]
            for i in range(400):
                msgs += [{"role": "user", "content": f"turn {i} lorem ipsum dolor sit amet " * 3}, {"role": "assistant", "content": f"reply {i}"}]
            msgs.append({"role": "user", "content": "say hi"})
            r = post(rb, {"model": "n", "messages": msgs, "max_tokens": 32, "stream": True}, {"Content-Type": "application/json"})
            body = r.read().decode(); print("windowed:", r.headers.get("X-Familia-Context-Warning"))
            assert r.status == 200 and "[DONE]" in body and "dropped" in (r.headers.get("X-Familia-Context-Warning") or "")
            print("OK")
        finally:
            proc.send_signal(signal.SIGTERM); proc.wait(10)

if __name__ == "__main__":
    main(*sys.argv[1:3]) if len(sys.argv) == 3 else sys.exit(__doc__)
