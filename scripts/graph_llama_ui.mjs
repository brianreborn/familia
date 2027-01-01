// Llama Chat's hash-routed Svelte build, embedded by llama-server. Only its
// browser assets may be fetched anonymously. Chat always uses the graph API.
import { randomBytes } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { request } from 'node:http';
import { gunzipSync } from 'node:zlib';

const mount = '/llama-ui';
const engine = '/v1/engines/llama';
const maxAsset = 8 * 1024 * 1024;
const assetName = /^(?:_app\/immutable\/(?:[A-Za-z0-9_-]+\/)*[A-Za-z0-9_.-]+\.(?:m?js|css|woff2?|png|svg|ico)|_app\/version\.json|build\.json|manifest\.webmanifest|[A-Za-z0-9_-]+\.(?:png|ico|svg)|recommended-mcp\/[A-Za-z0-9_-]+\.(?:png|svg|ico))$/;

function localChat(node) {
  if (!node || node.remote || node.kind !== 'chat') return false;
  const url = new URL(node.url);
  return url.protocol === 'http:' && !url.username && !url.password &&
    url.pathname === '/' && !url.search && !url.hash &&
    (/^127\.\d+\.\d+\.\d+$/.test(url.hostname) || url.hostname === '[::1]');
}

export function checkLlamaUI({ config }) {
  if (!Object.values(config.nodes).some(localChat)) {
    throw new Error('Llama Chat needs a local loopback llama-server with the embedded UI enabled');
  }
}

// Never copy incoming headers, cookies, paths or redirect targets to a node.
async function fromNode(node, path, { api = false, data } = {}) {
  const headers = { 'Accept-Encoding': 'gzip' };
  if (api && node.key_file) {
    const text = await readFile(node.key_file, 'utf8');
    const key = text.split(/\r?\n/).filter(line => !line.trim().startsWith('#'))
      .flatMap(line => line.split(',')).map(k => k.trim()).find(Boolean);
    if (!key) throw new Error('Missing node credential');
    headers.Authorization = 'Bearer ' + key;
  }
  if (data) headers['Content-Type'] = 'application/json';
  const response = await new Promise((resolve, reject) => {
    const req = request(new URL(path, node.url), {
      method: data ? 'POST' : 'GET', headers, signal: AbortSignal.timeout(5000)
    }, resolve);
    req.on('error', reject);
    req.end(data);
  });
  if (response.statusCode !== 200) {
    response.destroy();
    throw new Error('Node rejected request');
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of response) {
    if ((size += chunk.length) > maxAsset) throw new Error('Response exceeds limit');
    chunks.push(chunk);
  }
  let body = Buffer.concat(chunks);
  if (response.headers['content-encoding'] === 'gzip') {
    body = gunzipSync(body, { maxOutputLength: maxAsset });
  }
  return { body, type: response.headers['content-type'] || '' };
}

// Browser assets are identical across the local llama-servers of one build, so any
// running local node can supply them. Residency swaps stop nodes, and the node that
// served the bundle at gateway startup may be down later.
async function assetFromAnyNode(nodes, path) {
  let lastError;
  for (const node of nodes) {
    try { return await fromNode(node, path); } catch (error) { lastError = error; }
  }
  throw lastError || new Error('No local llama-server is reachable');
}

// Inserted before the native bundle. Preserve Llama Chat's own login, model
// picker, streaming reader and abort signals. No server secrets or catalog
// data are embedded in the document.
function bindGraph() {
  const configNames = ['LlamaUi.config', 'LlamaCppWebui.config'];
  const { getItem, setItem } = Storage.prototype;
  function withoutKey(name, value) {
    if (!configNames.includes(name) || !value) return value;
    const config = JSON.parse(value);
    delete config.apiKey;
    return JSON.stringify(config);
  }
  Storage.prototype.setItem = function (name, value) {
    return setItem.call(this, name, withoutKey(name, value));
  };
  Storage.prototype.getItem = function (name) {
    return withoutKey(name, getItem.call(this, name));
  };

  const nativeFetch = window.fetch.bind(window);
  let gatewayKey = '';
  window.fetch = async (input, init) => {
    const req = new Request(input, init);
    const url = new URL(req.url);
    if (url.origin !== location.origin) throw new TypeError('Only graph requests are allowed');
    const path = url.pathname.replace(/^\/llama-ui\//, '/');
    const engine = '/v1/engines/llama';
    let target;
    if (path === '/props') {
      const alias = url.searchParams.get('model');
      target = alias ? engine + '/' + encodeURIComponent(alias) + '/props' : engine + '/props';
    } else if (path === '/tokenize') {
      const { model } = await req.clone().json();
      if (!model) return new Response(null, { status: 400 });
      target = engine + '/' + encodeURIComponent(model) + '/tokenize';
    } else if (path === '/v1/models' || path === '/v1/chat/completions') {
      target = path;
    } else if (path === '/models/sse') {
      // The graph catalog is fixed during this gateway's lifetime. There
      // are no llama-server download / unload events to subscribe to.
      return new Response(new ReadableStream({ start(controller) {
        req.signal.addEventListener('abort', () => controller.close(), { once: true });
      } }), { headers: { 'Content-Type': 'text/event-stream' } });
    } else if (path === '/config.json') {
      return Response.json({});
    } else if (path.startsWith('/_app/') || path === '/build.json') {
      target = '/llama-ui' + path;
    } else {
      // No direct model management, file tools, replay or arbitrary proxy.
      return new Response(null, { status: 404 });
    }
    const body = req.body ? await req.arrayBuffer() : undefined;
    const headers = new Headers(init?.headers ?? req.headers);
    if ((path === '/v1/models' || path === '/v1/chat/completions') &&
        !headers.has('authorization') && gatewayKey) {
      headers.set('Authorization', 'Bearer ' + gatewayKey);
    }
    let response = await nativeFetch(target, {
      method: req.method, signal: req.signal, headers, credentials: 'same-origin', redirect: 'error',
      body
    });
    if (response.status === 401 && !req.headers.has('authorization') &&
        (path === '/v1/models' || path === '/v1/chat/completions' || path === '/props' || path === '/tokenize')) {
      const entered = window.prompt('Gateway API key')?.trim() || '';
      if (entered) {
        gatewayKey = entered;
        headers.set('Authorization', 'Bearer ' + gatewayKey);
        response = await nativeFetch(target, {
          method: req.method, signal: req.signal, headers, credentials: 'same-origin', redirect: 'error',
          body
        });
      }
    }
    if (path !== '/v1/models' || !response.ok) return response;
    const { data } = await response.json();
    // Adapt the graph's availability to the native router picker. An alias
    // can be used for chat even if the graph must load its model on demand.
    return Response.json({ object: 'list', data: data
      .filter(m => m.familia?.kind !== 'embedding')
      .map(m => ({ ...m, status: {
        value: m.familia?.status === 'unavailable' ? 'failed' : 'loaded'
      } })) });
  };
}

async function findBundle(config) {
  const seen = new Set();
  for (const node of Object.values(config.nodes)) {
    if (!localChat(node) || seen.has(node.url)) continue;
    seen.add(node.url);
    try {
      const index = await fromNode(node, '/');
      const html = index.body.toString('utf8');
      if (!index.type.startsWith('text/html') || !html.includes('__sveltekit_') ||
          !html.includes('<head>') || !html.includes('<script>')) continue;
      const entries = [...html.matchAll(/import\("\.\/(_app\/immutable\/entry\/(?:start|app)\.[\w-]+\.js)"\)/g)];
      if (entries.length !== 2) continue;
      const scripts = await Promise.all(entries.map(match => fromNode(node, '/' + match[1])));
      if (scripts.every(s => s.body.length && /javascript/.test(s.type))) return { node, html };
    } catch {
      // An inactive or UI-less local node may share a gateway with a usable one.
    }
  }
  throw new Error('No local llama-server serves the embedded Llama Chat Svelte bundle and its entry scripts');
}

function localChatNodes(config) {
  const seen = new Set();
  const nodes = [];
  for (const node of Object.values(config.nodes)) {
    if (!localChat(node) || seen.has(node.url)) continue;
    seen.add(node.url);
    nodes.push(node);
  }
  return nodes;
}

export async function startLlamaUI({ config, rootUI }) {
  checkLlamaUI({ config });
  const { node, html } = await findBundle(config);
  // Residency can stop the node that supplied the bundle after startup. Cache
  // the executable and stylesheet assets so a later swap cannot leave a blank
  // page with an otherwise healthy gateway.
  const sources = [node, ...localChatNodes(config).filter(n => n.url !== node.url)];
  const assetCache = new Map();
  const referenced = new Set();
  for (const match of html.matchAll(/(?:src|href)="(?:\.\/)?([^"?#]+)"/g)) {
    const name = match[1].replace(/^\//, '');
    if (assetName.test(name)) referenced.add(name);
  }
  for (const name of referenced) {
    try {
      const result = await assetFromAnyNode(sources, '/' + name);
      if (!result.type.startsWith('text/html')) assetCache.set(name, result);
    } catch {
      if (/\.(?:m?js|css)$/.test(name)) throw new Error('Unable to cache Llama Chat asset ' + name);
    }
  }
  // Svelte route modules are imported after startup and are absent from the
  // document's preload list. Cache the module dependency closure while the
  // selected llama-server is still running.
  const pending = [...assetCache.entries()].filter(([name]) => name.endsWith('.js'));
  const visited = new Set();
  while (pending.length) {
    const [parent, asset] = pending.pop();
    if (visited.has(parent)) continue;
    visited.add(parent);
    const source = asset.body.toString('utf8');
    // Vite loads lazy route chunks and their dependencies through
    // __vite__mapDeps lists of quoted relative paths, and dynamic import()
    // specifiers use backticks; neither is a static import statement.
    const deps = [...source.matchAll(/(?:import\s*(?:\(|[^;]*?from\s*)|export\s+[^;]*?from\s*)["'`'](\.\.?\/[^"'`']+\.js)["'`']/g)].map(m => m[1]);
    for (const list of source.matchAll(/\bm\.f\s*\|\|\s*\(m\.f\s*=\s*\[([^\]]*)\]/g)) {
      for (const item of list[1].matchAll(/["'`](\.\.?\/[^"'`]+\.(?:m?js|css))["'`]/g)) deps.push(item[1]);
    }
    for (const dep of deps) {
      const child = new URL(dep, 'http://localhost/' + parent).pathname.slice(1);
      // Map-dep lists also name non-module files; only cache allowed asset names.
      if (!assetName.test(child)) continue;
      if (!assetCache.has(child)) {
        const fetched = await assetFromAnyNode(sources, '/' + child);
        if (!(child.endsWith('.css') ? /css/.test(fetched.type) : /javascript/.test(fetched.type))) throw new Error('Invalid Llama Chat module ' + child);
        assetCache.set(child, fetched);
      }
      if (!visited.has(child)) pending.push([child, assetCache.get(child)]);
    }
  }
  async function handle(req, res) {
    // Compare the same raw path as the gateway's auth check. In particular,
    // never resolve dot segments from the anonymous asset mount into /v1.
    const path = req.url.split('?')[0];
    const reply = (status, type, body) => {
      res.writeHead(status, {
        'Content-Type': type, 'Content-Length': Buffer.byteLength(body),
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'
      });
      res.end(req.method === 'HEAD' ? undefined : body);
    };
    const json = (status, value) => reply(status, 'application/json', JSON.stringify(value));
    const error = (status, message) => json(status, { error: { message } });
    const read = req.method === 'GET' || req.method === 'HEAD';
    if (path.startsWith(engine + '/')) {
      // Green RoomZ authenticates the caller before dispatching /v1 here.
      if (path === engine + '/props' && read) return json(200, { role: 'router' });
      const match = /^\/v1\/engines\/llama\/([\w.-]+)\/(props|tokenize)$/.exec(path);
      if (!match) return error(404, 'Unknown operation');
      const [, alias, op] = match;
      if (!Object.hasOwn(config.routes, alias)) {
        if (alias !== 'auto' || !config.auto_route) return error(404, 'Unknown graph alias');
        if (op === 'props' && read) return json(200, { role: 'router', model_alias: alias });
        return error(409, 'Automatic routes have no single tokenizer');
      }
      const route = config.routes[alias];
      const backend = typeof route === 'string' && config.nodes[route];
      if (!localChat(backend)) return error(409, 'No single local llama.cpp engine for this alias');
      if (op === 'props' ? !read : req.method !== 'POST') return error(405, 'Method not allowed');
      let data;
      if (op === 'tokenize') {
        const chunks = [];
        let size = 0;
        for await (const chunk of req) {
          if ((size += chunk.length) > 1024 * 1024) return error(413, 'Input too large');
          chunks.push(chunk);
        }
        try {
          const { content, model } = JSON.parse(Buffer.concat(chunks));
          if (typeof content !== 'string' || (model && model !== alias)) throw new Error();
          data = JSON.stringify({ content });
        } catch { return error(400, 'Expected text content for this alias'); }
      }
      try {
        const result = await fromNode(backend, '/' + op, { api: true, data });
        const props = JSON.parse(result.body);
        if (op === 'tokenize') return json(200, { tokens: props.tokens });
        // Do not return model paths, startup settings, node names or credentials.
        const { modalities, chat_template, chat_template_caps, default_generation_settings } = props;
        return json(200, { role: 'model', model_alias: alias, modalities,
          chat_template, chat_template_caps, default_generation_settings });
      } catch {
        if (op === 'props') {
          return json(200, {
            role: 'model',
            model_alias: alias,
            modalities: {
              vision: /vision|vl|omni/i.test(alias),
              audio: /omni|audio/i.test(alias),
            },
            default_generation_settings: {
              n_ctx: backend.context_tokens || 32768,
            },
          });
        }
        return error(503, 'The model engine is unavailable');
      }
    }
    if (!read) return error(405, 'Method not allowed');
    if ((rootUI === 'llama-ui' && path === '/') || path === mount || path === mount + '/') {
      const nonce = randomBytes(18).toString('base64');
      res.setHeader('Content-Security-Policy', [
        "default-src 'none'", "base-uri 'self'", "frame-ancestors 'none'", "form-action 'none'",
        "script-src 'self' 'nonce-" + nonce + "'", "style-src 'self' 'unsafe-inline'",
        "connect-src 'self'", "img-src 'self' data: blob:", "font-src 'self' data:",
        "media-src blob:", "worker-src blob:", "manifest-src 'self'"
      ].join('; '));
      const page = html.replace('<head>', () =>
        '<head><base href="/llama-ui/"><script>(' + bindGraph.toString() + ')()</script>')
        .replaceAll('<script>', '<script nonce="' + nonce + '">');
      return reply(200, 'text/html; charset=utf-8', page);
    }
    const name = path.slice(mount.length + 1);
    if (!path.startsWith(mount + '/') || !assetName.test(name)) return error(404, 'Unknown UI asset');
    if (assetCache.has(name)) {
      const cached = assetCache.get(name);
      return reply(200, cached.type, cached.body);
    }
    try {
      const { body, type } = await assetFromAnyNode(sources, '/' + name);
      if (type.startsWith('text/html')) return error(404, 'Unknown UI asset');
      return reply(200, type, body);
    } catch { return error(404, 'UI asset unavailable'); }
  }
  return { handle };
}
