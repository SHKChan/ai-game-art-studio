// Agent activity: what the agent (and you, and the studio itself) ran, when, how it went. Replaces the jobs dock.
import { S, api, el, guard, badge, emit, on, refreshProject, L } from './core.js';
import { tError } from './i18n.js';
import { loadQueue } from './review.js';

const WHO = { agent: ['by-agent', 'Agent'], studio: ['by-studio', 'Studio'], human: ['by-human', 'You'] };
let filter = 'all', last = [], timer = null, wasLive = false;

function when(ts) { return ts ? new Date(ts * 1000).toLocaleString() : ''; }

export async function renderActivity(root) {
  root.innerHTML = '';
  const list = el('div', { class: 'card tl', id: 'actList' });
  const chips = el('div', { class: 'row' }, ...[['all', 'All'], ['live', 'Running'], ['failed', 'Failed'], ['agent', 'By the agent']].map(([k, l]) =>
    el('button', { 'aria-pressed': String(filter === k), onclick: () => { filter = k; renderActivity(root); } }, l)));
  root.append(el('div', { class: 'ph' }, el('h1', {}, 'Agent activity'), el('span', { class: 'muted' }, 'Who ran what, when, and how it went')), chips, list);
  drawList(list);
}

function drawList(list) {
  list.innerHTML = '';
  const jobs = last.filter(j => filter === 'all' || (filter === 'live' && ['queued', 'running'].includes(j.status)) ||
    (filter === 'failed' && j.status === 'failed') || (filter === 'agent' && j.by === 'agent'));
  if (!jobs.length) { list.append(el('p', { class: 'muted' }, 'No jobs yet.')); return; }
  for (const j of jobs) {
    const live = ['queued', 'running'].includes(j.status);
    const [cls, who] = WHO[j.by] || ['by-human', '—'];
    list.append(el('div', { class: 'ev' }, el('span', { class: 'small muted', 'data-no-i18n': '' }, when(j.created_at)), el('span', { class: cls }, who),
      el('div', {}, el('div', { class: 'row' }, badge(j.status), el('b', { 'data-no-i18n': '' }, j.label), j.budget != null ? el('span', { class: 'muted small' }, `budget ${j.budget_used}/${j.budget}`) : null),
        live ? el('div', { class: 'bar' }, el('i', { style: `width:${Math.round((j.progress || 0) * 100)}%` })) : null,
        el('div', { class: 'muted small', 'data-no-i18n': '' }, j.error ? '⚠ ' + tError(j.error_code, j.error) : j.message)),
      el('div', { class: 'row' },
        live ? el('button', { class: 'small', onclick: () => guard(async () => { await api(`/api/jobs/${j.id}/cancel`, { body: {} }); poll(); }) }, 'Cancel') : null,
        ['failed', 'cancelled'].includes(j.status) ? el('button', { class: 'small', onclick: () => guard(async () => { await api(`/api/jobs/${j.id}/retry`, { body: {} }); poll(); }) }, 'Retry') : null,
        j.result?.asset_id ? el('button', { class: 'small', onclick: () => emit('open-asset', j.result.asset_id) }, 'Open') : null,
        el('button', { class: 'small', onclick: () => window.studioShowTab('queue', { job: j.id }) }, L('Details', '详情')))));
  }
}

async function poll() {
  clearTimeout(timer);
  try {
    last = (await api('/api/jobs?limit=80')).filter(j => !j.project_id || j.project_id === S.project);
    S.jobs = last; emit('jobs-list', last);
    const live = last.some(j => ['queued', 'running'].includes(j.status)), held = last.filter(j => j.status === 'held').length;
    const nh = document.getElementById('nHeld'); if (nh) nh.textContent = held || '';
    const dot = document.getElementById('liveDot'); if (dot) dot.hidden = !live;
    const list = document.getElementById('actList'); if (list?.isConnected) drawList(list);
    if (wasLive && !live) { await refreshProject(); await loadQueue(); }
    wasLive = live;
    timer = setTimeout(poll, live ? 800 : 4000);
  } catch (e) { timer = setTimeout(poll, 6000); }
}
export function pollJobs() { poll(); }
on('jobs', () => poll());
