// Supervise and reverse-proxy the private Hermes Webapp instance behind Green RoomZ.
import { spawn } from 'node:child_process';
import { accessSync, constants, readFileSync } from 'node:fs';
import { request } from 'node:http';
import { connect, createServer } from 'node:net';
import { dirname, resolve } from 'node:path';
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

export async function startHermes({ port, rootUI, aliases, contexts, keyFile, signal }) {
  const { sourceDir, py } = resolveHermesInstall();
  const privatePort = await pickEphemeralPort();
  const alias = aliases.includes('auto')
    ? 'auto'
    : (aliases.includes('chat') ? 'chat' : (aliases.includes('coder') ? 'coder' : aliases[0]));
  if (!alias) throw new Error('Hermes Webapp requires at least one chat route alias');
  const ctx = contexts[alias] || 32768;

  const child = spawn(py, [resolve(here, 'graph_hermes.py'), '--serve', String(port), sourceDir], {
    stdio: ['pipe', 'ignore', 'pipe'],
  });
  child.stderr.on('data', chunk => {
    for (const line of chunk.toString('utf8').split(/\r?\n/)) {
      if (line) console.error('Green RoomZ [hermes]: ' + line);
    }
  });
  child.stdin.end(JSON.stringify({ keyFile, alias, ctx, privatePort }) + '\n');

  try {
    await waitForHermes(privatePort, child, signal);
  } catch (err) {
    if (child.exitCode === null) child.kill('SIGTERM');
    throw err;
  }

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
    const headers = { ...req.headers };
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

  async function close() {
    if (child.exitCode !== null) return;
    child.kill('SIGTERM');
    await new Promise((resolveClose) => {
      const timer = setTimeout(() => {
        if (child.exitCode === null) child.kill('SIGKILL');
        resolveClose();
      }, 3000);
      timer.unref();
      child.once('exit', () => { clearTimeout(timer); resolveClose(); });
    });
  }

  return { handle, upgrade, close };
}
