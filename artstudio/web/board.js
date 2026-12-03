// Characters board: one row per character, one column per pipeline stage; a cell that waits for you opens the review.
import { S, el, guard } from './core.js';
import { op, ago } from './review.js';
import { continueCards } from './home.js';

const LABEL = { awaiting_review: 'Waiting for you', approved: 'Approved', rejected: 'Sent back', pending: 'Not started', stale: 'Out of date',
  running: 'Running', failed: 'Failed', done: 'Done' };
const ACTIONS = ['idle', 'walk', 'attack', 'cast', 'hit', 'death'];

export async function renderBoard(root, ctx) {
  root.innerHTML = '';
  if (!S.project) { root.append(el('p', { class: 'muted' }, 'Create or select a project first.')); return; }
  const { characters } = await op('char3d_list', { project: S.project });
  const url = (c, r) => `/files/${c.project_id}/characters/${c.character_id}/char3d/${r}`;
  const cell = (c, gateId, label) => {
    const n = c.nodes.find(x => x.id === gateId);
    if (!n) return el('span', { class: 'cell' }, label ? el('span', {}, label) : null, '—');
    // a gate that has not been reached yet shows the step before it as running / failed
    const before = c.nodes.filter(x => x.kind === 'auto' && x.stage === n.stage && (!n.action || x.action === n.action || !x.action));
    let st = n.status;
    if (st === 'pending' && before.some(x => x.status === 'running')) st = 'running';
    if (st === 'pending' && before.some(x => x.status === 'failed')) st = 'failed';
    const open = ['awaiting_review', 'rejected'].includes(st);
    return el('button', { class: 'cell ' + st, disabled: !open, onclick: () => ctx.show('review', { key: `c:${c.character_id}:${gateId}` }) },
      n.preview?.length && st !== 'pending' ? el('img', { src: url(c, n.preview[0]), alt: '' }) : null,
      label ? el('span', {}, label) : null, el('span', {}, LABEL[st] || st));
  };
  const rows = characters.map(c => {
    const lib = c.nodes.find(x => x.id === 'library');
    return el('tr', {},
      el('td', { class: 'who' }, el('b', { 'data-no-i18n': '' }, c.name), el('div', { class: 'small muted' }, el('span', {}, '3D pipeline'), ' · ',
        el('span', { 'data-no-i18n': '' }, [c.profile?.weapon, c.profile?.attack_style].filter(Boolean).join(' · '))), el('div', { class: 'mono small muted', 'data-no-i18n': '' }, c.character_id)),
      el('td', {}, cell(c, 'g1_fourview')), el('td', {}, cell(c, 'g2_model')),
      el('td', {}, el('div', { class: 'acts6' }, ...ACTIONS.filter(a => c.actions.includes(a)).map(a => cell(c, 'g3_' + a, a)))),
      el('td', {}, cell(c, 'g4_sprites')), el('td', {}, el('span', { class: 'cell ' + (lib?.status || '') }, LABEL[lib?.status] || '—')));
  });
  root.append(el('div', { class: 'ph' }, el('h1', {}, 'Characters'), el('span', { class: 'muted' }, 'One row per character, one column per stage; click a cell that waits for you to review it.')));
  if (rows.length) {
    root.append(el('div', { class: 'board' }, el('table', {}, el('thead', {}, el('tr', {}, el('th', {}), el('th', {}, 'G1 four-view'), el('th', {}, 'G2 3D model'),
      el('th', {}, 'G3 actions'), el('th', {}, 'G4 pixel sprites'), el('th', {}, 'Library'))), el('tbody', {}, ...rows))));
  } else {
    root.append(el('div', { class: 'card' }, el('h3', {}, 'No 3D pipeline characters yet'),
      el('p', { class: 'small muted' }, 'Ask an agent to run char3d_create with a concept image; each gate then shows up here and in Review.')));
  }
  const skip = new Set(characters.map(c => c.character_id));
  const cards = await continueCards(ctx.show, skip);
  root.append(el('h3', { class: 'section' }, '2D actions (Motion Studio) and imported characters'),
    cards || el('p', { class: 'muted small' }, 'None yet.'), el('button', { style: 'margin-top:10px', onclick: () => ctx.show('wizard', { cid: null }) }, '+ Character'));
}
export { ago };
