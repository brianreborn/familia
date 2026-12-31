// Adapt the pinned, standalone Green RoomZ Unicorn page to the graph catalog.
// Fail at startup if its integration points change. Never serve an unadapted,
// unauthenticated fallback, or inject secrets into HTML.
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';

export function unicornPage() {
  let html = readFileSync(new URL('../green-roomz/web/unicorn.html', import.meta.url), 'utf8')
    .replaceAll('\r\n', '\n');
  function edit(from, to) {
    const updated = html.replace(from, () => to);
    if (updated === html) throw new Error('Unsupported Green RoomZ Unicorn page. Synchronize pins.');
    html = updated;
  }
  edit(/  <span class="hint">.*?<\/span>/, `  <nav class="row" aria-label="Browser clients">
    <a href="/unicorn">Unicorn</a><a href="/llama-ui">Llama Chat</a><a href="/hermes">Hermes Webapp</a>
  </nav>
  <div class="row">
    <label>Gateway key <input id="caller-key" type="password" autocomplete="off" spellcheck="false"></label>
    <button id="connect" type="button">Connect</button>
    <button id="disconnect" type="button">Disconnect</button>
  </div>`);
  edit('select, button { background:', 'select, button, input[type=password] { background:');
  edit(/    <a href="\/">operator<\/a>[\s\S]*?<a href="\/v1\/models">models<\/a>/, '');
  edit('id="health">checking…', 'id="health" role="status">Enter a gateway key');
  edit('id="send">Send', 'id="send" disabled>Send');
  edit('Type a message. Slash commands work: /text /code /auto /vision …', 'Message the selected model');
  edit(/  async function refreshHealth\(\) \{[\s\S]*?\n  \}\n/, `
  const keyEl = document.getElementById('caller-key');
  let key = '';
  let connecting = null;

  function disconnect() {
    connecting?.abort();
    abort?.abort();
    key = keyEl.value = '';
    messages.length = pending.length = 0;
    sessionId = null;
    logEl.replaceChildren();
    modelEl.replaceChildren();
    promptEl.value = '';
    sendEl.disabled = true;
    healthEl.textContent = 'Enter a gateway key';
    renderChips();
  }

  async function connect() {
    const input = keyEl.value.trim();
    if (!input || abort) return;
    disconnect();
    const controller = connecting = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    healthEl.textContent = 'Connecting…';
    try {
      const r = await fetch('/v1/models', {
        signal: controller.signal, headers: { Authorization: 'Bearer ' + input }
      });
      if (!r.ok) throw new Error(r.status === 401 ? 'Key rejected' : 'Catalog HTTP ' + r.status);
      const { data } = await r.json();
      if (controller.signal.aborted) return;
      for (const m of data) {
        if (m.familia?.kind !== 'chat' || m.familia.status !== 'ready') continue;
        modelEl.add(new Option(m.id, m.id));
      }
      if (!modelEl.value) throw new Error('No chat routes available');
      key = input;
      healthEl.textContent = 'Connected';
      sendEl.disabled = false;
      promptEl.focus();
    } catch (e) {
      if (connecting === controller) healthEl.textContent = e.message;
    } finally {
      clearTimeout(timeout);
    }
  }
  keyEl.onkeydown = e => { if (e.key === 'Enter') connect(); };
  document.getElementById('connect').onclick = connect;
  document.getElementById('disconnect').onclick = disconnect;
  window.addEventListener('pagehide', disconnect);
`);
  edit('    if (abort) return;', '    if (abort || !key || !modelEl.value) return;');
  edit("    const headers = { 'content-type': 'application/json' };",
       "    const headers = { 'content-type': 'application/json', Authorization: 'Bearer ' + key };");
  edit("model: modelEl.value || 'general-text-speculator'", 'model: modelEl.value');
  edit('      sendEl.disabled = false;\n      stopEl.disabled', '      sendEl.disabled = !key;\n      stopEl.disabled');
  edit(/  addLog\('sys', 'Unicorn and chat-mvp[\s\S]*?setInterval\(refreshHealth, 15000\);/,
       "  keyEl.focus();");
  function hash(tag) {
    const source = html.split('<' + tag + '>')[1]?.split('</' + tag + '>')[0];
    if (!source) throw new Error('Missing Unicorn ' + tag);
    return "'sha256-" + createHash('sha256').update(source).digest('base64') + "'";
  }
  const csp = ["default-src 'none'", "connect-src 'self'", "img-src 'self' data: blob:",
    "media-src blob: data:", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'",
    'script-src ' + hash('script'), 'style-src ' + hash('style')].join('; ');
  return { html, csp };
}
