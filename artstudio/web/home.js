// Building blocks for the start page (the review inbox): quick-start entries, characters to continue, recent assets.
import { S, api, el, emit, fileUrl, charUrl, badge } from './core.js';

function master(c) { const m = c?.masters || {}; return m.right || m.east || m.south || m.primary || Object.values(m)[0]; }

export function quickStart(show) {
  const entry = (title, text, tab, cta) => el('div', { class: 'entry', onclick: () => show(tab) },
    el('h3', {}, title), el('p', { class: 'muted small' }, text), el('button', {}, cta));
  const prov = (id) => S.providers.find(p => p.id === id);
  const gen = el('div', { class: 'row small' }, el('span', { class: 'muted' }, 'AI generators:'),
    ...['codex', 'comfyui'].map(id => { const p = prov(id); const ok = !!p?.status.available;
      return el('span', { class: 'pill ' + (ok ? 'on' : 'off'), title: ok ? '' : (p?.status.reason || '') }, (ok ? '● ' : '○ ') + (id === 'codex' ? 'Codex CLI' : 'ComfyUI') + (p?.status.details?.is_mock ? ' (MOCK)' : '')); }));
  return el('div', {}, el('div', { class: 'entries' },
    entry('Motion Studio', 'Animate a character: upload one image, list the actions you need, and let Codex or your local ComfyUI draw every frame.', 'wizard', 'Start'),
    entry('Pixel Forge', 'Skill effects, items, icons and scenery from the built-in pixel engine — tweak speed, colours, outline and glow live. Works offline.', 'forge', 'Open'),
    entry('Asset Import', 'Bring in sprite sheets, GIFs, videos or PNG frames: remove the background, slice and align them.', 'import', 'Open')), gen);
}

// Motion Studio characters (2D actions from a reference) and pack characters, as cards.
export async function continueCards(show, skip = new Set()) {
  const chars = S.data.characters.filter(c => !skip.has(c.id)).slice(0, 24);
  if (!chars.length) return null;
  const plans = await Promise.all(chars.map(c => api(`/api/projects/${S.project}/characters/${c.id}/plan`).catch(() => null)));
  return el('div', { class: 'cards' }, ...chars.map((c, i) => {
    const p = plans[i]; const n = p?.actions.length || 0; const g = p ? p.actions.filter(a => a.asset_id).length : 0; const m = master(c);
    // Characters that came with their animations (asset packs, imports) have no Motion Studio plan: show their
    // idle frame and open the Library filtered to them instead of the reference-image step.
    const own = S.data.assets.filter(a => a.character_id === c.id && a.animation);
    if (!n && !m && own.length) {
      const idle = own.find(a => a.animation.name === 'idle') || own[0];
      const f = idle.animation.frames.find(x => x.status !== 'rejected');
      return el('div', { class: 'pick', title: c.description || '', onclick: () => { S.libChar = c.id; S.libTags = []; show('library'); } },
        el('div', { class: 'thumb checker' }, f ? el('img', { src: fileUrl(idle, f.file), alt: c.name }) : el('span', { class: 'muted small' }, '—')),
        el('div', { class: 'name', 'data-no-i18n': '' }, c.name), el('div', { class: 'small muted' }, `${own.length} animations imported`));
    }
    return el('div', { class: 'pick', onclick: () => show('wizard', { cid: c.id, step: !n ? 1 : (g ? 4 : 2) }) },
      el('div', { class: 'thumb checker' }, m ? el('img', { src: charUrl(c, m.file), alt: c.name }) : el('span', { class: 'muted small' }, 'no reference')),
      el('div', { class: 'name', 'data-no-i18n': '' }, c.name), el('div', { class: 'small muted' }, `${g}/${n} actions generated`));
  }));
}

export function recentAssets(limit = 8) {
  const recent = [...S.data.assets].sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0)).slice(0, limit);
  if (!recent.length) return null;
  return el('div', { class: 'assets' }, ...recent.map(a => {
    const f = a.animation?.frames?.find(x => x.status !== 'rejected');
    return el('div', { class: 'asset', onclick: () => emit('open-asset', a.id) },
      el('div', { class: 'thumb checker' }, f ? el('img', { src: fileUrl(a, f.file), alt: a.name, loading: 'lazy' }) : '—'),
      el('div', { class: 'name', title: a.name, 'data-no-i18n': '' }, a.name), el('div', { class: 'row small' }, badge(a.type, ''), badge(a.status)));
  }));
}
