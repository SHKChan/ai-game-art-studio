// Shell (P4): left navigation (5 sections + Agent activity + System), a sub-menu per section, top bar with project,
// search (Ctrl+K) and service health dots. Every page keeps its own <section id="tab-…"> and render function.
import { initI18n, setLang, LANGS, getLang, t } from './i18n.js';
import { S, fill, L, api, el, toast, guard, on, emit, refreshProject, select, readFile, waitJob } from './core.js';
import { renderAnimation, openAsset } from './anim.js';
import { renderCharacter, renderProcedural, renderImport, renderGenerate, renderExport } from './studios.js';
import { renderWizard } from './wizard.js';
import { renderForge } from './forge.js';
import { renderLibrary, renderStorage } from './library.js';
import { renderRemix, renderProp3d } from './remix.js';
import { renderFlow, renderQueue, renderProfiles } from './flow.js';
import { renderEnvs, renderConnections, renderSettings } from './envs.js';
import { renderEasy, renderEasy3d } from './easy.js';
import { renderSkills } from './skills.js';
import { renderLive, initPill } from './live.js';
import { renderAgents } from './agents.js';
import { renderInbox, renderReview } from './review.js';
import { renderBoard } from './board.js';
import { renderActivity, pollJobs } from './activity.js';
import { renderSystem, loadHealth } from './system.js';
import { initPalette } from './palette.js';

const SECTIONS = {
  inbox: [['inbox', 'Inbox']],
  easy: [['easy', 'Draw'], ['easy3d', 'Picture to 3D'], ['live', 'Live dashboard']],
  characters: [['board', 'Board'], ['wizard', 'Motion Studio'], ['character', 'Character details'], ['animation', 'Animation editor']],
  forge: [['forge', 'Pixel Forge'], ['skills', 'Skill composer'], ['procedural', 'Pixel documents']],
  remix: [['remix', 'Remix'], ['prop3d', '3D turnaround']],
  assets: [['library', 'Library'], ['import', 'Asset Import'], ['storage', 'Trash & disk space']],
  flow: [['flow', 'Overview'], ['queue', 'Queue & runs'], ['profiles', 'Profiles & rules'], ['agents', 'Agent access'], ['generate', 'Generation & workflows']],
  export: [['export', 'Export']],
  activity: [['activity', 'Agent activity']],
  system: [['system', 'Health & settings'], ['envs', 'Environments'], ['connections', 'Connections'], ['settings', 'Settings']],
};
const ALIAS = { home: 'inbox' };
const HIDDEN = { review: 'inbox' };          // tabs without a sub-menu entry, and the section they belong to
const ctx = () => ({ show: showTab, projectForm, deleteProjectBox, loadProjects });
const RENDER = { inbox: (r, o) => renderInbox(r, ctx(), o), review: (r, o) => renderReview(r, ctx(), o), board: (r, o) => renderBoard(r, ctx(), o),
  wizard: renderWizard, forge: renderForge, library: needs(renderLibrary), character: renderCharacter, animation: renderAnimation,
  procedural: renderProcedural, import: renderImport, generate: renderGenerate, export: renderExport,
  easy: needs(renderEasy), easy3d: needs(renderEasy3d), live: renderLive, skills: needs(renderSkills), agents: renderAgents,
  remix: needs(renderRemix), prop3d: needs(renderProp3d), storage: renderStorage, flow: renderFlow, queue: renderQueue, profiles: renderProfiles,
  envs: renderEnvs, connections: renderConnections, settings: renderSettings,
  activity: (r) => renderActivity(r, ctx()), system: (r) => renderSystem(r, ctx()) };
let current = 'inbox';
const drawing = new Map();
function needs(fn) { return (r, o) => { if (!S.project || S.creating) { fill(r, projectForm()); return; } return fn(r, o); }; }

function sectionOf(tab) { return HIDDEN[tab] || Object.keys(SECTIONS).find(k => SECTIONS[k].some(([t]) => t === tab)) || 'inbox'; }

export function showTab(name, opts) {
  name = ALIAS[name] || name;
  if (!RENDER[name]) name = 'inbox';
  current = name;
  const sec = sectionOf(name);
  document.querySelectorAll('.nv[data-nav]').forEach(b => b.classList.toggle('on', b.dataset.nav === sec));
  const sub = document.getElementById('subnav');
  sub.innerHTML = '';
  if (SECTIONS[sec].length > 1) {
    for (const [tab, label] of SECTIONS[sec]) sub.append(el('button', { role: 'tab', 'data-tab': tab, class: tab === name ? 'active' : '',
      'aria-selected': String(tab === name), onclick: () => showTab(tab) }, label));
  }
  document.querySelectorAll('.tab').forEach(tb => tb.classList.toggle('active', tb.id === 'tab-' + name));
  if (location.hash.slice(1) !== name) history.pushState(null, '', '#' + name);
  document.getElementById('mainScroll').scrollTop = 0;
  let root = document.getElementById('tab-' + name);
  if (drawing.has(name)) {   // still being drawn: that run finishes into a detached node, else the page would show twice
    const fresh = root.cloneNode(false); root.replaceWith(fresh); root = fresh;
  }
  const run = {};
  drawing.set(name, run);
  guard(async () => { try { await RENDER[name](root, opts); } finally { if (drawing.get(name) === run) drawing.delete(name); } });
}
window.studioShowTab = showTab;
export const currentTab = () => current;
on('open-asset', (id) => { S.asset = id; showTab('animation'); });
addEventListener('popstate', () => { const h = location.hash.slice(1); if (h && h !== current) showTab(h); });

async function loadProjects(selectId) {
  const projects = await api('/api/projects');
  const sel = document.getElementById('projectSelect');
  sel.innerHTML = '';
  for (const p of projects) sel.append(el('option', { value: p.id }, `${p.name} (${p.counts.assets})`));
  if (!projects.length) { S.project = null; sel.append(el('option', { value: '' }, '— no project —')); }
  else { S.project = selectId || S.project || projects[0].id; sel.value = S.project; }
  await refreshProject();
}

async function loadProviders() {
  S.providers = await api('/api/providers');
  emit('providers', S.providers);
}

// Delete = move to <workspace>/_trash/ (recoverable). Typing the name confirms, so one stray click cannot delete.
export function deleteProjectBox(project) {
  const box = el('div', { class: 'danger-zone' });
  const open = el('button', { class: 'danger small', onclick: () => {
    box.innerHTML = '';
    const name = el('input', { placeholder: project.name, 'aria-label': 'Type the project name to confirm', 'data-no-i18n': '' });
    const go = el('button', { class: 'danger', disabled: true, onclick: () => guard(async () => {
      const r = await api(`/api/projects/${project.id}`, { method: 'DELETE', body: { confirm: name.value } });
      toast('Project moved to the trash folder');
      console.info('project trash:', r.trash);
      S.project = null; S.asset = null; S.libChar = ''; S.libTags = [];
      await loadProjects(); showTab('inbox');
    }) }, 'Delete');
    name.oninput = () => { go.disabled = name.value.trim() !== project.name; };
    box.append(el('p', { class: 'small' }, 'Type the project name to confirm. The folder is moved to workspace/_trash and can be restored from there.'),
      el('div', { class: 'row' }, name, go, el('button', { class: 'small', onclick: () => box.replaceWith(deleteProjectBox(project)) }, 'Cancel')));
  } }, 'Delete project…');
  box.append(el('h4', {}, 'Danger zone'), open);
  return box;
}

function newProject() {
  S.creating = true; showTab('inbox');
}

function projectForm() {
  const name = el('input', { value: 'My RPG', 'aria-label': 'Project name' }), game = el('input', { placeholder: 'game title (optional)' });
  const style = select([['pixel', 'Pixel art'], ['hd', 'HD illustration']], 'pixel');
  return el('div', { class: 'card', id: 'projectForm' }, el('h3', {}, 'New project'),
    el('div', { class: 'form' }, el('label', {}, 'Name'), name, el('label', {}, 'Game'), game, el('label', {}, 'Default style'), style),
    el('div', { class: 'row' }, el('button', { class: 'primary', onclick: () => guard(async () => {
      const p = await api('/api/projects', { body: { name: name.value, game: game.value, default_style: style.value } });
      S.creating = false; await loadProjects(p.id); showTab('inbox'); }) }, 'Create project'),
      S.project ? el('button', { onclick: () => { S.creating = false; showTab('inbox'); } }, 'Cancel') : null));
}

// Theme: System (follows the OS) / Dark / Light, remembered per browser.
function applyTheme(choice) {
  const sys = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  document.documentElement.dataset.theme = choice === 'system' ? sys : choice;
}
function initTheme() {
  let choice = 'system';
  try { choice = localStorage.getItem('artstudio.theme') || 'system'; } catch (e) { /* storage unavailable */ }
  const sel = document.getElementById('themeSelect');
  for (const [v, l] of [['system', 'System theme'], ['dark', 'Dark'], ['light', 'Light']]) sel.append(el('option', { value: v }, l));
  sel.value = choice;
  applyTheme(choice);
  sel.onchange = () => { try { localStorage.setItem('artstudio.theme', sel.value); } catch (e) { /* ignore */ } applyTheme(sel.value); };
  window.matchMedia?.('(prefers-color-scheme: light)').addEventListener?.('change', () => { if (sel.value === 'system') applyTheme('system'); });
}

async function boot() {
  initI18n();
  const ls = document.getElementById('langSelect');
  for (const [k, v] of Object.entries(LANGS)) ls.append(el('option', { value: k }, v));
  ls.value = getLang();
  ls.onchange = () => setLang(ls.value);
  document.querySelectorAll('.nv[data-nav]').forEach(b => b.onclick = () => showTab(SECTIONS[b.dataset.nav][0][0]));
  document.getElementById('projectSelect').onchange = async (e) => { S.project = e.target.value; S.asset = null; await refreshProject(); showTab(current === 'review' ? 'inbox' : current); emit('jobs'); };
  document.getElementById('newProjectBtn').onclick = newProject;
  initTheme();
  initDrop();
  initPill();
  initPalette({ show: showTab, sections: SECTIONS });
  S.templates = await api('/api/templates');
  await Promise.all([loadProviders(), loadProjects()]);
  const start = ALIAS[location.hash.slice(1)] || location.hash.slice(1);
  showTab(start && RENDER[start] && start !== 'review' ? start : 'inbox');
  pollJobs();
  loadHealth();
  setInterval(() => { if (!document.hidden) loadProviders().catch(() => {}); }, 15000);
  setInterval(loadHealth, 60000);
}
on('health', () => loadHealth());
on('reload-providers', () => guard(loadProviders));
// project names in the top bar carry the asset count: keep it right after every change
on('project', (d) => { const o = [...document.getElementById('projectSelect').options].find(x => x.value === S.project); if (o && d) o.textContent = `${d.project.name} (${d.assets.length})`; });

// Drop files anywhere to import them (the import page and drop zones keep their own handling).
function initDrop() {
  let depth = 0;
  const veil = el('div', { class: 'dropveil', hidden: true }, el('b', {}, L('Drop to add to the library', '松开即可加入资源库')));
  document.body.append(veil);
  const mine = (e) => e.dataTransfer?.types.includes('Files') && S.project && !document.querySelector('dialog[open], .sed') && !['import', 'wizard', 'prop3d', 'character', 'easy3d'].includes(current);
  addEventListener('dragenter', e => { if (mine(e)) { depth++; veil.hidden = false; } });
  addEventListener('dragleave', e => { if (!veil.hidden && --depth <= 0) { depth = 0; veil.hidden = true; } });
  addEventListener('dragover', e => { if (mine(e)) e.preventDefault(); });
  addEventListener('drop', e => { if (veil.hidden) return; e.preventDefault(); depth = 0; veil.hidden = true; guard(() => quickImport([...e.dataTransfer.files])); });
}
async function quickImport(files) {
  let n = 0;
  for (const f of files) {
    toast(L(`Importing ${f.name}…`, `正在导入 ${f.name}…`));
    const job = await api(`/api/projects/${S.project}/import`, { body: { files: [{ name: f.name, data: await readFile(f) }], mode: S.data.project.default_style, slicing: { method: 'single' } } });
    const j = await waitJob(job); if (j?.status === 'succeeded') { n++; S.lastImport = j.result.asset_id; }
  }
  await refreshProject();
  if (n) { toast(L(`${n} imported. For sprite sheets, use Asset Import to cut them into frames.`, `已导入 ${n} 个。精灵表请到「素材导入」里切帧。`)); showTab('library', n === 1 ? { select: S.lastImport } : {}); }
}
boot().catch(e => toast(e.message, true));
export { openAsset };
