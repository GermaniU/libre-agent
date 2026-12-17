/* LocalAgent SPA — vanilla frontend that replicates design/redesign.dc.html and consumes /api/. */

// ----------------------------------------------------------------- state
const PROFILE_NAME_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;

function mcpStorageKey(profile = state?.profile) {
  return profile ? `la-mcps2:${profile}` : 'la-mcps2';
}

function emptyMemFileState(defaultLimit) {
  return {
    entries: [],
    draftEntries: [],
    newEntry: '',
    chars: 0,
    limit: defaultLimit,
    saving: false,
    error: null,
    saved: false,
    dirty: false,
  };
}

// ¿El usuario ya eligió capacidades del compositor? Flag explícito, o (instalaciones previas
// al flag) algún valor guardado distinto de los defaults viejos: eso solo pudo venir de él.
const OLD_CAP_DEFAULTS = { web: true, vault: true, html: false, workspace: true, thinking: false, memoria: true };
function capsTouchedInitial() {
  if (localStorage.getItem('la-caps-touched') === 'true') return true;
  return Object.entries(OLD_CAP_DEFAULTS).some(([k, def]) => {
    const v = localStorage.getItem(`la-cap-${k}`);
    return v !== null && v !== String(def);
  });
}

const state = {
  theme: localStorage.getItem('la-theme') || 'dark',
  collapsedSb: localStorage.getItem('la-collapsed') !== null
    ? localStorage.getItem('la-collapsed') === 'true'
    : (typeof window !== 'undefined' && window.innerWidth <= 640),
  profile: localStorage.getItem('la-profile') || '',
  profiles: [],
  defaultProfile: null,
  profilesLoading: false,
  profilesError: null,
  profileMenu: false,
  sessions: {},
  activeId: null,
  models: [],
  modelId: localStorage.getItem('la-model') || null,
  modelMenu: false,
  modelMenuAt: 'header', // 'header' | 'composer': dónde se abrió el selector de modelo
  plusMenu: false,       // menú + del compositor
  plusSub: false,        // submenú Herramientas
  attachments: [],       // adjuntos pendientes: {localId, id, name, kind, size, status, preview, ...}
  recState: 'idle',      // micrófono: idle | recording | transcribing
  sttDisabled: '',       // motivo si el STT falló (deshabilita 🎙 con tooltip)
  capAllowed: null,      // {web, vault, workspace, html}: false = desactivado por tools_allowed
  moreMenu: false,
  menuId: null,
  renamingId: null,
  renameVal: '',
  draft: '',
  sending: false,
  abortCtrl: null,
  advOpen: false,
  cfgOpen: false,
  cfgTab: 'general', // general | alma | memoria | tools | mcp | tg (ver CFG_TABS)
  // Sin preferencia del usuario: solo Memoria (Web se decide al cargar el perfil, ver
  // applyDefaultCaps). Con preferencia (capsTouched): se respeta lo guardado.
  caps: {
    web: JSON.parse(localStorage.getItem('la-cap-web') ?? 'false'),
    vault: JSON.parse(localStorage.getItem('la-cap-vault') ?? 'false'),
    html: JSON.parse(localStorage.getItem('la-cap-html') ?? 'false'),
    workspace: JSON.parse(localStorage.getItem('la-cap-workspace') ?? 'false'),
    thinking: JSON.parse(localStorage.getItem('la-cap-thinking') ?? 'false'),
    memoria: JSON.parse(localStorage.getItem('la-cap-memoria') ?? 'true'),
  },
  capsTouched: capsTouchedInitial(),
  temp: parseFloat(localStorage.getItem('la-temp') ?? '0.4'),
  topP: parseFloat(localStorage.getItem('la-topp') ?? '0.9'),
  maxTok: parseInt(localStorage.getItem('la-maxtok') ?? '8192', 10),
  ctx: localStorage.getItem('la-ctx') ?? 'auto',
  modelCtxLimit: null,
  searchQuery: '',
  modal: null,
  toast: null,
  traces: null,
  tracesOpen: false,
  sysPrompt: '',
  cfg: { ollamaUrl: '', vaultDir: '', workspaceDir: '', tgToken: '', tgChats: '' },
  mcpServers: [],
  selectedMcps: JSON.parse(localStorage.getItem(mcpStorageKey(localStorage.getItem('la-profile') || '')) ?? localStorage.getItem('la-mcps2') ?? '[]'),
  metaShow: JSON.parse(localStorage.getItem('la-meta') ?? 'true'),
  enterSends: JSON.parse(localStorage.getItem('la-enter') ?? 'true'),
  autoCompact: JSON.parse(localStorage.getItem('la-autocompact') ?? 'false'),
  compacting: false,
  compactNotice: null,
  copiedId: null,
  thinkOpen: {}, // msgIndex -> bool
  callsOpen: null,
  soulDraft: '',
  soulState: { loading: false, saving: false, error: null, saved: false, dirty: false, loaded: false },
  memFiles: {
    loading: false,
    loaded: false,
    error: null,
    user: emptyMemFileState(1375),
    memory: emptyMemFileState(2200),
  },
  agentsMd: {
    loading: false,
    loaded: false,
    saving: false,
    error: null,
    saved: false,
    content: '',
    draft: '',
    chars: 0,
    limit: 8000,
    overLimit: false,
    dirty: false,
  },
  profileConfig: {
    loading: false,
    loaded: false,
    saving: false,
    error: null,
    saved: false,
    data: { memory_backend: 'file', memory_auto_extract: false },
  },
  memStore: {
    loading: false,
    loaded: false,
    error: null,
    notConfigured: false,
    query: '',
    limit: 50,
    entries: [],
    exporting: false,
  },
  toolsState: {
    loading: false,
    loaded: false,
    saving: false,
    error: null,
    saved: false,
    tools: [],
  },
  mcpTest: {}, // serverName -> { loading, ok, tools, error }
  mcpError: null,
  mcpConfigs: [],      // [{name, type, target, env_keys, raw}]
  mcpEditing: null,    // name of the server being edited (null = none)
  mcpAdding: false,    // showing the "new server" form
  // structured MCP form (shared by add + edit)
  mcpForm: { type: 'stdio', name: '', command: '', args: '', url: '', env: [], showJson: false, jsonText: '' },
  mcpImportText: '',
};

// Defaults de un chat nuevo sin preferencia guardada: solo Memoria; Web únicamente si el perfil
// la permite y no tiene Vault (con vault, el agente debería buscar primero en tus notas).
// Vault y Archivos nunca se encienden solos: el usuario los activa desde el menú +.
function applyDefaultCaps() {
  if (state.capsTouched) return;
  const allowed = state.capAllowed || {};
  Object.assign(state.caps, {
    web: allowed.web !== false && allowed.vault === false,
    vault: false, workspace: false, html: false, thinking: false, memoria: true,
  });
}
applyDefaultCaps();

// ----------------------------------------------------------------- utilities
const $ = (sel, ctx = document) => ctx.querySelector(sel);
const $$ = (sel, ctx = document) => Array.from(ctx.querySelectorAll(sel));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const clamp = (v, min, max) => Math.max(min, Math.min(max, v));

function savePrefs() {
  localStorage.setItem('la-theme', state.theme);
  localStorage.setItem('la-collapsed', state.collapsedSb);
  localStorage.setItem('la-profile', state.profile || '');
  localStorage.setItem('la-model', state.modelId || '');
  localStorage.setItem('la-cap-web', state.caps.web);
  localStorage.setItem('la-cap-vault', state.caps.vault);
  localStorage.setItem('la-cap-html', state.caps.html);
  localStorage.setItem('la-cap-workspace', state.caps.workspace);
  localStorage.setItem('la-cap-thinking', state.caps.thinking);
  localStorage.setItem('la-cap-memoria', state.caps.memoria);
  if (state.capsTouched) localStorage.setItem('la-caps-touched', 'true');
  localStorage.setItem('la-temp', state.temp);
  localStorage.setItem('la-topp', state.topP);
  localStorage.setItem('la-maxtok', state.maxTok);
  localStorage.setItem('la-ctx', state.ctx);
  localStorage.setItem(mcpStorageKey(), JSON.stringify(state.selectedMcps));
  localStorage.setItem('la-meta', state.metaShow);
  localStorage.setItem('la-enter', state.enterSends);
  localStorage.setItem('la-autocompact', state.autoCompact);
}

function shortArgs(args) {
  if (!args || !Object.keys(args).length) return 'sin argumentos';
  return Object.entries(args)
    .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
    .join(' · ')
    .slice(0, 110);
}

function formatTime(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  if (sameDay) return d.toLocaleTimeString('es-AR', { hour: '2-digit', minute: '2-digit' });
  return d.toLocaleDateString('es-AR', { day: 'numeric', month: 'short' });
}

// ----------------------------------------------------------------- API (centralizado con X-LocalAgent-Profile)
function buildApiHeaders(extra = {}) {
  const headers = { ...extra };
  if (state.profile) {
    headers['X-LocalAgent-Profile'] = state.profile;
  }
  return headers;
}

async function apiFetch(path, options = {}) {
  const { headers, ...rest } = options;
  return fetch(path, {
    ...rest,
    headers: buildApiHeaders(headers),
  });
}

async function parseApiError(res) {
  let detail = '';
  try {
    const text = await res.text();
    try {
      const json = JSON.parse(text);
      if (json && typeof json.detail === 'string') detail = json.detail;
      else if (json && json.detail) detail = JSON.stringify(json.detail);
      else detail = text;
    } catch {
      detail = text;
    }
  } catch {
    detail = res.statusText || 'Error de red';
  }
  const err = new Error(detail ? `${res.status}: ${detail}` : `HTTP ${res.status}`);
  err.status = res.status;
  err.detail = detail || `HTTP ${res.status}`;
  return err;
}

async function apiRequest(path, { method = 'GET', json, headers, signal } = {}) {
  const reqHeaders = { ...headers };
  let body;
  if (json !== undefined) {
    reqHeaders['Content-Type'] = 'application/json';
    body = JSON.stringify(json);
  }
  const r = await apiFetch(path, { method, headers: reqHeaders, body, signal });
  if (!r.ok) throw await parseApiError(r);
  return r.json();
}

function apiGet(path) { return apiRequest(path); }
function apiPost(path, body) { return apiRequest(path, { method: 'POST', json: body }); }
function apiPut(path, body) { return apiRequest(path, { method: 'PUT', json: body }); }
function apiDelete(path) { return apiRequest(path, { method: 'DELETE' }); }

// ----------------------------------------------------------------- SOUL override por chat
// Por defecto la web NO manda `system`: el backend lee SOUL.md fresco en cada turno, así que
// editarlo fuera de la UI aplica al siguiente mensaje. Solo si el usuario edita el SOUL en el
// panel Avanzado se guarda un override para ESE chat (en memoria, clave perfil+sesión).
const soulOverrides = new Map();
const soulKey = (name) => `${state.profile || ''}\u0000${name || ''}`;
function getSoulOverride(name = state.activeId) { return soulOverrides.get(soulKey(name)) ?? null; }
function setSoulOverride(name, text) {
  if (text == null || !text.trim() || text === state.sysPrompt) soulOverrides.delete(soulKey(name));
  else soulOverrides.set(soulKey(name), text);
}
function moveSoulOverride(from, to) {
  const v = soulOverrides.get(soulKey(from));
  soulOverrides.delete(soulKey(from));
  if (v != null) soulOverrides.set(soulKey(to), v);
}
function updateSoulOverrideDom() {
  const on = getSoulOverride() != null;
  const el = $('#soul-override-note');
  if (el) el.style.display = on ? 'flex' : 'none';
  const pill = $('#soul-override-pill');
  if (pill) pill.style.display = on ? 'inline-flex' : 'none';
}

async function saveSession(name, sess) {
  await apiPost(`/api/sessions/${encodeURIComponent(name)}`, { data: sess });
}

async function deleteSession(name) {
  await apiDelete(`/api/sessions/${encodeURIComponent(name)}`);
}

async function deleteAllSessionsApi(channel) {
  const qs = channel ? `?channel=${encodeURIComponent(channel)}` : '';
  return apiDelete(`/api/sessions${qs}`);
}

async function renameSession(oldName, newName) {
  await apiPost(`/api/sessions/${encodeURIComponent(oldName)}/rename`, { new: newName });
}

// ----------------------------------------------------------------- lightweight markdown
function inlineMd(s) {
  return s
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\*([^*]+)\*/g, '<em>$1</em>')
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) =>
      /^(https?:|mailto:|\/|#)/i.test(url.trim())
        ? `<a href="${url}" target="_blank" rel="noopener">${label}</a>`
        : `${label} (${url})`); // schemes like javascript: are not turned into a link
}

function mdToHtml(src) {
  const rawLines = String(src ?? '').split('\n'); // esc() does not alter line breaks: indices stay aligned
  let text = esc(src);
  const lines = text.split('\n');
  const out = [];
  let i = 0;
  function flushPara(buf) {
    if (!buf.length) return;
    out.push(`<p>${inlineMd(buf.join(' '))}</p>`);
  }
  while (i < lines.length) {
    const line = lines[i];
    // code block
    if (line.startsWith('```')) {
      flushPara([]);
      const lang = line.slice(3).trim();
      const code = [];
      i++;
      while (i < lines.length && !lines[i].startsWith('```')) code.push(rawLines[i++]);
      i++;
      const codeText = code.join('\n');
      const copyId = 'code-' + Math.random().toString(36).slice(2, 8);
      out.push(`<div class="code-block"><div class="code-header"><span class="code-lang">${lang || 'text'} · ${codeText.length} chars</span><button class="code-copy" data-action="copyCode" data-copy="${esc(codeText)}" id="${copyId}"><svg class="svg-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"></rect><path d="M5 15V5a2 2 0 0 1 2-2h10"></path></svg> Copiar</button></div><pre><code>${esc(codeText)}</code></pre></div>`);
      continue;
    }
    // table
    if (line.includes('|') && !/^&gt;/.test(line)) {
      flushPara([]);
      const rows = [];
      while (i < lines.length && lines[i].includes('|') && !/^&gt;/.test(lines[i])) { rows.push(lines[i]); i++; }
      out.push(renderTable(rows));
      continue;
    }
    // heading
    if (/^#{1,3} /.test(line)) {
      flushPara([]);
      const level = line.match(/^(#+)/)[1].length;
      out.push(`<h${level}>${inlineMd(line.replace(/^#{1,3} /, ''))}</h${level}>`);
      i++; continue;
    }
    // list
    if (/^[-*] /.test(line)) {
      flushPara([]);
      const items = [];
      while (i < lines.length && /^[-*] /.test(lines[i])) {
        items.push(inlineMd(lines[i].replace(/^[-*] /, '')));
        i++;
      }
      out.push(`<ul>${items.map(x => `<li>${x}</li>`).join('')}</ul>`);
      continue;
    }
    // numbered list
    if (/^\d+\. /.test(line)) {
      flushPara([]);
      const items = [];
      while (i < lines.length && /^\d+\. /.test(lines[i])) {
        items.push(inlineMd(lines[i].replace(/^\d+\. /, '')));
        i++;
      }
      out.push(`<ol>${items.map(x => `<li>${x}</li>`).join('')}</ol>`);
      continue;
    }
    // blockquote: se junta el bloque `> …` y su interior se renderiza como Markdown completo
    // (listas, negritas, código), así que las citas anidan bien
    if (/^&gt; ?/.test(line)) {
      const inner = [];
      while (i < lines.length && /^&gt; ?/.test(lines[i])) {
        inner.push(rawLines[i].replace(/^> ?/, ''));
        i++;
      }
      const innerSrc = inner.join('\n');
      if (VERIFY_MARK_RE.test(innerSrc)) {
        // verify.py siempre agrega la nota al FINAL. Respuestas guardadas antes del fix de
        // _excerpt pueden traer citas con saltos de línea que rompen el bloque `>`: la nota
        // abarca todo lo que sigue hasta el final, con o sin `>`.
        const tail = rawLines.slice(i).map(l => l.replace(/^> ?/, ''));
        while (tail.length && !tail[tail.length - 1].trim()) tail.pop();
        out.push(renderVerifyNote([innerSrc, ...tail].join('\n')));
        i = lines.length;
        continue;
      }
      out.push(`<blockquote>${mdToHtml(innerSrc)}</blockquote>`);
      continue;
    }
    // hr
    if (/^---+$/.test(line)) { flushPara([]); out.push('<hr>'); i++; continue; }
    // blank
    if (!line.trim()) { flushPara([]); i++; continue; }
    // paragraph
    let para = [];
    while (i < lines.length && lines[i].trim() && !/^(```|#{1,3} |[-*] |\d+\. |---|&gt;)/.test(lines[i]) && !lines[i].includes('|')) {
      para.push(lines[i]); i++;
    }
    flushPara(para);
  }
  flushPara([]);
  return out.join('\n');
}

// Nota del verificador de fuentes (verify.py: `> ⚠️ **Verificador de fuentes:** …` al final de
// la respuesta) → callout ámbar plegable, cerrado por defecto con el resumen de observaciones.
const VERIFY_MARK_RE = /^\s*⚠️\s*\*\*Verificador de fuentes:\*\*/;
const verifyOpen = new Set(); // claves de callouts abiertos: sobreviven a los re-render

function verifyKey(src) {
  let h = 0;
  for (let k = 0; k < src.length; k++) h = (h * 31 + src.charCodeAt(k)) | 0;
  return 'v' + (h >>> 0).toString(36);
}

function renderVerifyNote(src) {
  const lines = src.split('\n');
  const first = lines[0].replace(VERIFY_MARK_RE, '').trim();
  const rest = lines.slice(1);
  const n = rest.filter(l => /^\s*[-*] /.test(l)).length;
  const key = verifyKey(src);
  const lead = first ? first.charAt(0).toUpperCase() + first.slice(1) : '';
  return `<details class="la-verify" data-vkey="${key}" ${verifyOpen.has(key) ? 'open' : ''}>
    <summary><span aria-hidden="true">⚠️</span><span>No verificado · ${n || 1} observaci${(n || 1) === 1 ? 'ón' : 'ones'}</span><span class="la-verify-chev" aria-hidden="true">${cIcon('chev', 12)}</span></summary>
    <div class="la-verify-body">
      <div class="la-verify-title">Verificador de fuentes</div>
      ${mdToHtml([lead, '', ...rest].join('\n'))}
    </div>
  </details>`;
}

function renderTable(rows) {
  const parsed = rows.map(r => r.split('|').map(c => c.trim()).filter(Boolean));
  if (parsed.length < 2) return `<p>${rows.join('<br>')}</p>`;
  const headers = parsed[0];
  const body = parsed.slice(2);
  const th = headers.map(h => `<th>${h}</th>`).join('');
  const tr = body.map(r => `<tr>${r.map(c => `<td>${inlineMd(c)}</td>`).join('')}</tr>`).join('');
  return `<div class="la-table-wrap"><table><thead><tr>${th}</tr></thead><tbody>${tr}</tbody></table></div>`;
}

// ----------------------------------------------------------------- main render
// render() reemplaza todo el DOM: guarda una "firma" del elemento enfocado para devolverle
// el foco después (navegación con teclado en switches, pestañas y menús).
const FOCUS_KEYS = ['action', 'input', 'name', 'target', 'idx', 'tab', 'source', 'val', 'id', 'k'];

function focusSignature() {
  const el = document.activeElement;
  if (!el || el === document.body || !$('#root')?.contains(el)) return null;
  const ds = el.dataset || {};
  if (!ds.action && !ds.input && !el.id) return null;
  const sig = { tag: el.tagName, id: el.id || null, data: {} };
  for (const k of FOCUS_KEYS) if (ds[k] !== undefined) sig.data[k] = ds[k];
  if (typeof el.selectionStart === 'number') { sig.selStart = el.selectionStart; sig.selEnd = el.selectionEnd; }
  return sig;
}

function restoreFocus(sig) {
  if (!sig) return;
  let el = sig.id ? document.getElementById(sig.id) : null;
  if (!el) {
    const sel = sig.tag.toLowerCase() + Object.entries(sig.data)
      .map(([k, v]) => `[data-${k.replace(/[A-Z]/g, c => '-' + c.toLowerCase())}="${CSS.escape(v)}"]`).join('');
    try { el = $(sel); } catch { el = null; }
  }
  if (!el || el.disabled) return;
  // con un modal abierto no devolvemos el foco a lo que quedó detrás
  const dialog = $('[role="dialog"][data-modal]');
  if (dialog && !dialog.contains(el)) return;
  el.focus({ preventScroll: true });
  if (sig.selStart != null && typeof el.setSelectionRange === 'function') {
    try { el.setSelectionRange(sig.selStart, sig.selEnd); } catch { /* inputs sin selección */ }
  }
}

function render() {
  const root = $('#root');
  const focusSig = focusSignature();
  const hadModal = !!$('[role="dialog"][data-modal]');
  const prevCfgScroll = $('#cfg-body')?.scrollTop || 0;
  root.className = `lc ${state.theme}`;
  // the theme also goes on <html>: body and scrollbars are outside #root
  document.documentElement.className = state.theme === 'light' ? 'light' : '';
  const act = state.sessions[state.activeId] || { messages: [], tools: {}, mem: {}, tokens: 0, ctx: 0 };
  root.innerHTML = `
    ${!state.collapsedSb ? `<div class="la-sb-backdrop" data-action="toggleCollapse" aria-hidden="true"></div>` : ''}
    ${renderSidebar()}
    <main style="flex:1;display:flex;flex-direction:column;min-width:0">
      ${renderHeader(act)}
      ${renderChat(act)}
      ${renderComposer(act)}
    </main>
    ${state.advOpen ? renderAdvanced() : ''}
    ${state.cfgOpen ? renderConfig() : ''}
    ${state.modal ? renderModal() : ''}
    ${state.toast ? `<div class="toast" role="status">${esc(state.toast)}</div>` : ''}
  `;
  const newCfgBody = $('#cfg-body');
  if (newCfgBody && prevCfgScroll) newCfgBody.scrollTop = prevCfgScroll;
  restoreFocus(focusSig);
  // modal recién abierto: el foco entra al diálogo (primer campo o botón de confirmar)
  const dialog = $('[role="dialog"][data-modal]');
  if (dialog && !hadModal && !dialog.contains(document.activeElement)) {
    (dialog.querySelector('input,select,textarea') || dialog.querySelector('[data-action="confirmModal"]'))?.focus();
  }
  focusComposer();
  scrollToBottom();
  typesetMath();
}

// Render LaTeX math ($…$, $$…$$, \(…\), \[…\]) in the chat using vendored KaTeX.
// No-op if KaTeX didn't load. Code blocks (pre/code) are ignored by default.
function typesetMath() {
  if (!window.renderMathInElement) return;
  const scope = document.getElementById('chat-scroll');
  if (!scope) return;
  try {
    window.renderMathInElement(scope, {
      delimiters: [
        { left: '$$', right: '$$', display: true },
        { left: '\\[', right: '\\]', display: true },
        { left: '\\(', right: '\\)', display: false },
        { left: '$', right: '$', display: false },
      ],
      throwOnError: false,
      ignoredClasses: ['code-block'],
    });
  } catch (e) { /* formula inválida: se deja el texto crudo */ }
}

function sessionLabel(name, sess) {
  return (sess && sess.title) ? sess.title : name;
}

function renderSidebar() {
  // most-recently-used first (like ChatGPT/Claude): new/active chats bubble to the top,
  // and the list stays stable instead of looking scrambled by number
  const q = state.searchQuery.trim().toLowerCase();
  const allSessions = Object.entries(state.sessions).sort((a, b) => (b[1].updated || 0) - (a[1].updated || 0));
  const sessions = q
    ? allSessions.filter(([name, sess]) =>
        sessionLabel(name, sess).toLowerCase().includes(q) ||
        name.toLowerCase().includes(q) || lastMsgPreview(sess).toLowerCase().includes(q))
    : allSessions;
  const activeId = state.activeId;
  const status = modelStatus();

  if (state.collapsedSb) {
    return `
    <aside data-screen-label="Sidebar colapsado" style="width:60px;min-width:60px;background:var(--bg1);border-right:1px solid var(--bd);display:flex;flex-direction:column;align-items:center;padding:14px 0 12px;gap:4px">
      <button class="icon-btn" data-action="toggleCollapse" aria-label="Expandir sidebar" title="Expandir" style="width:32px;height:32px;border-radius:9px;background:var(--ac);border:none;cursor:pointer;display:flex;align-items:center;justify-content:center;margin-bottom:6px">
        <svg class="svg-icon" width="17" height="17" viewBox="0 0 24 24" fill="#fff"><path d="M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z"></path></svg>
      </button>
      <button class="icon-btn" data-action="newChat" aria-label="Nuevo chat" title="Nuevo chat" style="width:36px;height:36px;border:1px solid var(--bd);border-radius:10px;background:transparent;color:var(--tx2);cursor:pointer;display:flex;align-items:center;justify-content:center">
        <svg class="svg-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"></path></svg>
      </button>
      <button class="icon-btn" data-action="newIncognito" aria-label="Chat incógnito" title="Nuevo chat incógnito" style="width:36px;height:36px;border:1px solid var(--bd);border-radius:10px;background:transparent;color:var(--inc);cursor:pointer;display:flex;align-items:center;justify-content:center;margin-bottom:6px">
        <svg class="svg-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19M1 1l22 22"></path></svg>
      </button>
      ${allSessions.map(([name, sess]) => {
        const active = name === activeId;
        const label = sessionLabel(name, sess);
        const borderCol = active ? (sess.incognito ? 'var(--inc)' : 'var(--ac)') : 'var(--bd)';
        return `<button data-action="selectSpace" data-id="${esc(name)}" title="${esc(label)}" aria-label="${esc(label)}" style="width:36px;height:36px;border-radius:10px;border:1px solid ${borderCol};background:${active ? 'var(--bg3)' : 'transparent'};color:${sess.incognito ? 'var(--inc)' : (active ? 'var(--tx)' : 'var(--tx2)')};font-family:inherit;font-size:13px;font-weight:600;cursor:pointer">${sess.incognito ? '🕶' : esc(label.trim().charAt(0).toUpperCase())}</button>`;
      }).join('')}
      <div style="flex:1"></div>
      <button class="icon-btn" data-action="openCfg" aria-label="Configuración" title="Configuración" style="width:32px;height:32px;border:none;background:transparent;color:var(--tx3);border-radius:8px;cursor:pointer;display:flex;align-items:center;justify-content:center;margin-bottom:4px">
        <svg class="svg-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.9 2.9l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.2a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.9-2.9l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.2a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.9-2.9l.1.1a1.7 1.7 0 0 0 1.9.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.2a1.7 1.7 0 0 0 1 1.5h.1a1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.9 2.9l-.1.1a1.7 1.7 0 0 0-.3 1.9v.1a1.7 1.7 0 0 0 1.5 1h.2a2 2 0 1 1 0 4h-.2a1.7 1.7 0 0 0-1.5 1z"></path></svg>
      </button>
      <span title="${esc(status.title)}" style="width:8px;height:8px;border-radius:50%;background:${status.dot}"></span>
    </aside>`;
  }

  return `
  <aside data-screen-label="Sidebar" style="width:264px;min-width:264px;background:var(--bg1);border-right:1px solid var(--bd);display:flex;flex-direction:column">
    <div style="display:flex;align-items:center;gap:10px;padding:14px 14px 10px">
      <div style="width:28px;height:28px;border-radius:8px;background:var(--ac);display:flex;align-items:center;justify-content:center;flex:none">
        <svg class="svg-icon" width="16" height="16" viewBox="0 0 24 24" fill="#fff"><path d="M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z"></path></svg>
      </div>
      <div style="flex:1;min-width:0">
        <div style="font-weight:600;font-size:15px;letter-spacing:-.01em">LocalAgent</div>
        <div style="font-size:11px;color:var(--tx3)">100% local · sin nube</div>
      </div>
      <button class="icon-btn" data-action="toggleCollapse" aria-label="Colapsar sidebar" title="Colapsar" style="width:28px;height:28px;border:none;background:transparent;color:var(--tx3);border-radius:7px;cursor:pointer;display:flex;align-items:center;justify-content:center">
        <svg class="svg-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 6l-6 6 6 6"></path></svg>
      </button>
    </div>
    <div style="padding:6px 12px 8px;display:flex;gap:6px">
      <button data-action="newChat" style="flex:1;display:flex;align-items:center;justify-content:center;gap:6px;height:35px;border:none;border-radius:10px;background:var(--ac);color:#fff;font-family:inherit;font-size:13px;font-weight:600;cursor:pointer">
        <svg class="svg-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"></path></svg>
        Nuevo chat
      </button>
      <button class="icon-btn" data-action="newIncognito" aria-label="Nuevo chat incógnito" title="Modo incógnito (no guarda historial, memoria ni trazas)" style="width:35px;height:35px;border:1px solid var(--bd);border-radius:10px;background:transparent;color:var(--inc);cursor:pointer;display:flex;align-items:center;justify-content:center;flex:none">
        <svg class="svg-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19M1 1l22 22"></path></svg>
      </button>
    </div>
    ${allSessions.length > 3 || state.searchQuery ? `
      <div style="padding:0 12px 8px;position:relative">
        <input id="sb-search" data-input="search" value="${esc(state.searchQuery)}" placeholder="Filtrar chats… (⌘K)" aria-label="Filtrar chats" style="width:100%;height:30px;border:1px solid var(--bd);border-radius:8px;background:var(--bg2);color:var(--tx);font-size:12px;padding:0 ${state.searchQuery ? '26px' : '10px'} 0 10px">
        ${state.searchQuery ? `<button data-action="clearSearch" aria-label="Limpiar filtro" style="position:absolute;right:16px;top:4px;width:22px;height:22px;border:none;background:transparent;color:var(--tx3);cursor:pointer;font-size:12px">✕</button>` : ''}
      </div>
    ` : ''}
    <nav aria-label="Espacios" style="flex:1;overflow-y:auto;padding:2px 0 8px;display:flex;flex-direction:column;gap:1px">
      ${sessions.length ? renderSpaceGroups(sessions, activeId) : `<div style="padding:18px 16px;font-size:12px;color:var(--tx3);text-align:center">Sin coincidencias para "${esc(state.searchQuery)}"</div>`}
    </nav>
    <div style="border-top:1px solid var(--bd);padding:10px 14px;display:flex;align-items:center;gap:8px;font-size:11.5px;color:var(--tx3)">
      <span style="width:7px;height:7px;border-radius:50%;background:${status.dot};flex:none" aria-hidden="true"></span>
      <span title="${esc(status.title)}" style="flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(status.text)}</span>
      <button class="icon-btn" data-action="openCfg" aria-label="Configuración" title="Configuración" style="width:26px;height:26px;flex:none;border:none;background:transparent;color:var(--tx3);border-radius:7px;cursor:pointer;display:flex;align-items:center;justify-content:center">
        <svg class="svg-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.9 2.9l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.2a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.9-2.9l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.2a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.9-2.9l.1.1a1.7 1.7 0 0 0 1.9.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.2a1.7 1.7 0 0 0 1 1.5h.1a1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.9 2.9l-.1.1a1.7 1.7 0 0 0-.3 1.9v.1a1.7 1.7 0 0 0 1.5 1h.2a2 2 0 1 1 0 4h-.2a1.7 1.7 0 0 0-1.5 1z"></path></svg>
      </button>
    </div>
  </aside>`;
}

// Sessions grouped by origin channel: Incognito (ephemeral), Web chats and Telegram chats.
const CHANNEL_META = {
  incognito: { label: 'Incógnito (efímero)', icon: '🕶️' },
  web: { label: 'Web', icon: '💬' },
  telegram: { label: 'Telegram', icon: '✈️' },
};
const CHANNEL_ORDER = ['incognito', 'web', 'telegram'];

function renderSpaceGroups(sessions, activeId) {
  const groups = {};
  for (const [name, sess] of sessions) {
    const ch = sess.incognito ? 'incognito' : (sess.channel === 'telegram' ? 'telegram' : 'web');
    (groups[ch] = groups[ch] || []).push([name, sess]);
  }
  const channels = CHANNEL_ORDER.filter(ch => groups[ch]?.length);
  // any unforeseen channel value still shows up, after the known ones
  for (const ch of Object.keys(groups)) if (!channels.includes(ch)) channels.push(ch);

  return channels.map(ch => {
    const meta = CHANNEL_META[ch] || { label: ch, icon: '•' };
    const rows = groups[ch].map(([name, sess]) => renderSpaceRow(name, sess, name === activeId)).join('');
    return `
      <div style="padding:10px 20px 4px;font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:${ch === 'incognito' ? 'var(--inc)' : 'var(--tx3)'};display:flex;align-items:center;gap:6px">
        <span aria-hidden="true">${meta.icon}</span><span>${esc(meta.label)}</span>
        <span style="opacity:.55;font-weight:500">${groups[ch].length}</span>
      </div>
      ${rows}`;
  }).join('');
}

function renderSpaceRow(name, sess, active) {
  const renaming = state.renamingId === name;
  const menuOpen = state.menuId === name;
  const label = sessionLabel(name, sess);
  const sub = lastMsgPreview(sess);
  return `
  <div style="position:relative;margin:0 8px">
    ${renaming ? `
      <input data-input="rename" data-id="${esc(name)}" value="${esc(state.renameVal)}" aria-label="Renombrar espacio" style="width:100%;height:38px;border:1px solid var(--ac);border-radius:10px;background:var(--bg2);color:var(--tx);font-family:inherit;font-size:13.5px;padding:0 10px">
    ` : `
      <div class="sb-row${active ? ' active' : ''}" role="button" tabindex="0" data-action="selectSpace" data-id="${esc(name)}" style="display:flex;align-items:center;gap:8px;padding:7px 8px 7px 10px;border-radius:10px;cursor:pointer;background:${active ? 'var(--bg3)' : 'transparent'};transition:background .12s">
        <div style="flex:1;min-width:0">
          <div style="font-size:13.5px;font-weight:500;color:${sess.incognito ? 'var(--inc)' : (active ? 'var(--tx)' : 'var(--tx2)')};white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(label)}">${esc(label)}</div>
          <div style="font-size:11.5px;color:var(--tx3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px">${esc(sub)}</div>
        </div>
        <span style="font-size:10.5px;color:var(--tx3);flex:none">${esc(formatTime(sess.updated))}</span>
        <button class="sb-row-menu icon-btn" data-action="openMenu" data-id="${esc(name)}" aria-label="Opciones del espacio" style="width:24px;height:24px;flex:none;border:none;background:transparent;color:var(--tx3);border-radius:6px;cursor:pointer;display:flex;align-items:center;justify-content:center">
          <svg class="svg-icon" width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="1.6"></circle><circle cx="12" cy="12" r="1.6"></circle><circle cx="19" cy="12" r="1.6"></circle></svg>
        </button>
      </div>
    `}
    ${menuOpen ? `
      <div role="menu" style="position:absolute;right:4px;top:40px;z-index:40;background:var(--bg2);border:1px solid var(--bd);border-radius:10px;box-shadow:var(--shadow);padding:4px;min-width:165px;animation:lcIn .12s ease">
        ${sess.incognito ? `
          <button class="menu-item" role="menuitem" data-action="saveIncognito" data-id="${esc(name)}" style="display:flex;align-items:center;gap:8px;width:100%;border:none;background:transparent;color:var(--tx);font-family:inherit;font-size:13px;padding:7px 10px;border-radius:7px;cursor:pointer;text-align:left">
            Guardar en historial
          </button>
        ` : `
          <button class="menu-item" role="menuitem" data-action="startRename" data-id="${esc(name)}" style="display:flex;align-items:center;gap:8px;width:100%;border:none;background:transparent;color:var(--tx);font-family:inherit;font-size:13px;padding:7px 10px;border-radius:7px;cursor:pointer;text-align:left">
            <svg class="svg-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3l4 4L8 20l-5 1 1-5zM15 5l4 4"></path></svg>
            Renombrar
          </button>
        `}
        <button class="menu-item" role="menuitem" data-action="deleteSpace" data-id="${esc(name)}" style="display:flex;align-items:center;gap:8px;width:100%;border:none;background:transparent;color:var(--err);font-family:inherit;font-size:13px;padding:7px 10px;border-radius:7px;cursor:pointer;text-align:left">
          <svg class="svg-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"></path></svg>
          Borrar
        </button>
      </div>
    ` : ''}
  </div>`;
}

function lastMsgPreview(sess) {
  const msgs = sess?.messages || [];
  if (!msgs.length) return 'Sin mensajes';
  const last = msgs[msgs.length - 1];
  if (!last.content && last.interrupted) return 'Respuesta interrumpida.';
  return (last.content || '').slice(0, 45).replace(/\n/g, ' ') + ((last.content || '').length > 45 ? '…' : '');
}

// Estado del modelo para los indicadores: nombre corto visible; ruta completa y backend solo
// en el tooltip (`title`). El modelo por defecto no listado (backend dormido) va en ámbar.
function modelStatus() {
  const model = state.models.find(m => m.name === state.modelId);
  if (!model) {
    const fallback = state.models.length ? 'Modelo no disponible' : 'Sin modelos';
    return { dot: 'var(--err)', text: fallback, title: fallback };
  }
  const dot = model.unlisted || !model.fits ? 'var(--cn)' : 'var(--ok)';
  const be = model.backend ? ` · ${model.backend}` : '';
  const note = model.unlisted ? ' · no listado (backend dormido o arrancando)' : '';
  return { dot, text: model.short || shortModelName(model.name), title: `${model.name}${be}${note}` };
}

function toolsSummary() {
  const isIncog = !!state.sessions[state.activeId]?.incognito;
  const toolsOn = ['web', 'vault', 'html', 'workspace'].filter(k => capOn(k, isIncog)).length;
  return `${toolsOn} tool${toolsOn === 1 ? '' : 's'} activa${toolsOn === 1 ? '' : 's'} · ${state.selectedMcps.length} MCP`;
}

function activeProfileInfo() {
  return state.profiles.find(p => p.name === state.profile) || null;
}

function profileDisplayLabel() {
  const info = activeProfileInfo();
  if (info) return info.display_name || info.name;
  if (state.profile) return state.profile;
  return state.profilesError ? 'Modo local' : 'Sin perfil';
}

function renderProfileMenu() {
  const err = state.profilesError;
  return `
  <div role="menu" aria-label="Selector de perfiles" class="la-dropdown">
    <div style="display:flex;align-items:center;padding:6px 8px 6px;border-bottom:1px solid var(--bd);margin-bottom:4px">
      <span style="font-size:11px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--tx3)">Perfiles</span>
      <button data-action="openCreateProfile" style="margin-left:auto;height:24px;padding:0 9px;border:none;border-radius:6px;background:var(--acbg);color:var(--ac);font-size:11.5px;font-weight:600;cursor:pointer">+ Nuevo</button>
    </div>
    ${state.profilesLoading && !state.profiles.length ? `
      <div role="status" style="padding:12px;font-size:12px;color:var(--tx3)">Cargando perfiles…</div>
    ` : err ? `
      <div style="padding:10px;font-size:12px;color:var(--err);line-height:1.45">
        ${err.status === 404 ? 'Perfiles no disponibles en el servidor (404). Usando modo local.' : esc(err.message)}
      </div>
    ` : !state.profiles.length ? `
      <div style="padding:12px;font-size:12px;color:var(--tx3)">No hay perfiles creados todavía.</div>
    ` : state.profiles.map(p => {
      const active = p.name === state.profile;
      const title = p.display_name || p.name;
      const showSlug = p.display_name && p.display_name !== p.name;
      const isDefault = p.name === state.defaultProfile;
      return `
      <div style="display:flex;align-items:center;gap:4px;padding:3px;border-radius:8px;background:${active ? 'var(--bg3)' : 'transparent'}">
        <button role="menuitemradio" aria-checked="${active}" data-action="selectProfile" data-name="${esc(p.name)}" style="flex:1;min-width:0;display:flex;align-items:center;gap:8px;border:none;background:transparent;color:var(--tx);padding:6px 7px;border-radius:6px;cursor:pointer;text-align:left">
          <span style="width:7px;height:7px;border-radius:50%;background:${active ? 'var(--ok)' : 'var(--bd2)'};flex:none"></span>
          <span style="flex:1;min-width:0">
            <span style="display:block;font-size:12.5px;font-weight:${active ? '600' : '500'};white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(title)}</span>
            <span style="display:block;font-size:10.5px;color:var(--tx3);font-family:'IBM Plex Mono',monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${showSlug ? `${esc(p.name)} · ` : ''}${p.sessions ?? 0} chats${p.has_soul ? ' · SOUL' : ''}${(p.mcps || []).length ? ` · ${p.mcps.length} MCP` : ''}${p.name === state.defaultProfile ? ' · predeterminado' : ''}</span>
          </span>
        </button>
        <button class="icon-btn" data-action="openRenameProfile" data-name="${esc(p.name)}" ${isDefault ? 'disabled' : ''} aria-label="Renombrar perfil ${esc(p.name)}" title="${isDefault ? 'Es el perfil por defecto del servidor: no se puede renombrar' : 'Renombrar'}" style="opacity:${isDefault ? '.35' : '1'};width:26px;height:26px;border:none;background:transparent;color:var(--tx3);border-radius:6px;cursor:pointer;display:flex;align-items:center;justify-content:center;flex:none">
          <svg class="svg-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3l4 4L8 20l-5 1 1-5z"></path></svg>
        </button>
        <button class="icon-btn" data-action="confirmDeleteProfile" data-name="${esc(p.name)}" ${isDefault ? 'disabled' : ''} aria-label="Mover perfil ${esc(p.name)} a la papelera" title="${isDefault ? 'Es el perfil por defecto del servidor: no se puede borrar' : 'Mover a papelera'}" style="opacity:${isDefault ? '.35' : '1'};width:26px;height:26px;border:none;background:transparent;color:var(--err);border-radius:6px;cursor:pointer;display:flex;align-items:center;justify-content:center;flex:none">
          <svg class="svg-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"></path></svg>
        </button>
      </div>`;
    }).join('')}
  </div>`;
}

// Íconos de la barra superior (mismo trazo que el compositor).
const HDR_ICON = {
  menu: 'M4 7h16M4 12h16M4 17h16',
  user: 'M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8M5 20a7 7 0 0 1 14 0',
  incog: 'M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19M1 1l22 22',
  sun: 'M12 3v2M12 19v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M3 12h2M19 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8',
  moon: 'M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8',
  agent: 'M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z',
  plug: 'M9 7V2M15 7V2M6 7h12v5a6 6 0 0 1-12 0zM12 18v4',
  sliders: 'M4 8h10M18 8h2M4 16h2M10 16h10M16 5.8a2.2 2.2 0 1 0 0 4.4 2.2 2.2 0 0 0 0-4.4M8 13.8a2.2 2.2 0 1 0 0 4.4 2.2 2.2 0 0 0 0-4.4',
  save: 'M5 3h11l3 3v15H5zM8 3v6h8V3M8 21v-7h8v7',
  trash: 'M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 10v6M14 10v6',
  chev: 'M6 9l6 6 6-6',
};
function hIcon(name, size = 15) {
  return `<svg class="svg-icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${HDR_ICON[name]}"></path></svg>`;
}

// Barra superior. Escritorio: perfil · título · contexto · (incógnito, tema: ícono + tooltip) ·
// Agente · MCP · ⋯. Móvil (≤640px): UNA fila — hamburguesa · perfil · título · ⋯; todo lo
// demás vive en el menú ⋯ con texto (ítems .la-mob-only). El modelo se elige SOLO en el
// compositor; aquí no hay selector.
function renderHeader(act) {
  const ctxMax = ctxTokens(state.ctx);
  const ctxUsed = Math.min(act.ctx || 0, ctxMax);
  const ctxRatio = ctxUsed / ctxMax;
  const ctxLabel = `${ctxUsed >= 1000 ? (ctxUsed / 1000).toFixed(1) + 'k' : ctxUsed} / ${ctxMax >= 1000 ? (ctxMax / 1000).toFixed(0) + 'k' : ctxMax} ctx`;
  const activeName = state.activeId ? sessionLabel(state.activeId, act) : 'Sin espacio';
  const ctxColor = ctxRatio > 0.85 ? 'var(--err)' : ctxRatio > 0.6 ? 'var(--cn)' : 'var(--ac)';
  const isIncog = !!act.incognito;
  const hasMsgs = (act.messages || []).length > 0;
  const themeName = state.theme === 'dark' ? 'Tema claro' : 'Tema oscuro';
  const nMcp = state.selectedMcps.length;
  const savedCount = Object.values(state.sessions).filter(s => !s.incognito).length;
  const mi = (action, icon, label, extra = '', cls = '') =>
    `<button class="menu-item la-more-item ${cls}" role="menuitem" data-action="${action}" ${extra}>${icon ? hIcon(icon, 14) : '<span style="width:14px"></span>'}<span>${label}</span></button>`;
  const compactDisabled = state.compacting || isIncog;
  return `
  <header data-screen-label="Header" class="la-header" style="border-bottom:1px solid ${isIncog ? 'var(--inc)' : 'var(--bd)'}">
    <button class="icon-btn la-hbtn la-mob-sb-btn" data-action="toggleCollapse" aria-label="Abrir lista de chats">${hIcon('menu', 18)}</button>
    <div class="la-hdr-prof-wrap">
      <button class="la-hdr-pill la-hdr-prof" data-action="toggleProfileMenu" aria-haspopup="menu" aria-expanded="${state.profileMenu}" aria-label="Perfil activo: ${esc(profileDisplayLabel())}. Cambiar o administrar perfiles" title="Perfil: ${esc(profileDisplayLabel())}">
        <span style="color:var(--ac);display:flex">${hIcon('user', 13)}</span>
        <span class="la-hdr-prof-name">${esc(profileDisplayLabel())}</span>
        <span class="la-hdr-prof-chev">${hIcon('chev', 11)}</span>
      </button>
      ${state.profileMenu ? renderProfileMenu() : ''}
    </div>
    <h1 class="la-hdr-title" title="${esc(activeName)}" style="color:${isIncog ? 'var(--inc)' : 'var(--tx)'}">${isIncog ? '🕶️ ' : ''}${esc(activeName)}</h1>
    ${isIncog ? `
      <span class="la-desk-only" title="Este chat no se guarda en la base de datos, memoria ni trazas" style="flex:none;font-size:11px;font-weight:600;padding:3px 8px;border-radius:999px;background:var(--incbg);color:var(--inc);border:1px solid var(--inc)">Incógnito</span>
      ${hasMsgs ? `<button class="la-desk-only" data-action="saveIncognito" data-id="${esc(state.activeId)}" title="Guardar esta conversación en el historial" style="flex:none;height:26px;padding:0 9px;border:1px solid var(--bd);border-radius:7px;background:transparent;color:var(--tx2);font-size:11.5px;font-weight:500;cursor:pointer">Guardar chat</button>` : ''}
    ` : ''}
    <div class="la-hdr-ctx la-desk-only" title="Contexto usado / disponible" aria-label="Contexto: ${esc(ctxLabel)}">
      <span style="width:44px;height:4px;border-radius:2px;background:var(--bg3);overflow:hidden;display:inline-block"><span style="display:block;height:100%;border-radius:2px;background:${ctxColor};width:${Math.max(3, Math.round(ctxRatio * 100))}%;transition:width .3s"></span></span>
      <span>${esc(ctxLabel)}</span>
    </div>
    <div class="la-hdr-spacer"></div>
    <button class="icon-btn la-hbtn la-tip la-desk-only" data-action="newIncognito" aria-label="Nuevo chat incógnito" data-tip="Nuevo chat incógnito" style="background:${isIncog ? 'var(--incbg)' : 'transparent'};color:${isIncog ? 'var(--inc)' : 'var(--tx3)'}">${hIcon('incog')}</button>
    <button class="icon-btn la-hbtn la-tip la-desk-only" data-action="toggleTheme" aria-label="Cambiar a ${themeName.toLowerCase()}" data-tip="${themeName}">${hIcon(state.theme === 'dark' ? 'sun' : 'moon')}</button>
    <button id="soul-override-pill" class="la-badge la-badge-warn la-desk-only" data-action="openAdv" title="Este chat usa un SOUL modificado (panel Avanzado)" style="display:${getSoulOverride() != null ? 'inline-flex' : 'none'};border:none;cursor:pointer;font-family:inherit;flex:none">SOUL modificado</button>
    <button class="la-hdr-pill la-desk-only" data-action="openCfgAgent" aria-label="Panel del agente" title="Configurar Alma, Memoria, Tools y MCP del perfil" style="color:var(--tx2);font-weight:500">${hIcon('agent', 13)}Agente</button>
    <button class="la-hdr-pill la-desk-only" data-action="openCfgMcp" aria-label="Configurar MCPs (${nMcp} activo${nMcp === 1 ? '' : 's'})" title="MCPs (${nMcp} activo${nMcp === 1 ? '' : 's'})" style="${nMcp ? 'border-color:var(--ac);background:var(--acbg);color:var(--ac);' : ''}font-weight:500">${hIcon('plug', 13)}MCP${nMcp ? ` · ${nMcp}` : ''}</button>
    <div class="la-more-wrap">
      <button class="icon-btn la-hbtn la-tip" data-action="toggleMore" aria-haspopup="menu" aria-expanded="${state.moreMenu}" aria-label="Más acciones" data-tip="Más acciones">
        <svg class="svg-icon" width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.7"></circle><circle cx="12" cy="12" r="1.7"></circle><circle cx="12" cy="19" r="1.7"></circle></svg>
      </button>
      ${state.moreMenu ? `
        <div role="menu" aria-label="Más acciones" class="la-more-menu">
          <div class="la-mob-only">
            <div class="la-more-ctx" aria-label="Contexto: ${esc(ctxLabel)}">
              <span style="flex:1;height:4px;border-radius:2px;background:var(--bg3);overflow:hidden;display:inline-block"><span style="display:block;height:100%;border-radius:2px;background:${ctxColor};width:${Math.max(3, Math.round(ctxRatio * 100))}%"></span></span>
              <span class="mono">${esc(ctxLabel)}</span>
            </div>
            ${isIncog && hasMsgs ? mi('saveIncognito', 'save', 'Guardar chat en el historial', `data-id="${esc(state.activeId)}"`) : ''}
            ${mi('newIncognito', 'incog', 'Nuevo chat incógnito')}
            ${mi('toggleTheme', state.theme === 'dark' ? 'sun' : 'moon', themeName)}
            ${mi('openAdv', 'sliders', `Parámetros avanzados${getSoulOverride() != null ? ' · SOUL modificado' : ''}`)}
            ${mi('openCfgAgent', 'agent', 'Agente (Alma, Memoria, Tools)')}
            ${mi('openCfgMcp', 'plug', `MCP${nMcp ? ` · ${nMcp} activo${nMcp === 1 ? '' : 's'}` : ''}`)}
            <div class="la-menu-sep"></div>
          </div>
          ${mi('clearChat', '', 'Vaciar mensajes')}
          ${mi('exportMd', '', 'Exportar como .md')}
          ${mi('exportHtml', '', 'Exportar como .html')}
          ${mi('copyChat', '', 'Copiar conversación')}
          <div class="la-menu-sep"></div>
          ${mi('compact', '', state.compacting ? '⤺ Compactando…' : '⤺ Compactar conversación',
            `${compactDisabled ? 'disabled' : ''} title="${isIncog ? 'No disponible en modo incógnito' : ((act.messages || []).length > 4 ? 'Resumir la conversación para liberar contexto' : 'Todavía no hay suficiente conversación para compactar')}" style="opacity:${compactDisabled || (act.messages || []).length <= 4 ? '.5' : '1'}"`)}
          <div class="la-menu-sep"></div>
          ${mi('confirmDeleteAll', 'trash', 'Borrar todos los chats de este perfil…', savedCount ? '' : 'disabled title="No hay chats guardados"', 'la-danger')}
        </div>
      ` : ''}
    </div>
  </header>`;
}

function ctxTokens(label) {
  if (label === 'auto') return state.modelCtxLimit || 32768;
  return { '4k': 4096, '8k': 8192, '16k': 16384, '32k': 32768, '64k': 65536, '128k': 131072 }[label] || 8192;
}

function renderModelMenu(curDot, at = 'header') {
  // desde el compositor el menú se abre hacia arriba y alineado a la derecha
  const pos = at === 'composer' ? 'class="la-model-menu-up" style="position:absolute;right:0;bottom:40px;' : 'style="position:absolute;left:0;top:36px;';
  return `
  <div role="listbox" aria-label="Modelo local" ${pos}z-index:50;width:300px;max-width:calc(100vw - 16px);max-height:min(64vh,460px);overflow-y:auto;background:var(--bg2);border:1px solid var(--bd);border-radius:12px;box-shadow:var(--shadow);padding:5px;animation:lcIn .12s ease">
    <div style="position:sticky;top:0;background:var(--bg2);padding:7px 10px 5px;font-size:11px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--tx3)">Modelos locales</div>
    ${state.models.map(m => {
      const selected = m.name === state.modelId;
      const dot = m.unlisted || !m.fits ? 'var(--cn)' : 'var(--ok)';
      const tag = [m.backend, m.gb ? `${m.gb} GB` : ''].filter(Boolean).join(' · ') || '—';
      const status = m.unlisted ? 'no listado (dormido)' : (m.fits ? 'disponible' : 'CPU (lento)');
      return `
      <button role="option" aria-selected="${selected}" data-action="selectModel" data-id="${esc(m.name)}" title="${esc(m.name)}" style="display:flex;align-items:center;gap:9px;width:100%;border:none;background:${selected ? 'var(--bg3)' : 'transparent'};font-family:inherit;padding:8px 10px;border-radius:8px;cursor:pointer;text-align:left">
        <span style="width:7px;height:7px;border-radius:50%;background:${dot};flex:none"></span>
        <span style="flex:1;min-width:0">
          <span style="display:block;font-size:13px;color:var(--tx);font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(m.short || shortModelName(m.name))}</span>
          <span style="display:block;font-size:11.5px;color:var(--tx3);margin-top:1px">${esc(tag)} · ${esc(status)}</span>
        </span>
      </button>`;
    }).join('')}
  </div>`;
}

function renderChat(act) {
  const msgs = act.messages || [];
  const empty = msgs.length === 0 && !state.sending;
  const isIncog = !!act.incognito;
  // Sugerencias por perfil: SOLO prompts que las tools reales del perfil cumplen.
  // estudio = vault paginado + diario MCP, sin web ni escritura. libre = web_search + write_html.
  const PROFILE_SUGGESTIONS = {
    estudio: [
      '¿En qué etapa del programa voy y qué me toca esta semana?',
      'Léeme el capítulo 2 del Enquiridión y cítalo textual',
      'Resume mi diario de estudio de esta semana',
      '¿Qué significa ser un masón según Wilmshurst?',
    ],
    libre: [
      'Genera una landing HTML para el proyecto',
      'Busca en la web novedades de Ollama',
      'Resume lo que hemos hablado esta semana',
      'Explícame los hooks de pynput con ejemplos',
    ],
  };
  const suggestions = PROFILE_SUGGESTIONS[state.profile] || PROFILE_SUGGESTIONS.libre;
  return `
  <div data-screen-label="Conversación" style="flex:1;overflow-y:auto;min-height:0" id="chat-scroll">
    <div class="la-chat-col" style="max-width:var(--cw);margin:0 auto;padding:28px 24px 12px;min-width:0;display:flex;flex-direction:column;gap:24px">
      ${empty ? `
        <div data-screen-label="Empty state" style="display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:9vh 12px 4vh;animation:lcIn .25s ease">
          <div style="width:44px;height:44px;border-radius:12px;background:${isIncog ? 'var(--incbg)' : 'var(--acbg)'};display:flex;align-items:center;justify-content:center;margin-bottom:16px">
            ${isIncog
              ? `<svg class="svg-icon" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="var(--inc)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19M1 1l22 22"></path></svg>`
              : `<svg class="svg-icon" width="22" height="22" viewBox="0 0 24 24" fill="var(--ac)"><path d="M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z"></path></svg>`}
          </div>
          <h2 style="margin:0 0 6px;font-size:22px;font-weight:600;letter-spacing:-.02em">${isIncog ? 'Modo incógnito' : '¿En qué trabajamos hoy?'}</h2>
          <p style="margin:0 0 26px;font-size:13.5px;color:var(--tx3)">${isIncog
            ? 'Este chat es efímero: no se guarda en SQLite, no lee ni escribe memoria y no genera trazas.'
            : `Todo corre local: ${esc(state.models.find(m => m.name === state.modelId)?.short || '...')}. ${state.profile === 'libre' ? 'Solo las búsquedas web que pidas salen a internet; el resto no sale de tu máquina.' : 'Nada sale de tu máquina.'}`}</p>
          <div class="la-suggest-grid" style="display:grid;grid-template-columns:1fr 1fr;gap:10px;width:100%;max-width:560px">
            ${suggestions.map(t => `
              <button class="suggest-card" data-action="suggest" data-text="${esc(t)}" style="border:1px solid var(--bd);border-radius:12px;background:var(--bg1);color:var(--tx2);font-family:inherit;font-size:13px;line-height:1.45;padding:12px 14px;text-align:left;cursor:pointer;transition:border-color .12s">${esc(t)}</button>
            `).join('')}
          </div>
        </div>
      ` : ''}
      ${msgs.map((m, idx) => renderMessage(m, idx, act)).join('')}
      ${state.sending && !hasPendingAi(msgs) ? renderTyping() : ''}
    </div>
  </div>`;
}

function hasPendingAi(msgs) {
  const last = msgs[msgs.length - 1];
  return last && last.role === 'assistant' && last.streaming;
}

function renderTyping() {
  return `
  <div style="display:flex;flex-direction:column;gap:10px">
    <div style="display:flex;align-items:center;gap:8px">
      <div style="width:22px;height:22px;border-radius:7px;background:var(--ac);display:flex;align-items:center;justify-content:center;flex:none">
        <svg class="svg-icon" width="12" height="12" viewBox="0 0 24 24" fill="#fff"><path d="M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z"></path></svg>
      </div>
      <span style="font-size:12.5px;font-weight:600;color:var(--tx2)">LocalAgent</span>
    </div>
    <div style="display:flex;align-items:center;gap:5px;padding:2px 0" aria-label="Generando respuesta">
      <span style="width:6px;height:6px;border-radius:50%;background:var(--tx3);animation:lcBlink 1.2s infinite"></span>
      <span style="width:6px;height:6px;border-radius:50%;background:var(--tx3);animation:lcBlink 1.2s infinite .2s"></span>
      <span style="width:6px;height:6px;border-radius:50%;background:var(--tx3);animation:lcBlink 1.2s infinite .4s"></span>
    </div>
  </div>`;
}

function renderMessage(m, idx, sess) {
  if (m.role === 'user') {
    const atts = Array.isArray(m.attachments) ? m.attachments : [];
    return `
    <div class="la-msg" style="display:flex;flex-direction:column;align-items:flex-end;gap:6px;min-width:0;animation:lcIn .2s ease">
      ${atts.length ? `<div class="la-msg-atts">${atts.map(a => a.kind === 'image'
        ? `<a class="la-msg-img" href="/api/upload/${encodeURIComponent(a.id)}${profileQuery()}" target="_blank" rel="noopener" title="${esc(a.name)}"><img src="/api/upload/${encodeURIComponent(a.id)}${profileQuery()}" alt="${esc(a.name)}" loading="lazy"></a>`
        : `<span class="la-att-chip" title="${esc(a.name)}"><span class="la-att-ico">${cIcon('doc', 15)}</span><span class="la-att-name">${esc(a.name)}</span></span>`).join('')}</div>` : ''}
      ${m.content ? `<div style="max-width:82%;background:var(--usr);border:1px solid var(--bd);border-radius:16px 16px 4px 16px;padding:10px 14px;font-size:14.5px;line-height:1.55;white-space:pre-wrap">${esc(m.content)}</div>` : ''}
    </div>`;
  }
  // assistant
  const modelFull = m.model || state.modelId || '';
  const modelName = shortModelName(modelFull);
  const calls = (sess.tools || {})[String(idx)] || [];
  const mems = (sess.mem || {})[String(idx)] || [];
  const meta = m.meta;
  const showThink = m.think && (m.thinkOpen || state.thinkOpen[idx] || (m.streaming && m.phase === 'think'));
  const body = mdToHtml(m.content);
  const copyId = 'copy-' + idx;
  const isCopied = state.copiedId === idx;
  const isLast = idx === (sess.messages || []).length - 1;
  return `
  <div class="la-msg" style="display:flex;flex-direction:column;gap:10px;min-width:0;animation:lcIn .2s ease">
    <div style="display:flex;align-items:center;gap:8px">
      <div style="width:22px;height:22px;border-radius:7px;background:var(--ac);display:flex;align-items:center;justify-content:center;flex:none">
        <svg class="svg-icon" width="12" height="12" viewBox="0 0 24 24" fill="#fff"><path d="M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4z"></path></svg>
      </div>
      <span style="font-size:12.5px;font-weight:600;color:var(--tx2);min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${esc(modelFull)}">LocalAgent <span style="font-weight:500;color:var(--tx3)">· ${esc(modelName)}</span></span>
    </div>
    ${m.error ? `
      <div style="border:1px solid var(--err);background:var(--errbg);border-radius:12px;padding:14px 16px;display:flex;gap:12px;align-items:flex-start">
        <svg class="svg-icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--err)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" style="flex:none;margin-top:1px"><path d="M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"></path></svg>
        <div style="flex:1">
          <div style="font-size:14px;font-weight:600;color:var(--err);margin-bottom:3px">Modelo no disponible</div>
          <div style="font-size:13.5px;line-height:1.55;color:var(--tx2)">${esc(m.content)}</div>
          <button class="la-btn" data-action="retryMsg" data-idx="${idx}" ${state.sending ? 'disabled' : ''} style="margin-top:10px;height:26px;padding:0 10px;border-color:var(--err);color:var(--err)">Reintentar</button>
        </div>
      </div>
    ` : ''}
    ${m.interrupted ? `
      <div role="status" style="border:1px solid var(--cn);background:rgba(232,179,104,.07);color:var(--tx2);border-radius:10px;padding:9px 12px;font-size:12.5px;display:flex;align-items:center;gap:8px">
        <span aria-hidden="true">⚠️</span><span>Respuesta interrumpida.</span>
      </div>
    ` : ''}
    ${m.think ? `
      <div style="border:1px solid var(--bd);border-radius:10px;background:var(--bg1);padding:9px 12px">
        <button data-action="toggleThink" data-idx="${idx}" style="display:flex;align-items:center;gap:8px;width:100%;border:none;background:transparent;color:var(--tx3);font-family:inherit;font-size:12.5px;font-weight:500;padding:0;cursor:pointer;text-align:left">
          <svg class="svg-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4l1.7 4.3L18 10l-4.3 1.7L12 16l-1.7-4.3L6 10l4.3-1.7zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z"></path></svg>
          ${m.streaming && m.phase === 'think' ? 'Razonando…' : 'Razonamiento'}
          <svg class="svg-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="margin-left:auto;transition:transform .15s;transform:${showThink ? 'rotate(180deg)' : 'none'}"><path d="M6 9l6 6 6-6"></path></svg>
        </button>
        ${showThink ? `<div ${m.streaming ? 'id="stream-think"' : ''} style="margin-top:7px;padding-top:8px;border-top:1px dashed var(--bd);font-size:13px;line-height:1.6;color:var(--tx3);white-space:pre-wrap">${esc(m.think)}</div>` : ''}
      </div>
    ` : ''}
    ${m.streaming && !m.content && !m.think ? `
      <div style="display:flex;align-items:center;gap:5px;padding:2px 0" aria-label="Generando respuesta">
        <span style="width:6px;height:6px;border-radius:50%;background:var(--tx3);animation:lcBlink 1.2s infinite"></span>
        <span style="width:6px;height:6px;border-radius:50%;background:var(--tx3);animation:lcBlink 1.2s infinite .2s"></span>
        <span style="width:6px;height:6px;border-radius:50%;background:var(--tx3);animation:lcBlink 1.2s infinite .4s"></span>
      </div>
    ` : ''}
    ${m.content && !m.error ? `
      <div class="msg-text" ${m.streaming ? 'id="stream-content"' : ''} style="font-size:15px;line-height:1.65;color:var(--tx)">${body}${m.streaming ? STREAM_CURSOR : ''}</div>
    ` : ''}
    ${calls.length ? `
      <div style="border:1px solid var(--bd);border-radius:10px;background:var(--bg1);overflow:hidden">
        <button data-action="toggleCalls" data-idx="${idx}" style="display:flex;align-items:center;gap:8px;width:100%;border:none;background:transparent;color:var(--tx3);font-family:inherit;font-size:12.5px;font-weight:500;padding:9px 12px;cursor:pointer;text-align:left">
          <svg class="svg-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.1-3.1a1 1 0 0 0 0-1.4l-1.6-1.6a1 1 0 0 0-1.4 0zM3 13l6 6M21 3l-6 6M3 3l18 18"></path></svg>
          🛠️ ${calls.length} tool${calls.length > 1 ? 's' : ''} ejecutada${calls.length > 1 ? 's' : ''}
          <span style="margin-left:auto;font-size:11px">${state.callsOpen === idx ? 'ocultar detalle' : 'ver detalle'}</span>
        </button>
        <div style="padding:0 12px 9px;display:flex;flex-direction:column;gap:4px">
          ${calls.map(c => {
            const running = m.streaming && !c.result;
            return `<div style="display:flex;align-items:baseline;gap:8px;font-size:12px;min-width:0">
              <span style="flex:none;width:6px;height:6px;border-radius:50%;align-self:center;background:${running ? 'var(--cn)' : 'var(--ok)'};${running ? 'animation:lcBlink 1.2s infinite' : ''}"></span>
              <span style="flex:none;font-family:'IBM Plex Mono',monospace;font-weight:600;color:var(--tx2)">${esc(c.tool)}</span>
              <span style="flex:1;font-family:'IBM Plex Mono',monospace;font-size:11.5px;color:var(--tx3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(shortArgs(c.args))}</span>
            </div>`;
          }).join('')}
        </div>
        ${state.callsOpen === idx ? `
          <div style="padding:9px 12px 11px;border-top:1px dashed var(--bd)">
            ${calls.map(c => `
              <div style="margin-bottom:8px">
                <div style="font-weight:600;font-size:13px;color:var(--tx)">${esc(c.tool)}</div>
                <div style="font-family:'IBM Plex Mono',monospace;font-size:11.5px;color:var(--tx3)">${esc(JSON.stringify(c.args).slice(0, 200))}</div>
                <div style="font-size:12px;color:var(--tx2);margin-top:2px">${esc((c.result || '').slice(0, 280))}</div>
              </div>
            `).join('')}
          </div>
        ` : ''}
      </div>
    ` : ''}
    ${mems.length ? `
      <div style="font-size:12px;color:var(--tx3)">💾 ${mems.length} recuerdo${mems.length > 1 ? 's' : ''} guardado${mems.length > 1 ? 's' : ''}: ${esc(mems.join('; ').slice(0, 120))}</div>
    ` : ''}
    <div style="display:flex;align-items:center;gap:2px;margin-top:-2px">
      ${meta && state.metaShow ? `<span style="font-size:12px;color:var(--tx3);font-family:'IBM Plex Mono',monospace;margin-right:10px">${esc(meta.secs)}s · ${esc(meta.gen)} tokens · ${esc(meta.tps)} tok/s${m.recall ? ` · 🧠 ${esc(m.recall)} recordado${m.recall > 1 ? 's' : ''}` : ''}</span>` : ''}
      <button class="icon-btn" data-action="copyMsg" data-idx="${idx}" id="${copyId}" aria-label="Copiar mensaje" title="Copiar" style="height:28px;padding:0 6px;border:none;background:transparent;color:${isCopied ? 'var(--ok)' : 'var(--tx3)'};border-radius:7px;cursor:pointer;display:flex;align-items:center;gap:4px;font-size:11.5px">
        ${isCopied ? '✓ Copiado' : `<svg class="svg-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"></rect><path d="M5 15V5a2 2 0 0 1 2-2h10"></path></svg>`}
      </button>
      <button class="icon-btn" data-action="editMsg" data-idx="${idx}" aria-label="Editar mensaje" title="Editar prompt" style="width:28px;height:28px;border:none;background:transparent;color:var(--tx3);border-radius:7px;cursor:pointer;display:flex;align-items:center;justify-content:center">
        <svg class="svg-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3l4 4L8 20l-5 1 1-5z"></path></svg>
      </button>
      ${isLast && !m.streaming && !state.sending ? `
        <button class="icon-btn" data-action="regenMsg" data-idx="${idx}" aria-label="Regenerar respuesta" title="Regenerar con el modelo actual" style="width:28px;height:28px;border:none;background:transparent;color:var(--tx3);border-radius:7px;cursor:pointer;display:flex;align-items:center;justify-content:center">
          <svg class="svg-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M23 4v6h-6M1 20v-6h6"></path><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"></path></svg>
        </button>
      ` : ''}
    </div>
  </div>`;
}

// ----------------------------------------------------------------- compositor (estilo Open WebUI)
// Íconos SVG inline de trazo fino (sin CDN), mismo estilo en toda la cápsula.
const CICON = {
  plus: 'M12 5v14M5 12h14',
  clip: 'M21.4 11.1l-9.2 9.2a6 6 0 0 1-8.5-8.5l9.2-9.2a4 4 0 0 1 5.7 5.7l-9.2 9.2a2 2 0 0 1-2.8-2.8l8.5-8.5',
  camera: 'M3 8a2 2 0 0 1 2-2h2l1.5-2h7L17 6h2a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7',
  wrench: 'M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9z',
  globe: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M3 12h18M12 3c-2.7 2.6-2.7 15.4 0 18M12 3c2.7 2.6 2.7 15.4 0 18',
  think: 'M12 4l1.7 4.3L18 10l-4.3 1.7L12 16l-1.7-4.3L6 10l4.3-1.7L12 4M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15',
  vault: 'M6 3h13v15H8a2 2 0 0 0-2 2V3M6 20a2 2 0 0 1 2-2h11',
  files: 'M3 7v10a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-6l-2-2H5a2 2 0 0 0-2 2z',
  html: 'M8 8l-4 4 4 4M16 8l4 4-4 4M14 5l-4 14',
  memory: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
  gear: 'M4 8h10M18 8h2M4 16h2M10 16h10M16 5.8a2.2 2.2 0 1 0 0 4.4 2.2 2.2 0 0 0 0-4.4M8 13.8a2.2 2.2 0 1 0 0 4.4 2.2 2.2 0 0 0 0-4.4',
  mic: 'M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3M5 11a7 7 0 0 0 14 0M12 18v3',
  send: 'M12 19V5M5 12l7-7 7 7',
  chev: 'M6 9l6 6 6-6',
  right: 'M9 6l6 6-6 6',
  x: 'M6 6l12 12M18 6L6 18',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  more: 'M12 5h.01M12 12h.01M12 19h.01',
  doc: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h6',
  cpu: 'M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4',
};
function cIcon(name, size = 16, extra = '') {
  return `<svg class="svg-icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" ${extra}><path d="${CICON[name]}"></path></svg>`;
}

// caps del compositor: etiqueta corta (píldora), etiqueta del menú e ícono
const CAP_META = {
  web: { pill: 'Web', menu: 'Búsqueda web', icon: 'globe', tip: 'Buscar en la web y leer páginas (web_search / web_fetch)' },
  thinking: { pill: 'Razonamiento', menu: 'Razonamiento', icon: 'think', tip: 'Razonamiento extendido antes de responder — solo en modelos que lo soportan; más lento' },
  vault: { pill: 'Vault', menu: 'Vault', icon: 'vault', tip: 'Buscar y leer notas del vault (vault_search)' },
  workspace: { pill: 'Archivos', menu: 'Archivos y terminal', icon: 'files', tip: 'Leer, editar archivos y ejecutar comandos en WORKSPACE_DIR' },
  html: { pill: 'HTML', menu: 'HTML', icon: 'html', tip: 'Generar documentos/páginas HTML (write_html)' },
  memoria: { pill: 'Memoria', menu: 'Memoria', icon: 'memory', tip: 'Recuerda hechos entre chats' },
};
const CAP_ORDER = ['web', 'thinking', 'vault', 'workspace', 'html', 'memoria'];
const TOOL_SCOPES = ['vault', 'workspace', 'html', 'memoria'];
const UPLOAD_MAX_FILES = 5;
const UPLOAD_MAX_BYTES = 20 * 1024 * 1024;
const REC_MAX_MS = 120000;

// ¿el perfil permite esta capacidad? (tools_allowed: un grupo sin ninguna tool permitida = off)
function capAllowed(k) {
  return state.capAllowed?.[k] !== false;
}
function capBlockReason(k, isIncog) {
  if (k === 'memoria' && isIncog) return 'Desactivada en modo incógnito';
  if (!capAllowed(k)) return 'Desactivado en este perfil';
  return '';
}
function capOn(k, isIncog) {
  return !!state.caps[k] && !capBlockReason(k, isIncog);
}
function computeCapAllowed(tools) {
  const out = { web: true, vault: true, workspace: true, html: true };
  if (!Array.isArray(tools)) return out;
  for (const k of Object.keys(out)) {
    const group = tools.filter(t => (t.source || 'local') === 'local' && t.group === k);
    if (group.length) out[k] = group.some(t => t.enabled !== false);
  }
  return out;
}

// "/…/Qwen3.5-4B-Uncensored-MLX-8bit" → "Qwen3.5 4B"; "llama3.2:latest" → "llama3.2"
function shortModelName(name) {
  if (!name) return '…';
  let base = String(name).split('/').pop().replace(/:latest$/, '');
  const parts = base.split(/[-_]/).filter(Boolean);
  if (parts.length > 1) {
    const size = parts.slice(1).find(p => /^\d+(\.\d+)?[bBmM]$/.test(p));
    base = size ? `${parts[0]} ${size.toUpperCase()}` : parts.slice(0, 2).join(' ');
  }
  return base.length > 22 ? base.slice(0, 21) + '…' : base;
}

function profileQuery() {
  return state.profile ? `?profile=${encodeURIComponent(state.profile)}` : '';
}

function fmtBytes(n) {
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
  if (n >= 1024) return Math.round(n / 1024) + ' KB';
  return n + ' B';
}

function renderAttachmentChips() {
  if (!state.attachments.length) return '';
  return `<div class="la-att-row" aria-label="Adjuntos">
    ${state.attachments.map(a => {
      const busy = a.status === 'uploading';
      const rm = `<button class="la-att-x" data-action="removeAttachment" data-id="${esc(a.localId)}" aria-label="Quitar ${esc(a.name)}" title="Quitar">${cIcon('x', 11)}</button>`;
      if (a.kind === 'image' && a.preview) {
        return `<div class="la-att-img ${busy ? 'busy' : ''}" title="${esc(a.name)}${busy ? ' — subiendo…' : ''}">
          <img src="${esc(a.preview)}" alt="${esc(a.name)}">${rm}</div>`;
      }
      const sub = busy ? 'subiendo…' : `${a.size ? fmtBytes(a.size) : ''}${a.truncated ? ' · truncado' : ''}`;
      return `<div class="la-att-chip ${busy ? 'busy' : ''}" title="${esc(a.name)}${a.truncated ? ` — se envían los primeros caracteres (de ${a.chars})` : ''}">
        <span class="la-att-ico">${cIcon('doc', 15)}</span>
        <span style="min-width:0"><span class="la-att-name">${esc(a.name)}</span><span class="la-att-sub">${esc(sub)}</span></span>${rm}</div>`;
    }).join('')}
  </div>`;
}

function renderPlusMenu(isIncog) {
  const canCapture = !!navigator.mediaDevices?.getDisplayMedia;
  const scopesOn = TOOL_SCOPES.filter(k => capOn(k, isIncog)).length;
  const sw = (on) => `<span class="la-switch la-mini-switch" aria-hidden="true" style="background:${on ? 'var(--ac)' : 'var(--bd2)'}"><span class="la-switch-knob" style="left:${on ? '15px' : '2.5px'}"></span></span>`;
  const capItem = (k, sub = false) => {
    const why = capBlockReason(k, isIncog);
    const on = capOn(k, isIncog);
    const m = CAP_META[k];
    return `<button class="la-menu-item" role="menuitemcheckbox" aria-checked="${on}" data-action="menuCap" data-k="${k}" ${why ? 'disabled aria-disabled="true"' : ''} title="${esc(why || m.tip)}">
      ${cIcon(m.icon, 16)}<span class="la-mi-label">${esc(m.menu)}${why && sub ? `<span class="la-mi-sub">${esc(why)}</span>` : ''}</span>${sw(on)}</button>`;
  };
  return `
  <div class="la-plus-menu" role="menu" aria-label="Agregar al mensaje">
    <button class="la-menu-item" role="menuitem" data-action="pickFiles" title="Texto, código, PDF o imágenes (máx. 20 MB, ${UPLOAD_MAX_FILES} por mensaje)">${cIcon('clip', 16)}<span class="la-mi-label">Subir archivos</span></button>
    <button class="la-menu-item" role="menuitem" data-action="captureScreen" ${canCapture ? '' : 'disabled aria-disabled="true"'} title="${canCapture ? 'Capturar una ventana o pestaña y adjuntarla' : 'Tu navegador no permite capturar la pantalla'}">${cIcon('camera', 16)}<span class="la-mi-label">Captura</span></button>
    <div class="la-menu-sep" role="separator"></div>
    <div class="la-sub-wrap">
      <button class="la-menu-item" role="menuitem" aria-haspopup="menu" aria-expanded="${!!state.plusSub}" data-action="togglePlusSub" title="Tools locales de este chat; los MCP activos en Memoria/MCP se ofrecen aparte aunque las apagues">${cIcon('wrench', 16)}<span class="la-mi-label">Herramientas<span class="la-mi-sub">Ámbitos seleccionados: ${scopesOn}</span></span>${cIcon('right', 14)}</button>
      ${state.plusSub ? `<div class="la-sub-menu" role="menu" aria-label="Herramientas">${TOOL_SCOPES.map(k => capItem(k, true)).join('')}</div>` : ''}
    </div>
    ${capItem('web')}
    ${capItem('thinking')}
  </div>`;
}

function renderComposer(act) {
  const isIncog = !!act?.incognito;
  const uploading = state.attachments.some(a => a.status === 'uploading');
  const hasAtt = state.attachments.some(a => a.status === 'ready');
  const draftOk = (state.draft.trim().length > 0 || hasAtt) && !uploading;
  const canSend = draftOk && !state.compacting;
  const boxBorder = state.taFocus ? (isIncog ? 'var(--inc)' : 'var(--ac)') : (isIncog ? 'rgba(159,122,234,.45)' : 'var(--bd)');
  const pills = CAP_ORDER.filter(k => capOn(k, isIncog));
  const model = state.models.find(m => m.name === state.modelId);
  const rec = state.recState;
  const micOk = !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
  const micWhy = !micOk ? 'Tu navegador no permite grabar audio' : (state.sttDisabled || '');
  const st = modelStatus();
  const kbd = 'font-family:\'IBM Plex Mono\',monospace;font-size:10px;border:1px solid var(--bd);border-radius:4px;padding:1px 4px;background:var(--bg1)';
  return `
  <div data-screen-label="Compositor" class="la-composer">
    <div style="max-width:var(--cw);margin:0 auto">
      <div id="composer-box" class="la-capsule${isIncog ? ' incog' : ''}" style="border-color:${boxBorder}">
        ${renderAttachmentChips()}
        <textarea data-input="draft" rows="1" placeholder="${isIncog ? 'Chat incógnito — nada se guardará en disco ni memoria…' : 'Pregunta lo que sea…'}" aria-label="Mensaje" class="la-ta">${esc(state.draft)}</textarea>
        <div class="la-cbar">
          <div class="la-cbar-left">
            <div style="position:relative;flex:none">
              <button class="la-cbtn" data-action="togglePlus" aria-haspopup="menu" aria-expanded="${!!state.plusMenu}" aria-label="Agregar archivos y herramientas" title="Adjuntar y herramientas">${cIcon('plus', 18)}</button>
              ${state.plusMenu ? renderPlusMenu(isIncog) : ''}
            </div>
            <div class="la-pills">
              ${pills.map(k => `<button class="la-pill la-tip" data-action="toggleCapPill" data-k="${k}" aria-pressed="true" data-tip="Desactivar ${esc(CAP_META[k].pill)}" aria-label="${esc(CAP_META[k].pill)} activado. Desactivar ${esc(CAP_META[k].pill)}"><span class="la-pill-check">${cIcon('check', 11, 'stroke-width="2.6"')}</span>${cIcon(CAP_META[k].icon, 13)}<span>${esc(CAP_META[k].pill)}</span></button>`).join('')}
            </div>
          </div>
          <div class="la-cbar-right">
            ${rec === 'recording' ? `
              <span class="la-rec" role="status" aria-live="polite"><span class="la-rec-dot"></span><span id="rec-time">0:00</span>
                <button class="la-att-x" style="position:static" data-action="cancelRec" aria-label="Cancelar grabación" title="Cancelar">${cIcon('x', 11)}</button></span>` : ''}
            ${rec === 'transcribing' ? `<span class="la-rec" role="status" style="color:var(--tx3)">Transcribiendo…</span>` : ''}
            <div style="position:relative;flex:none">
              <button class="la-model-btn" data-action="toggleModelMenu" data-at="composer" aria-haspopup="listbox" aria-expanded="${state.modelMenu && state.modelMenuAt === 'composer'}" aria-label="Modelo: ${esc(shortModelName(model?.name || state.modelId))}${model?.backend ? ` (${esc(model.backend)})` : ''}. Cambiar modelo" title="${esc(model?.name || state.modelId || 'Seleccionar modelo')}">
                <span class="la-model-dot" style="background:${st.dot}" aria-hidden="true"></span><span class="la-model-name">${esc(shortModelName(model?.name || state.modelId))}</span>${model?.backend ? `<span class="la-model-be">${esc(model.backend)}</span>` : ''}${cIcon('chev', 12)}
              </button>
              ${state.modelMenu && state.modelMenuAt === 'composer' ? renderModelMenu(null, 'composer') : ''}
            </div>
            <button class="la-cbtn la-tip" data-action="openAdv" aria-label="Parámetros avanzados" data-tip="Parámetros avanzados">${cIcon('gear', 17)}</button>
            <button class="la-cbtn${rec === 'recording' ? ' rec' : ''}" data-action="mic" ${micWhy || rec === 'transcribing' ? 'disabled' : ''} aria-pressed="${rec === 'recording'}" aria-label="${rec === 'recording' ? 'Detener y transcribir' : 'Dictar por voz'}" title="${esc(micWhy || (rec === 'recording' ? 'Detener y transcribir' : 'Dictar por voz (máx. 2 min)'))}">${cIcon('mic', 17)}</button>
            ${!state.sending ? `
              <button id="composer-send" class="la-send" data-action="send" ${canSend ? '' : 'disabled'} aria-label="Enviar mensaje" title="${state.compacting ? 'Compactando…' : uploading ? 'Subiendo adjuntos…' : 'Enviar (Enter)'}" style="background:${canSend ? (isIncog ? 'var(--inc)' : 'var(--ac)') : 'var(--bg3)'};color:${canSend ? '#fff' : 'var(--tx3)'}">${cIcon('send', 16, 'stroke-width="2.2"')}</button>
            ` : `
              <button class="la-send" data-action="stop" aria-label="Detener generación" title="Detener" style="background:var(--tx);color:var(--bg0)">
                <svg class="svg-icon" width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="5" y="5" width="14" height="14" rx="2"></rect></svg>
              </button>
            `}
          </div>
        </div>
      </div>
      <div class="la-cfoot">
        ${state.compactNotice ? `<span style="color:var(--ok);font-weight:500">${esc(state.compactNotice)}</span>` : ''}
        <div style="margin-left:auto;display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px">
          <span id="composer-count" class="mono" style="visibility:${state.draft.trim() ? 'visible' : 'hidden'}">${state.draft.length} car.</span>
          <span class="la-cfoot-kbd"><kbd style="${kbd}">Enter</kbd> envía · <kbd style="${kbd}">⇧Enter</kbd> salto</span>
          <span class="mono">${esc(toolsSummary())}</span>
        </div>
      </div>
    </div>
  </div>`;
}

function renderAdvanced() {
  return `
  <div>
    <div data-action="closeAdv" style="position:absolute;inset:0;background:rgba(0,0,0,.45);z-index:60"></div>
    <aside data-screen-label="Panel Avanzado" role="dialog" aria-label="Parámetros avanzados" style="position:absolute;top:0;right:0;bottom:0;width:340px;background:var(--bg1);border-left:1px solid var(--bd);z-index:70;display:flex;flex-direction:column;animation:lcSlide .2s ease;box-shadow:var(--shadow)">
      <div style="display:flex;align-items:center;padding:16px 18px 12px;border-bottom:1px solid var(--bd)">
        <div>
          <div style="font-size:15px;font-weight:600">Avanzado</div>
          <div style="font-size:11.5px;color:var(--tx3);margin-top:1px">Parámetros de ${esc(state.models.find(m => m.name === state.modelId)?.short || '...')}</div>
        </div>
        <button data-action="closeAdv" aria-label="Cerrar panel" style="margin-left:auto;width:30px;height:30px;border:none;background:transparent;color:var(--tx3);border-radius:8px;cursor:pointer;display:flex;align-items:center;justify-content:center">
          <svg class="svg-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"></path></svg>
        </button>
      </div>
      <div style="flex:1;overflow-y:auto;padding:18px;display:flex;flex-direction:column;gap:20px">
        <label style="display:block" title="Controla la aleatoriedad. Más alto = respuestas más creativas y variadas; más bajo = más predecibles y consistentes. Recomendado: 0.2–0.4 para tools/datos/código, 0.7–1.0 para escritura creativa.">
          <span style="display:flex;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:8px">Temperatura<span style="margin-left:auto;font-family:'IBM Plex Mono',monospace;font-size:12px;color:var(--tx)">${state.temp}</span></span>
          <input data-input="temp" type="range" min="0" max="2" step="0.1" value="${state.temp}" style="width:100%;accent-color:var(--ac)">
        </label>
        <label style="display:block" title="Núcleo de probabilidad: el modelo elige solo entre las palabras más probables que juntas suman este porcentaje. Más bajo = más conservador y repetitivo. Déjalo en 0.9 salvo que sepas por qué cambiarlo.">
          <span style="display:flex;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:8px">Top-p<span style="margin-left:auto;font-family:'IBM Plex Mono',monospace;font-size:12px;color:var(--tx)">${state.topP}</span></span>
          <input data-input="topp" type="range" min="0" max="1" step="0.05" value="${state.topP}" style="width:100%;accent-color:var(--ac)">
        </label>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
          <label style="display:block" title="Largo máximo de la respuesta, en tokens. Si te corta respuestas largas, súbelo (~4 caracteres ≈ 1 token).">
            <span style="display:block;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:6px">Máx. tokens</span>
            <input data-input="maxtok" type="number" value="${state.maxTok}" style="width:100%;height:36px;border:1px solid var(--bd);border-radius:9px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:13px;padding:0 10px">
          </label>
          <label style="display:block" title="Ventana de contexto: cuánta conversación y resultados de tools recuerda el modelo en una sola llamada. Con Ollama se envía como num_ctx (más contexto = más memoria pero más VRAM). Con MLX/llama.cpp el límite lo aplica LocalAgent recortando el historial más antiguo antes de cada llamada; «Auto» usa DEFAULT_CTX (32k por defecto).">
            <span style="display:block;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:6px">Contexto</span>
            <select data-input="ctx" style="width:100%;height:36px;border:1px solid var(--bd);border-radius:9px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:13px;padding:0 8px">
              ${['auto', '4k', '8k', '16k', '32k', '64k', '128k'].map(v => {
                const labels = {
                  auto: `Auto (${state.modelCtxLimit ? (state.modelCtxLimit >= 1000 ? Math.round(state.modelCtxLimit / 1024) + 'k' : state.modelCtxLimit) : 'modelo'})`,
                  '4k': '4 096', '8k': '8 192', '16k': '16 384',
                  '32k': '32 768', '64k': '65 536', '128k': '131 072',
                };
                return `<option value="${v}" ${state.ctx === v ? 'selected' : ''}>${labels[v]}</option>`;
              }).join('')}
            </select>
          </label>
        </div>
        <label style="display:block">
          <span style="display:block;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:6px">System prompt (SOUL de este chat)</span>
          <textarea data-input="sysprompt" rows="6" aria-describedby="soul-override-help" style="width:100%;border:1px solid var(--bd);border-radius:10px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;line-height:1.55;padding:10px;resize:vertical">${esc(getSoulOverride() ?? state.sysPrompt)}</textarea>
          <span id="soul-override-help" style="display:block;font-size:11.5px;color:var(--tx3);margin-top:4px;line-height:1.45">Sin cambios se usa el SOUL.md del perfil, leído fresco en cada turno. Si lo editas aquí, aplica solo a este chat.</span>
        </label>
        <div id="soul-override-note" role="status" style="display:${getSoulOverride() != null ? 'flex' : 'none'};align-items:center;gap:8px;border:1px solid var(--cn);background:rgba(232,179,104,.12);color:var(--cn);border-radius:8px;padding:7px 10px;font-size:12px">
          <span style="flex:1">SOUL modificado para este chat</span>
          <button class="la-btn" data-action="resetSoulOverride" style="height:26px;padding:0 9px;font-size:11.5px">Restablecer SOUL</button>
        </div>
      </div>
      <div style="padding:14px 18px;border-top:1px solid var(--bd);display:flex;gap:10px">
        <button data-action="resetAdv" style="height:36px;padding:0 14px;border:1px solid var(--bd);border-radius:9px;background:transparent;color:var(--tx2);font-family:inherit;font-size:13px;font-weight:500;cursor:pointer">Restablecer</button>
        <button data-action="closeAdv" style="flex:1;height:36px;border:none;border-radius:9px;background:var(--ac);color:#fff;font-family:inherit;font-size:13px;font-weight:600;cursor:pointer">Listo</button>
      </div>
    </aside>
  </div>`;
}

const CFG_TABS = [
  { id: 'general', label: 'General' },
  { id: 'alma', label: 'Alma' },
  { id: 'memoria', label: 'Memoria' },
  { id: 'tools', label: 'Tools' },
  { id: 'mcp', label: 'MCP' },
  { id: 'tg', label: 'Telegram' },
];

function renderConfig() {
  // Una sola fila: lo del perfil (Alma · Memoria · Tools · MCP) entre General y Telegram.
  const tabs = CFG_TABS;
  return `
  <div>
    <div data-action="closeCfg" style="position:absolute;inset:0;background:rgba(0,0,0,.45);z-index:80"></div>
    <div id="cfg-dialog" data-screen-label="Configuración" role="dialog" aria-modal="true" aria-label="Configuración" class="la-cfg-dialog">
      <div style="display:flex;align-items:center;gap:10px;padding:14px 20px 10px;border-bottom:1px solid var(--bd);flex:none">
        <div style="font-size:15px;font-weight:600">Configuración</div>
        ${state.profile ? `<span class="la-badge la-badge-muted">Perfil: ${esc(profileDisplayLabel())}</span>` : ''}
        <button data-action="closeCfg" aria-label="Cerrar" style="margin-left:auto;width:30px;height:30px;border:none;background:transparent;color:var(--tx3);border-radius:8px;cursor:pointer;display:flex;align-items:center;justify-content:center">
          <svg class="svg-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"></path></svg>
        </button>
      </div>
      <div role="tablist" aria-label="Secciones de configuración" class="la-tabs-bar">
        ${tabs.map(t => `
          <button role="tab" aria-selected="${state.cfgTab === t.id}" data-action="cfgTab" data-tab="${t.id}" style="height:36px;padding:0 12px;border:none;background:transparent;color:${state.cfgTab === t.id ? 'var(--tx)' : 'var(--tx3)'};font-family:inherit;font-size:13px;font-weight:600;cursor:pointer;border-bottom:2px solid ${state.cfgTab === t.id ? 'var(--ac)' : 'transparent'};margin-bottom:-1px;white-space:nowrap">${t.label}</button>
        `).join('')}
      </div>
      <div id="cfg-body" class="la-cfg-body">
        ${state.cfgTab === 'general' ? renderCfgGeneral() : ''}
        ${state.cfgTab === 'alma' ? renderAgentAlma() : ''}
        ${state.cfgTab === 'memoria' ? renderAgentMemoria() : ''}
        ${state.cfgTab === 'tools' ? renderAgentTools() : ''}
        ${state.cfgTab === 'mcp' ? renderCfgMcp() : ''}
        ${state.cfgTab === 'tg' ? renderCfgTg() : ''}
      </div>
      <div style="padding:12px 20px;border-top:1px solid var(--bd);display:flex;flex:none">
        <button data-action="closeCfg" style="flex:1;height:36px;border:none;border-radius:9px;background:var(--ac);color:#fff;font-family:inherit;font-size:13px;font-weight:600;cursor:pointer">Listo</button>
      </div>
    </div>
  </div>`;
}

function renderCfgGeneral() {
  return `
  <div style="display:flex;flex-direction:column;gap:12px">
    <div style="font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--tx3)">Conexión</div>
    <label style="display:block">
      <span style="display:block;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:6px">Endpoint de Ollama</span>
      <input value="${esc(state.cfg.ollamaUrl)}" readonly style="width:100%;height:36px;border:1px solid var(--bd);border-radius:9px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;padding:0 10px">
    </label>
    <label style="display:block">
      <span style="display:block;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:6px">Carpeta del vault (Obsidian)</span>
      <input value="${esc(state.cfg.vaultDir)}" placeholder="Sin vault configurado en este perfil" readonly style="width:100%;height:36px;border:1px solid var(--bd);border-radius:9px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;padding:0 10px">
    </label>
    <label style="display:block">
      <span style="display:block;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:6px">Workspace (archivos y shell)</span>
      <input value="${esc(state.cfg.workspaceDir)}" readonly style="width:100%;height:36px;border:1px solid var(--bd);border-radius:9px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;padding:0 10px">
    </label>
  </div>
  <div style="display:flex;flex-direction:column;gap:12px">
    <div style="font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--tx3)">Apariencia</div>
    <div style="display:flex;align-items:center;gap:10px">
      <span style="flex:1;font-size:13px;font-weight:500;color:var(--tx2)">Tema</span>
      <div style="display:flex;border:1px solid var(--bd);border-radius:9px;overflow:hidden">
        <button data-action="setTheme" data-theme="dark" style="height:30px;padding:0 14px;border:none;background:${state.theme === 'dark' ? 'var(--acbg)' : 'transparent'};color:${state.theme === 'dark' ? 'var(--ac)' : 'var(--tx3)'};font-family:inherit;font-size:12.5px;font-weight:500;cursor:pointer">Oscuro</button>
        <button data-action="setTheme" data-theme="light" style="height:30px;padding:0 14px;border:none;border-left:1px solid var(--bd);background:${state.theme === 'light' ? 'var(--acbg)' : 'transparent'};color:${state.theme === 'light' ? 'var(--ac)' : 'var(--tx3)'};font-family:inherit;font-size:12.5px;font-weight:500;cursor:pointer">Claro</button>
      </div>
    </div>
  </div>
  <div style="display:flex;flex-direction:column;gap:14px">
    <div style="font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--tx3)">Comportamiento</div>
    <div style="display:flex;align-items:center;gap:10px">
      <div style="flex:1">
        <div style="font-size:13px;font-weight:500;color:var(--tx2)">Enter envía el mensaje</div>
        <div style="font-size:11.5px;color:var(--tx3)">Si está apagado, Enter hace salto de línea.</div>
      </div>
      <button data-action="toggleEnter" role="switch" aria-checked="${state.enterSends}" style="width:36px;height:21px;border-radius:999px;border:none;cursor:pointer;background:${state.enterSends ? 'var(--ac)' : 'var(--bg3)'};position:relative;transition:background .15s;flex:none">
        <span style="position:absolute;top:2.5px;left:${state.enterSends ? '17.5px' : '2.5px'};width:16px;height:16px;border-radius:50%;background:#fff;transition:left .15s"></span>
      </button>
    </div>
    <div style="display:flex;align-items:center;gap:10px">
      <div style="flex:1">
        <div style="font-size:13px;font-weight:500;color:var(--tx2)">Mostrar metadata</div>
        <div style="font-size:11.5px;color:var(--tx3)">Tiempo, tokens y tok/s bajo cada respuesta.</div>
      </div>
      <button data-action="toggleMeta" role="switch" aria-checked="${state.metaShow}" style="width:36px;height:21px;border-radius:999px;border:none;cursor:pointer;background:${state.metaShow ? 'var(--ac)' : 'var(--bg3)'};position:relative;transition:background .15s;flex:none">
        <span style="position:absolute;top:2.5px;left:${state.metaShow ? '17.5px' : '2.5px'};width:16px;height:16px;border-radius:50%;background:#fff;transition:left .15s"></span>
      </button>
    </div>
    <div style="display:flex;align-items:center;gap:10px">
      <div style="flex:1">
        <div style="font-size:13px;font-weight:500;color:var(--tx2)">Auto-compactar contexto</div>
        <div style="font-size:11.5px;color:var(--tx3)">Al llegar al 85% del contexto, resume automáticamente la conversación.</div>
      </div>
      <button data-action="toggleAutoCompact" role="switch" aria-checked="${state.autoCompact}" style="width:36px;height:21px;border-radius:999px;border:none;cursor:pointer;background:${state.autoCompact ? 'var(--ac)' : 'var(--bg3)'};position:relative;transition:background .15s;flex:none">
        <span style="position:absolute;top:2.5px;left:${state.autoCompact ? '17.5px' : '2.5px'};width:16px;height:16px;border-radius:50%;background:#fff;transition:left .15s"></span>
      </button>
    </div>
  </div>
  <div style="display:flex;flex-direction:column;gap:12px">
    <div style="font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--tx3)">Datos y privacidad</div>
    <div style="display:flex;align-items:center;gap:10px;padding:10px 12px;border:1px solid var(--bd);border-radius:10px;background:var(--bg2)">
      <div style="flex:1">
        <div style="font-size:13px;font-weight:500;color:var(--tx)">Limpiar historial de chats</div>
        <div style="font-size:11.5px;color:var(--tx3)">Borra las conversaciones guardadas en SQLite local.</div>
      </div>
      <button data-action="confirmDeleteAll" style="height:30px;padding:0 12px;border:1px solid var(--err);border-radius:8px;background:var(--errbg);color:var(--err);font-family:inherit;font-size:12px;font-weight:600;cursor:pointer;flex:none">Borrar todos…</button>
    </div>
  </div>`;
}

// Structured MCP form (add or edit). Matches the design: stdio|http toggle,
// Comando+Argumentos (stdio) or URL (http), env/headers key-value pairs, Pegar JSON.
function renderMcpForm(isEdit) {
  const f = state.mcpForm;
  const nameOk = !f.name.trim() || /^[a-zA-Z0-9_-]{1,60}$/.test(f.name.trim());
  const isHttp = f.type === 'http';
  const targetOk = isHttp ? /^https?:\/\//i.test(f.url.trim()) : !!f.command.trim();
  const canSave = !!f.name.trim() && /^[a-zA-Z0-9_-]{1,60}$/.test(f.name.trim()) && targetOk;
  const lbl = 'font-size:11px;font-weight:600;color:var(--tx2);margin-bottom:4px;display:block';
  const req = '<span style="color:var(--ac)" title="obligatorio">*</span>';
  const inp = (b) => `width:100%;height:34px;border:1px solid ${b || 'var(--bd)'};border-radius:8px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;padding:0 10px`;
  const seg = (t, on) => `<button data-action="mcpType" data-type="${t}" style="height:28px;padding:0 14px;border:none;border-radius:7px;background:${on ? 'var(--ac)' : 'transparent'};color:${on ? '#fff' : 'var(--tx3)'};font-family:'IBM Plex Mono',monospace;font-size:12px;font-weight:600;cursor:pointer">${t}</button>`;
  return `
    <div style="border-top:1px solid var(--bd);padding:12px;display:flex;flex-direction:column;gap:11px">
      <div style="display:flex;align-items:center;gap:8px">
        <div style="display:flex;gap:2px;background:var(--bg1);border:1px solid var(--bd);border-radius:9px;padding:2px">${seg('stdio', !isHttp)}${seg('http', isHttp)}</div>
        <div style="flex:1"></div>
        <button data-action="mcpTogglePasteJson" style="height:28px;padding:0 12px;border:1px solid var(--bd);border-radius:8px;background:transparent;color:var(--tx3);font-family:inherit;font-size:12px;cursor:pointer">${f.showJson ? 'Usar campos' : 'Pegar JSON'}</button>
      </div>
      ${f.showJson ? `
        <div>
          <span style="${lbl}">Config JSON del server</span>
          <textarea data-input="mcpJson" rows="6" spellcheck="false" placeholder='{"command":"npx","args":["-y","algo"],"env":{"CLAVE":"valor"}}' style="width:100%;border:1px solid var(--bd);border-radius:8px;background:var(--bg1);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12px;padding:8px 10px;resize:vertical">${esc(f.jsonText)}</textarea>
        </div>
      ` : `
        <div>
          <span style="${lbl}">Nombre ${req}</span>
          <input data-input="mcpFName" ${isEdit ? 'disabled' : ''} value="${esc(f.name)}" placeholder="p. ej. taskflow-mcp" style="${inp(nameOk ? '' : 'var(--err)')}${isEdit ? ';opacity:.6' : ''}">
          ${!nameOk ? '<span style="font-size:10.5px;color:var(--err);margin-top:3px;display:block">Solo letras, números, - y _ (máx 60)</span>' : ''}
        </div>
        ${isHttp ? `
          <div>
            <span style="${lbl}">URL ${req}</span>
            <input data-input="mcpFUrl" value="${esc(f.url)}" placeholder="http://host:puerto/mcp" style="${inp(f.url.trim() && !targetOk ? 'var(--err)' : '')}">
          </div>
        ` : `
          <div style="display:flex;gap:8px">
            <div style="flex:0 0 40%"><span style="${lbl}">Comando ${req}</span>
              <input data-input="mcpFCommand" value="${esc(f.command)}" placeholder="npx / node / uvx" style="${inp()}"></div>
            <div style="flex:1"><span style="${lbl}">Argumentos</span>
              <input data-input="mcpFArgs" value="${esc(f.args)}" placeholder="/ruta/al/server/dist/index.js" style="${inp()}"></div>
          </div>
        `}
        <div>
          <span style="${lbl}">${isHttp ? 'Headers' : 'Variables de entorno'} <span style="font-weight:400;color:var(--tx3)">se guardan en mcp.json local, nunca salen de tu máquina</span></span>
          <div style="display:flex;flex-direction:column;gap:6px">
            ${(f.env || []).map((e, i) => `
              <div style="display:flex;gap:6px;align-items:center">
                <input data-input="mcpEnvK" data-idx="${i}" value="${esc(e.k)}" placeholder="CLAVE" style="${inp()};flex:0 0 38%">
                <input data-input="mcpEnvV" data-idx="${i}" type="${e.show ? 'text' : 'password'}" value="${esc(e.v)}" placeholder="valor" style="${inp()};flex:1">
                <button data-action="mcpEnvShow" data-idx="${i}" aria-label="Ver/ocultar valor" style="width:30px;height:30px;flex:none;border:1px solid var(--bd);border-radius:7px;background:transparent;color:var(--tx3);cursor:pointer">${e.show ? '🙈' : '👁'}</button>
                <button data-action="mcpEnvDel" data-idx="${i}" aria-label="Quitar variable" style="width:30px;height:30px;flex:none;border:1px solid var(--bd);border-radius:7px;background:transparent;color:var(--tx3);cursor:pointer">✕</button>
              </div>
            `).join('')}
            <button data-action="mcpEnvAdd" style="align-self:flex-start;height:28px;padding:0 12px;border:1px dashed var(--bd2);border-radius:8px;background:transparent;color:var(--tx2);font-family:inherit;font-size:12px;cursor:pointer">+ Variable</button>
          </div>
        </div>
      `}
      ${state.mcpError ? `<div style="font-size:12px;color:var(--err)">${esc(state.mcpError)}</div>` : ''}
      <div style="display:flex;align-items:center;gap:8px">
        <button data-action="saveMcpForm" ${canSave || f.showJson ? '' : 'disabled'} style="height:30px;padding:0 16px;border:none;border-radius:8px;background:${canSave || f.showJson ? 'var(--ac)' : 'var(--bg3)'};color:${canSave || f.showJson ? '#fff' : 'var(--tx3)'};font-family:inherit;font-size:12px;font-weight:600;cursor:${canSave || f.showJson ? 'pointer' : 'default'}">Guardar</button>
        <button data-action="cancelMcpForm" style="height:30px;padding:0 12px;border:1px solid var(--bd);border-radius:8px;background:transparent;color:var(--tx3);font-family:inherit;font-size:12px;cursor:pointer">Cancelar</button>
        <span style="font-size:11px;color:var(--tx3);margin-left:auto">Guardar reinicia el server y redescubre sus tools</span>
      </div>
    </div>`;
}

function renderCfgMcp() {
  const scopeLabel = state.profile ? `perfil "${esc(state.profile)}"` : 'proyecto';
  return `
  <div style="display:flex;flex-direction:column;gap:10px">
    <div style="font-size:12.5px;color:var(--tx3);line-height:1.5">Servidores MCP declarados en el <code style="font-family:'IBM Plex Mono',monospace;font-size:11.5px;background:var(--bg3);border-radius:5px;padding:1px 6px">mcp.json</code> del ${scopeLabel}. Se conectan al iniciar cada chat.</div>
    ${state.mcpServers.map(name => {
      const on = state.selectedMcps.includes(name);
      const conf = state.mcpConfigs.find(c => c.name === name) || { type: '?', target: '', env_keys: [] };
      const editing = state.mcpEditing === name;
      const nEnv = (conf.env_keys || []).length;
      const tRes = state.mcpTest[name];
      const toolNames = Array.isArray(tRes?.tools)
        ? tRes.tools.map(t => (typeof t === 'string' ? t : (t?.name || JSON.stringify(t))))
        : [];
      return `
      <div style="border:1px solid ${editing ? 'var(--ac)' : 'var(--bd)'};border-radius:10px;background:var(--bg2);overflow:hidden">
        <div style="display:flex;align-items:center;gap:8px;padding:10px 12px;flex-wrap:wrap">
          <span style="width:7px;height:7px;border-radius:50%;background:${on ? 'var(--ok)' : 'var(--tx3)'};flex:none"></span>
          <div style="flex:1;min-width:140px">
            <div style="font-size:13px;font-weight:600;font-family:'IBM Plex Mono',monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(name)}${nEnv ? ` <span style="font-weight:400;font-size:10px;color:var(--tx3);background:var(--bg3);border-radius:5px;padding:1px 6px">${nEnv} env</span>` : ''}</div>
            <div style="font-size:11px;color:var(--tx3);font-family:'IBM Plex Mono',monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(conf.type)} · ${esc(conf.target) || '(sin destino)'}</div>
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex:none">
            <button class="la-btn" data-action="testMcp" data-name="${esc(name)}" ${tRes?.loading ? 'disabled' : ''} aria-label="Probar conexión con ${esc(name)}" title="Probar conexión y listar tools" style="height:26px;padding:0 9px;font-size:11.5px">
              ${tRes?.loading ? 'Probando…' : 'Probar'}
            </button>
            <button data-action="editMcp" data-name="${esc(name)}" aria-label="Editar ${esc(name)}" title="Ver / editar configuración" style="width:28px;height:28px;border:none;background:transparent;color:${editing ? 'var(--ac)' : 'var(--tx3)'};border-radius:7px;cursor:pointer;display:flex;align-items:center;justify-content:center;flex:none">
              <svg class="svg-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3l4 4L8 20l-5 1 1-5z"></path></svg>
            </button>
            <button data-action="toggleMcp" data-name="${esc(name)}" role="switch" aria-checked="${on}" aria-label="Activar ${esc(name)}" title="${on ? 'Activo: sus tools se ofrecen al modelo' : 'Inactivo'}" style="width:36px;height:21px;border-radius:999px;border:none;cursor:pointer;background:${on ? 'var(--ac)' : 'var(--bg3)'};position:relative;transition:background .15s;flex:none">
              <span style="position:absolute;top:2.5px;left:${on ? '17.5px' : '2.5px'};width:16px;height:16px;border-radius:50%;background:#fff;transition:left .15s"></span>
            </button>
            <button data-action="delMcp" data-name="${esc(name)}" aria-label="Quitar ${esc(name)}" title="Quitar del mcp.json" style="width:28px;height:28px;border:none;background:transparent;color:var(--tx3);border-radius:7px;cursor:pointer;display:flex;align-items:center;justify-content:center;flex:none">
              <svg class="svg-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13M9 7V4h6v3"></path></svg>
            </button>
          </div>
        </div>
        ${tRes && !tRes.loading ? `
          <div role="status" style="border-top:1px solid var(--bd);padding:8px 12px;font-size:11.5px;background:${tRes.ok ? 'rgba(76,175,130,.08)' : 'var(--errbg)'};color:${tRes.ok ? 'var(--ok)' : 'var(--err)'}">
            ${tRes.ok ? `
              <div style="font-weight:600">✓ Conexión exitosa · ${toolNames.length} tool${toolNames.length === 1 ? '' : 's'}</div>
              ${toolNames.length ? `<div style="margin-top:4px;font-family:'IBM Plex Mono',monospace;font-size:11px;color:var(--tx2);display:flex;flex-wrap:wrap;gap:4px">${toolNames.map(tn => `<span style="background:var(--bg1);border:1px solid var(--bd);border-radius:5px;padding:1px 6px">${esc(tn)}</span>`).join('')}</div>` : ''}
            ` : `
              <div>✕ Error al probar: ${esc(tRes.error || 'No se pudo conectar')}</div>
            `}
          </div>
        ` : ''}
        ${editing ? renderMcpForm(true) : ''}
      </div>`;
    }).join('') || '<div style="font-size:13px;color:var(--tx3);padding:8px 0">No hay MCPs configurados en este perfil.</div>'}
    ${state.mcpAdding ? `
      <div style="border:1px solid var(--ac);border-radius:10px;background:var(--bg2);overflow:hidden">
        <div style="padding:10px 12px;font-size:12px;font-weight:600;color:var(--tx2)">Nuevo servidor MCP</div>
        ${renderMcpForm(false)}
      </div>
    ` : `
      <button data-action="openAddMcp" style="align-self:flex-start;display:flex;align-items:center;gap:7px;height:34px;padding:0 14px;border:1px dashed var(--bd2);border-radius:10px;background:transparent;color:var(--tx2);font-family:inherit;font-size:12.5px;font-weight:600;cursor:pointer">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"></path></svg>
        Agregar servidor
      </button>
    `}
    <div style="font-size:11px;color:var(--tx2);line-height:1.5;background:var(--acbg);border-radius:8px;padding:9px 11px">💡 Los servidores activos aquí se suman al chat aunque apagues las tools locales (Web/Vault/Files/HTML). Usa un modelo con soporte de tools (Ollama o llama.cpp).</div>
  </div>`;
}

function calcMemChars(entries) {
  const clean = (entries || []).map(e => String(e || '').trim()).filter(Boolean);
  return clean.length ? clean.join('\n§\n').length + 1 : 0;
}

function renderStatusBadge(st) {
  if (st.loading) return `<span class="la-badge la-badge-muted">Cargando…</span>`;
  if (st.saving) return `<span class="la-badge la-badge-muted">Guardando…</span>`;
  if (st.saved) return `<span class="la-badge la-badge-ok">✓ Guardado</span>`;
  if (st.dirty) return `<span class="la-badge la-badge-warn">Sin guardar</span>`;
  return '';
}

function renderErrorBox(err, retryAction, extraAttr = '') {
  if (!err) return '';
  const msg = typeof err === 'string' ? err : (err.detail || err.message || 'Error inesperado');
  return `
  <div role="alert" style="border:1px solid var(--err);background:var(--errbg);color:var(--err);border-radius:9px;padding:9px 12px;font-size:12px;display:flex;align-items:center;gap:10px;flex-wrap:wrap">
    <span style="flex:1;min-width:160px">${esc(msg)}</span>
    ${retryAction ? `<button class="la-btn" data-action="${esc(retryAction)}" ${extraAttr} style="height:26px;padding:0 10px;border-color:var(--err);color:var(--err)">Reintentar</button>` : ''}
  </div>`;
}

function renderLegacyNotice(what) {
  return `<div role="note" style="font-size:12px;color:var(--tx3);line-height:1.5;border:1px dashed var(--bd2);border-radius:9px;padding:10px 12px">Sin perfil activo (modo legacy): para editar ${esc(what)} elige o crea un perfil en el selector de la barra superior.</div>`;
}

// GET /api/memory/store → {server, entries:[...]}: cada entrada es lo que devuelve mcp-memory
// (memory_recent/memory_search), típicamente {id, content, namespace, tags, created_at}.
function storeItemId(item) {
  if (!item || typeof item !== 'object') return '';
  return String(item.id ?? item._id ?? item.memory_id ?? '');
}

function storeItemText(item) {
  if (item == null) return '';
  if (typeof item !== 'object') return String(item);
  return item.content ?? item.text ?? item.memory ?? item.value ?? item.summary ?? JSON.stringify(item);
}

function renderMemFileCard(target, filename, subtitle) {
  const f = state.memFiles[target];
  const used = f.dirty ? calcMemChars(f.draftEntries) : (f.chars ?? calcMemChars(f.draftEntries));
  const limit = f.limit || (target === 'user' ? 1375 : 2200);
  const over = used > limit;
  const hasSep = f.draftEntries.some(e => e.includes('§')) || (f.newEntry || '').includes('§');
  const ratioCls = over ? 'la-badge-err' : used > limit * 0.85 ? 'la-badge-warn' : 'la-badge-muted';

  return `
  <div class="la-card">
    <div class="la-card-hd" style="border-bottom:1px solid var(--bd)">
      <div style="flex:1;min-width:150px">
        <div style="font-size:13px;font-weight:600;font-family:'IBM Plex Mono',monospace">${esc(filename)}</div>
        <div style="font-size:11.5px;color:var(--tx3)">${esc(subtitle)}</div>
      </div>
      <span id="mem-count-${target}" class="la-badge ${ratioCls}">${used} / ${limit} car.</span>
      ${renderStatusBadge({ loading: state.memFiles.loading, saving: f.saving, saved: f.saved, dirty: f.dirty })}
    </div>
    <div style="padding:12px;display:flex;flex-direction:column;gap:10px;background:var(--bg1)">
      ${state.memFiles.loading ? `
        <div style="font-size:12px;color:var(--tx3)">Cargando entradas…</div>
      ` : state.memFiles.error ? `
        ${renderErrorBox(state.memFiles.error.status === 404 ? 'Endpoint /api/memory/files no disponible en el servidor (404).' : state.memFiles.error, 'reloadMemFiles')}
      ` : `
        ${f.draftEntries.length ? f.draftEntries.map((entry, idx) => `
          <div style="display:flex;gap:6px;align-items:flex-start">
            <textarea data-input="memEntry" data-target="${target}" data-idx="${idx}" rows="2" aria-label="Entrada ${idx + 1} de ${esc(filename)}" style="flex:1;border:1px solid ${entry.includes('§') ? 'var(--err)' : 'var(--bd)'};border-radius:8px;background:var(--bg2);color:var(--tx);font-size:12.5px;line-height:1.45;padding:7px 9px;resize:vertical">${esc(entry)}</textarea>
            <button class="icon-btn" data-action="memRemoveEntry" data-target="${target}" data-idx="${idx}" aria-label="Eliminar entrada ${idx + 1}" title="Quitar entrada" style="width:30px;height:30px;border:1px solid var(--bd);border-radius:8px;background:transparent;color:var(--tx3);cursor:pointer;display:flex;align-items:center;justify-content:center;flex:none">✕</button>
          </div>
        `).join('') : `
          <div style="font-size:12px;color:var(--tx3);padding:6px 0">Sin entradas en ${esc(filename)} todavía.</div>
        `}
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
          <input data-input="memNew" data-target="${target}" value="${esc(f.newEntry)}" placeholder="Agregar entrada nueva (sin §)…" aria-label="Nueva entrada para ${esc(filename)}" style="flex:1;min-width:160px;height:34px;border:1px solid var(--bd);border-radius:8px;background:var(--bg2);color:var(--tx);font-size:12.5px;padding:0 10px">
          <button class="la-btn" data-action="memAddEntry" data-target="${target}" style="height:34px">+ Agregar</button>
        </div>
        ${hasSep ? `<div style="font-size:11.5px;color:var(--err)">Las entradas no pueden contener el separador §.</div>` : ''}
        ${over ? `<div style="font-size:11.5px;color:var(--err)">⚠️ Excede el límite de ${limit} caracteres; reduce o elimina entradas antes de guardar.</div>` : ''}
        ${renderErrorBox(f.error)}
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <button class="la-btn la-btn-primary" data-action="saveMemFile" data-target="${target}" ${f.saving || hasSep || over ? 'disabled' : ''}>${f.saving ? 'Guardando…' : 'Guardar'}</button>
          ${f.dirty ? `<button class="la-btn" data-action="discardMemFile" data-target="${target}">Descartar</button>` : ''}
        </div>
      `}
    </div>
  </div>`;
}

function renderAgentAlma() {
  const s = state.soulState;
  const a = state.agentsMd;
  const agentsChars = a.dirty ? a.draft.trim().length : (a.chars ?? a.draft.trim().length);
  const agentsLimit = a.limit || 8000;
  const agentsOver = a.dirty ? agentsChars > agentsLimit : (a.overLimit || agentsChars > agentsLimit);
  const traces = state.traces || [];

  return `
  <div style="display:flex;flex-direction:column;gap:14px">
    <div class="la-card">
      <div class="la-card-hd" style="border-bottom:1px solid var(--bd)">
        <div style="flex:1;min-width:140px">
          <div style="font-size:13px;font-weight:600;font-family:'IBM Plex Mono',monospace">SOUL.md</div>
          <div style="font-size:11.5px;color:var(--tx3)">Quién es el agente (identidad, tono, límites)</div>
        </div>
        <span id="soul-count" class="la-badge la-badge-muted">${state.soulDraft.length} car.</span>
        ${renderStatusBadge(s)}
      </div>
      <div style="padding:12px;display:flex;flex-direction:column;gap:10px;background:var(--bg1)">
        ${s.loading ? `<div style="font-size:12px;color:var(--tx3)">Cargando SOUL.md…</div>` :
          s.error ? renderErrorBox(s.error, 'reloadSoul') : `
          <textarea data-input="soul" rows="6" aria-label="Contenido de SOUL.md" placeholder="Describe la identidad, tono y reglas del agente…" style="width:100%;border:1px solid var(--bd);border-radius:8px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;line-height:1.55;padding:10px;resize:vertical">${esc(state.soulDraft)}</textarea>
          ${!state.soulDraft.trim() ? `<div style="font-size:11.5px;color:var(--tx3)">SOUL.md vacío — el agente usará instrucciones por defecto.</div>` : ''}
          <div style="display:flex;gap:8px;align-items:center">
            <button class="la-btn la-btn-primary" data-action="saveSoul" ${s.saving ? 'disabled' : ''}>${s.saving ? 'Guardando…' : 'Guardar'}</button>
            ${s.dirty ? `<button class="la-btn" data-action="discardSoul">Descartar</button>` : ''}
          </div>
        `}
      </div>
    </div>

    ${renderMemFileCard('user', 'USER.md', 'Quién eres tú y tu contexto (entradas separadas por §)')}

    <div class="la-card">
      <div class="la-card-hd" style="border-bottom:1px solid var(--bd)">
        <div style="flex:1;min-width:140px">
          <div style="font-size:13px;font-weight:600;font-family:'IBM Plex Mono',monospace">AGENTS.md</div>
          <div style="font-size:11.5px;color:var(--tx3)">Cómo trabaja (procedimientos y flujos, opcional)</div>
        </div>
        <span id="agents-count" class="la-badge ${agentsOver ? 'la-badge-err' : 'la-badge-muted'}">${agentsChars} / ${agentsLimit} car.</span>
        ${renderStatusBadge(a)}
      </div>
      <div style="padding:12px;display:flex;flex-direction:column;gap:10px;background:var(--bg1)">
        ${a.loading ? `<div style="font-size:12px;color:var(--tx3)">Cargando AGENTS.md…</div>` :
          a.error ? renderErrorBox(a.error.status === 404 ? 'Endpoint /api/agents-md no disponible en el servidor (404).' : a.error, 'reloadAgentsMd') : `
          <div id="agents-over-warn" style="display:${agentsOver ? 'block' : 'none'};border:1px solid var(--cn);background:rgba(232,179,104,.12);color:var(--cn);border-radius:8px;padding:8px 10px;font-size:12px">
            ⚠️ Supera el límite de ${agentsLimit} caracteres: al inyectarlo en el prompt se truncará el exceso.
          </div>
          <textarea data-input="agents" rows="6" aria-label="Contenido de AGENTS.md" placeholder="Opcional: flujos de trabajo, convenciones o pasos que el agente debe seguir…" style="width:100%;border:1px solid ${agentsOver ? 'var(--cn)' : 'var(--bd)'};border-radius:8px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;line-height:1.55;padding:10px;resize:vertical">${esc(a.draft)}</textarea>
          ${!a.draft.trim() ? `<div style="font-size:11.5px;color:var(--tx3)">Sin AGENTS.md configurado (opcional, cero costo de contexto).</div>` : ''}
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <button class="la-btn la-btn-primary" data-action="saveAgentsMd" ${a.saving ? 'disabled' : ''}>${a.saving ? 'Guardando…' : 'Guardar'}</button>
            ${a.dirty ? `<button class="la-btn" data-action="discardAgentsMd">Descartar</button>` : ''}
            <button class="la-btn la-btn-danger" data-action="confirmDeleteAgentsMd" ${a.saving || (!a.content && !a.draft) ? 'disabled' : ''} style="margin-left:auto">Borrar</button>
          </div>
        `}
      </div>
    </div>

    <div class="la-card">
      <div class="la-card-hd">
        <div style="flex:1;min-width:0">
          <div style="font-size:13px;font-weight:500;font-family:'IBM Plex Mono',monospace">trace.jsonl</div>
          <div style="font-size:11.5px;color:var(--tx3)">Últimos turnos registrados del perfil</div>
        </div>
        <button class="la-btn" data-action="toggleTraces">${state.tracesOpen ? 'Ocultar' : 'Ver recientes'}</button>
      </div>
      ${state.tracesOpen ? `
        <div style="border-top:1px solid var(--bd);max-height:220px;overflow-y:auto;padding:8px 12px;background:var(--bg1);display:flex;flex-direction:column;gap:6px">
          ${traces.length ? traces.slice().reverse().map(t => `
            <div style="font-size:11.5px;padding:6px 8px;border:1px solid var(--bd);border-radius:7px;background:var(--bg2)">
              <div style="display:flex;gap:8px;font-family:'IBM Plex Mono',monospace;color:var(--tx3);font-size:10.5px;flex-wrap:wrap">
                <span>${esc(t.ts || '')}</span>
                <span style="color:var(--tx2)">${esc(t.model || '')}</span>
                <span>${esc(t.secs ?? 0)}s · ${esc(t.tps ?? 0)} tok/s</span>
                ${t.error ? `<span style="color:var(--err)">error</span>` : ''}
              </div>
              <div style="color:var(--tx);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(t.prompt || '')}</div>
              ${(t.tools || []).length ? `<div style="color:var(--ac);font-family:'IBM Plex Mono',monospace;font-size:10.5px;margin-top:2px">🛠 ${(t.tools || []).map(x => esc(x.tool)).join(', ')}</div>` : ''}
            </div>
          `).join('') : '<div style="font-size:12px;color:var(--tx3)">Sin trazas registradas todavía.</div>'}
        </div>
      ` : ''}
    </div>
  </div>`;
}

function renderAgentMemoria() {
  const pc = state.profileConfig;
  const backend = pc.data?.memory_backend === 'mcp' ? 'mcp' : 'file';
  const autoExt = !!pc.data?.memory_auto_extract;
  const ms = state.memStore;

  return `
  <div style="display:flex;flex-direction:column;gap:14px">
    <div class="la-card">
      <div class="la-card-hd" style="border-bottom:1px solid var(--bd)">
        <div style="flex:1">
          <div style="font-size:13px;font-weight:600">Configuración de memoria</div>
          <div style="font-size:11.5px;color:var(--tx3)">Preferencias en <code style="font-family:'IBM Plex Mono',monospace">profile.yaml</code></div>
        </div>
        ${renderStatusBadge({ loading: pc.loading, saving: pc.saving, saved: pc.saved })}
      </div>
      <div style="padding:12px;display:flex;flex-direction:column;gap:12px;background:var(--bg1)">
        ${!state.profile ? renderLegacyNotice('la configuración de memoria') :
          pc.loading ? `<div role="status" style="font-size:12px;color:var(--tx3)">Cargando configuración del perfil…</div>` :
          pc.error ? renderErrorBox(pc.error.status === 404 ? 'Endpoint /api/profile/config no disponible en el servidor (404).' : pc.error, 'reloadProfileConfig') : `
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
            <div style="flex:1;min-width:160px">
              <div style="font-size:13px;font-weight:500;color:var(--tx)">Backend de memoria</div>
              <div style="font-size:11.5px;color:var(--tx3)">Archivo local (MEMORY.md) o servidor MCP</div>
            </div>
            <div role="group" aria-label="Backend de memoria" style="display:flex;border:1px solid var(--bd);border-radius:8px;overflow:hidden">
              <button data-action="setMemBackend" data-val="file" aria-pressed="${backend === 'file'}" ${pc.saving ? 'disabled' : ''} style="height:30px;padding:0 12px;border:none;background:${backend === 'file' ? 'var(--acbg)' : 'transparent'};color:${backend === 'file' ? 'var(--ac)' : 'var(--tx3)'};font-size:12px;font-weight:600;cursor:pointer">file</button>
              <button data-action="setMemBackend" data-val="mcp" aria-pressed="${backend === 'mcp'}" ${pc.saving ? 'disabled' : ''} style="height:30px;padding:0 12px;border:none;border-left:1px solid var(--bd);background:${backend === 'mcp' ? 'var(--acbg)' : 'transparent'};color:${backend === 'mcp' ? 'var(--ac)' : 'var(--tx3)'};font-size:12px;font-weight:600;cursor:pointer">mcp</button>
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:10px">
            <div style="flex:1">
              <div style="font-size:13px;font-weight:500;color:var(--tx)">Auto-extraer memoria</div>
              <div style="font-size:11.5px;color:var(--tx3)">Extrae hechos relevantes automáticamente al cerrar turnos.</div>
            </div>
            <button data-action="toggleAutoExtract" role="switch" aria-checked="${autoExt}" aria-label="Auto-extraer memoria" ${pc.saving ? 'disabled' : ''} class="la-switch" style="background:${autoExt ? 'var(--ac)' : 'var(--bg3)'}">
              <span class="la-switch-knob" style="left:${autoExt ? '17.5px' : '2.5px'}"></span>
            </button>
          </div>
        `}
      </div>
    </div>

    ${renderMemFileCard('memory', 'MEMORY.md', 'Notas persistentes del agente (entradas separadas por §)')}

    <div class="la-card">
      <div class="la-card-hd" style="border-bottom:1px solid var(--bd)">
        <div style="flex:1;min-width:150px">
          <div style="font-size:13px;font-weight:600">Explorador del store MCP</div>
          <div style="font-size:11.5px;color:var(--tx3)">Recuerdos indexados en el servidor mcp-memory del perfil${ms.server ? ` · <code style="font-family:'IBM Plex Mono',monospace">${esc(ms.server)}</code>` : ''}</div>
        </div>
        <button class="la-btn" data-action="exportMemStore" ${ms.exporting || ms.notConfigured ? 'disabled' : ''} title="Descargar como JSONL">
          ${ms.exporting ? 'Exportando…' : 'Exportar'}
        </button>
      </div>
      <div style="padding:12px;display:flex;flex-direction:column;gap:10px;background:var(--bg1)">
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <input data-input="memStoreQuery" value="${esc(ms.query)}" placeholder="Buscar recuerdos…" aria-label="Buscar en el store de memoria" style="flex:1;min-width:160px;height:34px;border:1px solid var(--bd);border-radius:8px;background:var(--bg2);color:var(--tx);font-size:12.5px;padding:0 10px">
          <button class="la-btn" data-action="searchMemStore" style="height:34px">Buscar</button>
          ${ms.query ? `<button class="la-btn" data-action="clearMemStoreQuery" style="height:34px">Limpiar</button>` : ''}
        </div>
        ${ms.loading ? `<div role="status" style="font-size:12px;color:var(--tx3)">${ms.query ? 'Buscando recuerdos…' : 'Cargando recuerdos…'}</div>` :
          ms.notConfigured ? `
            <div style="padding:14px 12px;border:1px dashed var(--bd2);border-radius:9px;font-size:12.5px;color:var(--tx3);text-align:center">
              Este perfil no tiene memoria MCP
            </div>
          ` : ms.error ? renderErrorBox(ms.error, 'searchMemStore') :
          !ms.entries.length ? `
            <div style="font-size:12px;color:var(--tx3);padding:8px 0">
              ${ms.query ? `Sin resultados para "${esc(ms.query)}".` : 'El store de memoria está vacío.'}
            </div>
          ` : `
            <div style="display:flex;flex-direction:column;gap:6px;max-height:280px;overflow-y:auto">
              ${ms.entries.map(item => {
                const id = storeItemId(item);
                const text = storeItemText(item);
                const tags = Array.isArray(item?.tags) ? item.tags.join(', ') : (item?.tags || '');
                const meta = [item?.namespace, tags, item?.created_at || item?.updated_at || item?.ts]
                  .filter(Boolean).map(String).join(' · ');
                return `
                <div style="display:flex;align-items:flex-start;gap:8px;padding:8px 10px;border:1px solid var(--bd);border-radius:8px;background:var(--bg2)">
                  <div style="flex:1;min-width:0">
                    <div style="font-size:12.5px;color:var(--tx);line-height:1.45;word-break:break-word">${esc(text)}</div>
                    ${meta ? `<div style="font-size:10.5px;color:var(--tx3);font-family:'IBM Plex Mono',monospace;margin-top:3px">${esc(meta)}</div>` : ''}
                  </div>
                  <button class="icon-btn" data-action="confirmDeleteStoreMem" data-id="${esc(String(id))}" ${id ? '' : 'disabled'} aria-label="Borrar recuerdo" title="${id ? 'Borrar del store' : 'Sin ID'}" style="width:28px;height:28px;border:1px solid var(--bd);border-radius:7px;background:transparent;color:var(--err);cursor:${id ? 'pointer' : 'default'};display:flex;align-items:center;justify-content:center;flex:none">✕</button>
                </div>`;
              }).join('')}
            </div>
          `}
      </div>
    </div>
  </div>`;
}

function renderAgentTools() {
  const ts = state.toolsState;
  const groups = {};
  for (const t of ts.tools) {
    const src = t.source || 'local';
    (groups[src] = groups[src] || []).push(t);
  }
  const sources = Object.keys(groups).sort((a, b) => {
    if (a === 'local') return -1;
    if (b === 'local') return 1;
    return a.localeCompare(b);
  });

  const readOnly = !state.profile;
  // no se deshabilita durante el guardado: saveTools() encola, y un botón deshabilitado
  // perdería el foco de teclado tras el re-render
  const lock = readOnly ? 'disabled' : '';
  const mcpErrors = Object.entries(ts.errors || {});
  const enabledTotal = ts.tools.filter(t => t.enabled).length;

  return `
  <div style="display:flex;flex-direction:column;gap:12px">
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      <div style="flex:1;min-width:180px;font-size:12.5px;color:var(--tx3);line-height:1.5">Tools que el modelo puede usar en este perfil (<code style="font-family:'IBM Plex Mono',monospace">tools_allowed</code> del profile.yaml).
        ${ts.loaded && !ts.error ? (ts.restricted ? ` Restringido: ${enabledTotal} de ${ts.tools.length} activas.` : ' Sin restricción: todas activas.') : ''}</div>
      ${renderStatusBadge({ loading: ts.loading, saving: ts.saving, saved: ts.saved })}
      ${sources.length && !ts.loading ? `
        <button class="la-btn" data-action="toolAll" ${lock} style="height:26px;padding:0 9px;font-size:11.5px">Todas</button>
        <button class="la-btn" data-action="toolNone" ${lock} style="height:26px;padding:0 9px;font-size:11.5px">Ninguna</button>
        <button class="la-btn" data-action="reloadTools" ${ts.saving ? 'disabled' : ''} aria-label="Recargar catálogo de tools" title="Recargar" style="height:26px;padding:0 9px;font-size:11.5px">↻</button>
      ` : ''}
    </div>
    ${readOnly ? renderLegacyNotice('las tools permitidas') : ''}
    ${ts.loaded && ts.error && ts.tools.length ? renderErrorBox(ts.error) : ''}
    ${mcpErrors.length && !ts.loading ? `
      <div role="alert" style="border:1px solid var(--cn);background:rgba(232,179,104,.12);color:var(--cn);border-radius:9px;padding:8px 12px;font-size:12px;line-height:1.5">
        ${mcpErrors.map(([srv, err]) => `<div>⚠️ MCP <strong>${esc(srv === '*' ? 'todos' : srv)}</strong> no respondió: ${esc(err)}. Sus tools no se listan; las ya permitidas se conservan al guardar.</div>`).join('')}
      </div>
    ` : ''}
    ${ts.loading ? `<div role="status" style="font-size:12px;color:var(--tx3)">Cargando catálogo de tools (conecta los MCP del perfil, puede tardar)…</div>` :
      ts.error && !ts.tools.length ? renderErrorBox(ts.error.status === 404 ? 'Endpoint /api/tools no disponible en el servidor (404).' : ts.error, 'reloadTools') :
      !sources.length ? `<div style="font-size:12.5px;color:var(--tx3);padding:8px 0">No hay tools declaradas para este perfil.</div>` :
      sources.map(src => {
        const list = groups[src];
        const activeCount = list.filter(t => t.enabled).length;
        const label = src === 'local' ? 'Tools locales' : (src.startsWith('mcp:') ? `MCP · ${src.slice(4)}` : src);
        return `
        <div class="la-card">
          <div class="la-card-hd" style="border-bottom:1px solid var(--bd)">
            <span style="font-size:12.5px;font-weight:600;color:var(--tx)">${esc(label)}</span>
            <span class="la-badge la-badge-muted">${activeCount}/${list.length}</span>
            <div style="margin-left:auto;display:flex;gap:6px">
              <button class="la-btn" data-action="toolGroupAll" data-source="${esc(src)}" ${lock} aria-label="Activar todas las tools de ${esc(label)}" style="height:26px;padding:0 9px;font-size:11.5px">Todas</button>
              <button class="la-btn" data-action="toolGroupNone" data-source="${esc(src)}" ${lock} aria-label="Desactivar todas las tools de ${esc(label)}" style="height:26px;padding:0 9px;font-size:11.5px">Ninguna</button>
            </div>
          </div>
          <div style="background:var(--bg1);display:flex;flex-direction:column">
            ${list.map((t, i) => `
              <div style="display:flex;align-items:center;gap:10px;padding:9px 12px;${i > 0 ? 'border-top:1px solid var(--bd);' : ''}">
                <div style="flex:1;min-width:0">
                  <div style="font-size:12.5px;font-weight:600;font-family:'IBM Plex Mono',monospace;color:var(--tx);word-break:break-word">${esc(t.name)}${t.available === false ? ' <span class="la-badge la-badge-warn" title="El servidor MCP no respondió; la tool sigue permitida">no disponible</span>' : ''}</div>
                  ${t.description ? `<div style="font-size:11.5px;color:var(--tx3);line-height:1.4;margin-top:2px">${esc(t.description)}</div>` : ''}
                </div>
                <button data-action="toggleTool" data-name="${esc(t.name)}" role="switch" aria-checked="${!!t.enabled}" aria-label="Habilitar tool ${esc(t.name)}" ${lock} class="la-switch" style="background:${t.enabled ? 'var(--ac)' : 'var(--bg3)'};${readOnly ? 'opacity:.5;cursor:default' : ''}">
                  <span class="la-switch-knob" style="left:${t.enabled ? '17.5px' : '2.5px'}"></span>
                </button>
              </div>
            `).join('')}
          </div>
        </div>`;
      }).join('')}
  </div>`;
}

function renderCfgTg() {
  return `
  <div style="display:flex;flex-direction:column;gap:12px">
    <div style="font-size:12px;color:var(--tx3);line-height:1.55;border:1px solid var(--bd);border-radius:10px;background:var(--bg1);padding:10px 12px">El bot de Telegram se configura con variables de entorno y se arranca con <code style="font-family:'IBM Plex Mono',monospace;font-size:11px;background:var(--bg3);border-radius:5px;padding:1px 5px">run-bot.sh</code>. Desde la web se muestra el estado de solo lectura.</div>
    <label style="display:block">
      <span style="display:block;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:6px">Bot token</span>
      <input value="${esc(state.cfg.tgToken || '')}" readonly style="width:100%;height:36px;border:1px solid var(--bd);border-radius:9px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;padding:0 10px">
    </label>
    <label style="display:block">
      <span style="display:block;font-size:13px;font-weight:500;color:var(--tx2);margin-bottom:6px">Chat IDs permitidos</span>
      <input value="${esc(state.cfg.tgChats || '')}" readonly style="width:100%;height:36px;border:1px solid var(--bd);border-radius:9px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:12.5px;padding:0 10px">
    </label>
  </div>`;
}

function renderModal() {
  const m = state.modal;
  if (!m) return '';
  const isProfileForm = m.kind === 'profile-create' || m.kind === 'profile-rename';
  const nameVal = (m.name || '').trim();
  const nameInvalid = isProfileForm && nameVal.length > 0 && !PROFILE_NAME_RE.test(nameVal);
  const typedOk = !m.requireText || (m.typed || '').trim().toLowerCase() === m.requireText;
  const canSubmit = isProfileForm ? PROFILE_NAME_RE.test(nameVal) && !m.busy : !m.busy && typedOk;
  const delCount = m.kind === 'delete-all' ? deleteAllCount(m.includeTelegram) : 0;

  return `
  <div>
    <div data-action="closeModal" style="position:absolute;inset:0;background:rgba(0,0,0,.5);z-index:100"></div>
    <div role="dialog" data-modal aria-modal="true" aria-label="${esc(m.title)}" style="position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);width:420px;max-width:92vw;background:var(--bg1);border:1px solid var(--bd);border-radius:14px;z-index:110;box-shadow:var(--shadow);animation:lcInModal .15s ease;overflow:hidden">
      <div style="padding:16px 20px 10px;font-size:15px;font-weight:600;color:var(--tx)">${esc(m.title)}</div>
      <div style="padding:0 20px 16px;font-size:13.5px;line-height:1.55;color:var(--tx2);display:flex;flex-direction:column;gap:12px">
        ${m.body ? `<p style="margin:0">${esc(m.body)}</p>` : ''}
        ${m.kind === 'delete-all' ? `
          <div role="alert" style="border:1px solid var(--err);background:var(--errbg);border-radius:10px;padding:10px 12px;color:var(--tx)">
            Se borrarán <strong id="modal-del-count">${delCount} chat${delCount === 1 ? '' : 's'}</strong> del perfil <strong>${esc(m.profileLabel)}</strong> de forma permanente. No se puede deshacer.
          </div>
          <p style="margin:0">Los chats de otros perfiles no se tocan. Los chats incógnito abiertos también se cierran.</p>
        ` : ''}
        ${isProfileForm ? `
          <label style="display:block">
            <span style="display:block;font-size:12px;font-weight:600;color:var(--tx2);margin-bottom:5px">${m.kind === 'profile-rename' ? 'Nuevo nombre del perfil' : 'Nombre del perfil'}</span>
            <input id="modal-profile-name" data-input="modalProfileName" value="${esc(m.name || '')}" placeholder="p. ej. estudio-2" aria-describedby="modal-profile-hint" style="width:100%;height:36px;border:1px solid ${nameInvalid ? 'var(--err)' : 'var(--bd)'};border-radius:8px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:13px;padding:0 10px">
            <span id="modal-profile-hint" style="display:block;font-size:11px;color:${nameInvalid ? 'var(--err)' : 'var(--tx3)'};margin-top:4px">Minúsculas, números, guion y guion bajo (1–32 caracteres).</span>
          </label>
          ${m.kind === 'profile-create' ? `
            <label style="display:block">
              <span style="display:block;font-size:12px;font-weight:600;color:var(--tx2);margin-bottom:5px">Inicializar desde</span>
              <select data-input="modalProfileClone" style="width:100%;height:36px;border:1px solid var(--bd);border-radius:8px;background:var(--bg2);color:var(--tx);font-size:13px;padding:0 10px">
                <option value="" ${!m.cloneFrom ? 'selected' : ''}>Perfil vacío</option>
                ${state.profiles.map(p => `<option value="${esc(p.name)}" ${m.cloneFrom === p.name ? 'selected' : ''}>Clonar "${esc(p.display_name || p.name)}" (${esc(p.name)})</option>`).join('')}
              </select>
            </label>
          ` : ''}
          ${m.error ? `<div role="alert" style="font-size:12px;color:var(--err);background:var(--errbg);border:1px solid var(--err);border-radius:8px;padding:8px 10px">${esc(m.error)}</div>` : ''}
        ` : ''}
        ${m.includeTelegramToggle ? `
          <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--tx2);cursor:pointer">
            <input type="checkbox" data-input="modalTg" ${m.includeTelegram ? 'checked' : ''} style="accent-color:var(--ac)">
            Incluir también la conversación de Telegram
          </label>
        ` : ''}
        ${m.requireText ? `
          <label style="display:block">
            <span style="display:block;font-size:12px;font-weight:600;color:var(--tx2);margin-bottom:5px">Escribe <code style="font-family:'IBM Plex Mono',monospace;color:var(--err)">${esc(m.requireText)}</code> para confirmar</span>
            <input id="modal-typed" data-input="modalTyped" value="${esc(m.typed || '')}" autocomplete="off" autocapitalize="off" spellcheck="false" aria-label="Escribe ${esc(m.requireText)} para confirmar" style="width:100%;height:36px;border:1px solid var(--bd);border-radius:8px;background:var(--bg2);color:var(--tx);font-family:'IBM Plex Mono',monospace;font-size:13px;padding:0 10px">
          </label>
        ` : ''}
      </div>
      <div style="padding:12px 20px;border-top:1px solid var(--bd);display:flex;justify-content:flex-end;gap:8px;background:var(--bg2)">
        ${m.kind !== 'alert' ? `<button data-action="closeModal" style="height:34px;padding:0 14px;border:1px solid var(--bd);border-radius:8px;background:transparent;color:var(--tx2);font-family:inherit;font-size:13px;cursor:pointer">Cancelar</button>` : ''}
        <button data-action="confirmModal" ${canSubmit ? '' : 'disabled'} style="height:34px;padding:0 16px;border:none;border-radius:8px;background:${m.danger ? 'var(--err)' : 'var(--ac)'};color:#fff;font-family:inherit;font-size:13px;font-weight:600;cursor:${canSubmit ? 'pointer' : 'default'};opacity:${canSubmit ? '1' : '.5'}">${m.busy ? 'Procesando…' : esc(m.kind === 'delete-all' ? `Borrar ${delCount} chat${delCount === 1 ? '' : 's'}` : (m.confirmLabel || 'Aceptar'))}</button>
      </div>
    </div>
  </div>`;
}

// ----------------------------------------------------------------- events
function attachEvents() {
  const root = $('#root');

  // clicks with data-action
  root.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const action = btn.dataset.action;
    const id = btn.dataset.id;
    const idx = btn.dataset.idx ? parseInt(btn.dataset.idx, 10) : null;
    switch (action) {
      case 'selectSpace': selectSpace(id); break;
      case 'newChat': newChat(); break;
      case 'newIncognito': newIncognito(); break;
      case 'saveIncognito': await saveIncognito(id); break;
      case 'clearChat': await clearChat(); break;
      case 'clearSearch': state.searchQuery = ''; render(); break;
      case 'confirmDeleteAll': confirmDeleteAll(); break;
      case 'closeModal': state.modal = null; render(); break;
      case 'confirmModal': await runModalConfirm(); break;
      case 'toggleCollapse': state.collapsedSb = !state.collapsedSb; savePrefs(); render(); break;
      case 'toggleProfileMenu':
        e.stopPropagation();
        state.profileMenu = !state.profileMenu;
        state.modelMenu = false;
        state.moreMenu = false;
        state.plusMenu = false;
        render();
        // refresca la lista (conteo de chats, perfiles creados fuera de la UI) sin bloquear el menú
        if (state.profileMenu && !state.profilesLoading) loadProfiles().then(() => { if (state.profileMenu) render(); });
        break;
      case 'selectProfile': await selectProfile(btn.dataset.name); break;
      case 'openCreateProfile': openCreateProfile(); break;
      case 'openRenameProfile': openRenameProfile(btn.dataset.name); break;
      case 'confirmDeleteProfile': confirmDeleteProfile(btn.dataset.name); break;
      case 'openCfg': state.cfgOpen = true; render(); break;
      case 'openCfgMcp': state.cfgOpen = true; state.cfgTab = 'mcp'; render(); break;
      case 'openCfgAgent':
        state.cfgOpen = true;
        state.cfgTab = 'alma';
        render();
        ensureAgentTabLoaded(state.cfgTab);
        break;
      case 'delMcp': delMcp(btn.dataset.name); break;
      case 'testMcp': await testMcp(btn.dataset.name); break;
      case 'openAddMcp': mcpFormReset(); state.mcpAdding = true; state.mcpEditing = null; render(); break;
      case 'editMcp': {
        const n = btn.dataset.name;
        if (state.mcpEditing === n) { state.mcpEditing = null; }
        else { mcpFormLoad(n); state.mcpEditing = n; state.mcpAdding = false; }
        render();
        break;
      }
      case 'cancelMcpForm': state.mcpEditing = null; state.mcpAdding = false; state.mcpError = null; render(); break;
      case 'saveMcpForm': await saveMcpForm(); break;
      case 'mcpType': state.mcpForm.type = btn.dataset.type; state.mcpError = null; render(); break;
      case 'mcpTogglePasteJson':
        state.mcpForm.showJson = !state.mcpForm.showJson;
        if (state.mcpForm.showJson && !state.mcpForm.jsonText) state.mcpForm.jsonText = JSON.stringify(mcpFormToConfig(), null, 2);
        render(); break;
      case 'mcpEnvAdd': state.mcpForm.env.push({ k: '', v: '', show: false }); render(); break;
      case 'mcpEnvDel': state.mcpForm.env.splice(+btn.dataset.idx, 1); render(); break;
      case 'mcpEnvShow': state.mcpForm.env[+btn.dataset.idx].show = !state.mcpForm.env[+btn.dataset.idx].show; render(); break;
      case 'closeCfg': state.cfgOpen = false; render(); break;
      case 'openMenu':
        e.stopPropagation();
        state.menuId = state.menuId === id ? null : id;
        render();
        break;
      case 'startRename':
        e.stopPropagation();
        state.renamingId = id;
        state.renameVal = sessionLabel(id, state.sessions[id]);
        state.menuId = null;
        render();
        setTimeout(() => $('[data-input="rename"]')?.focus(), 0);
        break;
      case 'deleteSpace': deleteSpace(id); break;
      case 'toggleModelMenu': {
        e.stopPropagation();
        const at = btn.dataset.at || 'header';
        state.modelMenu = !(state.modelMenu && state.modelMenuAt === at);
        state.modelMenuAt = at;
        state.moreMenu = false;
        state.profileMenu = false;
        state.plusMenu = false;
        render();
        break;
      }
      case 'togglePlus':
        e.stopPropagation();
        state.plusMenu = !state.plusMenu;
        state.plusSub = false;
        state.modelMenu = false; state.moreMenu = false; state.profileMenu = false;
        render();
        if (state.plusMenu) focusMenuItem(0);
        break;
      case 'togglePlusSub':
        e.stopPropagation();
        state.plusSub = !state.plusSub;
        render();
        if (state.plusSub) $('.la-sub-menu [role^="menuitem"]:not([disabled])')?.focus();
        break;
      case 'menuCap':
      case 'toggleCapPill':
        e.stopPropagation();
        // la píldora solo existe encendida: clic = apagar (se reactiva desde el menú +)
        if (action === 'toggleCapPill') state.caps[btn.dataset.k] = false;
        else state.caps[btn.dataset.k] = !state.caps[btn.dataset.k];
        state.capsTouched = true;
        savePrefs(); render();
        break;
      case 'pickFiles':
        closePlusMenu();
        $('#la-file-input')?.click();
        break;
      case 'captureScreen': closePlusMenu(); await captureScreen(); break;
      case 'removeAttachment': removeAttachment(id); break;
      case 'mic': await toggleRecording(); break;
      case 'cancelRec': stopRecording(true); break;
      case 'selectModel': await selectModel(btn.dataset.id); break;
      case 'toggleMore':
        e.stopPropagation();
        state.moreMenu = !state.moreMenu;
        state.modelMenu = false;
        state.profileMenu = false;
        state.plusMenu = false;
        render();
        break;
      case 'toggleTheme': state.theme = state.theme === 'dark' ? 'light' : 'dark'; savePrefs(); render(); break;
      case 'openAdv':
        state.advOpen = true;
        render();
        refreshSoulBaseline();
        break;
      case 'resetSoulOverride': {
        if (state.activeId) setSoulOverride(state.activeId, null);
        const ta = $('[data-input="sysprompt"]');
        if (ta) ta.value = state.sysPrompt;
        updateSoulOverrideDom();
        showToast('✓ Este chat vuelve a usar el SOUL.md del perfil');
        break;
      }
      case 'closeAdv': state.advOpen = false; render(); break;
      case 'resetAdv':
        state.temp = 0.4; state.topP = 0.9; state.maxTok = 8192; state.ctx = 'auto';
        savePrefs(); render();
        break;
      case 'toggleCap':
        state.caps[btn.dataset.k] = !state.caps[btn.dataset.k];
        state.capsTouched = true;
        savePrefs(); render();
        break;
      case 'send': sendMessage(); break;
      case 'stop': stopMessage(); break;
      case 'retryMsg': await retryMessage(idx); break;
      case 'compact': state.moreMenu = false; compactChat(); break;
      case 'toggleAutoCompact': state.autoCompact = !state.autoCompact; savePrefs(); render(); break;
      case 'suggest':
        state.draft = btn.dataset.text;
        render();
        sendMessage();
        break;
      case 'toggleThink':
        state.thinkOpen[idx] = !state.thinkOpen[idx];
        render();
        break;
      case 'toggleCalls':
        state.callsOpen = state.callsOpen === idx ? null : idx;
        render();
        break;
      case 'copyMsg':
        await copyText(idx);
        break;
      case 'copyCode':
        await navigator.clipboard.writeText(btn.dataset.copy || '');
        showToast('✓ Código copiado');
        break;
      case 'exportMd': exportChat('md'); break;
      case 'exportHtml': exportChat('html'); break;
      case 'copyChat': await copyChat(); break;
      case 'editMsg': editMessage(idx); break;
      case 'regenMsg': await regenMessage(idx); break;
      case 'cfgTab':
        state.cfgTab = btn.dataset.tab;
        render();
        ensureAgentTabLoaded(state.cfgTab);
        break;
      case 'setTheme':
        state.theme = btn.dataset.theme;
        savePrefs();
        render();
        break;
      case 'toggleEnter': state.enterSends = !state.enterSends; savePrefs(); render(); break;
      case 'toggleMeta': state.metaShow = !state.metaShow; savePrefs(); render(); break;
      case 'toggleMcp': toggleMcp(btn.dataset.name); break;
      case 'reloadSoul': await loadSoul(); break;
      case 'saveSoul': await saveSoul(); break;
      case 'discardSoul':
        state.soulDraft = state.sysPrompt;
        state.soulState.dirty = false;
        state.soulState.saved = false;
        render();
        break;
      case 'reloadMemFiles': await loadMemFiles(); break;
      case 'memAddEntry': addMemEntry(btn.dataset.target); break;
      case 'memRemoveEntry': removeMemEntry(btn.dataset.target, idx); break;
      case 'saveMemFile': await saveMemFile(btn.dataset.target); break;
      case 'discardMemFile': discardMemFile(btn.dataset.target); break;
      case 'reloadAgentsMd': await loadAgentsMd(); break;
      case 'saveAgentsMd': await saveAgentsMd(); break;
      case 'discardAgentsMd':
        state.agentsMd.draft = state.agentsMd.content;
        state.agentsMd.dirty = false;
        state.agentsMd.saved = false;
        render();
        break;
      case 'confirmDeleteAgentsMd': confirmDeleteAgentsMd(); break;
      case 'reloadProfileConfig': await loadProfileConfig(); break;
      case 'setMemBackend': await saveProfileConfig({ memory_backend: btn.dataset.val }); break;
      case 'toggleAutoExtract': await saveProfileConfig({ memory_auto_extract: !state.profileConfig.data?.memory_auto_extract }); break;
      case 'searchMemStore': await loadMemoryStore(); break;
      case 'clearMemStoreQuery':
        state.memStore.query = '';
        await loadMemoryStore();
        break;
      case 'exportMemStore': await exportMemoryStore(); break;
      case 'confirmDeleteStoreMem': confirmDeleteStoreMem(btn.dataset.id); break;
      case 'reloadTools': await loadTools(); break;
      case 'toggleTool': await toggleTool(btn.dataset.name); break;
      case 'toolGroupAll': await setToolGroup(btn.dataset.source, true); break;
      case 'toolGroupNone': await setToolGroup(btn.dataset.source, false); break;
      case 'toolAll': await setToolGroup('*', true); break;
      case 'toolNone': await setToolGroup('*', false); break;
      case 'toggleTraces': await toggleTraces(); break;
    }
  });

  // inputs
  root.addEventListener('input', (e) => {
    const t = e.target;
    const input = t.dataset.input;
    if (!input) return;
    switch (input) {
      case 'draft':
        state.draft = t.value;
        updateComposer();
        break;
      case 'search':
        state.searchQuery = t.value;
        render();
        setTimeout(() => {
          const el = $('#sb-search');
          if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
        }, 0);
        break;
      case 'modalTg':
        if (state.modal) {
          state.modal.includeTelegram = t.checked;
          if (state.modal.kind === 'delete-all') render(); // el conteo cambia
        }
        break;
      case 'modalTyped':
        if (state.modal) {
          state.modal.typed = t.value;
          updateTypedConfirmDom();
        }
        break;
      case 'modalProfileName':
        if (state.modal) {
          state.modal.name = t.value;
          state.modal.error = null;
          updateProfileModalDom();
        }
        break;
      case 'modalProfileClone':
        if (state.modal) state.modal.cloneFrom = t.value;
        break;
      case 'rename': state.renameVal = t.value; break;
      case 'temp': state.temp = parseFloat(t.value); savePrefs(); render(); break;
      case 'topp': state.topP = parseFloat(t.value); savePrefs(); render(); break;
      case 'maxtok': state.maxTok = parseInt(t.value, 10) || 0; savePrefs(); render(); break;
      case 'ctx': state.ctx = t.value; savePrefs(); render(); break;
      case 'sysprompt':
        if (state.activeId) setSoulOverride(state.activeId, t.value);
        updateSoulOverrideDom();
        break;
      case 'soul':
        state.soulDraft = t.value;
        state.soulState.dirty = state.soulDraft !== state.sysPrompt;
        state.soulState.saved = false;
        updateSoulCountDom();
        break;
      case 'agents':
        state.agentsMd.draft = t.value;
        state.agentsMd.dirty = state.agentsMd.draft !== state.agentsMd.content;
        state.agentsMd.saved = false;
        updateAgentsCountDom();
        break;
      case 'memEntry': {
        const tgt = t.dataset.target;
        const i = +t.dataset.idx;
        const f = state.memFiles[tgt];
        if (f && i >= 0 && i < f.draftEntries.length) {
          f.draftEntries[i] = t.value;
          f.dirty = true;
          f.saved = false;
          updateMemCountDom(tgt);
        }
        break;
      }
      case 'memNew': {
        const tgt = t.dataset.target;
        if (state.memFiles[tgt]) state.memFiles[tgt].newEntry = t.value;
        break;
      }
      case 'memStoreQuery':
        state.memStore.query = t.value;
        break;
      case 'mcpFName': state.mcpForm.name = t.value; break;
      case 'mcpFCommand': state.mcpForm.command = t.value; break;
      case 'mcpFArgs': state.mcpForm.args = t.value; break;
      case 'mcpFUrl': state.mcpForm.url = t.value; break;
      case 'mcpJson': state.mcpForm.jsonText = t.value; break;
      case 'mcpEnvK': state.mcpForm.env[+t.dataset.idx].k = t.value; break;
      case 'mcpEnvV': state.mcpForm.env[+t.dataset.idx].v = t.value; break;
      case 'mcpImport': state.mcpImportText = t.value; break;
    }
  });

  root.addEventListener('keydown', (e) => {
    const t = e.target;
    if (t.closest?.('.la-plus-menu') && handlePlusMenuKey(e)) return;
    if (t.dataset.input === 'rename') {
      if (e.key === 'Enter') { e.preventDefault(); commitRename(t.dataset.id); }
      if (e.key === 'Escape') { state.renamingId = null; render(); }
      return;
    }
    if (t.dataset.input === 'memNew' && e.key === 'Enter') {
      e.preventDefault();
      addMemEntry(t.dataset.target);
      return;
    }
    if (t.dataset.input === 'memStoreQuery' && e.key === 'Enter') {
      e.preventDefault();
      loadMemoryStore();
      return;
    }
    if ((t.dataset.input === 'modalProfileName' || t.dataset.input === 'modalTyped') && e.key === 'Enter') {
      e.preventDefault();
      runModalConfirm();
      return;
    }
    if (t.getAttribute('role') === 'button' && t.dataset.action && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      t.click();
      return;
    }
    if (t.dataset.input === 'draft') {
      if (e.key === 'Enter' && !e.shiftKey && state.enterSends) {
        e.preventDefault();
        if (canSendNow()) sendMessage();
      }
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !state.enterSends) {
        e.preventDefault();
        if (canSendNow()) sendMessage();
      }
    }
  });

  // ⌘V con imagen en el compositor → adjunto de imagen (el texto se pega normal)
  root.addEventListener('paste', (e) => {
    if (e.target.dataset?.input !== 'draft') return;
    const files = Array.from(e.clipboardData?.files || []).filter(f => f.type.startsWith('image/'));
    if (!files.length) return;
    e.preventDefault();
    uploadFiles(files.map((f, i) => (f.name && f.name !== 'image.png') ? f
      : new File([f], `pegado-${Date.now()}${i ? '-' + i : ''}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`, { type: f.type })));
  });

  // drag & drop sobre la cápsula
  const dropBox = (e) => e.target.closest?.('#composer-box');
  root.addEventListener('dragover', (e) => {
    if (!dropBox(e) || !Array.from(e.dataTransfer?.types || []).includes('Files')) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
    dropBox(e).classList.add('drag');
  });
  root.addEventListener('dragleave', (e) => {
    const box = dropBox(e);
    if (box && !box.contains(e.relatedTarget)) box.classList.remove('drag');
  });
  root.addEventListener('drop', (e) => {
    const box = dropBox(e);
    if (!box) return;
    e.preventDefault();
    box.classList.remove('drag');
    const files = Array.from(e.dataTransfer?.files || []);
    if (files.length) uploadFiles(files);
  });

  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (state.collapsedSb) { state.collapsedSb = false; savePrefs(); }
      render();
      setTimeout(() => $('#sb-search')?.focus(), 0);
      return;
    }
    if (e.key === 'Escape') {
      if (state.plusMenu) { closePlusMenu(); $('[data-action="togglePlus"]')?.focus(); }
      else if (state.recState === 'recording') stopRecording(true);
      else if (state.modal) { state.modal = null; render(); }
      else if (state.cfgOpen) { state.cfgOpen = false; render(); }
      else if (state.advOpen) { state.advOpen = false; render(); }
      else if (state.profileMenu || state.modelMenu || state.moreMenu || state.menuId) {
        state.profileMenu = false; state.modelMenu = false; state.moreMenu = false; state.menuId = null; render();
      }
    }
  });

  root.addEventListener('focusin', (e) => {
    if (e.target.dataset.input === 'draft') { state.taFocus = true; updateComposer(); }
  });
  root.addEventListener('focusout', (e) => {
    if (e.target.dataset.input === 'draft') { state.taFocus = false; updateComposer(); }
  });

}

// ----------------------------------------------------------------- actions
let _toastTimer = null;
function showToast(text, ms = 2400) {
  state.toast = text;
  clearTimeout(_toastTimer);
  const root = $('#root');
  if (state.sending && root) {
    // durante el streaming no re-renderizamos todo el DOM (parpadeo): solo el nodo del toast
    let node = root.querySelector('.toast');
    if (!node) {
      node = document.createElement('div');
      node.className = 'toast';
      node.setAttribute('role', 'status');
      root.appendChild(node);
    }
    node.textContent = text;
    _toastTimer = setTimeout(() => {
      state.toast = null;
      node.remove();
    }, ms);
    return;
  }
  render();
  _toastTimer = setTimeout(() => { state.toast = null; render(); }, ms);
}

function showAlertModal(title, body) {
  state.modal = { kind: 'alert', title, body, confirmLabel: 'Entendido' };
  render();
}

async function runModalConfirm() {
  const m = state.modal;
  if (!m) return;
  if (m.kind === 'profile-create' || m.kind === 'profile-rename') {
    const name = (m.name || '').trim();
    if (!PROFILE_NAME_RE.test(name)) {
      m.error = 'Nombre inválido: usa minúsculas, números, - o _ (máx 32, sin espacios).';
      render();
      return;
    }
    m.busy = true;
    m.error = null;
    render();
    if (typeof m.onConfirm === 'function') {
      await m.onConfirm(m);
    }
    return;
  }
  if (m.busy) return;
  if (m.requireText && (m.typed || '').trim().toLowerCase() !== m.requireText) {
    $('#modal-typed')?.focus();
    return;
  }
  state.modal = null;
  render();
  if (m && typeof m.onConfirm === 'function') {
    await m.onConfirm(m);
  }
}

function updateProfileModalDom() {
  const m = state.modal;
  if (!m) return;
  const val = (m.name || '').trim();
  const ok = PROFILE_NAME_RE.test(val);
  const invalid = val.length > 0 && !ok;
  const inp = $('#modal-profile-name');
  const hint = $('#modal-profile-hint');
  if (inp) inp.style.borderColor = invalid ? 'var(--err)' : 'var(--bd)';
  if (hint) hint.style.color = invalid ? 'var(--err)' : 'var(--tx3)';
  const confirmBtn = $('[data-action="confirmModal"]');
  if (confirmBtn) {
    confirmBtn.disabled = !ok || !!m.busy;
    confirmBtn.style.opacity = ok && !m.busy ? '1' : '.5';
    confirmBtn.style.cursor = ok && !m.busy ? 'pointer' : 'default';
  }
}

// Habilita "Borrar" solo cuando el texto coincide, sin re-render (no perder el foco del input).
function updateTypedConfirmDom() {
  const m = state.modal;
  if (!m) return;
  const ok = (m.typed || '').trim().toLowerCase() === m.requireText && !m.busy;
  const btn = $('[data-action="confirmModal"]');
  if (btn) {
    btn.disabled = !ok;
    btn.style.opacity = ok ? '1' : '.5';
    btn.style.cursor = ok ? 'pointer' : 'default';
  }
}

function updateSoulCountDom() {
  const el = $('#soul-count');
  if (el) el.textContent = `${state.soulDraft.length} car.`;
}

function updateAgentsCountDom() {
  const a = state.agentsMd;
  const limit = a.limit || 8000;
  // mismo criterio que el server (_agents_view): len(content.strip())
  const chars = a.draft.trim().length;
  const over = chars > limit;
  const el = $('#agents-count');
  if (el) {
    el.textContent = `${chars} / ${limit} car.`;
    el.className = `la-badge ${over ? 'la-badge-err' : 'la-badge-muted'}`;
  }
  const warn = $('#agents-over-warn');
  if (warn) warn.style.display = over ? 'block' : 'none';
  const ta = $('[data-input="agents"]');
  if (ta) ta.style.borderColor = over ? 'var(--cn)' : 'var(--bd)';
}

function updateMemCountDom(target) {
  const f = state.memFiles[target];
  if (!f) return;
  const used = calcMemChars(f.draftEntries);
  const limit = f.limit || (target === 'user' ? 1375 : 2200);
  const over = used > limit;
  const hasSep = f.draftEntries.some(e => e.includes('§'));
  const el = $(`#mem-count-${target}`);
  if (el) {
    el.textContent = `${used} / ${limit} car.`;
    el.className = `la-badge ${over ? 'la-badge-err' : used > limit * 0.85 ? 'la-badge-warn' : 'la-badge-muted'}`;
  }
  const saveBtn = $(`[data-action="saveMemFile"][data-target="${target}"]`);
  if (saveBtn) saveBtn.disabled = f.saving || over || hasSep;
}

function pruneEmptyUnselected(keepName) {
  for (const [k, s] of Object.entries(state.sessions)) {
    if (k !== keepName && /^Chat \d+$/.test(k) && !(s.messages || []).length && !s.incognito) {
      delete state.sessions[k];
    }
  }
}

function selectSpace(name) {
  state.activeId = name;
  state.menuId = null;
  pruneEmptyUnselected(name);
  render();
}

let _newChatLock = false;
async function newChat() {
  if (_newChatLock) return;
  _newChatLock = true;
  try {
    // Reuse an already open empty Chat N if it's active
    const cur = state.sessions[state.activeId];
    if (cur && !cur.incognito && !(cur.messages || []).length && /^Chat \d+$/.test(state.activeId || '')) {
      return;
    }
    const base = 'Chat ';
    let n = 1;
    while (state.sessions[base + n]) n++;
    const name = base + n;
    pruneEmptyUnselected(name);
    state.sessions[name] = { messages: [], tools: {}, mem: {}, tokens: 0, ctx: 0, channel: 'web', updated: Date.now() / 1000 };
    state.activeId = name;
    render();
  } finally {
    setTimeout(() => { _newChatLock = false; }, 250);
  }
}

function newIncognito() {
  const cur = state.sessions[state.activeId];
  if (cur?.incognito && !(cur.messages || []).length) return;
  const base = 'Incógnito';
  let name = base;
  let n = 2;
  while (state.sessions[name]) name = `${base} ${n++}`;
  pruneEmptyUnselected(name);
  state.sessions[name] = {
    messages: [], tools: {}, mem: {}, tokens: 0, ctx: 0,
    channel: 'web', incognito: true, updated: Date.now() / 1000,
  };
  state.activeId = name;
  state.menuId = null;
  render();
}

async function saveIncognito(name) {
  const sess = state.sessions[name];
  if (!sess || !sess.incognito) return;
  state.menuId = null;
  const firstUser = (sess.messages || []).find(m => m.role === 'user')?.content || '';
  let target = firstUser ? deriveTitle(firstUser) : '';
  if (!target || state.sessions[target]) {
    let n = 1;
    while (state.sessions[`Chat ${n}`]) n++;
    target = `Chat ${n}`;
  }
  moveSoulOverride(name, target);
  delete state.sessions[name];
  const savedSess = { ...sess };
  delete savedSess.incognito;
  delete savedSess.hasUploads;
  savedSess.updated = Date.now() / 1000;
  state.sessions[target] = savedSess;
  if (state.activeId === name) state.activeId = target;
  await saveSession(target, savedSess);
  showToast(`✓ Guardado como "${target}"`);
}

async function clearChat() {
  const name = state.activeId;
  const old = state.sessions[name];
  if (!name || !old) return;
  state.moreMenu = false;
  state.sessions[name] = {
    messages: [], tools: {}, mem: {}, tokens: 0, ctx: 0,
    channel: old.channel || 'web', ...(old.incognito ? { incognito: true } : {}),
    updated: Date.now() / 1000,
  };
  if (!old.incognito && (old.messages || []).length) {
    await saveSession(name, state.sessions[name]);
  }
  if (old.incognito && old.hasUploads) purgeIncognitoUploads(name);
  showToast('✓ Conversación vaciada');
}

function flashNotice(text, ms = 2500) {
  state.compactNotice = text;
  render();
  setTimeout(() => { state.compactNotice = null; render(); }, ms);
}

async function compactChat() {
  const name = state.activeId;
  if (!name || state.compacting) return;
  const sess = state.sessions[name];
  if (sess?.incognito) {
    flashNotice('No disponible en modo incógnito');
    return;
  }
  // nothing to compact on a short chat — give feedback instead of silently doing nothing
  if (!sess || (sess.messages || []).length <= 4) {
    flashNotice('Nada para compactar todavía (conversación corta)');
    return;
  }
  if (!state.modelId) { showAlertModal('Falta modelo', 'Selecciona un modelo primero.'); return; }

  state.compacting = true;
  render();
  try {
    const data = await apiPost('/api/compact', { session: name, model: state.modelId, keep: 4 });
    if (data.compacted && data.session) {
      state.sessions[name] = data.session;
      flashNotice('✓ Conversación compactada');
    }
  } catch (e) {
    showAlertModal('No se pudo compactar', e.message);
  } finally {
    state.compacting = false;
    render();
  }
}

function deriveTitle(prompt) {
  const clean = String(prompt || '')
    .split('\n')[0]
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/`+([^`]*)`+/g, '$1')
    .replace(/^\s*(?:[-+*]|\d+[.)])\s+/, '')
    .replace(/[#*_~`>]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!clean) return '';
  if (clean.length <= 48) return clean;
  let cut = clean.slice(0, 47).replace(/\s+$/, '');
  const sp = cut.lastIndexOf(' ');
  if (sp > 0) cut = cut.slice(0, sp);
  cut = cut.replace(/[ .,;:]+$/, '');
  return cut + '…';
}

async function commitRename(oldName) {
  const newName = state.renameVal.trim();
  if (!newName || newName === oldName) { state.renamingId = null; render(); return; }
  state.renamingId = null;
  try {
    // backend first: if the name already exists (409) we don't touch local state
    await renameSession(oldName, newName);
    moveSoulOverride(oldName, newName);
    const sess = state.sessions[oldName];
    delete state.sessions[oldName];
    if (sess) sess.title = newName;
    state.sessions[newName] = sess;
    state.activeId = newName;
  } catch (e) {
    showAlertModal('No se pudo renombrar', e.message);
  }
  render();
}

function deleteSpace(name) {
  const sess = state.sessions[name];
  if (!sess) return;
  state.menuId = null;
  const doDelete = async () => {
    delete state.sessions[name];
    setSoulOverride(name, null);
    if (!sess.incognito) await deleteSession(name);
    else if (sess.hasUploads) purgeIncognitoUploads(name);
    const remaining = Object.entries(state.sessions)
      .sort((a, b) => (b[1].updated || 0) - (a[1].updated || 0))
      .map(([k]) => k);
    state.activeId = remaining[0] || null;
    if (!state.activeId) await newChat(); else render();
  };
  if (sess.incognito && !(sess.messages || []).length) {
    doDelete();
    return;
  }
  state.modal = {
    kind: 'confirm',
    title: 'Borrar conversación',
    body: `¿Seguro que quieres borrar "${sessionLabel(name, sess)}"? Esta acción no se puede deshacer.`,
    confirmLabel: 'Borrar',
    danger: true,
    onConfirm: doDelete,
  };
  render();
}

// Chats que borraría "Borrar todos" según incluya o no Telegram (los incógnito no cuentan:
// no están guardados, aunque también se limpian de la lista).
function deleteAllCount(includeTelegram) {
  return Object.values(state.sessions)
    .filter(s => !s.incognito && (includeTelegram || s.channel !== 'telegram')).length;
}

// Acción destructiva de alto impacto (ya costó sesiones reales): vive en el menú ⋯, muestra
// cuántos chats y de qué perfil, y exige escribir "borrar" para habilitar el botón.
function confirmDeleteAll() {
  state.moreMenu = false;
  const hasTg = Object.values(state.sessions).some(s => s.channel === 'telegram');
  state.modal = {
    kind: 'delete-all',
    title: 'Borrar todos los chats de este perfil',
    profileLabel: profileDisplayLabel(),
    requireText: 'borrar',
    typed: '',
    confirmLabel: 'Borrar todos',
    danger: true,
    includeTelegramToggle: hasTg,
    includeTelegram: false,
    onConfirm: async (m) => {
      const channel = m.includeTelegram ? 'all' : 'web';
      const res = await deleteAllSessionsApi(channel);
      for (const [k, s] of Object.entries(state.sessions)) {
        if (channel === 'all' || s.channel !== 'telegram') delete state.sessions[k];
      }
      state.activeId = Object.keys(state.sessions)[0] || null;
      if (!state.activeId) await newChat();
      showToast(`✓ ${res.deleted || 0} chat${res.deleted === 1 ? '' : 's'} borrado${res.deleted === 1 ? '' : 's'}`);
    },
  };
  render();
}

async function refreshContextLimit(model) {
  if (!model) return;
  try {
    const data = await apiGet(`/api/context-limit?model=${encodeURIComponent(model)}`);
    if (data?.limit) {
      state.modelCtxLimit = data.limit;
      render();
    }
  } catch { /* fallback to default */ }
}

async function selectModel(name) {
  state.modelId = name;
  state.modelMenu = false;
  state.modelCtxLimit = null;
  savePrefs();
  render();
  await refreshContextLimit(name);
}

function mcpFormReset() {
  state.mcpForm = { type: 'stdio', name: '', command: '', args: '', url: '', env: [], showJson: false, jsonText: '' };
  state.mcpError = null;
}

// Populate the structured form from an existing server's raw config (for edit).
function mcpFormLoad(name) {
  const conf = state.mcpConfigs.find(c => c.name === name);
  const raw = conf?.raw || {};
  const isHttp = raw.type === 'http' || !!raw.url;
  const envObj = isHttp ? (raw.headers || {}) : (raw.env || {});
  state.mcpForm = {
    type: isHttp ? 'http' : 'stdio',
    name,
    command: raw.command || '',
    args: (raw.args || []).join(' '),
    url: raw.url || '',
    env: Object.entries(envObj).map(([k, v]) => ({ k, v: String(v), show: false })),
    showJson: false,
    jsonText: '',
  };
  state.mcpError = null;
}

// Build the mcp.json server config dict from the structured form fields.
function mcpFormToConfig() {
  const f = state.mcpForm;
  const pairs = {};
  for (const { k, v } of f.env) { if (k.trim()) pairs[k.trim()] = v; }
  let cfg;
  if (f.type === 'http') {
    cfg = { type: 'http', url: f.url.trim() };
    if (Object.keys(pairs).length) cfg.headers = pairs;
  } else {
    cfg = { command: f.command.trim(), args: f.args.trim() ? f.args.trim().split(/\s+/) : [] };
    if (Object.keys(pairs).length) cfg.env = pairs;
  }
  return cfg;
}

async function saveMcpForm() {
  state.mcpError = null;
  const f = state.mcpForm;
  const name = f.name.trim();
  if (!/^[a-zA-Z0-9_-]{1,60}$/.test(name)) {
    state.mcpError = 'Nombre inválido: solo letras, números, - y _ (máx 60)';
    return render();
  }
  let config;
  if (f.showJson) {
    try { config = JSON.parse(f.jsonText); }
    catch { state.mcpError = 'JSON inválido'; return render(); }
    if (typeof config !== 'object' || Array.isArray(config) || !config) {
      state.mcpError = 'El JSON debe ser un objeto de config del server'; return render();
    }
  } else {
    config = mcpFormToConfig();
    if (f.type === 'http' && !/^https?:\/\//i.test(config.url || '')) {
      state.mcpError = 'La URL debe empezar con http:// o https://'; return render();
    }
    if (f.type === 'stdio' && !config.command) {
      state.mcpError = 'Falta el comando del server'; return render();
    }
  }
  try {
    const editing = state.mcpEditing === name;
    const data = await apiRequest(`/api/mcps${editing ? '/' + encodeURIComponent(name) : ''}`, {
      method: editing ? 'PUT' : 'POST',
      json: editing ? { config } : { name, config },
    });
    state.mcpServers = data.servers;
    state.mcpConfigs = data.configs;
    delete state.mcpTest[name];
    if (!editing && !state.selectedMcps.includes(name)) {
      state.selectedMcps.push(name);
      localStorage.setItem(mcpStorageKey(), JSON.stringify(state.selectedMcps));
    }
    state.mcpEditing = null;
    state.mcpAdding = false;
    mcpFormReset();
  } catch (e) {
    state.mcpError = e.detail || e.message;
  }
  render();
}

async function importMcps() {
  state.mcpError = null;
  try {
    const data = await apiPost('/api/mcps/import', { text: state.mcpImportText });
    state.mcpServers = data.servers;
    state.mcpConfigs = data.configs;
    for (const n of data.added || []) {
      if (!state.selectedMcps.includes(n)) state.selectedMcps.push(n);
    }
    localStorage.setItem(mcpStorageKey(), JSON.stringify(state.selectedMcps));
    state.mcpImportText = '';
  } catch (e) {
    state.mcpError = e.detail || e.message;
  }
  render();
}

function delMcp(name) {
  const scopeLabel = state.profile ? `perfil "${state.profile}"` : 'proyecto';
  state.modal = {
    kind: 'confirm',
    title: 'Quitar servidor MCP',
    body: `¿Quitar "${name}" del mcp.json del ${scopeLabel}?`,
    confirmLabel: 'Quitar',
    danger: true,
    onConfirm: async () => {
      state.mcpError = null;
      try {
        const data = await apiDelete(`/api/mcps/${encodeURIComponent(name)}`);
        state.mcpServers = data.servers;
        state.mcpConfigs = data.configs;
        delete state.mcpTest[name];
        state.selectedMcps = state.selectedMcps.filter(n => n !== name);
        localStorage.setItem(mcpStorageKey(), JSON.stringify(state.selectedMcps));
        showToast(`✓ "${name}" eliminado`);
      } catch (e) {
        state.mcpError = e.detail || e.message;
      }
      render();
    },
  };
  render();
}

async function testMcp(name) {
  state.mcpTest[name] = { loading: true, ok: null, tools: [], error: null };
  render();
  try {
    const data = await apiPost(`/api/mcps/${encodeURIComponent(name)}/test`, {});
    state.mcpTest[name] = {
      loading: false,
      ok: !!data.ok,
      tools: Array.isArray(data.tools) ? data.tools : [],
      error: data.error || null,
    };
  } catch (e) {
    state.mcpTest[name] = {
      loading: false,
      ok: false,
      tools: [],
      // 404 = el MCP ya no está en el mcp.json del perfil (detail del server lo dice)
      error: e.detail || e.message,
    };
  }
  render();
}

function toggleMcp(name) {
  if (state.selectedMcps.includes(name)) {
    state.selectedMcps = state.selectedMcps.filter(x => x !== name);
  } else {
    state.selectedMcps.push(name);
  }
  savePrefs();
  render();
}

// ----------------------------------------------------------------- profiles & hot-swap
async function loadProfiles() {
  state.profilesLoading = true;
  state.profilesError = null;
  try {
    // /api/profiles está exento de validar el perfil: funciona aunque el guardado ya no exista
    const data = await apiGet('/api/profiles');
    state.profiles = Array.isArray(data?.profiles) ? data.profiles : [];
    state.defaultProfile = data?.default || null;
  } catch (e) {
    state.profiles = [];
    state.profilesError = { status: e.status, message: e.detail || e.message };
  } finally {
    state.profilesLoading = false;
  }
}

function resetAgentPanelStates() {
  state.soulState = { loading: false, saving: false, error: null, saved: false, dirty: false, loaded: false };
  state.memFiles = {
    loading: false,
    loaded: false,
    error: null,
    user: emptyMemFileState(1375),
    memory: emptyMemFileState(2200),
  };
  state.agentsMd = {
    loading: false,
    loaded: false,
    saving: false,
    error: null,
    saved: false,
    content: '',
    draft: '',
    chars: 0,
    limit: 8000,
    overLimit: false,
    dirty: false,
  };
  state.profileConfig = {
    loading: false,
    loaded: false,
    saving: false,
    error: null,
    saved: false,
    data: { memory_backend: 'file', memory_auto_extract: false },
  };
  state.memStore = {
    loading: false,
    loaded: false,
    error: null,
    notConfigured: false,
    query: '',
    limit: 50,
    entries: [],
    exporting: false,
  };
  state.toolsState = {
    loading: false,
    loaded: false,
    saving: false,
    error: null,
    saved: false,
    tools: [],
  };
  state.mcpTest = {};
  state.mcpEditing = null;
  state.mcpAdding = false;
  state.mcpError = null;
  state.traces = null;
  state.tracesOpen = false;
}

// Cambio de perfil en caliente: sesiones + núcleo del perfil. Las pestañas pesadas del panel
// Agente (tools conecta los MCP del perfil) se cargan perezosamente al abrirlas.
async function loadProfileData() {
  try {
    state.sessions = (await apiGet('/api/sessions')) || {};
    const sorted = Object.entries(state.sessions)
      .sort((a, b) => (b[1].updated || 0) - (a[1].updated || 0))
      .map(([k]) => k);
    state.activeId = sorted[0] || null;
  } catch (e) {
    state.sessions = {};
    state.activeId = null;
    showToast(`No se pudieron cargar las sesiones: ${e.detail || e.message}`, 4000);
  }
  await loadProfileCore();
  if (!state.activeId) await newChat();
  if (state.cfgOpen) ensureAgentTabLoaded(state.cfgTab);
}

// env + MCPs + SOUL + profile.yaml del perfil activo (la selección de MCPs es por perfil).
async function loadProfileCore() {
  const [envRes, mcpsRes, soulRes, cfgRes, toolsRes] = await Promise.allSettled([
    apiGet('/api/env'),
    apiGet('/api/mcps'),
    apiGet('/api/soul'),
    state.profile ? apiGet('/api/profile/config') : Promise.reject(Object.assign(new Error('legacy'), { status: 0 })),
    apiGet('/api/tools?mcp=false'), // solo locales (barato): qué ámbitos permite tools_allowed
  ]);
  state.capAllowed = computeCapAllowed(toolsRes.status === 'fulfilled' ? toolsRes.value?.tools : null);
  applyDefaultCaps(); // Web por defecto depende de lo que permita este perfil

  if (cfgRes.status === 'fulfilled') {
    const data = cfgRes.value && typeof cfgRes.value === 'object' ? cfgRes.value : {};
    state.profileConfig = { ...state.profileConfig, loading: false, loaded: true, error: null, data };
  }

  const env = envRes.status === 'fulfilled' ? (envRes.value || {}) : {};
  state.cfg = {
    ...state.cfg,
    ollamaUrl: env.ollama_url || '',
    vaultDir: env.vault_dir || '',
    workspaceDir: env.workspace_dir || '',
    tgToken: env.tg_token || '',
    tgChats: env.tg_chats || '',
  };

  const mcps = mcpsRes.status === 'fulfilled' ? (mcpsRes.value || {}) : { servers: [], configs: [] };
  state.mcpServers = mcps.servers || [];
  state.mcpConfigs = mcps.configs || [];
  const savedMcpRaw = localStorage.getItem(mcpStorageKey());
  if (savedMcpRaw === null) {
    // sin preferencia guardada: mcp_default del profile.yaml si existe; si no, todos los del mcp.json
    const def = state.profileConfig.data?.mcp_default;
    state.selectedMcps = Array.isArray(def) ? [...def] : [...state.mcpServers];
  } else {
    try { state.selectedMcps = JSON.parse(savedMcpRaw) || []; } catch { state.selectedMcps = []; }
  }
  state.selectedMcps = state.selectedMcps.filter(n => state.mcpServers.includes(n));
  localStorage.setItem(mcpStorageKey(), JSON.stringify(state.selectedMcps));

  if (soulRes.status === 'fulfilled') {
    const content = soulRes.value?.content || '';
    state.sysPrompt = content;
    state.soulDraft = content;
    state.soulState = { ...state.soulState, loading: false, loaded: true, error: null, dirty: false };
  } else {
    state.sysPrompt = '';
    state.soulDraft = '';
    state.soulState = {
      ...state.soulState,
      loading: false,
      loaded: true,
      error: { status: soulRes.reason?.status, message: soulRes.reason?.detail || soulRes.reason?.message || 'Error al cargar SOUL.md' },
    };
  }
}

async function selectProfile(name) {
  state.profileMenu = false;
  if (!name || name === state.profile) { render(); return; }
  if (state.sending || state.compacting) {
    showToast('Detén o espera el turno actual antes de cambiar de perfil');
    return;
  }
  const prev = state.profile;
  state.profile = name;
  state.menuId = null;
  state.renamingId = null;
  state.modelMenu = false;
  state.moreMenu = false;
  localStorage.setItem('la-profile', name);
  resetAgentPanelStates();
  // incógnitos del perfil anterior desaparecen: sus adjuntos en /tmp también
  for (const [n, s] of Object.entries(state.sessions)) {
    if (s.incognito && s.hasUploads) {
      fetch(`/api/uploads/${encodeURIComponent(n)}?incognito=true`, { method: 'DELETE', headers: { 'X-LocalAgent-Profile': prev } }).catch(() => {});
    }
  }
  clearAttachments(); // los adjuntos pendientes pertenecen al perfil anterior
  state.plusMenu = false;
  state.capAllowed = null;
  state.sessions = {};
  state.activeId = null;
  render();
  await loadProfileData();
  render();
  showToast(`✓ Perfil: ${profileDisplayLabel()}`);
}

function openCreateProfile() {
  state.profileMenu = false;
  state.modal = {
    kind: 'profile-create',
    title: 'Crear nuevo perfil',
    body: 'Cada perfil mantiene sus propias sesiones, SOUL, memoria, tools y servidores MCP.',
    name: '',
    cloneFrom: '',
    confirmLabel: 'Crear perfil',
    error: null,
    busy: false,
    onConfirm: async (m) => {
      const name = m.name.trim();
      const payload = { name };
      if (m.cloneFrom) payload.clone_from = m.cloneFrom;
      try {
        await apiPost('/api/profiles', payload);
        state.modal = null;
        await loadProfiles();
        await selectProfile(name);
        showToast(`✓ Perfil "${name}" creado`);
      } catch (e) {
        m.busy = false;
        m.error = e.detail || e.message;
        render();
      }
    },
  };
  render();
  setTimeout(() => $('#modal-profile-name')?.focus(), 0);
}

function openRenameProfile(oldName) {
  state.profileMenu = false;
  state.modal = {
    kind: 'profile-rename',
    title: `Renombrar perfil "${oldName}"`,
    body: 'Cambia el identificador de carpeta del perfil.',
    name: oldName,
    confirmLabel: 'Renombrar',
    error: null,
    busy: false,
    onConfirm: async (m) => {
      const newName = m.name.trim();
      if (newName === oldName) { state.modal = null; render(); return; }
      try {
        await apiPost(`/api/profiles/${encodeURIComponent(oldName)}/rename`, { new_name: newName });
        state.modal = null;
        // Migrar preferencia de MCPs guardada si existía
        const prevMcps = localStorage.getItem(mcpStorageKey(oldName));
        if (prevMcps !== null) {
          localStorage.setItem(mcpStorageKey(newName), prevMcps);
          localStorage.removeItem(mcpStorageKey(oldName));
        }
        if (state.profile === oldName) {
          state.profile = newName;
          localStorage.setItem('la-profile', newName);
        }
        await loadProfiles();
        render();
        showToast(`✓ Perfil renombrado a "${newName}"`);
      } catch (e) {
        m.busy = false;
        m.error = e.detail || e.message;
        render();
      }
    },
  };
  render();
  setTimeout(() => {
    const inp = $('#modal-profile-name');
    if (inp) { inp.focus(); inp.select(); }
  }, 0);
}

function confirmDeleteProfile(name) {
  state.profileMenu = false;
  state.modal = {
    kind: 'confirm',
    title: `Mover perfil "${name}" a la papelera`,
    body: `El perfil "${name}" se moverá a la papelera (profiles/.trash/) y dejará de aparecer en la lista. No se borra nada: sus sesiones, memoria y bases de datos quedan en la papelera y puedes recuperarlo moviendo la carpeta de vuelta.`,
    confirmLabel: 'Mover a papelera',
    danger: true,
    onConfirm: async () => {
      try {
        const res = await apiDelete(`/api/profiles/${encodeURIComponent(name)}`);
        const trashName = String(res?.trashed_to || '').split(/[\\/]/).filter(Boolean).pop();
        localStorage.removeItem(mcpStorageKey(name));
        await loadProfiles();
        if (state.profile === name) {
          const next = (state.defaultProfile && state.profiles.some(p => p.name === state.defaultProfile))
            ? state.defaultProfile
            : (state.profiles[0]?.name || '');
          state.profile = next;
          localStorage.setItem('la-profile', next);
          resetAgentPanelStates();
          await loadProfileData();
        }
        render();
        showToast(`✓ Perfil "${name}" movido a la papelera${trashName ? ` (.trash/${trashName})` : ''}`, 3500);
      } catch (e) {
        showAlertModal('No se pudo borrar el perfil', e.detail || e.message);
      }
    },
  };
  render();
}

// ----------------------------------------------------------------- agent panel actions
function ensureAgentTabLoaded(tab) {
  if (tab === 'alma') {
    if (!state.soulState.loaded && !state.soulState.loading) loadSoul();
    if (!state.memFiles.loaded && !state.memFiles.loading) loadMemFiles();
    if (!state.agentsMd.loaded && !state.agentsMd.loading) loadAgentsMd();
  } else if (tab === 'memoria') {
    if (!state.profileConfig.loaded && !state.profileConfig.loading) loadProfileConfig();
    if (!state.memFiles.loaded && !state.memFiles.loading) loadMemFiles();
    if (!state.memStore.loaded && !state.memStore.loading) loadMemoryStore();
  } else if (tab === 'tools') {
    if (!state.toolsState.loaded && !state.toolsState.loading) loadTools();
  }
}

// Trae el SOUL.md actual (pudo editarse fuera de la UI) para mostrarlo como base en el panel
// Avanzado. No toca un override ni un borrador del Alma con cambios sin guardar.
async function refreshSoulBaseline() {
  try {
    const content = (await apiGet('/api/soul'))?.content || '';
    if (content === state.sysPrompt) return;
    state.sysPrompt = content;
    if (!state.soulState.dirty) state.soulDraft = content;
    const ta = $('[data-input="sysprompt"]');
    if (ta && getSoulOverride() == null && document.activeElement !== ta) ta.value = content;
  } catch { /* sin red: se queda la base anterior; el backend igual usa el SOUL fresco */ }
}

async function loadSoul() {
  state.soulState = { ...state.soulState, loading: true, error: null };
  render();
  try {
    const data = await apiGet('/api/soul');
    state.sysPrompt = data?.content || '';
    state.soulDraft = state.sysPrompt;
    state.soulState = { loading: false, saving: false, error: null, saved: false, dirty: false, loaded: true };
  } catch (e) {
    state.soulState = { ...state.soulState, loading: false, loaded: true, error: { status: e.status, message: e.detail || e.message } };
  }
  render();
}

async function saveSoul() {
  state.soulState.saving = true;
  state.soulState.error = null;
  state.soulState.saved = false;
  render();
  try {
    await apiPost('/api/soul', { content: state.soulDraft });
    state.sysPrompt = state.soulDraft;
    state.soulState = { loading: false, saving: false, error: null, saved: true, dirty: false, loaded: true };
    showToast('✓ SOUL.md guardado');
  } catch (e) {
    state.soulState.saving = false;
    state.soulState.error = { status: e.status, message: e.detail || e.message };
  }
  render();
}

async function loadMemFiles() {
  state.memFiles.loading = true;
  state.memFiles.error = null;
  try {
    const data = await apiGet('/api/memory/files');
    for (const target of ['user', 'memory']) {
      const src = data?.[target] || {};
      const entries = Array.isArray(src.entries) ? src.entries : [];
      state.memFiles[target] = {
        ...emptyMemFileState(target === 'user' ? 1375 : 2200),
        entries: [...entries],
        draftEntries: [...entries],
        chars: src.chars ?? calcMemChars(entries),
        limit: src.limit ?? (target === 'user' ? 1375 : 2200),
      };
    }
    state.memFiles.loaded = true;
  } catch (e) {
    state.memFiles.loaded = true;
    state.memFiles.error = { status: e.status, message: e.detail || e.message };
  } finally {
    state.memFiles.loading = false;
  }
  if (state.cfgOpen) render();
}

function addMemEntry(target) {
  const f = state.memFiles[target];
  if (!f) return;
  const val = (f.newEntry || '').trim();
  if (!val) return;
  if (val.includes('§')) {
    f.error = 'La entrada no puede contener el separador §.';
    render();
    return;
  }
  f.draftEntries.push(val);
  f.newEntry = '';
  f.dirty = true;
  f.saved = false;
  f.error = null;
  render();
}

function removeMemEntry(target, idx) {
  const f = state.memFiles[target];
  if (!f || idx === null || idx < 0 || idx >= f.draftEntries.length) return;
  f.draftEntries.splice(idx, 1);
  f.dirty = true;
  f.saved = false;
  f.error = null;
  render();
}

function discardMemFile(target) {
  const f = state.memFiles[target];
  if (!f) return;
  f.draftEntries = [...f.entries];
  f.newEntry = '';
  f.dirty = false;
  f.saved = false;
  f.error = null;
  render();
}

async function saveMemFile(target) {
  const f = state.memFiles[target];
  if (!f) return;
  const cleaned = f.draftEntries.map(e => String(e || '').trim()).filter(Boolean);
  f.saving = true;
  f.error = null;
  f.saved = false;
  render();
  try {
    const res = await apiPut(`/api/memory/files/${encodeURIComponent(target)}`, { entries: cleaned });
    f.entries = Array.isArray(res?.entries) ? [...res.entries] : [...cleaned];
    f.draftEntries = [...f.entries];
    f.chars = res?.chars ?? calcMemChars(f.entries);
    if (res?.limit) f.limit = res.limit;
    f.dirty = false;
    f.saved = true;
    showToast(`✓ ${target === 'user' ? 'USER.md' : 'MEMORY.md'} guardado`);
  } catch (e) {
    f.error = e.detail || e.message;
  } finally {
    f.saving = false;
  }
  render();
}

async function loadAgentsMd() {
  state.agentsMd.loading = true;
  state.agentsMd.error = null;
  try {
    const data = await apiGet('/api/agents-md');
    const content = data?.content || '';
    state.agentsMd = {
      loading: false,
      loaded: true,
      saving: false,
      error: null,
      saved: false,
      content,
      draft: content,
      chars: data?.chars ?? content.length,
      limit: data?.limit ?? 8000,
      overLimit: !!data?.over_limit,
      dirty: false,
    };
  } catch (e) {
    state.agentsMd.loading = false;
    state.agentsMd.loaded = true;
    state.agentsMd.error = { status: e.status, message: e.detail || e.message };
  }
  if (state.cfgOpen) render();
}

async function saveAgentsMd(overrideContent) {
  const content = overrideContent !== undefined ? overrideContent : state.agentsMd.draft;
  state.agentsMd.saving = true;
  state.agentsMd.error = null;
  state.agentsMd.saved = false;
  render();
  try {
    const res = await apiPut('/api/agents-md', { content });
    // Si PUT devuelve la forma completa, úsala; si devuelve {ok}, recarga o usa valores locales
    const nextContent = typeof res?.content === 'string' ? res.content : content;
    state.agentsMd = {
      loading: false,
      loaded: true,
      saving: false,
      error: null,
      saved: content !== '',
      content: nextContent,
      draft: nextContent,
      chars: res?.chars ?? nextContent.trim().length,
      limit: res?.limit ?? state.agentsMd.limit ?? 8000,
      overLimit: res?.over_limit ?? (nextContent.trim().length > (res?.limit ?? state.agentsMd.limit ?? 8000)),
      dirty: false,
    };
    showToast(content === '' ? '✓ AGENTS.md borrado' : '✓ AGENTS.md guardado');
  } catch (e) {
    state.agentsMd.saving = false;
    state.agentsMd.error = { status: e.status, message: e.detail || e.message };
  }
  render();
}

function confirmDeleteAgentsMd() {
  state.modal = {
    kind: 'confirm',
    title: 'Borrar AGENTS.md',
    body: '¿Seguro que quieres borrar el archivo AGENTS.md de este perfil?',
    confirmLabel: 'Borrar',
    danger: true,
    onConfirm: async () => {
      await saveAgentsMd('');
    },
  };
  render();
}

async function loadProfileConfig() {
  if (!state.profile) {
    // modo legacy: no hay profile.yaml (el server respondería 400)
    state.profileConfig = { ...state.profileConfig, loading: false, loaded: true, error: null };
    if (state.cfgOpen) render();
    return;
  }
  state.profileConfig.loading = true;
  state.profileConfig.error = null;
  try {
    const data = await apiGet('/api/profile/config');
    state.profileConfig = {
      loading: false,
      loaded: true,
      saving: false,
      error: null,
      saved: false,
      data: data && typeof data === 'object' ? data : { memory_backend: 'file', memory_auto_extract: false },
    };
  } catch (e) {
    state.profileConfig.loading = false;
    state.profileConfig.loaded = true;
    state.profileConfig.error = { status: e.status, message: e.detail || e.message };
  }
  if (state.cfgOpen) render();
}

async function saveProfileConfig(patch) {
  const pc = state.profileConfig;
  if (!state.profile) return;
  const prev = { ...pc.data };
  // PUT /api/profile/config hace merge en el server (claves desconocidas se conservan):
  // basta con mandar el parche; la respuesta es el profile.yaml completo resultante.
  pc.data = { ...prev, ...patch };
  pc.saving = true;
  pc.error = null;
  pc.saved = false;
  render();
  try {
    const res = await apiPut('/api/profile/config', patch);
    if (res && typeof res === 'object' && !Array.isArray(res)) pc.data = res;
    pc.saved = true;
    showToast('✓ Configuración de memoria guardada');
  } catch (e) {
    pc.data = prev;
    pc.error = { status: e.status, message: e.detail || e.message };
  } finally {
    pc.saving = false;
  }
  render();
}

async function loadMemoryStore() {
  const ms = state.memStore;
  ms.loading = true;
  ms.error = null;
  ms.notConfigured = false;
  if (state.cfgOpen) render();
  try {
    const q = encodeURIComponent(ms.query.trim());
    const limit = encodeURIComponent(ms.limit || 50);
    const data = await apiGet(`/api/memory/store?q=${q}&limit=${limit}`);
    // contrato (api.py memory_store): {server, entries:[...]}; 404 = el perfil no tiene mcp-memory
    ms.entries = Array.isArray(data?.entries) ? data.entries : [];
    ms.server = data?.server || '';
    ms.loaded = true;
  } catch (e) {
    ms.loaded = true;
    if (e.status === 404) {
      ms.notConfigured = true;
      ms.entries = [];
    } else {
      ms.error = { status: e.status, message: e.detail || e.message };
    }
  } finally {
    ms.loading = false;
  }
  if (state.cfgOpen) render();
}

function confirmDeleteStoreMem(id) {
  if (!id) return;
  state.modal = {
    kind: 'confirm',
    title: 'Borrar recuerdo del store',
    body: '¿Eliminar este recuerdo de la memoria MCP del perfil? Esta acción no se puede deshacer.',
    confirmLabel: 'Borrar',
    danger: true,
    onConfirm: async () => {
      try {
        await apiDelete(`/api/memory/store/${encodeURIComponent(id)}`);
        state.memStore.entries = state.memStore.entries.filter(item => storeItemId(item) !== String(id));
        render();
        showToast('✓ Recuerdo eliminado');
      } catch (e) {
        showAlertModal('No se pudo borrar', e.detail || e.message);
      }
    },
  };
  render();
}

async function exportMemoryStore() {
  const ms = state.memStore;
  ms.exporting = true;
  render();
  try {
    const res = await apiFetch('/api/memory/store/export');
    if (!res.ok) throw await parseApiError(res);
    const blob = await res.blob();
    const disp = res.headers.get('content-disposition') || '';
    const match = disp.match(/filename="?([^"]+)"?/i);
    const filename = match ? match[1] : `memory-${state.profile || 'local'}.jsonl`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast('✓ Memoria exportada');
  } catch (e) {
    if (e.status === 404) {
      ms.notConfigured = true;
      showToast('Este perfil no tiene memoria MCP');
    } else {
      showAlertModal('No se pudo exportar', e.detail || e.message);
    }
  } finally {
    ms.exporting = false;
    render();
  }
}

async function loadTools() {
  state.toolsState.loading = true;
  state.toolsState.error = null;
  try {
    const data = await apiGet('/api/tools');
    state.toolsState = {
      loading: false,
      loaded: true,
      saving: false,
      error: null,
      saved: false,
      tools: Array.isArray(data?.tools) ? data.tools : [],
      restricted: !!data?.restricted,
      errors: data?.errors && typeof data.errors === 'object' ? data.errors : {},
    };
    state.capAllowed = computeCapAllowed(state.toolsState.tools);
  } catch (e) {
    state.toolsState.loading = false;
    state.toolsState.loaded = true;
    state.toolsState.error = { status: e.status, message: e.detail || e.message };
  }
  if (state.cfgOpen) render();
}

let _toolsSaveQueued = false;
async function saveTools() {
  const ts = state.toolsState;
  if (ts.saving) {
    _toolsSaveQueued = true;
    return;
  }
  ts.saving = true;
  ts.error = null;
  ts.saved = false;
  render();
  let failed = false;
  try {
    do {
      _toolsSaveQueued = false;
      const enabled = ts.tools.filter(t => t.enabled).map(t => t.name);
      await apiPut('/api/tools', { enabled });
    } while (_toolsSaveQueued);
    ts.saved = true;
    ts.restricted = true; // tras guardar, tools_allowed queda como lista explícita
    state.capAllowed = computeCapAllowed(ts.tools);
  } catch (e) {
    failed = true;
    ts.error = { status: e.status, message: e.detail || e.message };
  } finally {
    ts.saving = false;
  }
  render();
  if (failed) {
    // los switches quedaron en un estado que el server rechazó: volver a la verdad del server
    const err = ts.error;
    await loadTools();
    state.toolsState.error = err;
    render();
  }
}

async function toggleTool(name) {
  if (!state.profile) return;
  const tool = state.toolsState.tools.find(t => t.name === name);
  if (!tool) return;
  tool.enabled = !tool.enabled;
  await saveTools();
}

async function setToolGroup(source, enabled) {
  if (!state.profile) return;
  let changed = false;
  for (const t of state.toolsState.tools) {
    if ((source === '*' || (t.source || 'local') === source) && !!t.enabled !== enabled) {
      t.enabled = enabled;
      changed = true;
    }
  }
  if (changed) await saveTools();
}

async function toggleTraces() {
  state.tracesOpen = !state.tracesOpen;
  if (state.tracesOpen) {
    try {
      const data = await apiGet('/api/traces?limit=25');
      state.traces = data.traces || [];
    } catch {
      state.traces = [];
    }
  }
  render();
}

async function copyText(idx) {
  const sess = state.sessions[state.activeId];
  const text = sess?.messages?.[idx]?.content || '';
  await navigator.clipboard.writeText(text);
  state.copiedId = idx;
  setTimeout(() => { state.copiedId = null; render(); }, 1600);
  render();
}

function editMessage(idx) {
  const sess = state.sessions[state.activeId];
  if (!sess?.messages?.[idx] || sess.messages[idx].role !== 'assistant') return;
  // re-edit = go back to that point: the previous user message goes to the draft and history is trimmed
  const prevUser = sess.messages[idx - 1];
  state.draft = prevUser?.role === 'user' ? prevUser.content : sess.messages[idx].content;
  // sus adjuntos siguen en el server: vuelven al compositor para re-editar / regenerar
  clearAttachments();
  if (prevUser?.role === 'user' && Array.isArray(prevUser.attachments)) {
    state.attachments = prevUser.attachments.slice(0, UPLOAD_MAX_FILES).map(a => ({
      ...a, localId: `a${++_attSeq}`, status: 'ready',
      preview: a.kind === 'image' ? `/api/upload/${encodeURIComponent(a.id)}${profileQuery()}` : null,
    }));
  }
  const cut = prevUser?.role === 'user' ? idx - 1 : idx;
  sess.messages = sess.messages.slice(0, cut);
  for (const k of Object.keys(sess.tools || {})) if (+k >= cut) delete sess.tools[k];
  for (const k of Object.keys(sess.mem || {})) if (+k >= cut) delete sess.mem[k];
  if (!sess.incognito) saveSession(state.activeId, sess);
  render();
}

async function regenMessage(idx) {
  const sess = state.sessions[state.activeId];
  if (!sess?.messages?.[idx] || sess.messages[idx].role !== 'assistant' || state.sending) return;
  const prevUser = sess.messages[idx - 1];
  if (!prevUser || prevUser.role !== 'user') return;
  editMessage(idx);
  await sendMessage();
}

function exportChat(format) {
  const sess = state.sessions[state.activeId];
  const lines = (sess?.messages || []).map(m => {
    if (format === 'md') return `**${m.role}:**\n${m.content}\n`;
    return `<p><strong>${m.role}:</strong></p><p>${esc(m.content).replace(/\n/g, '<br>')}</p>`;
  });
  const blob = new Blob([format === 'md' ? lines.join('\n---\n') : `<!doctype html><html><body>${lines.join('')}</body></html>`], { type: 'text/plain' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `chat-${state.activeId}.${format}`;
  a.click();
}

async function copyChat() {
  const sess = state.sessions[state.activeId];
  const text = (sess?.messages || []).map(m => `${m.role}: ${m.content}`).join('\n\n---\n\n');
  await navigator.clipboard.writeText(text);
  state.moreMenu = false;
  showToast('✓ Conversación copiada');
}

function updateComposer() {
  const ta = $('[data-input="draft"]');
  if (ta) {
    ta.style.height = 'auto';
    ta.style.height = Math.min(ta.scrollHeight, 200) + 'px';
  }
  const box = $('#composer-box');
  const isIncog = !!state.sessions[state.activeId]?.incognito;
  if (box) box.style.borderColor = state.taFocus ? (isIncog ? 'var(--inc)' : 'var(--ac)') : (isIncog ? 'rgba(159,122,234,.45)' : 'var(--bd)');
  const count = $('#composer-count');
  if (count) {
    count.textContent = `${state.draft.length} car.`;
    count.style.visibility = state.draft.trim() ? 'visible' : 'hidden';
  }
  const btn = $('#composer-send');
  if (btn) {
    const ok = canSendNow();
    btn.disabled = !ok;
    btn.style.background = ok ? (isIncog ? 'var(--inc)' : 'var(--ac)') : 'var(--bg3)';
    btn.style.color = ok ? '#fff' : 'var(--tx3)';
    btn.style.cursor = ok ? 'pointer' : 'default';
  }
}

function focusComposer() {
  const ta = $('[data-input="draft"]');
  if (ta && !state.sending) {
    updateComposer();
  }
}

function scrollToBottom() {
  const el = $('#chat-scroll');
  if (el) el.scrollTop = el.scrollHeight;
}

// ----------------------------------------------------------------- compositor: menú +, adjuntos, voz
function closePlusMenu() {
  if (!state.plusMenu) return;
  state.plusMenu = false;
  state.plusSub = false;
  render();
}

function plusMenuItems(scope) {
  return $$(':scope > [role^="menuitem"]:not([disabled]), :scope > .la-sub-wrap > [role^="menuitem"]:not([disabled])', scope);
}

function focusMenuItem(i) {
  const items = plusMenuItems($('.la-plus-menu') || document.createElement('div'));
  if (items.length) items[(i + items.length) % items.length].focus();
}

// Flechas ↑/↓ (con Home/End) recorren el menú; → abre Herramientas; ← vuelve. Esc lo maneja el
// listener global. Enter/Espacio son el clic nativo del <button>.
function handlePlusMenuKey(e) {
  const inSub = !!e.target.closest('.la-sub-menu');
  const scope = inSub ? $('.la-sub-menu') : $('.la-plus-menu');
  const items = inSub ? $$('[role^="menuitem"]:not([disabled])', scope) : plusMenuItems(scope);
  const i = items.indexOf(e.target);
  const go = (n) => { e.preventDefault(); items[(n + items.length) % items.length]?.focus(); return true; };
  switch (e.key) {
    case 'ArrowDown': return go(i + 1);
    case 'ArrowUp': return go(i - 1);
    case 'Home': return go(0);
    case 'End': return go(items.length - 1);
    case 'ArrowRight':
      if (!inSub && e.target.dataset.action === 'togglePlusSub') {
        e.preventDefault();
        if (!state.plusSub) { state.plusSub = true; render(); }
        $('.la-sub-menu [role^="menuitem"]:not([disabled])')?.focus();
        return true;
      }
      return false;
    case 'ArrowLeft':
      if (inSub) {
        e.preventDefault();
        state.plusSub = false;
        render();
        $('[data-action="togglePlusSub"]')?.focus();
        return true;
      }
      return false;
    case 'Tab': closePlusMenu(); return false;
  }
  return false;
}

function canSendNow() {
  if (state.sending || state.compacting) return false;
  if (state.attachments.some(a => a.status === 'uploading')) return false;
  return !!state.draft.trim() || state.attachments.some(a => a.status === 'ready');
}

let _attSeq = 0;
async function uploadFiles(files) {
  if (!state.activeId) await newChat();
  const session = state.activeId;
  const sess = state.sessions[session];
  const incognito = !!sess?.incognito;
  for (const file of files) {
    if (state.attachments.length >= UPLOAD_MAX_FILES) {
      showToast(`Máximo ${UPLOAD_MAX_FILES} adjuntos por mensaje`, 3000);
      break;
    }
    if (file.size > UPLOAD_MAX_BYTES) {
      showToast(`"${file.name}" supera 20 MB`, 3000);
      continue;
    }
    const isImg = /^image\/(png|jpe?g|webp|gif)$/.test(file.type);
    const item = {
      localId: `a${++_attSeq}`, id: null, name: file.name || 'archivo', size: file.size,
      kind: isImg ? 'image' : 'text', status: 'uploading',
      preview: isImg ? URL.createObjectURL(file) : null,
    };
    state.attachments.push(item);
    render();
    try {
      const fd = new FormData();
      fd.append('file', file, item.name);
      fd.append('session', session);
      fd.append('incognito', incognito ? 'true' : 'false');
      const res = await apiFetch('/api/upload', { method: 'POST', body: fd });
      if (!res.ok) throw await parseApiError(res);
      const meta = await res.json();
      Object.assign(item, meta, { status: 'ready' });
      if (incognito && sess) sess.hasUploads = true;
      if (meta.kind !== 'image' && item.preview) { URL.revokeObjectURL(item.preview); item.preview = null; }
      if (meta.truncated) showToast(`"${meta.name}" es largo: se envían los primeros caracteres`, 3500);
    } catch (e) {
      state.attachments = state.attachments.filter(a => a !== item);
      if (item.preview) URL.revokeObjectURL(item.preview);
      showToast(`No se pudo adjuntar "${item.name}": ${e.detail || e.message}`, 4500);
    }
    render();
  }
}

function removeAttachment(localId) {
  const a = state.attachments.find(x => x.localId === localId);
  if (a?.preview) URL.revokeObjectURL(a.preview);
  state.attachments = state.attachments.filter(x => x.localId !== localId);
  render();
}

function clearAttachments() {
  for (const a of state.attachments) if (a.preview) URL.revokeObjectURL(a.preview);
  state.attachments = [];
}

function purgeIncognitoUploads(name, keepalive = false) {
  apiFetch(`/api/uploads/${encodeURIComponent(name)}?incognito=true`, { method: 'DELETE', keepalive })
    .catch(() => { /* best-effort: el server barre /tmp tras 24 h */ });
}

// 📸 Captura: el usuario elige ventana/pestaña; tomamos 1 frame y lo adjuntamos como PNG.
async function captureScreen() {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    showToast('Tu navegador no permite capturar la pantalla', 3000);
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
    const video = document.createElement('video');
    video.muted = true;
    video.srcObject = stream;
    await video.play();
    await new Promise(r => (video.videoWidth ? r() : video.addEventListener('loadeddata', r, { once: true })));
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext('2d').drawImage(video, 0, 0);
    const blob = await new Promise(r => canvas.toBlob(r, 'image/png'));
    if (!blob) throw new Error('no se pudo generar la imagen');
    const ts = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
    await uploadFiles([new File([blob], `captura-${ts}.png`, { type: 'image/png' })]);
  } catch (e) {
    if (e?.name !== 'NotAllowedError' && e?.name !== 'AbortError') {
      showToast(`No se pudo capturar la pantalla: ${e.message || e}`, 4000);
    }
  } finally {
    stream?.getTracks().forEach(t => t.stop());
  }
}

// 🎙 Dictado: MediaRecorder → /api/transcribe (Whisper local) → texto al compositor (no envía).
let _rec = null; // {recorder, stream, chunks, t0, timer, cancelled}
function recMime() {
  const opts = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
  return opts.find(m => window.MediaRecorder?.isTypeSupported?.(m)) || '';
}

async function toggleRecording() {
  if (state.recState === 'recording') { stopRecording(false); return; }
  if (state.recState !== 'idle' || state.sttDisabled) return;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    showToast(e?.name === 'NotAllowedError' ? 'Permiso de micrófono denegado' : `No se pudo abrir el micrófono: ${e.message || e}`, 4000);
    return;
  }
  const mime = recMime();
  const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
  _rec = { recorder, stream, chunks: [], t0: Date.now(), cancelled: false, timer: null };
  recorder.ondataavailable = (ev) => { if (ev.data?.size) _rec?.chunks.push(ev.data); };
  recorder.onstop = () => finishRecording();
  recorder.start(250);
  state.recState = 'recording';
  render();
  _rec.timer = setInterval(() => {
    if (!_rec) return;
    const ms = Date.now() - _rec.t0;
    const el = $('#rec-time');
    if (el) el.textContent = `${Math.floor(ms / 60000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, '0')}`;
    if (ms >= REC_MAX_MS) stopRecording(false); // máx. 2 min
  }, 250);
}

function stopRecording(cancel) {
  if (!_rec) return;
  _rec.cancelled = !!cancel;
  clearInterval(_rec.timer);
  if (_rec.recorder.state !== 'inactive') _rec.recorder.stop();
  else finishRecording();
}

async function finishRecording() {
  const rec = _rec;
  _rec = null;
  if (!rec) return;
  rec.stream.getTracks().forEach(t => t.stop());
  if (rec.cancelled || !rec.chunks.length) {
    state.recState = 'idle';
    render();
    return;
  }
  const type = rec.recorder.mimeType || rec.chunks[0].type || 'audio/webm';
  const ext = type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm';
  state.recState = 'transcribing';
  render();
  try {
    const fd = new FormData();
    fd.append('file', new Blob(rec.chunks, { type }), `dictado.${ext}`);
    const res = await apiFetch('/api/transcribe', { method: 'POST', body: fd });
    if (!res.ok) throw await parseApiError(res);
    const text = ((await res.json()).text || '').trim();
    if (text) {
      state.draft = state.draft.trim() ? `${state.draft.replace(/\s+$/, '')} ${text}` : text;
    } else {
      showToast('No se entendió el audio', 2500);
    }
  } catch (e) {
    if (e.status === 503 || e.status === 502 || !e.status) {
      state.sttDisabled = `Dictado no disponible: ${e.detail || e.message}`;
    }
    showToast(`No se pudo transcribir: ${e.detail || e.message}`, 4500);
  } finally {
    state.recState = 'idle';
    render();
    const ta = $('[data-input="draft"]');
    if (ta) { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }
  }
}

// ----------------------------------------------------------------- streaming chat
const turnSnapshots = new Map();
const turnSnapKey = (name, idx) => `${state.profile || ''}\u0000${name}\u0000${idx}`;

function defaultTurnOpts(name, sess) {
  const isIncog = !!sess.incognito;
  const toolGroups = ['web', 'vault', 'html', 'workspace'].filter(k => capOn(k, isIncog));
  if (toolGroups.length) toolGroups.push('skills');
  return {
    model: state.modelId,
    temperature: state.temp,
    top_p: state.topP,
    max_tokens: state.maxTok || null,
    num_ctx: state.ctx === 'auto' ? null : ctxTokens(state.ctx),
    // null = el backend usa SOUL.md fresco del perfil; solo un override explícito viaja
    system: getSoulOverride(name),
    use_tools: toolGroups.length > 0,
    tool_groups: toolGroups,
    think: state.caps.thinking,
    use_memory: isIncog ? false : state.caps.memoria,
    incognito: isIncog,
    mcp_servers: state.selectedMcps,
  };
}

async function runTurn(name, sess, text, attRefs, opts, priorHistory) {
  const isIncog = !!sess.incognito;
  state.sending = true;
  state.abortCtrl = new AbortController();

  sess.messages.push(attRefs.length ? { role: 'user', content: text, attachments: attRefs } : { role: 'user', content: text });
  sess.updated = Date.now() / 1000;

  // assistant message placeholder
  const aiIdx = sess.messages.length;
  sess.messages.push({ role: 'assistant', content: '', think: '', streaming: true, model: opts.model || state.modelId });
  turnSnapshots.set(turnSnapKey(name, aiIdx), { text, attRefs, opts: { ...opts } });
  render();

  try {
    const body = {
      session: name,
      message: text,
      ...opts,
      history: priorHistory,
    };
    // sin adjuntos el request queda idéntico al de siempre
    if (attRefs.length) body.attachments = attRefs.map(a => a.id);

    // apiFetch: el streaming también lleva X-LocalAgent-Profile (el turno corre en el perfil activo)
    const res = await apiFetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: state.abortCtrl.signal,
    });
    if (!res.ok) throw await parseApiError(res);
    if (!res.body) throw new Error('El navegador no soporta streaming.');

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop(); // last incomplete one stays in the buffer
      for (const line of lines) {
        if (!line.trim()) continue;
        try {
          const ev = JSON.parse(line);
          handleEvent(ev, sess, aiIdx, name);
        } catch (e) {
          console.error('NDJSON parse error:', e, line);
        }
      }
    }
    // final line
    if (buf.trim()) {
      try { handleEvent(JSON.parse(buf), sess, aiIdx, name); } catch (e) {}
    }
  } catch (err) {
    const m = sess.messages[aiIdx];
    if (m) {
      m.streaming = false;
      if (err.name === 'AbortError') {
        m.content = 'Generación detenida.';
      } else {
        m.content = `⚠️ Error: ${err.message}`;
        m.error = true;
      }
      render();
    }
  } finally {
    state.sending = false;
    state.abortCtrl = null;
    const last = sess.messages[sess.messages.length - 1];
    if (last && last.streaming) { last.streaming = false; }
    sess.updated = Date.now() / 1000;
    if (!isIncog) await saveSession(name, sess);
    render();
    // auto-compact: free up context once we cross 85% usage, if enabled
    if (!isIncog && state.autoCompact && !state.compacting) {
      const ratio = (sess.ctx || 0) / ctxTokens(state.ctx);
      if (ratio > 0.85) await compactChat();
    }
  }
}

async function sendMessage() {
  const text = state.draft.trim();
  // block while compacting: both would write the same session (race)
  if (!canSendNow()) return;
  if (!state.activeId) await newChat();
  if (!state.modelId) { showAlertModal('Falta modelo', 'Selecciona un modelo primero.'); return; }

  const atts = state.attachments.filter(a => a.status === 'ready' && a.id);
  const attRefs = atts.map(a => ({ id: a.id, name: a.name, kind: a.kind }));
  clearAttachments();
  state.draft = '';

  const name = state.activeId;
  const sess = state.sessions[name];
  const isIncog = !!sess.incognito;
  const priorHistory = isIncog
    ? (sess.messages || []).map(m => ({ role: m.role, content: m.content }))
    : [];
  const opts = defaultTurnOpts(name, sess);
  await runTurn(name, sess, text, attRefs, opts, priorHistory);
}

async function retryMessage(idx) {
  if (state.sending || state.compacting) return;
  const name = state.activeId;
  const sess = state.sessions[name];
  if (!sess) return;
  const failed = sess.messages[idx];
  const userMsg = sess.messages[idx - 1];
  if (!failed || failed.role !== 'assistant' || !failed.error ||
      !userMsg || userMsg.role !== 'user') return;
  const isIncog = !!sess.incognito;
  const snap = turnSnapshots.get(turnSnapKey(name, idx));
  const text = userMsg.content || '';
  const attRefs = Array.isArray(userMsg.attachments)
    ? userMsg.attachments.map(a => ({ id: a.id, name: a.name, kind: a.kind }))
    : [];
  // remove the failed exchange (user + assistant) so the retry does not duplicate the user
  // message, locally or on the server, then send it again with the same options/attachments
  sess.messages.splice(idx - 1, 2);
  const remap = (obj) => {
    const out = {};
    for (const [k, v] of Object.entries(obj || {})) {
      const n = parseInt(k, 10);
      if (n < idx - 1) out[k] = v;
      else if (n > idx) out[String(n - 2)] = v;
    }
    return out;
  };
  if (sess.tools) sess.tools = remap(sess.tools);
  if (sess.mem) sess.mem = remap(sess.mem);
  if (!isIncog) {
    try { await saveSession(name, sess); } catch (e) { console.warn('No se pudo limpiar el turno fallido:', e); }
  }
  const opts = snap ? snap.opts : defaultTurnOpts(name, sess);
  const priorHistory = isIncog
    ? (sess.messages || []).map(m => ({ role: m.role, content: m.content }))
    : [];
  await runTurn(name, sess, text, attRefs, opts, priorHistory);
}

function handleEvent(ev, sess, aiIdx, name) {
  const m = sess.messages[aiIdx];
  if (!m) return;
  if (ev.type === 'token') {
    m.content += ev.token || '';
    m.phase = 'answer';
  } else if (ev.type === 'think') {
    m.think = (m.think || '') + (ev.token || '');
    m.phase = 'think';
  } else if (ev.type === 'tool') {
    sess.tools = sess.tools || {};
    sess.tools[aiIdx] = sess.tools[aiIdx] || [];
    sess.tools[aiIdx].push({ tool: ev.name, args: ev.args, result: '' });
    render();
    return;
  } else if (ev.type === 'tool_result') {
    const list = (sess.tools || {})[aiIdx] || [];
    const entry = [...list].reverse().find(c => c.tool === ev.name && !c.result);
    if (entry) entry.result = ev.result || '(sin salida)';
    render();
    return;
  } else if (ev.type === 'recall') {
    if (ev.count > 0) m.recall = ev.count;
  } else if (ev.type === 'done') {
    m.content = ev.reply;
    // keep m.think: it stays as a collapsible "Razonamiento" block
    m.phase = 'answer';
    m.streaming = false;
    m.meta = ev.meta;
    if (ev.usage) {
      sess.ctx = ev.usage.ctx ?? sess.ctx;
      sess.tokens = (sess.tokens || 0) + (ev.usage.total || 0);
    }
    if (ev.calls?.length) sess.tools[aiIdx] = ev.calls;
    if (ev.saved_facts?.length) { sess.mem = sess.mem || {}; sess.mem[aiIdx] = ev.saved_facts; }
    if (ev.interrupted) m.interrupted = true;
    if (ev.title) sess.title = ev.title;
  } else if (ev.type === 'error') {
    m.error = true;
    if (ev.text) m.content = ev.text;
  } else if (ev.type === 'warning') {
    console.warn(ev.text);
    showToast(ev.text || 'Aviso', 3500);
  }
  // throttled updates; during streaming, patch ONLY the live nodes (no full re-render → no flicker)
  if (!state._raf) {
    state._raf = requestAnimationFrame(() => {
      state._raf = null;
      streamPatch(sess, aiIdx);
    });
  }
}

const STREAM_CURSOR = '<span style="display:inline-block;width:8px;height:16px;background:var(--ac);border-radius:2px;margin-left:3px;vertical-align:text-bottom;animation:lcCursor .9s steps(1) infinite"></span>';

// Incrementally update the streaming message's content/think nodes instead of re-rendering
// the whole app (the source of the flicker). Falls back to one full render only when the DOM
// structure must change: first content token, the reasoning block appearing, etc.
function streamPatch(sess, aiIdx) {
  const m = sess.messages[aiIdx];
  if (!m || !m.streaming) { render(); return; }
  const cNode = document.getElementById('stream-content');
  const tNode = document.getElementById('stream-think');
  const needFull = (m.content && !cNode) || (m.phase === 'think' && m.think && !tNode);
  if (needFull) { render(); return; }
  if (tNode && m.phase === 'think') tNode.textContent = m.think;
  if (cNode) cNode.innerHTML = mdToHtml(m.content) + STREAM_CURSOR;
  pinScroll();
}

function pinScroll() {
  const sc = document.getElementById('chat-scroll');
  if (sc && sc.scrollHeight - sc.scrollTop - sc.clientHeight < 140) sc.scrollTop = sc.scrollHeight;
}

function stopMessage() {
  if (state.abortCtrl) state.abortCtrl.abort();
}

// ----------------------------------------------------------------- init
// Decide el perfil inicial: el guardado en localStorage si sigue existiendo; si no, el default
// del servidor; si no hay default, modo legacy ('' = sin header, compat 100% con el server).
async function resolveInitialProfile() {
  await loadProfiles();
  if (state.profilesError) {
    // servidor sin perfiles (404) u otro error: no mandar un header que el server rechazaría
    if (state.profilesError.status === 404) state.profile = '';
    return;
  }
  const names = state.profiles.map(p => p.name);
  if (state.profile && !names.includes(state.profile)) {
    state.profile = '';
  }
  if (!state.profile && state.defaultProfile && names.includes(state.defaultProfile)) {
    state.profile = state.defaultProfile;
  }
  localStorage.setItem('la-profile', state.profile || '');
}

// Tooltip visible para botones de solo ícono ([data-tip]), al hover y al foco por teclado.
// Un único nodo fijo fuera de #root: no lo recortan contenedores con overflow (píldoras) ni se
// pierde en los re-render. aria-label sigue siendo el nombre accesible; esto es lo visual.
function initTooltips() {
  const tip = document.createElement('div');
  tip.className = 'la-tooltip';
  tip.setAttribute('role', 'presentation');
  tip.setAttribute('aria-hidden', 'true');
  document.body.appendChild(tip);
  let cur = null;
  const hide = () => { cur = null; tip.classList.remove('show'); };
  const show = (el) => {
    const text = el.dataset.tip;
    if (!text) return;
    cur = el;
    tip.textContent = text;
    tip.classList.add('show');
    const r = el.getBoundingClientRect();
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    const below = r.bottom + 6 + th < window.innerHeight - 4;
    const left = Math.max(6, Math.min(window.innerWidth - tw - 6, r.left + r.width / 2 - tw / 2));
    tip.style.left = `${left}px`;
    tip.style.top = `${below ? r.bottom + 6 : r.top - th - 6}px`;
  };
  const canHover = window.matchMedia?.('(hover: hover)').matches;
  document.addEventListener('mouseover', (e) => {
    if (!canHover) return;
    const el = e.target.closest?.('[data-tip]');
    if (el && el !== cur) show(el); else if (!el && cur) hide();
  });
  document.addEventListener('focusin', (e) => {
    const el = e.target.closest?.('[data-tip]');
    if (el && el.matches(':focus-visible')) show(el); else hide();
  });
  document.addEventListener('focusout', hide);
  document.addEventListener('mousedown', hide, true);
  document.addEventListener('scroll', hide, true);
  window.addEventListener('blur', hide);
  // el botón bajo el cursor puede desaparecer en un re-render: no dejar el tooltip colgado
  new MutationObserver(() => { if (cur && !cur.isConnected) hide(); })
    .observe(document.getElementById('root'), { childList: true });
}

async function init() {
  attachEvents(); // only once: #root persists and the listeners were accumulating on each render
  // <details> del verificador: recordamos cuáles abrió el usuario (render() reemplaza el DOM)
  document.addEventListener('toggle', (e) => {
    const d = e.target;
    if (!d.classList?.contains('la-verify')) return;
    if (d.open) verifyOpen.add(d.dataset.vkey); else verifyOpen.delete(d.dataset.vkey);
  }, true);
  initTooltips();
  document.addEventListener('click', (e) => {
    if (e.target.closest?.('.la-plus-menu')) return; // clics dentro del menú + no lo cierran
    if (state.modelMenu || state.moreMenu || state.menuId || state.profileMenu || state.plusMenu) {
      state.modelMenu = false; state.moreMenu = false; state.menuId = null; state.profileMenu = false;
      state.plusMenu = false; state.plusSub = false;
      render();
    }
  });
  // input de archivos fuera de #root: sobrevive a los re-render mientras el selector está abierto
  const fileInput = document.createElement('input');
  Object.assign(fileInput, { type: 'file', multiple: true, id: 'la-file-input', hidden: true });
  fileInput.addEventListener('change', () => {
    const files = Array.from(fileInput.files || []);
    fileInput.value = '';
    if (files.length) uploadFiles(files);
  });
  document.body.appendChild(fileInput);
  // los adjuntos de chats incógnito viven en /tmp del server: se borran al cerrar la pestaña
  window.addEventListener('pagehide', () => {
    for (const [name, s] of Object.entries(state.sessions)) {
      if (s.incognito && s.hasUploads) purgeIncognitoUploads(name, true);
    }
  });
  try {
    // el perfil va primero: TODAS las llamadas siguientes llevan su header
    await resolveInitialProfile();
    // critical to paint: sessions + models. It renders as soon as these two arrive.
    const [sessions, models] = await Promise.all([
      apiGet('/api/sessions'),
      // sin backend de inferencia la UI igual debe abrir (perfiles, memoria, tools, MCP)
      apiGet('/api/models').catch((e) => {
        console.warn('No se pudieron listar modelos:', e.message);
        return { models: [], default: null };
      }),
    ]);
    state.sessions = sessions;
    const sortedNames = Object.entries(sessions)
      .sort((a, b) => (b[1].updated || 0) - (a[1].updated || 0))
      .map(([k]) => k);
    state.activeId = sortedNames[0] || null;

    state.models = models.models.map(m => ({
      ...m,
      short: shortModelName(m.name),
      tag: m.backend || (`${m.gb} GB` + (m.fits ? '' : ' ⚠️ CPU')),
    }));
    // el backend puede no listar el modelo por defecto (llama-server dormido bajo demanda) y aun
    // así el chat se enruta ahí: lo mostramos igual, marcado como "no listado"
    if (models.default && !state.models.some(m => m.name === models.default)) {
      state.models.push({
        name: models.default, short: shortModelName(models.default), fits: true, unlisted: true,
        backend: models.default_backend || '', tag: models.default_backend || '',
      });
    }
    const pick = state.models.find(m => m.name === state.modelId)
              || state.models.find(m => m.name === models.default)
              || state.models[0];
    state.modelId = pick?.name;
    if (!state.activeId) await newChat(); else render(); // UI already visible, without waiting for the rest
    refreshContextLimit(state.modelId);

    // non-critical: env + mcps + soul (+ config del perfil) llegan después y re-renderizan
    await loadProfileCore();
    render();
  } catch (e) {
    $('#root').innerHTML = `<div style="padding:40px;color:var(--err)">No se pudo conectar con el backend: ${esc(e.message)}</div>`;
    console.error(e);
  }
}

init();
