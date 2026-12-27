// Ctrl+K: jump to any page, character, asset, review item or command.
import { S, L, el, api, toast, guard } from './core.js';
import { t } from './i18n.js';
import { Q, copy, op } from './review.js';

export function initPalette({ show, sections }) {
  const scrim = document.getElementById('scrim'), input = document.getElementById('kq'), res = document.getElementById('kres');
  let items = [], sel = 0;
  const index = () => [
    ...[...document.querySelectorAll('.nv[data-nav]')].map(b => ({ l: b.querySelector('span')?.textContent || '', k: t('Page'), go: () => b.click() })),
    ...Object.values(sections).flat().map(([tab, label]) => ({ l: t(label), k: t('Page'), go: () => show(tab) })),
    ...Q.items.map(x => ({ l: x.kind === 'char3d' ? `${x.name} · ${x.gate}` : `${x.items?.length || 1} × ${x.note || ''}`, k: t('Review'), go: () => show('review', { key: x.key }) })),
    ...(S.data?.characters || []).map(c => ({ l: c.name, k: t('Character'), go: () => show('wizard', { cid: c.id, step: 1 }) })),
    ...(S.data?.assets || []).map(a => ({ l: a.name, k: `${t('Asset')} · ${(a.tags || []).slice(0, 4).join(' ')}`, go: () => show('library', { select: a.id }) })),
    ...(S.data?.assets || []).filter(() => input.value.length > 1).map(a => ({ l: L('Remix: ', '改造：') + a.name, k: L('Command', '命令'), go: () => show('remix', { assets: [a.id] }) })),
    { l: t('New project'), k: t('Command'), go: () => { S.creating = true; show('inbox'); } },
    { l: t('Copy the sentence for an agent'), k: t('Command'), go: async () => { const m = await op('mcp_status').catch(() => null); if (m) copy(m.say); } },
    { l: L('Pause the job queue', '暂停任务队列'), k: t('Command'), go: () => guard(async () => { await api('/api/queue/pause', { body: {} }); toast(L('Queue paused', '队列已暂停')); }) },
    { l: L('Resume the job queue', '继续任务队列'), k: t('Command'), go: () => guard(async () => { await api('/api/queue/resume', { body: {} }); toast(L('Queue running', '队列已继续')); }) },
    { l: t('Check services'), k: t('Command'), go: () => show('system') },
  ];
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    items = index().filter(x => !q || `${x.l} ${x.k}`.toLowerCase().includes(q)).slice(0, 14);
    sel = Math.min(sel, Math.max(0, items.length - 1));
    res.innerHTML = '';
    items.forEach((x, i) => res.append(el('div', { class: i === sel ? 'sel' : '', 'data-no-i18n': '', onclick: () => go(i) }, el('span', {}, x.l), el('span', { class: 'small muted' }, x.k))));
    if (!items.length) res.append(el('div', { class: 'muted' }, t('Nothing found')));
  };
  const open = () => { scrim.classList.add('on'); input.value = ''; sel = 0; draw(); input.focus(); };
  const close = () => scrim.classList.remove('on');
  const go = (i) => { const x = items[i]; close(); if (x) x.go(); };
  document.getElementById('openK').addEventListener('click', open);
  document.getElementById('openK').addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
  document.addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); scrim.classList.contains('on') ? close() : open(); } });
  input.addEventListener('input', () => { sel = 0; draw(); });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { sel = Math.min(sel + 1, items.length - 1); draw(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { sel = Math.max(sel - 1, 0); draw(); e.preventDefault(); }
    else if (e.key === 'Enter') go(sel); else if (e.key === 'Escape') close();
  });
  scrim.addEventListener('click', (e) => { if (e.target === scrim) close(); });
}
