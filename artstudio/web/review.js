// Review inbox (start page) and the review view: everything a person has to look at — 3D pipeline gates and
// assets an agent submitted ("accept" gate) — with keyboard review (A approve, R rework, J/K next/prev).
import { S, api, el, toast, guard, fileUrl, badge, refreshProject, emit, on } from './core.js';
import { t } from './i18n.js';
import { quickStart, recentAssets } from './home.js';

export const op = (name, body) => api('/api/ops/' + name, { body: body || {} });
const c3url = (pid, cid, rel) => `/files/${pid}/characters/${cid}/char3d/${rel}`;
const DIRS = [['down', '↓ Front'], ['left', '← Left'], ['right', '→ Right'], ['up', '↑ Back']];
const STAGE = { g1: 'G1 four-view', g2: 'G2 3D model', g3: 'G3 action', g4: 'G4 pixel sprites' };
const ACTIONS = ['idle', 'walk', 'attack', 'cast', 'hit', 'death'];
export const Q = { items: [], rejected: [] };

export function ago(ts) {
  if (!ts) return '';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString();
}
const keyOf = (x) => x.kind === 'char3d' ? `c:${x.character_id}:${x.gate}` : x.kind === 'batch' ? x.key : `a:${x.asset_id}`;

function group(list) {
  const out = [], batches = {};
  for (const x of list) {
    if (x.kind !== 'asset') { out.push({ ...x, key: keyOf(x) }); continue; }
    const k = 'b:' + (x.request_note || '') + ':' + (x.round || 1);
    if (!batches[k]) { batches[k] = { kind: 'batch', key: k, note: x.request_note || '', round: x.round || 1, items: [], since: x.since }; out.push(batches[k]); }
    batches[k].items.push(x);
  }
  return out;
}

export async function loadQueue() {
  if (!S.project) { Q.items = []; Q.rejected = []; } else {
    const all = await op('review_queue', { project: S.project, status: 'all' });
    Q.items = group(all.filter(x => x.status === 'awaiting_review'));
    Q.rejected = all.filter(x => x.status === 'rejected').map(x => ({ ...x, key: keyOf(x) }));
  }
  const n = document.getElementById('nInbox');
  if (n) n.textContent = Q.items.length ? String(Q.items.length) : '';
  return Q;
}
on('project', () => guard(loadQueue));
setInterval(() => { if (S.project) loadQueue().catch(() => {}); }, 20000);

function title(x) {
  if (x.kind === 'batch') return el('h3', {}, el('span', {}, 'Accept'), ' · ', el('span', { 'data-no-i18n': '' }, `${x.items.length} ×`), ' ',
    el('span', {}, x.items.every(i => i.procedural) ? 'Pixel Forge assets' : 'assets'));
  if (x.kind === 'asset') return el('h3', {}, el('span', { 'data-no-i18n': '' }, x.name), ' · ', el('span', {}, 'Accept'));
  return el('h3', {}, el('span', { 'data-no-i18n': '' }, x.name || x.character_id), ' · ', el('span', {}, STAGE[x.stage] || x.stage),
    x.action ? [' · ', el('span', {}, x.action)] : null);
}
function thumbs(x, n = 4) {
  const imgs = x.kind === 'batch' ? x.items.slice(0, 5).map(i => i.thumb && `/files/${i.project_id}/assets/${i.asset_id}/${i.thumb}`)
    : x.kind === 'asset' ? [x.thumb && `/files/${x.project_id}/assets/${x.asset_id}/${x.thumb}`]
    : (x.preview || []).slice(0, n).map(r => c3url(x.project_id, x.character_id, r));
  return el('div', { class: 'thumbs' }, ...imgs.filter(Boolean).map(u => el('img', { src: u, alt: '', loading: 'lazy' })));
}

// ------------------------------------------------------------------ inbox
export async function renderInbox(root, ctx) {
  root.innerHTML = '';
  if (!S.project || S.creating) {
    root.append(el('div', { class: 'ph' }, el('h1', {}, 'Welcome')), el('p', { class: 'muted' }, 'Start by creating a project — it keeps characters, animations and exports together.'), ctx.projectForm());
    return;
  }
  await loadQueue();
  const open = (x) => ctx.show('review', { key: x.key });
  const items = Q.items.map(x => el('div', { class: 'qitem', tabindex: '0', onclick: () => open(x), onkeydown: (e) => { if (e.key === 'Enter') open(x); } },
    thumbs(x), el('div', {}, title(x), x.kind === 'batch' && x.note ? el('div', { class: 'small muted', 'data-no-i18n': '' }, x.note) : null,
      el('div', { class: 'meta' }, badge('Waiting for you', 'acc'), el('span', { class: 'badge' }, ago(x.since)),
        x.is_test_fixture ? badge('TEST FIXTURE', 'fixture') : null, x.kind === 'batch' ? el('span', { class: 'badge' }, 'Redo in place, old result kept') : null)),
    el('button', { class: 'primary' }, x.kind === 'batch' ? 'Look one by one →' : 'Review →')));
  const sent = Q.rejected.map(x => { const r = x.review || {};
    return el('div', { class: 'rw', onclick: () => ctx.show('review', { key: x.key }) }, thumbs(x, 1),
      el('div', {}, title(x), el('div', { class: 'small muted', 'data-no-i18n': '' }, [...(r.reasons || []), r.note].filter(Boolean).join(' · ')),
        x.suggested_rerun?.length ? el('div', { class: 'mono small muted' }, x.suggested_rerun.map(s => `char3d_rerun ${s.node}`).join(' · ')) :
        x.suggested_next ? el('div', { class: 'mono small muted' }, x.suggested_next) : null),
      el('div', {}, badge('waiting for the agent', 'run'), el('div', { class: 'small muted' }, ago(x.since)))); });
  const [mcp, board, jobs] = await Promise.all([op('mcp_status').catch(() => null), op('char3d_list', { project: S.project }).catch(() => ({ characters: [] })),
    api(`/api/jobs?limit=20&project=${S.project}`).catch(() => [])]);
  const live = jobs.filter(j => ['queued', 'running'].includes(j.status));
  const left = el('div', {},
    el('div', { class: 'sec' }, el('h2', {}, 'Waiting for you'), el('span', { class: 'small muted' }, el('kbd', {}, 'A'), ' ', el('span', {}, 'approve'), ' · ', el('kbd', {}, 'R'), ' ', el('span', {}, 'rework'), ' · ', el('kbd', {}, 'J'), '/', el('kbd', {}, 'K'), ' ', el('span', {}, 'next / previous'))),
    ...(items.length ? items : [el('div', { class: 'card' }, el('h3', {}, 'Nothing is waiting for you'),
      el('p', { class: 'muted small' }, 'Agents wait in wait_for_review and continue as soon as you decide. New results appear here.'))]),
    sent.length ? el('div', { class: 'sec' }, el('h2', {}, 'Sent back'), el('span', { class: 'small muted' }, 'the agent applies your notes')) : null, ...sent,
    live.length ? el('div', { class: 'sec' }, el('h2', {}, 'Running')) : null,
    ...live.map(j => el('div', { class: 'rw', onclick: () => ctx.show('activity') }, el('span', { class: 'badge ' + (j.by === 'agent' ? 'acc' : '') }, j.by === 'agent' ? 'Agent' : j.by === 'studio' ? 'Studio' : 'You'),
      el('div', {}, el('b', { 'data-no-i18n': '' }, j.label), el('div', { class: 'small muted', 'data-no-i18n': '' }, j.message || '')),
      el('div', {}, el('div', { class: 'bar' }, el('i', { style: `width:${Math.round((j.progress || 0) * 100)}%` })), el('div', { class: 'small muted' }, `${Math.round((j.progress || 0) * 100)}%`)))),
    el('div', { class: 'sec' }, el('h2', {}, 'Recent assets')), recentAssets(8) || el('p', { class: 'muted small' }, 'No assets yet — use Procedural, Import or Generation.'));
  const sayText = mcp?.say || '';
  const clients = (mcp?.clients || []).map(c => [el('span', {}, c.client === 'claude' ? 'Claude Code' : 'Codex'),
    el('span', {}, badge(c.registered ? 'registered' : 'not registered', c.registered ? 'ok' : 'warn'))]).flat();
  const pipes = board.characters.map(c => { const g = c.nodes.filter(n => n.kind === 'gate');
    const cnt = (s) => g.filter(n => n.status === s).length;
    return [el('span', { 'data-no-i18n': '' }, c.name), el('span', {}, `${cnt('approved')}/${g.length} `, el('span', {}, 'approved'),
      cnt('awaiting_review') ? [' · ', el('b', { 'data-no-i18n': '' }, String(cnt('awaiting_review'))), ' ', el('span', {}, 'waiting')] : null,
      cnt('rejected') ? [' · ', el('b', { 'data-no-i18n': '' }, String(cnt('rejected'))), ' ', el('span', {}, 'sent back')] : null)]; }).flat();
  const right = el('aside', {},
    el('div', { class: 'card' }, el('h3', {}, 'Get an agent working'), el('p', { class: 'small muted' }, 'Say this in Claude Code or Codex — the agent attaches the tools and starts the studio itself:'),
      el('div', { class: 'say', 'data-no-i18n': '' }, sayText), el('button', { onclick: () => copy(sayText) }, 'Copy'),
      clients.length ? el('div', { class: 'kv', style: 'margin-top:10px' }, ...clients) : null,
      mcp && !mcp.clients.some(c => c.registered) ? el('div', { class: 'say', 'data-no-i18n': '' }, mcp.install) : null),
    pipes.length ? el('div', { class: 'card' }, el('h3', {}, '3D pipelines'), el('div', { class: 'kv' }, ...pipes),
      el('button', { class: 'ghost small', style: 'margin-top:8px', onclick: () => ctx.show('board') }, 'Open the board →')) : null,
    Q.items.length ? el('div', { class: 'card' }, el('h3', {}, 'Work yourself'), quickStart(ctx.show)) : null);
  if (!Q.items.length) left.insertBefore(el('div', { class: 'worksec' }, el('div', { class: 'sec' }, el('h2', {}, 'Work yourself')), quickStart(ctx.show)), left.querySelectorAll('.sec')[1] || null);
  root.append(el('div', { class: 'ph' }, el('h1', {}, 'Review'), el('span', { class: 'muted' }, el('b', { 'data-no-i18n': '' }, String(Q.items.length)), ' ', el('span', {}, 'waiting for you'), ' · ',
    el('b', { 'data-no-i18n': '' }, String(Q.rejected.length)), ' ', el('span', {}, 'sent back'))), el('div', { class: 'ibx' }, left, right));
}

export async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast('Copied'); } catch (e) { toast('Could not copy — select the text and copy it yourself', true); }
}

// ------------------------------------------------------------------ review view
const R = { key: null, playing: true, frame: 0, acc: 0, dur: [], speed: 1, bg: 'checker', mode: 'pixel', foot: true, grid: false, onion: false,
  solo: null, codes: new Set(), args: new Set(), note: '', pins: [], panels: [], focus: 0, dec: {}, batch: null };
function resetVerdict() { Object.assign(R, { frame: 0, acc: 0, solo: null, codes: new Set(), args: new Set(), note: '', pins: [], focus: 0, dec: {} }); }

export async function renderReview(root, ctx, opts) {
  if (opts?.key && opts.key !== R.key) { R.key = opts.key; resetVerdict(); }
  await loadQueue();
  const x = Q.items.find(i => i.key === R.key) || Q.rejected.find(i => i.key === R.key);
  if (!x) { R.key = null; return ctx.show('inbox'); }
  root.innerHTML = '';
  R.panels = []; R.batch = null; CUR = null;
  const list = el('div', { class: 'qlist' }, ...Q.items.map(i => el('button', { class: i.key === x.key ? 'cur' : '', onclick: () => ctx.show('review', { key: i.key }) },
    thumbs(i, 1).firstChild || el('span', {}), el('span', {}, title(i)))), el('p', { class: 'small muted' }, el('kbd', {}, 'J'), ' ', el('span', {}, 'next'), ' · ', el('kbd', {}, 'K'), ' ', el('span', {}, 'previous')));
  const h = title(x);
  h.style.cssText = 'margin:0;font-size:20px';
  root.append(el('div', { class: 'ph' }, el('button', { class: 'ghost', onclick: () => ctx.show('inbox') }, '← Inbox'), h));
  if (x.kind === 'char3d') return gateView(root, ctx, x, list);
  return batchView(root, ctx, x.kind === 'batch' ? x : { kind: 'batch', key: x.key, note: x.request_note, items: [x] }, list);
}

function next(ctx) {
  const i = Q.items.findIndex(q => q.key === R.key);
  const rest = Q.items.filter(q => q.key !== R.key);
  if (!rest.length) { R.key = null; toast('Everything reviewed'); return ctx.show('inbox'); }
  ctx.show('review', { key: rest[Math.min(Math.max(i, 0), rest.length - 1)].key });
}

async function gateView(root, ctx, x, list) {
  const g = await op('review_get', { project: x.project_id, character: x.character_id, gate: x.gate });
  const url = (r) => c3url(x.project_id, x.character_id, r);
  root.querySelector('.ph').append(...[el('span', { class: 'mono muted small', 'data-no-i18n': '' }, `${x.gate} · ${g.run_id || ''}`), g.is_test_fixture ? badge('TEST FIXTURE', 'fixture') : null,
    x.status === 'rejected' ? badge('sent back', 'rejected') : null].filter(Boolean));
  const center = el('div', {});
  const o = g.outputs || {};
  if (g.stage === 'g3' && o.pixel) {
    const frames = (mode) => DIRS.map(([d]) => ((mode === 'hd' && o.hd?.[d]?.length) ? o.hd[d] : (o.pixel[d] || [])).map(url));
    const fps = Math.max(1, +o.fps || 10);
    const build = () => {
      center.innerHTML = '';
      R.panels = [];
      const set = frames(R.mode);
      R.dur = set[0].map(() => 1000 / fps);
      if (R.frame >= R.dur.length) R.frame = 0;
      const dirs = el('div', { class: 'dirs', id: 'dirs' });
      DIRS.forEach(([d, label], i) => {
        if (R.solo !== null && R.solo !== i) return;
        const cv = el('canvas', { 'aria-label': label });
        dirs.append(el('div', { class: 'dirp' }, el('div', { class: 'lab' }, el('span', {}, label), el('kbd', {}, String(i + 1))), cv));
        const p = { cv, dir: d, imgs: set[i].map(u => { const im = new Image(); im.src = u; return im; }), ground: null, scale: 2, last: -1 };
        cv.addEventListener('click', (e) => { const r = cv.getBoundingClientRect(); R.playing = false;
          R.pins.push({ n: R.pins.length + 1, direction: d, frame: R.frame, x: +((e.clientX - r.left) / r.width).toFixed(4), y: +((e.clientY - r.top) / r.height).toFixed(4), note: '' });
          drawPins(); upd(); syncTools(); repaintAll(); });
        R.panels.push(p);
      });
      const seg = (key, opts, extra) => el('div', { class: 'grp' }, ...opts.map(([v, l]) => el('button', { 'aria-pressed': String(R[key] === v),
        onclick: () => { R[key] = v; if (extra) extra(); build(); } }, l)));
      const tog = (key, label) => el('button', { 'aria-pressed': String(R[key]), onclick: (e) => { R[key] = !R[key]; e.currentTarget.setAttribute('aria-pressed', String(R[key])); repaintAll(); } }, label);
      const tools = el('div', { class: 'tools' },
        el('div', { class: 'grp' }, el('button', { id: 'rvPlay', title: 'Space', onclick: () => { R.playing = !R.playing; syncTools(); } }, ''),
          el('button', { title: '←', onclick: () => step(-1) }, '◀'), el('span', { class: 'mono', id: 'rvFno', style: 'min-width:56px;text-align:center' }, ''),
          el('button', { title: '→', onclick: () => step(1) }, '▶')),
        el('span', { class: 'lbl' }, 'Speed'), seg('speed', [[0.5, '0.5×'], [1, '1×'], [2, '2×']]),
        el('span', { class: 'lbl' }, 'View'), seg('mode', [['pixel', 'Pixel'], ['hd', 'HD']], () => { R.frame = 0; }),
        el('span', { class: 'lbl' }, 'Background'), seg('bg', [['checker', 'Checker'], ['dark', 'Dark'], ['light', 'Light'], ['tile', 'Floor tiles']]),
        el('span', { class: 'lbl' }, 'Overlays'), el('div', { class: 'grp' }, tog('foot', 'Foot line'), tog('grid', 'Pixel grid'), tog('onion', 'Onion skin'),
          el('button', { disabled: true, title: 'The bone overlay comes from a Blender render pass (real Blender run needed)' }, 'Skeleton')));
      const sd = R.solo ?? 0;
      const strip = el('div', { class: 'strip', id: 'rvStrip' }, ...set[sd].map((u, i) => el('button', { 'data-f': String(i), onclick: () => { R.frame = i; R.acc = 0; R.playing = false; syncTools(); repaintAll(); } },
        el('img', { src: u, alt: '' }))));
      center.append(dirs, tools, el('div', { class: 'small muted' }, 'Keyframes — click to jump; click on any direction to drop an annotation pin'), strip);
      requestAnimationFrame(() => { layout(); syncTools(); repaintAll(); });
    };
    build();
  } else {
    // G1 / G2 / G4: the gate's output images (checks, renders, contact sheets, GIFs), click to enlarge
    const imgs = [];
    const walk = (v, k) => { if (typeof v === 'string' && /\.(png|gif|webp|jpe?g)$/i.test(v)) imgs.push([k, v]);
      else if (Array.isArray(v)) v.forEach(y => walk(y, k)); else if (v && typeof v === 'object') Object.entries(v).forEach(([kk, y]) => walk(y, k ? `${k}.${kk}` : kk)); };
    walk(o, '');
    center.append(el('div', { class: 'gallery' }, ...imgs.slice(0, 24).map(([k, r]) => {
      const im = el('img', { src: url(r), alt: k, loading: 'lazy' });
      im.onclick = (e) => { if (e.altKey) return pinImage(e, r); zoom(url(r)); };
      return el('figure', {}, im, el('figcaption', { class: 'mono', 'data-no-i18n': '' }, `${k} — ${r.split('/').pop()}`));
    })), el('p', { class: 'small muted' }, 'Click an image to enlarge; Alt+click drops an annotation pin on it.'));
  }
  root.append(el('div', { class: 'rv' }, list, center, verdict(ctx, x, g)));
  upd(); drawPins();
}

function pinImage(e, rel) {
  const r = e.currentTarget.getBoundingClientRect();
  R.pins.push({ n: R.pins.length + 1, image: rel, x: +((e.clientX - r.left) / r.width).toFixed(4), y: +((e.clientY - r.top) / r.height).toFixed(4), note: '' });
  drawPins(); upd();
}
function zoom(u) { const z = el('div', { class: 'zoom', onclick: () => z.remove() }, el('img', { src: u, alt: '' })); document.body.append(z); }

let layoutT;
addEventListener('resize', () => { clearTimeout(layoutT); layoutT = setTimeout(() => { if (document.getElementById('dirs')?.isConnected) { layout(); repaintAll(); } }, 120); });
function layout() {
  const box = document.getElementById('dirs');
  if (!box || !R.panels.length) return;
  const im = R.panels[0].imgs.find(i => i.naturalWidth);
  if (!im) { setTimeout(() => { layout(); repaintAll(); }, 150); return; }
  const w = im.naturalWidth, h = im.naturalHeight;
  const W = box.clientWidth, H = Math.max(240, window.innerHeight - 330);
  let cols = R.solo !== null ? 1 : 4;
  let s = Math.floor((W - 16 * cols) / cols / w);
  if (R.solo === null && (s < 3 || window.innerWidth < 900)) { cols = 2; s = Math.min(Math.floor((W - 32) / 2 / w), Math.floor(H / 2 / h)); }
  if (R.solo !== null) s = Math.min(s, Math.floor(H / h));
  box.style.gridTemplateColumns = `repeat(${cols},minmax(0,1fr))`;
  R.panels.forEach(p => { p.scale = Math.max(1, Math.min(R.mode === 'hd' ? 4 : 8, s)); p.last = -1; });
}
function cssVar(n) { return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); }
function groundOf(p) {
  if (p.ground !== null || !p.imgs.every(i => i.complete && i.naturalWidth)) return p.ground;
  const c = document.createElement('canvas'); c.width = p.imgs[0].naturalWidth; c.height = p.imgs[0].naturalHeight;
  const x = c.getContext('2d', { willReadFrequently: true }); let g = 0;
  for (const im of p.imgs) { x.clearRect(0, 0, c.width, c.height); x.drawImage(im, 0, 0); const d = x.getImageData(0, 0, c.width, c.height).data;
    for (let y = c.height - 1; y > g; y--) { let hit = false; for (let k = 0; k < c.width; k++) if (d[(y * c.width + k) * 4 + 3] > 8) { hit = true; break; } if (hit) { g = y + 1; break; } } }
  p.ground = g; return g;
}
function paint(p) {
  const im = p.imgs[R.frame]; if (!im || !im.complete || !im.naturalWidth) return false;
  const w = im.naturalWidth, h = im.naturalHeight, s = p.scale, W = w * s, H = h * s;
  if (p.cv.width !== W || p.cv.height !== H) { p.cv.width = W; p.cv.height = H; }
  const c = p.cv.getContext('2d'); c.imageSmoothingEnabled = false;
  if (R.bg === 'dark' || R.bg === 'light') { c.fillStyle = R.bg === 'dark' ? '#1e1e1e' : '#e9e9e9'; c.fillRect(0, 0, W, H); }
  else if (R.bg === 'tile') { const tt = 16 * s; for (let y = 0; y < H; y += tt) for (let x = 0; x < W; x += tt) { c.fillStyle = ((x / tt + y / tt) % 2) ? '#3b3631' : '#45403a'; c.fillRect(x, y, tt, tt); } }
  else { const tt = 4 * s; c.fillStyle = cssVar('--chk1'); c.fillRect(0, 0, W, H); c.fillStyle = cssVar('--chk2'); for (let y = 0; y < H; y += tt) for (let x = ((y / tt) % 2) * tt; x < W; x += 2 * tt) c.fillRect(x, y, tt, tt); }
  const prev = p.imgs[R.frame - 1];
  if (R.onion && prev?.complete) { c.globalAlpha = 0.28; c.drawImage(prev, 0, 0, W, H); c.globalAlpha = 1; }
  c.drawImage(im, 0, 0, W, H);
  if (R.foot) { const g = groundOf(p); if (g) { c.fillStyle = cssVar('--accent'); c.fillRect(0, g * s, W, 1); } }
  if (R.grid && s >= 3) { c.fillStyle = '#00000026'; for (let x = 0; x < W; x += s) c.fillRect(x, 0, 1, H); for (let y = 0; y < H; y += s) c.fillRect(0, y, W, 1); }
  const err = cssVar('--err');
  for (const pin of R.pins) { if (pin.direction !== p.dir) continue; c.globalAlpha = pin.frame === R.frame ? 1 : 0.35; c.fillStyle = err; c.beginPath(); c.arc(pin.x * W, pin.y * H, 9, 0, 7); c.fill();
    c.fillStyle = '#fff'; c.font = 'bold 11px system-ui'; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText(String(pin.n), pin.x * W, pin.y * H + 0.5); c.globalAlpha = 1; }
  return true;
}
function repaintAll() { R.panels.forEach(p => { p.last = -1; }); }
function step(d) { if (!R.dur.length) return; R.playing = false; R.frame = (R.frame + d + R.dur.length) % R.dur.length; R.acc = 0; syncTools(); }
function syncTools() {
  const b = document.getElementById('rvPlay'); if (b) b.textContent = R.playing ? '❚❚' : '▶';
  const f = document.getElementById('rvFno'); if (f) f.textContent = `${R.frame + 1} / ${R.dur.length}`;
  document.querySelectorAll('#rvStrip button').forEach(x => x.classList.toggle('cur', +x.dataset.f === R.frame));
}
let lastT = performance.now();
function tick(tm) {
  const dt = Math.min(250, tm - lastT); lastT = tm;
  if (R.panels.length && R.panels[0].cv.isConnected) {
    if (R.playing && R.dur.length) { R.acc += dt * R.speed; let changed = false; while (R.acc >= R.dur[R.frame]) { R.acc -= R.dur[R.frame]; R.frame = (R.frame + 1) % R.dur.length; changed = true; } if (changed) syncTools(); }
    for (const p of R.panels) if (p.last !== R.frame && paint(p)) p.last = R.frame;
  }
  requestAnimationFrame(tick);
}
requestAnimationFrame(tick);
new MutationObserver(repaintAll).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

let CUR = null;
function verdict(ctx, x, g) {
  const args = el('div', { class: 'codes', id: 'rvArgs' });
  const argBox = () => {
    args.innerHTML = '';
    const opts = g.stage === 'g3' && R.codes.has('silhouette') ? DIRS.map(([d]) => ['silhouette', d])
      : g.stage === 'g4' ? [...R.codes].filter(c => ['palette_shift', 'lost_detail'].includes(c)).flatMap(c => ACTIONS.map(a => [c, a])) : [];
    for (const [c, a] of opts) { const k = `${c}:${a}`; args.append(el('button', { 'aria-pressed': String(R.args.has(k)), onclick: (e) => { R.args.has(k) ? R.args.delete(k) : R.args.add(k); e.currentTarget.setAttribute('aria-pressed', String(R.args.has(k))); upd(); } }, k)); }
  };
  const codes = el('div', { class: 'codes' }, ...(g.reason_codes || []).map(c => el('button', { 'data-code': c, 'aria-pressed': String(R.codes.has(c)), title: g.rework?.[c]?.hint || '',
    onclick: (e) => { R.codes.has(c) ? R.codes.delete(c) : R.codes.add(c); e.currentTarget.setAttribute('aria-pressed', String(R.codes.has(c))); argBox(); upd(); } }, c)));
  argBox();
  const checks = Object.entries(g.checks || {});
  CUR = { x, g, ctx };
  return el('aside', { class: 'card verdict' }, el('h2', {}, 'Verdict'),
    checks.length ? el('div', { class: 'checks' }, ...checks.map(([k, v]) => el('div', {}, el('b', { style: `color:var(--${v.ok ? 'ok' : 'warn'})` }, v.ok ? '✓' : '!'),
      el('span', { class: 'mono', 'data-no-i18n': '' }, k + (v.value !== undefined && v.value !== null && typeof v.value !== 'object' ? ` — ${v.value}` : ''))))) : el('p', { class: 'small muted' }, 'No automatic checks for this step.'),
    el('h3', {}, 'Rework reasons'), codes, args,
    el('div', { class: 'pins', id: 'rvPins' }),
    el('textarea', { id: 'rvNote', placeholder: t('Note (optional), e.g. the staff passes through the hat brim facing left'), oninput: (e) => { R.note = e.target.value; } }, R.note),
    el('div', { class: 'small muted', style: 'margin-top:8px' }, 'The agent will then run:'), el('div', { class: 'nextcmd', id: 'rvNext', 'data-no-i18n': '' }),
    el('div', { class: 'errm', id: 'rvErr' }),
    el('div', { class: 'acts' }, el('button', { class: 'danger', id: 'rvRework', onclick: () => decide(ctx, x, g, false) }, el('span', {}, 'Rework'), ' ', el('kbd', {}, 'R')),
      el('button', { class: 'primary', id: 'rvApprove', onclick: () => decide(ctx, x, g, true) }, el('span', {}, 'Approve'), ' ', el('kbd', {}, 'A'))),
    (g.reviews || []).length ? [el('h3', {}, 'Review history'), el('div', { class: 'hist' }, ...g.reviews.slice().reverse().map(r => el('div', {},
      el('b', {}, r.decision), ' ', el('span', { class: 'muted' }, ago(r.at)), el('div', { class: 'mono muted', 'data-no-i18n': '' }, [...(r.reasons || []), r.note].filter(Boolean).join(' · ')))))] : null);
}
function reasons() {
  const out = [];
  for (const c of R.codes) { const a = [...R.args].filter(k => k.startsWith(c + ':')); if (a.length) out.push(...a); else out.push(c); }
  return out;
}
function upd() {
  const e = document.getElementById('rvErr'); if (e) e.textContent = '';
  const n = document.getElementById('rvNext'); if (!n || !CUR) return;
  const rs = reasons();
  if (!rs.length && !R.pins.length) { n.textContent = t('(shows up once you pick a reason or drop a pin)'); return; }
  const nodes = [...new Set([...R.codes].map(c => CUR.g.rework?.[c]?.node).filter(Boolean))];
  const hints = [...R.codes].map(c => CUR.g.rework?.[c]?.hint).filter(Boolean);
  n.textContent = `reasons: ${rs.join(' ') || '—'}${R.pins.length ? ` · ${R.pins.length} pin(s)` : ''}\n` +
    (nodes.length ? nodes.map(y => `→ char3d_rerun ${y}`).join('\n') : '→ ' + t('(the agent decides from the pins)')) + (hints.length ? `\n${hints.join('; ')}` : '') +
    (CUR.g.stage === 'g3' ? '\n' + t('other approved actions stay approved') : '');
}
function drawPins() {
  const box = document.getElementById('rvPins'); if (!box) return;
  box.innerHTML = '';
  if (!R.pins.length) return;
  box.append(el('h3', {}, 'Annotations'), ...R.pins.map((p, i) => el('div', {}, el('span', { class: 'pin' }, String(p.n)),
    el('input', { value: p.note, placeholder: p.direction ? `${p.direction} · #${p.frame + 1}` : (p.image || '').split('/').pop(), 'data-no-i18n': '', oninput: (e) => { p.note = e.target.value; } }),
    el('button', { class: 'ghost small', 'aria-label': 'Remove annotation', onclick: () => { R.pins.splice(i, 1); R.pins.forEach((q, k) => { q.n = k + 1; }); drawPins(); upd(); repaintAll(); } }, '✕'))));
}
async function decide(ctx, x, g, ok) {
  const err = document.getElementById('rvErr');
  const rs = reasons();
  if (!ok && !rs.length && !R.pins.length) { err.textContent = t('A rework needs at least one reason code or one annotation pin, so the agent knows what to change.'); return; }
  if (!ok && g.stage === 'g3' && R.codes.has('silhouette') && ![...R.args].some(k => k.startsWith('silhouette:'))) { err.textContent = t('Pick the direction of the silhouette problem.'); return; }
  const anns = R.pins.map(p => { const a = { x: p.x, y: p.y, note: p.note || '' }; if (p.direction) { a.direction = p.direction; a.frame = p.frame; } if (p.image) a.image = p.image; return a; });
  await guard(async () => {
    const r = await op('char3d_review', { project: x.project_id, character: x.character_id, gate: x.gate, decision: ok ? 'approved' : 'rejected',
      reasons: ok ? [] : rs, note: R.note, annotations: ok ? [] : anns });
    toast(ok ? 'Approved' : 'Sent back to the agent');
    if (r?.job) emit('jobs');
    resetVerdict();
    await refreshProject();
    next(ctx);
  });
}

// ------------------------------------------------------------------ accept a batch of generated assets
function batchView(root, ctx, b, list) {
  const assets = b.items.map(i => S.data.assets.find(a => a.id === i.asset_id)).filter(Boolean);
  if (b.note) root.querySelector('.ph').append(el('span', { class: 'small muted', 'data-no-i18n': '' }, b.note));
  const grid = el('div', { class: 'batch', id: 'rvBatch' });
  const sum = el('span', { class: 'small', style: 'margin-left:auto', 'data-no-i18n': '' });
  const draw = () => {
    grid.innerHTML = '';
    assets.forEach((a, i) => {
      const d = R.dec[a.id] || {};
      const frames = (a.animation?.frames || []).filter(f => f.status !== 'rejected');
      const img = el('img', { src: frames[0] ? fileUrl(a, frames[0].file) : '', alt: a.name });
      if (frames.length > 1) { let k = 0; const play = () => { if (!img.isConnected) return; k = (k + 1) % frames.length; img.src = fileUrl(a, frames[k].file); setTimeout(play, frames[k].duration_ms || 100); }; setTimeout(play, frames[0].duration_ms || 100); }
      const proc = a.procedural;
      grid.append(el('div', { class: 'bt' + (i === R.focus ? ' f' : '') + (d.s === 'a' ? ' acc' : d.s === 'r' ? ' rej' : ''), tabindex: '0',
        onfocus: () => { R.focus = i; grid.querySelectorAll('.bt').forEach((y, k) => y.classList.toggle('f', k === i)); } },
        img, el('div', { 'data-no-i18n': '' }, el('b', {}, a.name)),
        proc ? el('div', { class: 'mono small muted', 'data-no-i18n': '', style: 'overflow-wrap:anywhere' }, `${proc.builder} ${JSON.stringify(proc.params || {})}${Object.keys(proc.edits || {}).length ? ' ' + JSON.stringify(proc.edits) : ''}`) : null,
        a.review?.round > 1 ? el('div', { class: 'small muted' }, el('span', {}, 'round'), ` ${a.review.round}`) : null,
        el('div', { class: 'row' }, el('button', { 'aria-pressed': String(d.s === 'a'), onclick: () => set(a.id, 'a') }, '✓ Accept'),
          el('button', { 'aria-pressed': String(d.s === 'r'), onclick: () => set(a.id, 'r') }, '↺ Rework')),
        d.s === 'r' ? el('input', { 'data-rn': a.id, value: d.n || '', placeholder: 'What should change? The agent redoes it with forge_redo', oninput: (e) => { R.dec[a.id].n = e.target.value; } }) : null));
    });
    const v = Object.values(R.dec);
    sum.textContent = `${v.filter(d => d.s === 'a').length} ✓ · ${v.filter(d => d.s === 'r').length} ↺ · ${assets.length - v.length} ?`;
  };
  const set = (id, s) => { R.dec[id] = { ...(R.dec[id] || {}), s }; draw(); if (s === 'r') setTimeout(() => grid.querySelector(`[data-rn="${CSS.escape(id)}"]`)?.focus(), 0); };
  R.batch = { assets, set, draw, grid };
  const err = el('div', { class: 'errm' });
  const submit = () => guard(async () => {
    if (assets.some(a => !R.dec[a.id])) { err.textContent = t('Some assets are still undecided.'); return; }
    if (assets.some(a => R.dec[a.id].s === 'r' && !(R.dec[a.id].n || '').trim())) { err.textContent = t('Write one line on what to change for each rework.'); return; }
    for (const a of assets) { const d = R.dec[a.id]; await op('asset_decide', { project: a.project_id, asset: a.id, decision: d.s === 'a' ? 'approved' : 'rejected', note: d.n || '' }); }
    toast('Decisions saved'); resetVerdict(); await refreshProject(); next(ctx);
  });
  root.append(el('div', { class: 'rv' }, list, el('div', { class: 'bspan' }, grid,
    el('div', { class: 'card row', style: 'margin-top:12px' }, el('span', { class: 'small muted' }, 'Accept = goes to the library as approved. Rework = the agent redoes the same asset with forge_redo; the old result stays as a version.'),
      sum, el('button', { onclick: () => { assets.forEach(a => { if (!R.dec[a.id]) R.dec[a.id] = { s: 'a' }; }); draw(); } }, 'Accept the rest'), el('button', { class: 'primary', id: 'rvSubmit', onclick: submit }, 'Submit decisions')), err)));
  draw();
}

// keyboard: only while the review view is open and focus is not in a text field
document.addEventListener('keydown', (e) => {
  const tab = document.getElementById('tab-review');
  if (!tab?.classList.contains('active') || e.ctrlKey || e.metaKey || e.altKey) return;
  if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || '') || document.getElementById('scrim')?.classList.contains('on')) return;
  const k = e.key.toLowerCase();
  const i = Q.items.findIndex(q => q.key === R.key);
  if ((k === 'j' || k === 'k') && Q.items.length) { const n = Q.items[(i + (k === 'j' ? 1 : -1) + Q.items.length) % Q.items.length]; window.studioShowTab('review', { key: n.key }); return; }
  if (CUR && R.panels.length + 1) {
    if (k === ' ') { e.preventDefault(); R.playing = !R.playing; syncTools(); }
    else if (e.key === 'ArrowLeft') step(-1); else if (e.key === 'ArrowRight') step(1);
    else if (k === 'a') document.getElementById('rvApprove')?.click(); else if (k === 'r') document.getElementById('rvRework')?.click();
    else if (/^[1-4]$/.test(k) && R.panels.length) { R.solo = R.solo === +k - 1 ? null : +k - 1; window.studioShowTab('review', { key: R.key }); }
    else if ((k === '0' || k === 'escape') && R.solo !== null) { R.solo = null; window.studioShowTab('review', { key: R.key }); }
  } else if (R.batch?.grid?.isConnected) {
    const a = R.batch.assets[R.focus]; if (!a) return;
    if (k === 'a') { R.batch.set(a.id, 'a'); R.focus = Math.min(R.focus + 1, R.batch.assets.length - 1); R.batch.draw(); }
    else if (k === 'r') R.batch.set(a.id, 'r');
    else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { R.focus = Math.max(0, Math.min(R.batch.assets.length - 1, R.focus + (e.key === 'ArrowRight' ? 1 : -1))); R.batch.draw(); }
  }
});
