// Supervise and reverse-proxy the private Hermes Webapp instance behind Green RoomZ.
import { spawn } from 'node:child_process';
import { accessSync, constants, readFileSync } from 'node:fs';
import { request } from 'node:http';
import { connect, createServer } from 'node:net';
import { dirname, posix, resolve } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));

function resolveHermesInstall() {
  const sourceDir = resolve(process.env.FAMILIA_HERMES_DIR || resolve(here, '../../hermes-agent'));
  const distIndex = resolve(sourceDir, 'apps/desktop/dist-webapp/index.html');
  try {
    accessSync(distIndex, constants.R_OK);
  } catch {
    throw new Error('Hermes Webapp dist missing; run scripts/install_graph_hermes.sh ' + sourceDir);
  }
  let py = process.env.FAMILIA_HERMES_WEBAPP_PYTHON || '';
  if (!py) {
    try {
      py = readFileSync(resolve(sourceDir, '.build/familia-python'), 'utf8').trim();
    } catch {
      throw new Error('Hermes Webapp Python missing; run scripts/install_graph_hermes.sh ' + sourceDir);
    }
  }
  try {
    accessSync(py, constants.X_OK);
  } catch {
    throw new Error('Hermes Webapp Python is not executable: ' + py);
  }
  return { sourceDir, py };
}

function pickEphemeralPort() {
  return new Promise((resolvePort, reject) => {
    const srv = createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address();
      const port = typeof addr === 'object' && addr ? addr.port : 0;
      srv.close(err => (err ? reject(err) : resolvePort(port)));
    });
  });
}

function waitForHermes(port, child, signal, timeoutMs = 120000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolveReady, reject) => {
    let done = false;
    const finish = (err) => {
      if (done) return;
      done = true;
      if (err) reject(err);
      else resolveReady();
    };
    const onExit = (code, sig) => finish(new Error(`Hermes Webapp exited before ready (code=${code} signal=${sig})`));
    const onAbort = () => finish(new Error('Aborted while waiting for Hermes Webapp'));
    child.once('exit', onExit);
    signal?.addEventListener('abort', onAbort, { once: true });

    const probe = () => {
      if (done) return;
      if (Date.now() > deadline) {
        child.off('exit', onExit);
        signal?.removeEventListener('abort', onAbort);
        return finish(new Error('Timed out waiting for Hermes Webapp on 127.0.0.1:' + port));
      }
      const req = request({ host: '127.0.0.1', port, path: '/api/status', method: 'GET', timeout: 1500 }, (res) => {
        res.resume();
        child.off('exit', onExit);
        signal?.removeEventListener('abort', onAbort);
        finish();
      });
      req.on('error', () => setTimeout(probe, 250));
      req.on('timeout', () => { req.destroy(); setTimeout(probe, 250); });
      req.end();
    };
    probe();
  });
}

function rewritePath(rawUrl, rootUI) {
  const qIdx = rawUrl.indexOf('?');
  const path = qIdx >= 0 ? rawUrl.slice(0, qIdx) : rawUrl;
  const search = qIdx >= 0 ? rawUrl.slice(qIdx) : '';
  if (path === '/hermes' || path === '/hermes/') {
    return { upstreamPath: '/' + search, prefix: '/hermes' };
  }
  if (path.startsWith('/hermes/')) {
    return { upstreamPath: path.slice('/hermes'.length) + search, prefix: '/hermes' };
  }
  if (path.startsWith('/v1/hermes/')) {
    return { upstreamPath: path.slice('/v1/hermes'.length) + search, prefix: '/v1/hermes' };
  }
  if (rootUI === 'hermes') {
    return { upstreamPath: (path || '/') + search, prefix: '' };
  }
  return { upstreamPath: (path || '/') + search, prefix: '/hermes' };
}

export async function checkHermes() {
  resolveHermesInstall();
}

const UPDATE_COMMAND = resolve(here, '..', 'familia') + ' update';
const UPDATE_MESSAGE = 'Familia manages this Hermes installation. In-app Hermes updates are disabled. ' +
  'To update Familia and its pinned Hermes version, run ' + UPDATE_COMMAND +
  ', rebuild the Hermes webapp with ' + resolve(here, 'install_graph_hermes.sh') +
  ' <hermes-agent directory>, and restart Familia.';

function managedPath(upstreamPath) {
  const raw = upstreamPath.split('?')[0];
  try {
    const normalized = posix.normalize(decodeURIComponent(raw));
    return normalized.length > 1 ? normalized.replace(/[/]+$/, '') : normalized;
  } catch {
    return raw;
  }
}

function json(res, status, body) {
  const data = JSON.stringify(body);
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(data),
    'cache-control': 'no-store',
  });
  res.end(data);
}

export async function startHermes({ port, rootUI, aliases, contexts, keyFile, signal, timing = {} }) {
  let install = resolveHermesInstall();
  const alias = aliases.includes('auto')
    ? 'auto'
    : (aliases.includes('chat') ? 'chat' : (aliases.includes('coder') ? 'coder' : aliases[0]));
  if (!alias) throw new Error('Hermes Webapp requires at least one chat route alias');
  const ctx = contexts[alias] || 32768;
  const initialDelay = timing.initialDelay ?? 1000;
  const maxDelay = timing.maxDelay ?? 30000;
  const stableMs = timing.stableMs ?? 60000;
  const stopMs = timing.stopMs ?? 3000;
  const drainMs = timing.drainMs ?? 120000;
  const healthMs = timing.healthMs ?? 5000;
  const readyMs = timing.readyMs ?? 120000;

  let closed = false;
  let supervised = false;
  let current = null;
  let privatePort = null;
  let retryTimer = null;
  let healthTimer = null;
  let failures = 0;
  const lifetime = new AbortController();

  function terminate(state) {
    if (!state || state.done) return Promise.resolve();
    if (state.stopping) return state.stopping;
    state.stopping = new Promise(resolveStop => {
      state.onStop = resolveStop;
      state.child.kill('SIGTERM');
      state.killTimer = setTimeout(() => {
        if (!state.done) state.child.kill('SIGKILL');
      }, stopMs);
    });
    return state.stopping;
  }

  async function launch() {
    const { sourceDir, py } = install;
    const chosen = await pickEphemeralPort();
    if (closed || signal?.aborted) throw new Error('Aborted while starting Hermes Webapp');
    const child = spawn(py, [resolve(here, 'graph_hermes.py'), '--serve', String(port), sourceDir], {
      stdio: ['pipe', 'ignore', 'pipe'],
    });
    const state = { child, port: chosen, done: false, readyAt: 0, drainingSince: 0 };
    current = state;
    child.stderr.on('data', chunk => {
      for (const line of chunk.toString('utf8').split(/\r?\n/)) {
        if (line) console.error('Green RoomZ [hermes]: ' + line);
      }
    });
    const ended = (code, sig) => {
      if (state.done) return;
      state.done = true;
      clearTimeout(state.killTimer);
      clearTimeout(state.restartDeadline);
      state.onStop?.();
      if (closed || !supervised || current !== state || !state.readyAt) return;
      privatePort = null;
      schedule('Hermes Webapp exited (code=' + code + ' signal=' + sig + ')');
    };
    child.once('exit', ended);
    child.once('error', err => {
      console.error('Green RoomZ [hermes]: ' + err.message);
      if (!child.pid) {
        child.emit('exit', null, null);
        ended(null, null);
      }
    });
    child.stdin.on('error', () => {});
    child.stdin.end(JSON.stringify({ keyFile, alias, ctx, privatePort: chosen }) + String.fromCharCode(10));
    try {
      await waitForHermes(chosen, child, lifetime.signal, readyMs);
      if (state.done) throw new Error('Hermes Webapp exited before ready');
      if (closed) throw new Error('Aborted while waiting for Hermes Webapp');
      state.readyAt = Date.now();
      privatePort = chosen;
    } catch (err) {
      await terminate(state);
      throw err;
    }
  }

  function schedule(reason) {
    if (closed || retryTimer) return;
    if (current?.readyAt && Date.now() - current.readyAt >= stableMs) failures = 0;
    const delay = Math.min(maxDelay, initialDelay * (2 ** Math.min(failures, 20)));
    failures += 1;
    console.error('Green RoomZ: ' + reason + '; restarting in ' + delay + ' ms');
    retryTimer = setTimeout(async () => {
      retryTimer = null;
      if (closed) return;
      try {
        // Re-read the interpreter selected by Familia's installer.
        install = resolveHermesInstall();
        await launch();
        if (!closed) console.error('Green RoomZ: /hermes restarted');
      } catch (err) {
        if (!closed) {
          privatePort = null;
          schedule('Hermes Webapp restart failed: ' + err.message);
        }
      }
    }, delay);
  }

  // Hermes can remain alive after a failed shutdown. Bound continuous draining
  // so the gateway can replace the unusable process.
  function checkHealth() {
    const state = current;
    if (closed || !state || state.done || !privatePort || state.healthPending) return;
    state.healthPending = true;
    const req = request({ host: '127.0.0.1', port: state.port, path: '/api/status', method: 'GET', timeout: 1500 }, res => {
      const chunks = [];
      let size = 0;
      res.on('data', chunk => {
        size += chunk.length;
        if (size <= 65536) chunks.push(chunk);
      });
      res.on('end', () => {
        if (closed || state.done || current !== state) return;
        let draining = false;
        try {
          const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
          draining = res.statusCode === 503 && body.error === 'gateway_not_ready' && body.state === 'draining';
        } catch {}
        if (!draining) {
          state.drainingSince = 0;
        } else if (!state.drainingSince) {
          state.drainingSince = Date.now();
        } else if (Date.now() - state.drainingSince >= drainMs && !state.stopping) {
          console.error('Green RoomZ: Hermes Webapp stayed draining; stopping it for a restart');
          privatePort = null;
          terminate(state);
        }
      });
    });
    req.on('error', () => {});
    req.on('timeout', () => req.destroy());
    req.on('close', () => { state.healthPending = false; });
    req.end();
  }

  let closing = null;
  function close() {
    if (closing) return closing;
    closed = true;
    privatePort = null;
    clearTimeout(retryTimer);
    clearInterval(healthTimer);
    signal?.removeEventListener('abort', onAbort);
    lifetime.abort();
    closing = terminate(current);
    return closing;
  }
  function onAbort() { void close(); }

  try {
    await launch();
  } catch (err) {
    await close();
    throw err;
  }
  supervised = true;
  if (current.done) {
    privatePort = null;
    schedule('Hermes Webapp exited during startup');
  }
  signal?.addEventListener('abort', onAbort, { once: true });
  if (signal?.aborted) {
    await close();
    throw new Error('Aborted while starting Hermes Webapp');
  }
  healthTimer = setInterval(checkHealth, healthMs);
  healthTimer.unref();

  // The public Host changes to Hermes' private address below. Translate only
  // requests whose Origin matches the public gateway; never make a foreign or
  // absent Origin valid, because Hermes uses it to authorize ticket exchange
  // and WebSocket connections.
  function samePublicOrigin(req) {
    const origin = req.headers.origin;
    const host = req.headers.host;
    return Boolean(origin && host && (origin === 'http://' + host || origin === 'https://' + host));
  }

  function handle(req, res) {
    const { upstreamPath, prefix } = rewritePath(req.url || '/', rootUI);
    const path = managedPath(upstreamPath);
    const checkUpdate = path === '/api/hermes/update/check' && req.method === 'GET';
    const statusCheck = path === '/api/status' && req.method === 'GET';
    const updateRoute = path === '/api/hermes/update' ||
      (path.startsWith('/api/hermes/update/') &&
       path !== '/api/hermes/update/check' && path !== '/api/hermes/update/receipt');
    if (updateRoute && req.method !== 'GET' && req.method !== 'HEAD') {
      req.resume();
      // Match Hermes' managed-install refusal so the UI displays the message.
      json(res, 200, {
        ok: false, pid: null, name: 'hermes-update',
        error: 'dashboard_update_managed_externally',
        message: UPDATE_MESSAGE, detail: UPDATE_MESSAGE, update_command: UPDATE_COMMAND,
      });
      return;
    }
    if (!privatePort) {
      req.resume();
      json(res, 503, { error: 'hermes_restarting', message: 'Hermes Webapp is restarting' });
      return;
    }
    const requestState = current;
    const headers = { ...req.headers };
    const rewrite = checkUpdate || statusCheck;
    if (rewrite) {
      headers['accept-encoding'] = 'identity';
      delete headers['if-none-match'];
      delete headers['if-modified-since'];
    }
    delete headers['connection'];
    delete headers['keep-alive'];
    delete headers['proxy-connection'];
    headers['host'] = '127.0.0.1:' + privatePort;
    if (samePublicOrigin(req)) headers['origin'] = 'http://127.0.0.1:' + privatePort;
    delete headers['x-forwarded-prefix'];
    if (prefix) headers['x-forwarded-prefix'] = prefix;
    if (req.headers.host) headers['x-forwarded-host'] = req.headers.host;
    headers['x-forwarded-proto'] = 'http';

    const upstream = request({
      host: '127.0.0.1',
      port: privatePort,
      path: upstreamPath,
      method: req.method,
      headers,
      agent: false,
    });
    res.once('close', () => upstream.destroy());
    upstream.on('error', () => {
      if (!res.headersSent && !res.destroyed) {
        res.writeHead(502, { 'content-type': 'text/plain; charset=utf-8' });
        res.end('Hermes Webapp upstream unavailable\n');
      } else if (!res.writableEnded) {
        res.destroy();
      }
    });
    upstream.on('response', (upRes) => {
      const outHeaders = { ...upRes.headers };
      delete outHeaders['connection'];
      delete outHeaders['keep-alive'];
      delete outHeaders['transfer-encoding'];

      const restartRoute = req.method === 'POST' && path === '/api/gateway/restart';
      if ((rewrite || restartRoute) && upRes.statusCode === 200 &&
          String(upRes.headers['content-type'] || '').includes('application/json') &&
          !upRes.headers['content-encoding']) {
        const chunks = [];
        let size = 0;
        upRes.on('data', chunk => {
          size += chunk.length;
          if (size > 1048576) {
            upRes.destroy();
            res.destroy();
          } else chunks.push(chunk);
        });
        upRes.on('error', () => res.destroy());
        upRes.on('end', () => {
          try {
            const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
            if (checkUpdate) {
              Object.assign(body, {
                install_method: 'managed-runtime', behind: null,
                update_available: false, can_apply: false,
                update_command: UPDATE_COMMAND, message: UPDATE_MESSAGE, commits: [],
              });
              delete body.rollback_to;
            } else if (statusCheck) {
              body.can_update_hermes = false;
            } else if (restartRoute && body.ok && !closed && current === requestState &&
                       !requestState.done && !requestState.restartDeadline) {
              // Hermes authenticated this restart. If it does not exit, stop it
              // so that Familia can launch its managed replacement.
              requestState.restartDeadline = setTimeout(() => {
                if (closed || current !== requestState || requestState.done) return;
                console.error('Green RoomZ: Hermes Webapp restart did not exit; stopping it');
                if (privatePort === requestState.port) privatePort = null;
                terminate(requestState);
              }, Math.min(drainMs, 30000));
              requestState.restartDeadline.unref();
            }
            json(res, 200, body);
          } catch {
            json(res, 502, { error: 'invalid_hermes_response' });
          }
        });
        return;
      }

      res.writeHead(upRes.statusCode || 502, outHeaders);
      if (req.method === 'HEAD') {
        upRes.resume();
        return res.end();
      }
      pipeline(upRes, res).catch(() => res.destroy());
    });
    if (req.method === 'GET' || req.method === 'HEAD') {
      upstream.end();
    } else {
      pipeline(req, upstream).catch(() => upstream.destroy());
    }
  }

  function upgrade(req, socket, head) {
    const { upstreamPath, prefix } = rewritePath(req.url || '/', rootUI);
    if (!privatePort) {
      socket.destroy();
      return;
    }
    const up = connect(privatePort, '127.0.0.1');
    up.on('error', () => socket.destroy());
    socket.on('error', () => up.destroy());
    up.on('connect', () => {
      const lines = [`${req.method} ${upstreamPath} HTTP/1.1`];
      let sawHost = false;
      for (let i = 0; i < req.rawHeaders.length; i += 2) {
        const k = req.rawHeaders[i];
        const v = req.rawHeaders[i + 1];
        const lk = k.toLowerCase();
        if (lk === 'host') {
          lines.push('Host: 127.0.0.1:' + privatePort);
          sawHost = true;
        } else if (lk === 'origin' && samePublicOrigin(req)) {
          lines.push('Origin: http://127.0.0.1:' + privatePort);
        } else if (lk === 'x-forwarded-prefix' || lk === 'x-forwarded-host' || lk === 'x-forwarded-proto') {
          continue;
        } else {
          lines.push(`${k}: ${v}`);
        }
      }
      if (!sawHost) lines.push('Host: 127.0.0.1:' + privatePort);
      if (prefix) lines.push('X-Forwarded-Prefix: ' + prefix);
      if (req.headers.host) lines.push('X-Forwarded-Host: ' + req.headers.host);
      lines.push('X-Forwarded-Proto: http');
      lines.push('', '');
      up.write(lines.join('\r\n'));
      if (head && head.length) up.write(head);
      socket.pipe(up).pipe(socket);
    });
  }

  return { handle, upgrade, close };
}
