import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

FAKE = r'''import json, os, signal, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

base = Path(os.environ["HERMES_TEST_DIR"])
options = json.load(sys.stdin)
with (base / "starts").open("a") as f:
    f.write(json.dumps({"pid": os.getpid(), "time": time.time(), "python": sys.argv[0]}) + chr(10))

if (base / "fail").exists():
    count = int((base / "fail").read_text())
    if count:
        (base / "fail").write_text(str(count - 1))
        sys.exit(3)

class H(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        auth = self.headers.get("authorization") == "Bearer test"
        if self.path.startswith("/api/hermes/update/check"):
            if not auth:
                return self.reply(401, {"error": "unauthorized"})
            return self.reply(200, {"current_version": "0.22.6", "install_method": "git",
                                    "behind": 4, "update_available": True, "can_apply": True})
        if self.path == "/api/status":
            if (base / "drain").exists():
                return self.reply(503, {"error": "gateway_not_ready", "state": "draining"})
            return self.reply(200, {"pid": os.getpid(), "gateway_state": "running",
                                    "can_update_hermes": True})
        if self.path == "/api/update-log":
            return self.reply(200, {"updates": len((base / "updates").read_text().splitlines())
                                    if (base / "updates").exists() else 0})
        return self.reply(404, {})

    def do_POST(self):
        if self.path.startswith("/api/hermes/update"):
            with (base / "updates").open("a") as f:
                f.write(self.path + chr(10))
            return self.reply(200, {"ok": True})
        if self.path == "/api/gateway/restart":
            if self.headers.get("authorization") != "Bearer test":
                return self.reply(401, {"error": "unauthorized"})
            return self.reply(200, {"ok": True, "pid": os.getpid(), "name": "gateway-restart"})
        return self.reply(404, {})

if (base / "ignore-term").exists():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
HTTPServer(("127.0.0.1", options["privatePort"]), H).serve_forever()
'''

DRIVER = r'''
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { existsSync, readFileSync, rmSync, writeFileSync, chmodSync, copyFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const base = process.env.HERMES_TEST_DIR;
const { startHermes } = await import(pathToFileURL(base + '/repo/scripts/graph_hermes.mjs'));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const starts = () => existsSync(base + '/starts')
  ? readFileSync(base + '/starts', 'utf8').trim().split(String.fromCharCode(10)).filter(Boolean).map(JSON.parse)
  : [];
async function until(fn, label) {
  const end = Date.now() + 10000;
  while (Date.now() < end) {
    try { if (await fn()) return; } catch {}
    await sleep(25);
  }
  throw new Error('timed out: ' + label);
}
const alive = pid => { try { process.kill(pid, 0); return true; } catch { return false; } };
let client, server;
const auth = { authorization: 'Bearer test' };
try {
  const controller = new AbortController();
  client = await startHermes({
    port: 18080, rootUI: 'unicorn', aliases: ['chat'], contexts: {}, keyFile: 'unused',
    signal: controller.signal,
    timing: { initialDelay: 100, maxDelay: 400, stableMs: 60000, stopMs: 150,
              drainMs: 700, healthMs: 50, readyMs: 5000 },
  });
  server = createServer((req, res) => client.handle(req, res));
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const url = 'http://127.0.0.1:' + server.address().port;
  const get = (path, headers = auth) => fetch(url + path, { headers });
  const post = (path, headers = auth) => fetch(url + path, { method: 'POST', headers });

  for (const path of ['/hermes/api/hermes/update', '/hermes/api/hermes/update/',
                      '/v1/hermes/api/hermes/update?x=1', '/hermes/api/hermes/%75pdate']) {
    const body = await (await post(path)).json();
    assert.equal(body.ok, false);
    assert.equal(body.error, 'dashboard_update_managed_externally');
    assert.match(body.message, /Familia manages/);
    assert.match(body.update_command, /familia update$/);
  }
  assert.equal((await (await get('/hermes/api/update-log')).json()).updates, 0);
  assert.equal((await get('/hermes/api/hermes/update/check', {})).status, 401);
  const check = await (await get('/hermes/api/hermes/update/check?force=true')).json();
  assert.equal(check.current_version, '0.22.6');
  assert.equal(check.update_available, false);
  assert.equal(check.can_apply, false);
  assert.match(check.message, /install_graph_hermes/);
  let status = await (await get('/hermes/api/status')).json();
  assert.equal(status.can_update_hermes, false);
  const first = status.pid;

  const current = async old => {
    const r = await get('/hermes/api/status');
    if (r.status !== 200) return false;
    const body = await r.json();
    if (body.pid === old) return false;
    status = body;
    return true;
  };

  // A failed replacement and another failure increase the retry delay.
  writeFileSync(base + '/fail', '2');
  process.kill(first, 'SIGKILL');
  await until(() => current(first), 'restart after SIGKILL');
  let log = starts();
  assert.equal(log.length, 4);
  assert.ok(log[1].time - log[0].time >= 0.09);
  assert.ok(log[2].time - log[1].time >= 0.18);
  assert.ok(log[3].time - log[2].time >= 0.35);

  // Successful restarts are picked up by the same public proxy.
  let previous = status.pid;
  const alternate = base + '/alternate-python';
  copyFileSync(process.env.HERMES_TEST_WRAPPER, alternate);
  chmodSync(alternate, 0o755);
  writeFileSync(base + '/source/.build/familia-python', alternate + String.fromCharCode(10));

  assert.equal((await post('/hermes/api/gateway/restart', {})).status, 401);
  await sleep(800);
  assert.equal(starts().length, 4);

  // A Hermes process that reports draining and ignores SIGTERM is replaced.
  // The current process above was started before ignore-term; send it draining.
  writeFileSync(base + '/ignore-term', '1');
  writeFileSync(base + '/drain', '1');
  await until(() => !alive(previous), 'stop draining process');
  rmSync(base + '/drain');
  await until(() => current(previous), 'restart after draining');
  assert.ok(existsSync(base + '/alternate-used'));

  previous = status.pid;
  const restart = await (await post('/hermes/api/gateway/restart')).json();
  assert.equal(restart.ok, true);
  await until(() => current(previous), 'force managed restart after hung restart');
  assert.equal(alive(previous), false);

  // Shutting down the gateway during backoff must cancel the pending restart.
  previous = status.pid;
  process.kill(previous, 'SIGKILL');
  await until(async () => (await get('/hermes/api/status')).status === 503, 'unavailable state');
  controller.abort();
  await client.close();
  const count = starts().length;
  await sleep(650);
  assert.equal(starts().length, count);
  assert.equal(alive(previous), false);
} finally {
  if (client) await client.close();
  if (server) {
    server.closeAllConnections();
    await new Promise(r => server.close(r));
  }
  for (const entry of starts()) {
    if (alive(entry.pid)) {
      try { process.kill(entry.pid, 'SIGKILL'); } catch {}
    }
  }
}
'''


@pytest.mark.skipif(os.name != "posix" or not shutil.which("node"), reason="requires POSIX and Node")
def test_managed_updates_and_restart_with_backoff(tmp_path):
    scripts = tmp_path / "repo" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "graph_hermes.mjs", scripts / "graph_hermes.mjs")
    (scripts / "graph_hermes.py").write_text(FAKE)
    source = tmp_path / "source"
    (source / "apps/desktop/dist-webapp").mkdir(parents=True)
    (source / "apps/desktop/dist-webapp/index.html").write_text("ok")
    (source / ".build").mkdir()
    primary = tmp_path / "python"
    primary.write_text("#!/bin/sh" + chr(10) + 'exec "' + sys.executable + '" "$@"' + chr(10))
    primary.chmod(0o755)
    (source / ".build/familia-python").write_text(str(primary) + chr(10))
    wrapper = tmp_path / "wrapper"
    wrapper.write_text("#!/bin/sh" + chr(10) + 'touch "$HERMES_TEST_DIR/alternate-used"' + chr(10)
                       + 'exec "' + sys.executable + '" "$@"' + chr(10))
    driver = tmp_path / "driver.mjs"
    driver.write_text(DRIVER)
    env = dict(os.environ, HERMES_TEST_DIR=str(tmp_path), FAMILIA_HERMES_DIR=str(source),
               HERMES_TEST_WRAPPER=str(wrapper))
    env.pop("FAMILIA_HERMES_WEBAPP_PYTHON", None)
    proc = subprocess.Popen(["node", str(driver)], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    try:
        out, err = proc.communicate(timeout=45)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        pytest.fail("Hermes supervision test timed out" + chr(10) + out + err)
    finally:
        log = tmp_path / "starts"
        if log.exists():
            for line in log.read_text().splitlines():
                pid = json.loads(line)["pid"]
                try:
                    # Only clean up processes belonging to this temporary test.
                    cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
                    if str(scripts).encode() in cmd:
                        os.kill(pid, signal.SIGKILL)
                except (FileNotFoundError, ProcessLookupError):
                    pass
    assert proc.returncode == 0, out + err
    assert "restarting in 100 ms" in err
    assert "restarting in 200 ms" in err
    assert "restarting in 400 ms" in err
