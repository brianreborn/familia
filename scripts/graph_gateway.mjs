// Green RoomZ public listener for a Familia graph. The Python supervisor owns
// node placement and routing. Its ephemeral adapter is reachable on loopback
// only, authenticated with a process-local token, and has no public UI.
import { request } from 'node:http';
import { randomBytes } from 'node:crypto';
import { createInterface } from 'node:readline';
import { pipeline } from 'node:stream/promises';
import { Gateway } from '../green-roomz/src/gateway.mjs';
import { SessionLedger } from '../green-roomz/src/sessions.mjs';
import { jsonResponse, secureEquals } from '../green-roomz/src/util.mjs';
import { unicornPage } from './graph_unicorn.mjs';

const uiNames = ['unicorn', 'llama-ui', 'hermes'];

function acceptsHTML(accept = '*/*') {
  const ranges = accept.toLowerCase().split(',').map(part => part.trim().split(/\s*;\s*/));
  for (const type of ['text/html', 'text/*', '*/*']) {
    const matches = ranges.filter(([mime]) => mime === type);
    if (matches.length) return matches.some(([, ...params]) => {
      const q = params.find(p => /^q\s*=/.test(p));
      return !q || Number(q.split('=')[1]) > 0;
    });
  }
  return false;
}

function text(res, status, body) {
  res.writeHead(status, { 'content-type': 'text/plain; charset=utf-8' });
  res.end(body + '\n');
}

function browserRoute(path, rootUI) {
  if (path === '/') return rootUI;
  if (path === '/unicorn' || path === '/unicorn/') return 'unicorn';
  if (path === '/llama-ui' || path.startsWith('/llama-ui/')) return 'llama-ui';
  if (path === '/hermes' || path.startsWith('/hermes/') || path.startsWith('/v1/hermes/')) return 'hermes';
}

// Map /llama-ui/<api> onto the graph API path it stands for, or undefined.
function llamaUIApiPath(path) {
  if (!path.startsWith('/llama-ui/')) return undefined;
  const sub = path.slice('/llama-ui'.length);
  if (sub === '/props' || sub === '/slots' || sub === '/tokenize') return sub;
  if (sub === '/v1/models' || /^\/v1\/models\/[A-Za-z0-9._-]+$/.test(sub)) return sub;
  if (sub === '/v1/chat/completions') return sub;
  if (sub.startsWith('/v1/engines/llama/')) return sub;
  return undefined;
}

function forbiddenOrigin(req) {
  const origin = req.headers.origin;
  return origin && origin !== 'http://' + req.headers.host && origin !== 'https://' + req.headers.host;
}

async function loadUI(name, options, check) {
  if (name === 'unicorn') return unicornPage();
  if (name === 'hermes') {
    const { checkHermes, startHermes } = await import('./graph_hermes.mjs');
    return check ? checkHermes(options) : startHermes(options);
  }
  if (name === 'llama-ui') {
    const { checkLlamaUI, startLlamaUI } = await import('./graph_llama_ui.mjs');
    return check ? checkLlamaUI(options) : startLlamaUI(options);
  }
  throw new Error('Unknown root_ui. Expected unicorn, llama-ui or hermes');
}

function uiOptions(config) {
  const { host, port, graph, graph_host: graphHost, root_ui: rootUI } = config.gateway;
  if (!uiNames.includes(rootUI)) throw new Error('Invalid root_ui');
  const aliases = Object.entries(config.routes).filter(([, route]) => {
    const name = Array.isArray(route) ? route[0] : route;
    const node = config.nodes[name];
    return node?.kind === 'chat' && !node.remote;
  }).map(([name]) => name);
  const contexts = {};
  for (const alias of aliases) {
    const route = config.routes[alias];
    const node = config.nodes[Array.isArray(route) ? route[0] : route];
    if (node.context_tokens) contexts[alias] = node.context_tokens;
  }
  if (config.auto_route && !config.routes.auto && !config.refused_routes?.auto &&
      (aliases.includes('chat') || aliases.includes('coder'))) {
    aliases.unshift('auto');
    const limits = Object.values(contexts);
    if (limits.length) contexts.auto = Math.min(...limits);
  }
  return { config, host, port, graph, graphHost, rootUI, aliases, contexts };
}

class GraphGateway extends Gateway {
  constructor({ config, key, keyFile, adapterPort, adapterKey, bodyLimit }) {
    super({ manifest: { gateway: config.gateway }, sessions: new SessionLedger() });
    if (!key || !adapterKey || !adapterPort) throw new Error('Missing graph credentials or private adapter');
    this.apiKey = key;
    this.uiToken = randomBytes(24).toString('base64url');
    this.adapter = { port: adapterPort, key: adapterKey };
    this.bodyLimit = bodyLimit;
    this.stopController = new AbortController();
    this.options = { ...uiOptions(config), keyFile, authorized: req => this.authorized(req),
      signal: this.stopController.signal };
    this.ui = new Map();
  }

  bindAddress() {
    // Graph binds (including explicit wildcard binds) have already passed
    // graph validation and the non-loopback key-file guard in the supervisor.
    return this.options.host;
  }

  authorized(req) {
    const auth = req.headers.authorization;
    const token = auth ? /^Bearer (.+)$/i.exec(auth)?.[1] : req.headers['x-api-key'];
    if (token && secureEquals(token, this.apiKey)) return true;
    const cookies = req.headers.cookie || '';
    const ui = /(?:^|;\s*)familia_ui=([^;]+)/.exec(cookies)?.[1];
    return Boolean(ui && secureEquals(ui, this.uiToken));
  }

  async start() {
    const { rootUI, host, port } = this.options;
    for (const name of [rootUI, ...uiNames.filter(n => n !== rootUI)]) {
      if (name === 'hermes' && rootUI !== name) {
        // Hermes loads in the background and can take longer than the listener
        // startup, so repeat the available-UI list once it is registered.
        this.hermesLoading = loadUI(name, this.options, false).then(client => {
          if (this.stopController.signal.aborted) return client.close?.();
          this.ui.set(name, client);
          console.error('Green RoomZ: /hermes ready');
          if (this.listening) console.error('Green RoomZ: available=' + uiNames.filter(n => this.ui.has(n)).join(','));
        }).catch(error => console.warn('Green RoomZ: /hermes unavailable: ' + error.message));
        continue;
      }
      try {
        this.ui.set(name, await loadUI(name, this.options, false));
      } catch (error) {
        if (name === rootUI) throw new Error('root_ui=' + name + ' unavailable: ' + error.message);
        console.warn('Green RoomZ: /' + name + ' unavailable: ' + error.message);
      }
    }
    const server = this.server = await this.listen(host, port);
    this.listening = true;
    server.on('upgrade', (req, socket, head) => {
      const hermes = this.ui.get('hermes');
      const path = req.url.split('?')[0];
      if (!hermes || forbiddenOrigin(req) || browserRoute(path, rootUI) !== 'hermes') return socket.destroy();
      Promise.resolve().then(() => hermes.upgrade(req, socket, head)).catch(() => socket.destroy());
    });
    console.error('Green RoomZ: listening on ' + host + ':' + port + ' root_ui=' + rootUI +
                  ' available=' + [...this.ui.keys()].join(','));
  }

  async stop() {
    this.stopController.abort();
    this.server?.close();
    this.server?.closeAllConnections();
    await Promise.allSettled([...this.ui.values()].map(ui => ui.close?.()));
  }

  async handle(req, res) {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'no-referrer');
    res.setHeader('Cache-Control', 'no-store');
    const path = req.url.split('?')[0];
    const read = req.method === 'GET' || req.method === 'HEAD';
    if (read && (Number(req.headers['content-length']) || req.headers['transfer-encoding'])) {
      return text(res, 400, 'GET and HEAD requests cannot include a body.');
    }
    if (forbiddenOrigin(req)) return text(res, 403, 'Cross-origin requests are disabled.');
    if (path === '/hermes' && read) {
      res.writeHead(308, { Location: '/hermes/' + (req.url.includes('?') ? req.url.slice(req.url.indexOf('?')) : '') });
      return res.end();
    }
    // Llama Chat API calls made relative to <base href="/llama-ui/"> (or by
    // clients that do not run the injected fetch shim) arrive under the mount.
    // Serve them as the matching graph API route instead of as static assets.
    const llamaApi = llamaUIApiPath(path);
    if (llamaApi) {
      if (!this.authorized(req)) {
        res.setHeader('WWW-Authenticate', 'Bearer');
        return jsonResponse(res, 401, { error: { message: 'Unauthorized', type: 'auth_error' } });
      }
      if (llamaApi === '/slots') {
        // The graph has no single llama-server slot list. An empty list means
        // "all slots idle" to Llama Chat, which is all it uses this call for.
        return jsonResponse(res, 200, []);
      }
      const apiPath = llamaApi === '/props' ? '/v1/engines/llama/props' : llamaApi;
      req.url = apiPath + req.url.slice(path.length);
      return this.handleApi(req, res, apiPath);
    }
    if (path === '/props' && read) {
      req.url = '/v1/engines/llama/props' + req.url.slice(path.length);
      return this.handleApi(req, res, '/v1/engines/llama/props');
    }
    const ui = browserRoute(path, this.options.rootUI);
    if (ui) {
      if (!read && (path === '/' || ui !== 'hermes')) {
        res.setHeader('Allow', 'GET, HEAD');
        return text(res, 405, 'Use GET or HEAD.');
      }
      if (path === '/' && !acceptsHTML(req.headers.accept)) {
        return text(res, 406, 'This is the browser UI. Use /v1/ for the API.');
      }
      const client = this.ui.get(ui);
      if (!client) return text(res, 503, ui + ' is unavailable on this gateway.');
      if (ui === 'unicorn') {
        return this.serveHtml(res, { 'content-security-policy': client.csp }, req.method, client.html);
      }
      if (ui === 'llama-ui') {
        res.setHeader('Set-Cookie', `familia_ui=${this.uiToken}; Path=/; HttpOnly; SameSite=Strict`);
      }
      return client.handle(req, res);
    }

    return this.handleApi(req, res, path);
  }

  async handleApi(req, res, path) {
    const read = req.method === 'GET' || req.method === 'HEAD';
    const health = path === '/health' || path === '/v1/health';
    const catalog = path === '/v1/models' || /^\/v1\/models\/[A-Za-z0-9._-]+$/.test(path);
    const infer = path === '/v1/chat/completions' || path === '/v1/embeddings';
    const native = path.startsWith('/v1/engines/llama/');
    if (!health && !catalog && !infer && !native) return text(res, 404, 'Not found.');
    if (!health && !this.authorized(req)) {
      res.setHeader('WWW-Authenticate', 'Bearer');
      return jsonResponse(res, 401, { error: { message: 'Unauthorized', type: 'auth_error' } });
    }
    if (native) {
      const llama = this.ui.get('llama-ui');
      if (!llama) return text(res, 503, 'Llama Chat unavailable.');
      return llama.handle(req, res);
    }
    if (infer ? req.method !== 'POST' : !read) {
      res.setHeader('Allow', infer ? 'POST' : 'GET, HEAD');
      return text(res, 405, 'Method not allowed.');
    }

    const headers = { authorization: 'Bearer ' + this.adapter.key };
    let body;
    if (infer) {
      const length = Number(req.headers['content-length']);
      if (!Number.isSafeInteger(length) || length < 0) return text(res, 400, 'Content-Length required.');
      if (length > this.bodyLimit) return text(res, 413, 'Request exceeds the gateway limit.');
      const chunks = [];
      req.setTimeout(30000, () => req.destroy());
      for await (const chunk of req) chunks.push(chunk);
      req.setTimeout(0);
      body = Buffer.concat(chunks);
      headers['content-type'] = 'application/json';
      headers['content-length'] = body.length;
      if (path === '/v1/chat/completions') {
        const identity = 'authenticated';
        const session = this.sessions.get(req.headers['x-session-id'], identity);
        const id = session?.id ?? this.sessions.create({ identity });
        res.setHeader('X-Green-Roomz-Session', id);
      }
    }
    // A fresh, fixed-destination request never carries browser cookies, caller
    // credentials or a user-supplied URL to the adapter. Stream with backpressure.
    const upstream = request({
      host: '127.0.0.1', port: this.adapter.port, path, method: infer ? 'POST' : 'GET',
      headers, agent: false,
    });
    res.once('close', () => upstream.destroy());
    upstream.on('error', () => {
      if (!res.headersSent && !res.destroyed) {
        jsonResponse(res, 503, { error: { message: 'Private graph adapter unavailable' } });
      } else if (!res.writableEnded) res.destroy();
    });
    upstream.on('response', response => {
      const headers = {};
      for (const [k, v] of Object.entries(response.headers)) {
        if (k === 'content-type' || k === 'content-length' || k.startsWith('x-familia-')) headers[k] = v;
      }
      res.writeHead(response.statusCode, headers);
      if (req.method === 'HEAD') {
        response.resume();
        return res.end();
      }
      pipeline(response, res).catch(() => res.destroy());
    });
    upstream.end(body);
  }
}

async function main() {
  if (Number(process.versions.node.split('.')[0]) < 22) throw new Error('Green RoomZ needs Node.js 22 or newer');
  if (process.argv.includes('--check')) {
    const chunks = [];
    for await (const chunk of process.stdin) chunks.push(chunk);
    const options = uiOptions(JSON.parse(Buffer.concat(chunks)));
    await loadUI(options.rootUI, options, true);
    return;
  }
  const input = createInterface({ input: process.stdin });
  const { value } = await input[Symbol.asyncIterator]().next();
  const gateway = new GraphGateway(JSON.parse(value));
  const stop = async () => {
    const deadline = setTimeout(() => process.exit(1), 5000);
    deadline.unref();
    await gateway.stop();
    process.exit(0);
  };
  input.once('close', stop);
  process.once('SIGTERM', stop);
  process.once('SIGINT', stop);
  try {
    await gateway.start();
  } catch (error) {
    await gateway.stop();
    throw error;
  }
}

main().catch(error => {
  console.error('Green RoomZ: ' + error.message);
  process.exit(1);
});
