// Asset packs browser (Asset Import tab): installed third-party packs → filter by English tags → import into the project.
import { S, api, el, toast, guard, select, waitJob, refreshProject } from './core.js';

const P = { packs: null, cfg: null, pack: null, opts: {}, tags: [], q: '', picked: new Set() };

// Clickable tag chips. `active` is the list of selected tags; onToggle(tag) is called on click.
export function tagChips(counts, active, onToggle, limit = 40) {
  const box = el('div', { class: 'chips', 'data-no-i18n': '' });
  const shown = counts.slice(0, limit);
  for (const t of active) if (!shown.some(([x]) => x === t)) shown.unshift([t, 0]);
  for (const [t, n] of shown) box.append(el('button', { class: 'chip' + (active.includes(t) ? ' on' : ''), title: n ? `${n}` : '', onclick: () => onToggle(t) },
    t, n ? el('span', { class: 'n' }, n) : null));
  return box;
}

const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== '').map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&');

export async function renderPackBrowser(box) {
  if (!P.packs) {
    const data = await api('/api/packs');
    P.packs = data.packs;               // mounted sources only
    P.unrecognised = data.unrecognised || [];
    P.notInstalled = data.not_installed || [];
    P.adapters = data.adapters || [];
    P.cfg = data.assets_local || null;
  }
  if (!P.pack) P.pack = (P.packs.find(p => p.available) || P.packs[0])?.id;
  const pack = P.packs.find(p => p.id === P.pack);
  box.innerHTML = '';
  const packSel = select(P.packs.map(p => [p.id, `${p.title}${p.available ? ` (${p.count})` : ' — not installed'}`]), P.pack, { 'aria-label': 'Asset pack', 'data-no-i18n': '' });
  packSel.onchange = () => { P.pack = packSel.value; P.opts = {}; P.tags = []; P.q = ''; P.picked.clear(); guard(() => renderPackBrowser(box)); };
  const head = el('div', { class: 'row' }, el('h3', {}, 'Asset packs'), packSel);
  box.append(head);
  if (P.cfg) {
    const dirIn = el('input', { value: P.cfg.assets_local || '', placeholder: P.cfg.default_path, 'aria-label': 'Local assets folder', 'data-no-i18n': '', style: 'flex:1;min-width:220px' });
    const saveDir = (val) => guard(async () => {
      await api('/api/config/assets-local', { body: { assets_local: val } });
      P.packs = null; P.pack = null; P.opts = {}; P.tags = []; P.q = ''; P.picked.clear();
      toast('Local assets folder saved');
      await renderPackBrowser(box);
    });
    const browseBtn = el('button', { class: 'small' }, 'Browse…');
    browseBtn.onclick = () => guard(async () => {
      browseBtn.disabled = true;
      browseBtn.textContent = 'Choosing…';
      try {
        const r = await api('/api/config/assets-local/pick', { body: { initial: dirIn.value || P.cfg.path } });
        if (!r.cancelled && r.path) {
          dirIn.value = r.path;
          await saveDir(r.path);
        }
      } finally {
        browseBtn.disabled = false;
        browseBtn.textContent = 'Browse…';
      }
    });
    box.append(
      el('div', { class: 'row small' },
        el('span', { class: 'muted' }, 'Local assets folder'),
        dirIn,
        browseBtn,
        el('button', { class: 'small', onclick: () => saveDir(dirIn.value) }, 'Save'),
        P.cfg.assets_local ? el('button', { class: 'small', onclick: () => saveDir('') }, 'Reset') : null),
      el('div', { class: 'row small muted' },
        el('span', {}, 'Packs folder: '),
        el('code', { class: 'mono', 'data-no-i18n': '' }, P.cfg.packs_dir),
        !P.cfg.exists ? el('span', { class: 'muted' }, 'Folder does not exist yet.') : null,
        P.cfg.packs_override ? el('span', { class: 'muted' }, 'Overridden by ARTSTUDIO_PACKS_DIR.') : null));
  }
  for (const u of P.unrecognised || []) box.append(unrecognisedCard(u, box));
  if (!pack) {
    box.append(el('div', { class: 'warnbox' }, 'No asset packs are mounted in the local assets folder. Added pack assets stay hidden until the pack is back.'));
    for (const u of P.notInstalled || []) box.append(el('p', { class: 'small muted', 'data-no-i18n': '' }, `${u.title}: ${u.install}`));
    return;
  }
  box.append(el('p', { class: 'small muted', 'data-no-i18n': '' }, pack.description), el('p', { class: 'small muted' }, el('b', {}, 'Licence: '), el('span', { 'data-no-i18n': '' }, pack.license)));
  if (!pack.available) {
    box.append(el('div', { class: 'warnbox' }, 'Not installed. Put the pack ZIP on this computer and run:'),
      el('pre', { class: 'mono' }, `python scripts/setup_asset_packs.py <pack.zip>\n→ ${pack.path}`));
    return;
  }
  // pack options (tier / variants / shadows)
  const optRow = el('div', { class: 'row' });
  for (const [k, spec] of Object.entries(pack.options || {})) {
    const cur = P.opts[k] ?? spec.default;
    let input;
    if (spec.type === 'boolean') { input = el('input', { type: 'checkbox', checked: !!cur }); input.onchange = () => { P.opts[k] = input.checked; P.picked.clear(); guard(() => renderPackBrowser(box)); }; }
    else { input = select(spec.enum, cur); input.onchange = () => { P.opts[k] = input.value; guard(() => renderPackBrowser(box)); }; }
    optRow.append(el('label', {}, spec.label || k, input));
  }
  const q = el('input', { placeholder: 'search…', value: P.q, 'aria-label': 'Search pack' });
  optRow.append(q);
  box.append(optRow);
  const res = await api(`/api/packs/${P.pack}/items?` + qs({ ...P.opts, tags: P.tags.join(','), q: P.q }));
  const chipBox = el('div', {});
  chipBox.append(el('div', { class: 'small muted' }, 'Tags (click to filter, all selected tags must match):'),
    tagChips(res.tags.filter(([t]) => !['pack', P.pack, 'pixel-art'].includes(t)), P.tags, (t) => {
      P.tags = P.tags.includes(t) ? P.tags.filter(x => x !== t) : [...P.tags, t]; guard(() => renderPackBrowser(box)); }));
  q.onchange = () => { P.q = q.value; guard(() => renderPackBrowser(box)); };
  const grid = el('div', { class: 'assets packgrid' });
  const count = el('span', { class: 'muted small', 'data-no-i18n': '' });
  const upd = () => { count.textContent = `${res.count} / ${res.total} · ${P.picked.size} ✓`; };
  for (const it of res.items) {
    const cb = el('input', { type: 'checkbox', checked: P.picked.has(it.id), 'aria-label': it.name });
    cb.onchange = () => { cb.checked ? P.picked.add(it.id) : P.picked.delete(it.id); upd(); };
    grid.append(el('label', { class: 'asset packitem', title: it.tags.join(' ') + (it.description ? '\n' + it.description : '') },
      el('div', { class: 'thumb checker' }, el('img', { src: `/api/packs/${P.pack}/thumb?` + qs({ item: it.id, ...P.opts }), alt: '', loading: 'lazy' })),
      el('div', { class: 'row small' }, cb, el('span', { class: 'name', 'data-no-i18n': '' }, it.name)),
      el('div', { class: 'small muted', 'data-no-i18n': '' }, `${it.type} · ${it.frames ?? '?'}f`)));
  }
  if (!res.items.length) grid.append(el('p', { class: 'muted' }, 'Nothing matches these tags.'));
  const doImport = (ids) => guard(async () => {
    if (!S.project) throw new Error('Create or select a project first.');
    if (!ids.length) throw new Error('Nothing selected');
    const job = await api(`/api/projects/${S.project}/packs/import`, { body: { pack: P.pack, items: ids, options: P.opts } });
    toast(`Importing ${ids.length} item(s)…`);
    await waitJob(job, async (j) => {
      await refreshProject();
      toast(`Imported ${j.result.imported.length}, skipped ${j.result.skipped.length} (already in project)`);
    });
  });
  upd();
  box.append(chipBox, el('div', { class: 'row' },
    el('button', { class: 'small', onclick: () => { res.items.forEach(i => P.picked.add(i.id)); guard(() => renderPackBrowser(box)); } }, 'select shown'),
    el('button', { class: 'small', onclick: () => { P.picked.clear(); guard(() => renderPackBrowser(box)); } }, 'select none'), count,
    el('span', { class: 'spacer' }),
    el('button', { onclick: () => doImport([...P.picked]) }, 'Import selected'),
    el('button', { class: 'primary', onclick: () => doImport(res.items.map(i => i.id)) }, 'Import all shown')), grid);
}

// A folder under assets_local without source.json: the user chooses — use the matching template, describe it by hand,
// or ignore it. Nothing is shown or written until then (POST /api/ops/source_* are human decisions).
function unrecognisedCard(u, box) {
  const reload = () => { P.packs = null; P.pack = null; guard(() => renderPackBrowser(box)); };
  const run = (op, body, msg) => guard(async () => { await api(`/api/ops/${op}`, { body }); toast(msg); reload(); });
  const card = el('div', { class: 'warnbox' },
    el('b', {}, 'New folder found: '), el('code', { class: 'mono', 'data-no-i18n': '' }, u.folder),
    u.error ? el('div', { class: 'small', 'data-no-i18n': '' }, u.error) : null);
  const row = el('div', { class: 'row' });
  if (u.template) row.append(el('button', { class: 'small primary', onclick: () => run('source_apply_template', { folder: u.folder }, 'Template applied') },
    'Use template', ' ', el('span', { 'data-no-i18n': '' }, u.template)));
  const form = el('div', { class: 'col', style: 'display:none;gap:6px' });
  row.append(el('button', { class: 'small', onclick: () => { form.style.display = form.style.display === 'none' ? 'flex' : 'none'; } }, 'Fill in manually'),
    el('button', { class: 'small', onclick: () => run('source_ignore', { folder: u.folder }, 'Folder ignored') }, 'Ignore'));
  const id = el('input', { placeholder: 'id (a-z, 0-9, -)', 'aria-label': 'Source id', 'data-no-i18n': '' });
  const title = el('input', { placeholder: 'Title', 'aria-label': 'Title', 'data-no-i18n': '' });
  const adapter = select(P.adapters.filter(a => a !== 'layered_character'), 'image_folder', { 'aria-label': 'Adapter', 'data-no-i18n': '' });
  const lic = el('input', { placeholder: 'Licence', 'aria-label': 'Licence', 'data-no-i18n': '' });
  const redis = el('input', { type: 'checkbox' });
  const cfg = el('textarea', { rows: 3, class: 'mono', 'aria-label': 'Adapter config (JSON)', 'data-no-i18n': '' }, '{"tags": [], "cell": null}');
  form.append(id, title, adapter, lic, el('label', { class: 'small' }, redis, ' ', 'May be redistributed'), cfg,
    el('button', { class: 'small primary', onclick: () => {
      let config;
      try { config = JSON.parse(cfg.value || '{}'); } catch { toast('Config is not valid JSON'); return; }
      if (config.cell === null) delete config.cell;
      run('source_create', { folder: u.folder, descriptor: { id: id.value.trim(), title: title.value.trim() || id.value.trim(),
        adapter: adapter.value, license: lic.value.trim(), redistributable: redis.checked, config } }, 'source.json saved');
    } }, 'Check and save'));
  card.append(row, form);
  return card;
}
