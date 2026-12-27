// System & settings: service health (with the reason and the fix), agent (MCP) registration, project settings and
// the danger zone. loadHealth() also fills the three health dots in the top bar.
import { S, L, api, el, toast, guard, refreshProject, select, on } from './core.js';
import { op, copy } from './review.js';

let H = null;      // last system_health result (Blender / Python tools / ComfyUI)

function detail(x) {
  if (!x) return '';
  return [x.version && `v${x.version}`, x.path || x.url, x.reason, x.fix, x.error, (x.missing_models || []).length ? `missing: ${x.missing_models.join(', ')}` : '']
    .filter(Boolean).join(' · ');
}

export async function loadHealth(full = false) {
  try { H = await op('system_health', { skip_models: !full }); } catch (e) { H = null; }
  drawDots();
  return H;
}
on('providers', () => drawDots());

function dots() {
  const prov = (id) => S.providers.find(p => p.id === id);
  const c = prov('comfyui'), x = prov('codex');
  return [
    ['ComfyUI', c ? c.status.available : null, c ? (c.status.available ? (c.status.details?.is_mock ? 'MOCK server (test fixtures)' : 'reachable') : c.status.reason) : ''],
    ['Blender', H ? H.blender.ok : null, H ? detail(H.blender) : 'not checked yet'],
    ['Codex', x ? x.status.available : null, x ? (x.status.available ? 'found and logged in' : x.status.reason) : ''],
  ];
}

let pop = null;
function drawDots() {
  const box = document.getElementById('health');
  if (!box) return;
  box.innerHTML = '';
  for (const [name, ok, why] of dots()) {
    box.append(el('button', { class: 'hd ' + (ok === null ? 'unk' : ok ? '' : 'bad'), title: why || '', onclick: (e) => {
      e.stopPropagation();
      if (pop) pop.remove();
      const r = e.currentTarget.getBoundingClientRect();
      pop = el('div', { class: 'pop', style: `top:${r.bottom + 6}px;left:${Math.max(8, Math.min(r.left, innerWidth - 330))}px` },
        el('b', {}, name), ' ', el('span', { class: 'badge ' + (ok ? 'ok' : 'err') }, ok ? 'available' : 'unavailable'),
        el('p', { class: 'small', 'data-no-i18n': '' }, why || ''),
        el('button', { class: 'small', onclick: () => { pop.remove(); pop = null; window.studioShowTab('system'); } }, 'Open System & settings'));
      document.body.append(pop);
    } }, el('b', {}), name));
  }
}
document.addEventListener('click', (e) => { if (pop && !e.target.closest('.pop')) { pop.remove(); pop = null; } });

export async function renderSystem(root, ctx) {
  root.innerHTML = '';
  const [mcp] = await Promise.all([op('mcp_status').catch(() => null), H ? null : loadHealth()]);
  const row = (ok, name, text) => el('div', { class: 'hrow2' }, el('b', { class: ok === null ? 'unk' : ok ? '' : 'bad' }),
    el('div', {}, el('b', {}, name), el('div', { class: 'small ' + (ok ? 'muted' : ''), 'data-no-i18n': '' }, text || '')));
  const services = el('div', { class: 'card' }, el('h3', {}, 'Services'),
    ...S.providers.map(p => row(p.status.available, p.name, p.status.available ? Object.entries(p.status.details || {}).filter(([k, v]) => v != null && typeof v !== 'object' && !['verified', 'engine', 'note', 'is_mock'].includes(k)).map(([k, v]) => `${k}: ${v}`).join(' · ') : p.status.reason)),
    el('div', { class: 'row' }, el('button', { class: 'primary', onclick: () => ctx.show('envs') }, L('Install / start ComfyUI', '部署 / 启动 ComfyUI')), el('button', { onclick: () => ctx.show('connections') }, L('Connections', 'API 与接口')), el('button', { onclick: () => ctx.show('settings') }, L('Settings', '参数设置'))),
    H ? [row(H.blender.ok, 'Blender (3D pipeline)', detail(H.blender)), row(H.python_tools.ok, 'Python tools (scipy)', detail(H.python_tools)),
      row(H.comfyui.ok, 'ComfyUI for the 3D pipeline', detail(H.comfyui)), row(null, 'GPU lock', H.gpu_lock.busy ? 'busy' : 'free — ComfyUI and Blender never run at the same time')] : null,
    el('div', { class: 'row', style: 'margin-top:8px' }, el('button', { onclick: () => guard(async () => { await loadHealth(true); toast('Checked'); renderSystem(root, ctx); }) }, 'Check again (incl. ComfyUI models)')));
  const agents = el('div', { class: 'card' }, el('h3', {}, 'Agents (MCP)'),
    mcp ? el('div', { class: 'kv' }, ...mcp.clients.flatMap(c => [el('span', {}, c.client === 'claude' ? 'Claude Code' : 'Codex'),
      el('span', {}, el('span', { class: 'badge ' + (c.registered ? 'ok' : 'warn') }, c.registered ? 'registered' : 'not registered'), ' ', el('span', { class: 'mono small muted', 'data-no-i18n': '' }, c.file))]),
      el('span', {}, 'This repository'), el('span', { class: 'mono small' }, mcp.project_file ? '.mcp.json ✓' : '.mcp.json —'),
      el('span', {}, 'Studio address'), el('span', { class: 'mono small', 'data-no-i18n': '' }, mcp.url || location.origin + '/')) : null,
    el('p', { class: 'small muted' }, 'Register once so agents in any folder see the studio:'),
    el('div', { class: 'say', 'data-no-i18n': '' }, mcp?.install || 'python -m artstudio mcp install --client all'),
    el('div', { class: 'row' }, el('button', { onclick: () => copy(mcp?.install || 'python -m artstudio mcp install --client all') }, 'Copy command'),
      el('button', { onclick: () => copy(mcp?.say || '') }, 'Copy the sentence for an agent')));
  const sources = el('div', { class: 'card' }, el('h3', {}, 'Asset sources (assets_local)'),
    el('p', { class: 'small muted' }, 'Mounted packs, unrecognised folders (use template / fill in / ignore) and the assets_local folder are managed on the Asset Import page.'),
    el('button', { onclick: () => ctx.show('import') }, 'Open asset sources'));
  const cards = [services, agents, sources];
  if (S.project && S.data) {
    const d = S.data;
    const lang = select([['en', 'English'], ['zh-CN', '中文']], d.project.prompt_language || 'en');
    lang.onchange = () => guard(async () => { await api(`/api/projects/${S.project}/settings`, { body: { prompt_language: lang.value } }); toast('Saved'); await refreshProject(); });
    cards.push(el('div', { class: 'card' }, el('h3', {}, 'Project'), el('p', { class: 'muted small', 'data-no-i18n': '' }, `${d.project.name} · ${d.project.game || ''} · ${d.project.default_style} · id ${d.project.id}`),
      el('div', { class: 'row' }, el('label', {}, 'Prompt language', lang)), ctx.deleteProjectBox(d.project)));
  }
  root.append(el('div', { class: 'ph' }, el('h1', {}, 'System & settings')), el('div', { class: 'sys' }, ...cards));
}
