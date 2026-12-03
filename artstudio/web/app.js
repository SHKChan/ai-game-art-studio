// Shell (P4): left navigation (5 sections + Agent activity + System), a sub-menu per section, top bar with project,
// search (Ctrl+K) and service health dots. Every page keeps its own <section id="tab-…"> and render function.
import { initI18n, setLang, LANGS, getLang, t } from './i18n.js';
import { S, api, el, toast, guard, on, emit, fileUrl, badge, fixtureBadge, refreshProject, select } from './core.js';
import { renderAnimation, openAsset } from './anim.js';
import { renderCharacter, renderProcedural, renderImport, renderGenerate, renderExport } from './studios.js';
import { renderWizard } from './wizard.js';
import { renderForge, openInForge } from './forge.js';
import { openSpriteEditor } from './sprite.js';
import { tagChips } from './packs.js';
import { renderInbox, renderReview } from './review.js';
import { renderBoard } from './board.js';
import { renderActivity, pollJobs } from './activity.js';
import { renderSystem, loadHealth } from './system.js';
import { initPalette } from './palette.js';

const SECTIONS = {
  inbox: [['inbox', 'Inbox']],
  characters: [['board', 'Board'], ['wizard', 'Motion Studio'], ['character', 'Character details'], ['animation', 'Animation editor']],
  forge: [['forge', 'Pixel Forge'], ['procedural', 'Pixel documents']],
  assets: [['library', 'Library'], ['import', 'Asset Import']],
  export: [['export', 'Export']],
  activity: [['activity', 'Agent activity']],
  system: [['system', 'Health & settings'], ['generate', 'Generation & workflows']],
};
const ALIAS = { home: 'inbox' };
const HIDDEN = { review: 'inbox' };          // tabs without a sub-menu entry, and the section they belong to
const ctx = () => ({ show: showTab, projectForm, deleteProjectBox, loadProjects });
const RENDER = { inbox: (r, o) => renderInbox(r, ctx(), o), review: (r, o) => renderReview(r, ctx(), o), board: (r, o) => renderBoard(r, ctx(), o),
  wizard: renderWizard, forge: renderForge, library: renderLibrary, character: renderCharacter, animation: renderAnimation,
  procedural: renderProcedural, import: renderImport, generate: renderGenerate, export: renderExport,
  activity: (r) => renderActivity(r, ctx()), system: (r) => renderSystem(r, ctx()) };
let current = 'inbox';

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
  guard(() => RENDER[name](document.getElementById('tab-' + name), opts));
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

function renderLibrary(root) {
  root.innerHTML = '';
  if (!S.project || S.creating) { root.append(projectForm()); return; }
  const d = S.data;
  const typeSel = select(['all', 'animation', 'character_sprite', 'item', 'effect', 'icon', 'tileset', 'environment', 'ui', 'concept', 'other'], 'all');
  if (S.libChar && !d.characters.some(c => c.id === S.libChar)) S.libChar = '';
  const charSel = select([['', 'all characters'], ...d.characters.map(c => [c.id, c.name])], S.libChar || '');
  const q = el('input', { placeholder: 'search…' });
  const grid = el('div', { class: 'assets' });
  const chipBox = el('div', {});
  S.libTags = (S.libTags || []).filter(t => d.assets.some(a => (a.tags || []).includes(t)));
  const drawChips = () => {
    const c = {};
    for (const a of d.assets) for (const t of a.tags || []) if (!['pack', 'procedural', 'pixel-art'].includes(t)) c[t] = (c[t] || 0) + 1;
    chipBox.innerHTML = '';
    chipBox.append(tagChips(Object.entries(c).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])), S.libTags,
      (t) => { S.libTags = S.libTags.includes(t) ? S.libTags.filter(x => x !== t) : [...S.libTags, t]; drawChips(); draw(); }, 36));
  };
  const draw = () => {
    grid.innerHTML = '';
    // search words match name / id / tags; selected tag chips must all be present
    const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    const list = d.assets.filter(a => (typeSel.value === 'all' || a.type === typeSel.value) && (!charSel.value || a.character_id === charSel.value)
      && S.libTags.every(t => (a.tags || []).includes(t))
      && words.every(w => (a.name + ' ' + a.id + ' ' + (a.tags || []).join(' ')).toLowerCase().includes(w)));
    for (const a of list) {
      const f = a.animation?.frames?.find(x => x.status !== 'rejected');
      grid.append(el('div', { class: 'asset', title: (a.tags || []).join(' '), onclick: () => emit('open-asset', a.id) },
        el('div', { class: 'thumb checker' }, f ? el('img', { src: fileUrl(a, f.file), alt: a.name, loading: 'lazy' }) : '—'),
        el('div', { class: 'name', title: a.name }, a.name),
        el('div', { class: 'row small' }, badge(a.type, ''), badge(a.art_style, ''), badge(a.status), fixtureBadge(a),
          a.animation ? el('span', { class: 'muted' }, `${a.animation.frames.length}f ${a.animation.direction !== 'none' ? a.animation.direction : ''}`) : null,
          a.procedural?.builder && a.ownership !== 'linked' ? el('button', { class: 'small', title: 'Redo in Pixel Forge', onclick: (e) => { e.stopPropagation(); openInForge(a); } }, '↻') : null,
          a.animation ? el('button', { class: 'small asset-edit', title: 'Edit pixels', onclick: (e) => { e.stopPropagation(); guard(() => openSpriteEditor(a.id, { onClose: () => guard(refreshProject).then(() => renderLibrary(root)) })); } }, '✎') : null)));
    }
    if (!list.length) grid.append(el('p', { class: 'muted' }, 'No assets yet — use Procedural, Import or Generation.'));
  };
  typeSel.onchange = draw; charSel.onchange = () => { S.libChar = charSel.value; draw(); }; q.oninput = draw;
  const imported = (c) => !Object.keys(c.masters || {}).length && d.assets.some(a => a.character_id === c.id && a.animation);
  const chars = el('div', {}, ...d.characters.map(c => imported(c) ? el('div', { class: 'row' },
    // pack / imported characters: the name filters the asset list to their animations
    el('a', { href: '#', 'data-no-i18n': '', onclick: (e) => { e.preventDefault(); charSel.value = c.id; S.libChar = c.id; draw(); } }, c.name),
    badge(c.direction_mode, ''), el('span', { class: 'muted small' }, `${d.assets.filter(a => a.character_id === c.id).length} animations imported`)) : el('div', { class: 'row' },
    el('a', { href: '#', 'data-no-i18n': '', onclick: (e) => { e.preventDefault(); showTab('wizard', { cid: c.id, step: 1 }); } }, c.name),
    el('a', { href: '#', class: 'small', onclick: (e) => { e.preventDefault(); S.character = c.id; showTab('character'); } }, 'details'),
    badge(c.direction_mode, ''), badge(c.art_style, ''), el('span', { class: 'muted small' }, `${Object.keys(c.masters).length}/${c.directions.length} masters`))));
  root.append(el('div', { class: 'grid cols2' },
    el('div', { class: 'card' }, el('h3', { 'data-no-i18n': '' }, d.project.name), el('p', { class: 'muted small', 'data-no-i18n': '' }, `${d.project.game || ''} · ${d.project.default_style} · id ${d.project.id}`),
      el('div', { class: 'row' }, el('label', {}, 'Prompt language', (() => { const s = select([['en', 'English'], ['zh-CN', '中文']], d.project.prompt_language || 'en');
        s.onchange = () => guard(async () => { await api(`/api/projects/${S.project}/settings`, { body: { prompt_language: s.value } }); toast('Saved'); await refreshProject(); }); return s; })())),
      el('h4', {}, 'Characters'), chars,
      el('button', { onclick: () => showTab('wizard', { cid: null }) }, '+ Character'),
      el('h4', {}, 'Samples'),
      el('button', { onclick: () => guard(async () => { const r = await api(`/api/projects/${S.project}/knight-sample`, { body: {} }); toast(`Imported ${r.assets.length} knight animations`); await refreshProject(); renderLibrary(root); }) },
        'Import knight sample'),
      el('p', { class: 'small muted' }, 'Project settings and deleting the project: System & settings.')),
    el('div', { class: 'card' }, el('div', { class: 'row' }, el('h3', {}, 'Assets'), typeSel, charSel, q), chipBox, grid)));
  drawChips(); draw();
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
  initPalette({ show: showTab, sections: SECTIONS });
  S.templates = await api('/api/templates');
  await Promise.all([loadProviders(), loadProjects()]);
  const start = ALIAS[location.hash.slice(1)] || location.hash.slice(1);
  showTab(start && RENDER[start] && start !== 'review' ? start : 'inbox');
  pollJobs();
  loadHealth();
  setInterval(loadProviders, 15000);
  setInterval(loadHealth, 60000);
}
on('project', () => { if (current === 'library') renderLibrary(document.getElementById('tab-library')); });
boot().catch(e => toast(e.message, true));
export { openAsset };
