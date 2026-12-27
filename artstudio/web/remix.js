// Remix Studio: take an asset, stack small steps (colour, shape, motion, combining), see the result live, save it as a new
// asset or a new version — for one asset or many. Plus: ready-made looks, AI redraw, and the 3D turnaround page.
import { S, fill, L, pick, api, post, del, el, toast, guard, badge, fixtureBadge, refreshProject, select, pathOf, asset, liveThumb, ask, seg, toggle, empty, pageHead, jobLine, Player, BGS, paramInput, chooseAsset,
  generatorSelect, loadProfiles, debounce, readFile, field, modal } from './core.js';

const R = { ids: [], chain: [], undo: [], redo: [], ops: null, open: 0, before: false, zoom: null, bg: 'checker', seq: 0, res: null, thumbs: {}, name: '', multi: new Set(), ai: { prompt: '', strength: 0.5, provider: 'auto', keep_palette: false, work_size: 1024 } };
let root, player, cv, info, strip, stack, notes, saveBox;
const op = (id) => R.ops.ops.find(o => o.id === id);
const src = () => asset(R.ids[0]);
const defaults = (o) => ({ op: o.id, ...Object.fromEntries(o.params.map(p => [p.key, structuredClone(p.default)])) });

export async function renderRemix(r, opts = {}) {
  root = r;
  if (!R.ops) R.ops = await api('/api/remix/ops');
  loadProfiles();
  if (opts?.assets) { R.ids = opts.assets.filter(asset); if (!opts.keep) { R.chain = opts.chain ? structuredClone(opts.chain) : []; R.undo = []; R.redo = []; } R.zoom = null; R.thumbs = {}; R.multi.clear(); R.name = ''; }
  R.ids = R.ids.filter(asset);
  if (!R.ids.length) {
    const recent = S.data.assets.filter(a => a.animation).sort((a, b) => b.updated_at - a.updated_at).slice(0, 18);
    fill(root, pageHead(L('Remix', '改造台'), L('Make something new out of what you already have', '在已有素材上微调、组合、二次创作')),
      recent.length ? el('div', { class: 'card' }, el('div', { class: 'row' }, el('h3', {}, L('Choose what to start from', '选择起点素材')), el('span', { class: 'spacer' }), el('button', { onclick: () => guard(async () => { const id = await chooseAsset(); if (id) renderRemix(root, { assets: [id] }); }) }, L('Search all…', '搜索全部…'))),
        el('div', { class: 'assets' }, ...recent.map(a => el('button', { class: 'asset', onclick: () => guard(() => renderRemix(root, { assets: [a.id] })) }, liveThumb(a), el('div', { class: 'name', 'data-no-i18n': '' }, a.name)))))
        : empty(L('Nothing to remix yet', '还没有可改造的素材'), L('Make or import an asset first.', '请先创建或导入素材。'), el('button', { class: 'primary', onclick: () => window.studioShowTab('forge') }, L('Open Pixel Forge', '打开像素工坊')), el('button', { onclick: () => window.studioShowTab('import') }, L('Import files', '导入文件'))));
    return;
  }
  cv = el('canvas', { class: 'fcanvas', 'aria-label': L('Preview', '预览') });
  info = el('div', { class: 'small muted', 'data-no-i18n': '' }); strip = el('div', { class: 'fthumbs' }); notes = el('div', {}); stack = el('div', { class: 'stack' }); saveBox = el('div', { class: 'card fsticky' });
  player = new Player(cv, { zoom: R.zoom || 4, bg: R.bg, onFrame: (i) => strip.querySelectorAll('img').forEach((x, j) => x.classList.toggle('cur', i === j)) });
  fill(root, el('div', { class: 'remix' }, el('div', { class: 'rleft' }, sourceCard(), looksCard()), el('div', { class: 'card rstage' }, stageBar(), el('div', { class: 'fview' }, cv), info, strip, notes), el('div', { class: 'rright' }, saveBox, el('div', { class: 'card' }, stackHead(), stack), aiCard())));
  drawStack(); drawSave();
  await refresh(true);
  drawLooks();
}

function sourceCard() {
  const a = src(), many = R.ids.length > 1;
  return el('div', { class: 'card' }, el('div', { class: 'row' }, el('h3', {}, many ? L(`${R.ids.length} assets`, `${R.ids.length} 个素材`) : L('Starting from', '起点素材')), el('span', { class: 'spacer' }),
    el('button', { class: 'small', onclick: () => guard(async () => { const id = await chooseAsset(); if (id) renderRemix(root, { assets: [id], keep: true }); }) }, L('Change', '更换'))),
    many ? el('div', { class: 'minis' }, ...R.ids.map((id, i) => el('button', { class: 'mini' + (i === 0 ? ' on' : ''), title: asset(id).name, onclick: () => { R.ids = [id, ...R.ids.filter(x => x !== id)]; guard(() => renderRemix(root)); } }, liveThumb(asset(id))))) : el('div', { class: 'srcrow' }, liveThumb(a), el('div', {}, el('b', { 'data-no-i18n': '' }, a.name), el('div', { class: 'small muted' }, `${a.animation.canvas.join('×')} · ${a.animation.frames.length} `, L('frames', '帧')), fixtureBadge(a))),
    many ? el('p', { class: 'small muted' }, L('The preview shows the highlighted one. Saving applies the steps to all of them.', '预览显示高亮的那个；保存时会应用到全部素材。')) : null);
}

function stageBar() {
  const play = el('button', { class: 'small', onclick: () => { play.textContent = player.toggle() ? L('❚❚ Pause', '❚❚ 暂停') : L('▶ Play', '▶ 播放'); } }, L('❚❚ Pause', '❚❚ 暂停'));
  const st = (d) => { player.step(d); play.textContent = L('▶ Play', '▶ 播放'); };
  const zoom = select([1, 2, 3, 4, 6, 8, 12].map(z => [z, z + '×']), R.zoom || 4, { 'aria-label': L('Zoom', '缩放'), id: 'rmxZoom' });
  zoom.onchange = () => { R.zoom = player.zoom = +zoom.value; player.draw(); };
  const bg = select(Object.keys(BGS).map(b => [b, { checker: L('checker', '棋盘格'), dark: L('dark', '深色'), light: L('light', '浅色'), green: L('green', '绿色') }[b]]), R.bg, { 'aria-label': L('Background', '背景') });
  bg.onchange = () => { R.bg = player.bg = bg.value; player.draw(); };
  return el('div', { class: 'row' }, seg([['after', L('Result', '改后')], ['before', L('Original', '原图')]], R.before ? 'before' : 'after', v => { R.before = v === 'before'; show(); }), el('span', { class: 'spacer' }),
    el('button', { class: 'small', 'aria-label': L('Previous frame', '上一帧'), onclick: () => st(-1) }, '◀'), play, el('button', { class: 'small', 'aria-label': L('Next frame', '下一帧'), onclick: () => st(1) }, '▶|'), zoom, bg);
}

async function show() {
  if (!R.res) return;
  let f = R.res.frames, d = R.res.durations, loop = R.res.loop, size = R.res.size;
  if (R.before) { const a = src(), fr = a.animation.frames.filter(x => x.status !== 'rejected'); f = fr.map(x => `/files/${a.project_id}/assets/${a.id}/${x.file}?v=${a.updated_at}`); d = fr.map(x => x.duration_ms); loop = a.animation.loop.enabled; size = a.animation.canvas; }
  if (!R.zoom) { player.zoom = Math.max(1, Math.min(8, Math.floor(380 / Math.max(...size)))); const z = document.getElementById('rmxZoom'); if (z) z.value = [1, 2, 3, 4, 6, 8].filter(x => x <= player.zoom).pop(); player.zoom = +(z?.value || player.zoom); }
  fill(strip, ...f.map((s, i) => el('img', { src: s, alt: '', title: d[i] + ' ms', onclick: () => { player.playing = false; player.i = i; player.run(); } })));
  info.textContent = `${size.join('×')} px · ${f.length} ${L('frames', '帧')} · ${d.reduce((x, y) => x + y, 0)} ms`;
  await player.set(f, d, loop);
}

async function refresh(first = false) {
  const seq = ++R.seq;
  fill(notes, );
  try {
    const r = await post(pathOf('/remix/preview'), { asset: R.ids[0], chain: R.chain });
    if (seq !== R.seq) return;
    const palNew = JSON.stringify(r.source_palette) !== JSON.stringify(R.res?.source_palette);
    R.res = r; await show();
    if (palNew && !first) drawStack();
    const N = { uneven_scale: L('This factor is not a whole number, so pixels become uneven. 2×, 3× or 4× keep them square.', '这个倍数不是整数，像素会大小不一；2×、3×、4× 能保持方正。'), canvas_crops: L('The canvas is smaller than the picture: parts are cut off.', '画布比图案小，部分内容会被裁掉。') };
    fill(notes, ...r.notes.map(n => el('div', { class: 'notebox' }, N[n] || n)));
  } catch (e) { if (seq === R.seq) fill(notes, el('div', { class: 'errbox' }, e.message)); }
}
const later = debounce(() => guard(() => refresh()), 160);

function change(fn, redraw = true) { R.undo.push(JSON.stringify(R.chain)); if (R.undo.length > 60) R.undo.shift(); R.redo = []; fn(); if (redraw) drawStack(); later(); drawSave(); }
function travel(from, to) { if (!from.length) return; to.push(JSON.stringify(R.chain)); R.chain = JSON.parse(from.pop()); drawStack(); later(); drawSave(); }

// ------------------------------------------------------------------ ready-made looks
function looksCard() { return el('div', { class: 'card', id: 'looks' }, el('h3', {}, L('Ready-made looks', '一键风格')), el('p', { class: 'small muted' }, L('Click one to use it. Tick several to save them all at once.', '点击即套用；勾选多个可一次全部生成。')), el('div', { class: 'looks' }), el('div', { class: 'lookbar' })); }
async function drawLooks() {
  const box = root.querySelector('.looks'); if (!box) return;
  const id = R.ids[0];
  const render = () => { fill(box, ...R.ops.preset_groups.map(g => { const ps = R.ops.presets.filter(p => p.group === g.id); if (!ps.length) return '';
    return el('div', {}, el('h4', {}, pick(g, 'label')), el('div', { class: 'lgrid' }, ...ps.map(p => { const tick = el('input', { type: 'checkbox', checked: R.multi.has(p.id), 'aria-label': L('Tick', '勾选') + ' ' + pick(p, 'name'), onclick: (e) => { e.stopPropagation(); e.target.checked ? R.multi.add(p.id) : R.multi.delete(p.id); lookBar(); } });
      return el('div', { class: 'look' }, el('button', { class: 'lookb', title: pick(p, 'name'), onclick: () => change(() => { R.chain = structuredClone(p.chain).map(s => ({ ...defaults(op(s.op)), ...s })); R.open = 0; }) }, el('span', { class: 'lt checker' }, R.thumbs[p.id] ? el('img', { src: R.thumbs[p.id], alt: '' }) : null), el('span', { 'data-no-i18n': '' }, pick(p, 'name'))), tick,
        p.mine ? el('button', { class: 'x', 'aria-label': L('Delete look', '删除风格'), onclick: () => guard(async () => { await del('/api/remix/presets/' + p.id); R.ops = await api('/api/remix/ops'); drawLooks(); }) }, '✕') : null); }))); })); };
  render(); lookBar();
  if (!R.ops.presets.every(p => p.id in R.thumbs)) {
    const r = await post(pathOf('/remix/variants'), { asset: id });
    if (id !== R.ids[0]) return;
    for (const v of r.variants) R.thumbs[v.id] = v.thumb || '';
    render();
  }
}
function lookBar() {
  const b = root.querySelector('.lookbar'), n = R.multi.size * R.ids.length; if (!b) return;
  fill(b, ...(R.multi.size ? [el('button', { class: 'primary', onclick: () => guard(async () => {
    const chains = R.ops.presets.filter(p => R.multi.has(p.id)).map(p => ({ name: pick(p, 'name'), chain: p.chain }));
    const job = await post(pathOf('/remix/batch'), { assets: R.ids, chains });
    fill(b, jobLine(job, j => guard(() => finished(j)))); }) }, L(`Make ${n} new asset${n > 1 ? 's' : ''}`, `生成 ${n} 个新素材`)), el('button', { onclick: () => { R.multi.clear(); drawLooks(); } }, L('Clear', '清空'))] : []));
}
async function finished(j) {
  if (j.status !== 'succeeded') return;
  await refreshProject();
  const n = (j.result.asset_ids || []).length, bad = Object.values(j.result.failed || {});
  toast(L(`${n} saved to the library`, `已保存 ${n} 个到资源库`) + (bad.length ? ' · ' + bad[0] : ''), !!bad.length);
  R.multi.clear(); drawLooks();
  const b = root.querySelector('.lookbar'); fill(b, el('div', { class: 'minis' }, ...(j.result.asset_ids || []).slice(0, 12).map(id => asset(id) ? el('button', { class: 'mini', title: asset(id).name, onclick: () => window.studioShowTab('library', { select: id }) }, liveThumb(asset(id))) : null)));
}

// ------------------------------------------------------------------ steps
function stackHead() {
  const add = el('button', { class: 'primary small', id: 'rmxAdd', onclick: () => guard(addStep) }, L('+ Add step', '+ 添加步骤'));
  return el('div', { class: 'row' }, el('h3', {}, L('Steps', '步骤')), el('span', { class: 'spacer' }), el('button', { class: 'small', title: 'Ctrl+Z', 'aria-label': L('Undo', '撤销'), onclick: () => travel(R.undo, R.redo) }, '↶'), el('button', { class: 'small', title: 'Ctrl+Shift+Z', 'aria-label': L('Redo', '重做'), onclick: () => travel(R.redo, R.undo) }, '↷'), add);
}
async function addStep() {
  const id = await modal(L('Add a step', '添加步骤'), close => el('div', { class: 'opmenu' }, ...R.ops.groups.map(g => el('div', {}, el('h4', {}, pick(g, 'label')), ...R.ops.ops.filter(o => o.group === g.id).map(o => el('button', { 'data-op': o.id, onclick: () => close(o.id) }, pick(o, 'label')))))), { wide: true });
  if (!id) return;
  const st = defaults(op(id)), need = op(id).params.find(p => p.key === 'asset' && !p.default && id !== 'palette_limit');
  if (need) { const a = await chooseAsset(L('Which asset?', '用哪个素材？'), a => a.id !== R.ids[0] || id === 'append'); if (!a) return; st.asset = a; }
  change(() => { R.chain.push(st); R.open = R.chain.length - 1; });
}
function summary(st) {
  const o = op(st.op), out = [];
  for (const p of o.params) { const v = st[p.key];
    if (p.type === 'asset') { if (v) out.push(asset(v)?.name || '?'); } else if (p.type === 'color') out.push(el('i', { class: 'sw', style: `background:${v}` })); else if (p.type === 'palette_map') out.push(...Object.values(v || {}).slice(0, 6).map(c => el('i', { class: 'sw', style: `background:${c}` })));
    else if (p.type !== 'palette' && JSON.stringify(v) !== JSON.stringify(p.default) && out.length < 4) out.push(p.type === 'bool' ? (v ? pick(p, 'label') : '') : p.type === 'enum' ? L(v, p.choices_zh?.[p.choices.indexOf(v)] || v) : `${v}`); }
  return out.filter(Boolean).flatMap((x, i) => typeof x === 'string' ? [i ? ' · ' : '', x] : [x]);
}
function drawStack() {
  if (!stack) return;
  if (!R.chain.length) { fill(stack, el('p', { class: 'muted small' }, L('No steps yet. Pick a look on the left or add a step.', '还没有步骤。可在左侧选一个风格，或添加步骤。'))); return; }
  fill(stack, ...R.chain.map((st, i) => {
    const o = op(st.op), open = R.open === i;
    const set = (k) => (v) => { const same = R.last === i + k && Date.now() - R.lastT < 900; R.last = i + k; R.lastT = Date.now(); if (!same) { R.undo.push(JSON.stringify(R.chain)); R.redo = []; } R.chain[i][k] = v; fill(sum, ...summary(R.chain[i])); later(); };
    const sum = el('span', { class: 'ssum small muted', 'data-no-i18n': '' }, ...summary(st));
    const c = el('div', { class: 'stp' + (open ? ' open' : '') + (st.off ? ' off' : ''), 'data-op': st.op },
      el('div', { class: 'stph', draggable: 'true', onclick: () => { R.open = open ? -1 : i; drawStack(); } }, el('span', { class: 'grip', 'aria-hidden': 'true' }, '⠿'), el('b', {}, pick(o, 'label')), sum, el('span', { class: 'spacer' }),
        el('button', { class: 'small ghost', title: st.off ? L('Turn on', '启用') : L('Turn off', '停用'), 'aria-label': st.off ? L('Turn on', '启用') : L('Turn off', '停用'), onclick: (e) => { e.stopPropagation(); change(() => { st.off = !st.off; }); } }, st.off ? '○' : '●'),
        el('button', { class: 'small ghost', 'aria-label': L('Move up', '上移'), disabled: !i, onclick: (e) => { e.stopPropagation(); change(() => { R.chain.splice(i - 1, 0, R.chain.splice(i, 1)[0]); R.open = i - 1; }); } }, '↑'),
        el('button', { class: 'small ghost', 'aria-label': L('Remove step', '移除步骤'), onclick: (e) => { e.stopPropagation(); change(() => { R.chain.splice(i, 1); }); } }, '✕')),
      open ? el('div', { class: 'stpb' }, ...(o.params.length ? o.params.map(p => paramInput(p, st[p.key], set(p.key), { asset: assetField, paletteMap })) : [el('p', { class: 'small muted' }, L('Nothing to set.', '无需设置。'))])) : null);
    const h = c.firstChild;
    h.ondragstart = (e) => { R.drag = i; e.dataTransfer.effectAllowed = 'move'; }; c.ondragover = (e) => { if (R.drag != null) { e.preventDefault(); c.classList.add('over'); } }; c.ondragleave = () => c.classList.remove('over');
    c.ondrop = (e) => { e.preventDefault(); const f = R.drag; R.drag = null; if (f != null && f !== i) change(() => { R.chain.splice(i, 0, R.chain.splice(f, 1)[0]); R.open = i; }); else c.classList.remove('over'); };
    return c;
  }));
}
function assetField(v, onchange) {
  const box = el('div', { class: 'srcrow' });
  const draw = (id) => { const a = asset(id); fill(box, a ? liveThumb(a) : el('span', { class: 'muted small' }, L('none', '未选')), el('div', {}, a ? el('div', { class: 'small', 'data-no-i18n': '' }, a.name) : null, el('button', { class: 'small', onclick: () => guard(async () => { const n = await chooseAsset(); if (n) { draw(n); onchange(n); } }) }, a ? L('Change', '更换') : L('Choose…', '选择…')), a ? el('button', { class: 'small ghost', onclick: () => { draw(''); onchange(''); } }, '✕') : null)); };
  draw(v); return box;
}
function paletteMap(v, onchange) {
  const m = { ...(v || {}) }, pal = R.res?.source_palette || [];
  return el('div', {}, el('p', { class: 'small muted' }, L('Colours of the original. Change one to replace it everywhere.', '原图用到的颜色。改动任意一个，整张图里的它都会替换。')), el('div', { class: 'swatches' }, ...pal.map(c => { const i = el('input', { type: 'color', value: m[c] || c, title: c, 'aria-label': c, class: m[c] ? 'chg' : '' });
    i.oninput = () => { if (i.value === c) delete m[c]; else m[c] = i.value; i.classList.toggle('chg', !!m[c]); onchange({ ...m }); }; return i; })), el('button', { class: 'small', onclick: () => { onchange({}); setTimeout(drawStack); } }, L('Reset colours', '还原颜色')));
}

// ------------------------------------------------------------------ saving
function drawSave() {
  const a = src(), many = R.ids.length > 1, linked = R.ids.some(i => asset(i)?.ownership === 'linked');
  const name = el('input', { placeholder: many ? L('name of the look (added to each name)', '风格名（附加到每个名称后）') : L('name (optional)', '名称（可选）'), value: R.name, 'aria-label': L('Name', '名称'), 'data-no-i18n': '' });
  name.oninput = () => { R.name = name.value; };
  const out = el('div', { id: 'rmxOut' }), off = !R.chain.some(s => !s.off);
  const save = (replace) => guard(async () => {
    if (many) { const job = await post(pathOf('/remix/batch'), { assets: R.ids, replace, chains: [{ name: R.name || L('remix', '改造'), chain: R.chain }] }); fill(out, jobLine(job, async j => { await refreshProject(); if (j.status === 'succeeded') fill(out, el('div', { class: 'row' }, badge(L(`${j.result.asset_ids.length} saved`, `已保存 ${j.result.asset_ids.length} 个`), 'ok'), el('button', { class: 'small', onclick: () => window.studioShowTab('library') }, L('Open library', '打开资源库')))); })); return; }
    const r = await post(pathOf('/remix/save'), { asset: a.id, chain: R.chain, name: R.name || null, replace });
    await refreshProject(); toast(replace ? L('Changed; the old state is kept as a version', '已更新，旧状态保留为历史版本') : L('Saved as a new asset', '已另存为新素材'));
    if (replace) { R.chain = []; R.undo = []; R.redo = []; R.thumbs = {}; await renderRemix(root); return; }
    fill(out, el('div', { class: 'row' }, badge(L('Saved', '已保存'), 'ok'), el('button', { class: 'small', onclick: () => window.studioShowTab('library', { select: r.asset_id }) }, L('Show in library', '在资源库中查看')), el('button', { class: 'small', onclick: () => guard(() => renderRemix(root, { assets: [r.asset_id] })) }, L('Remix the result', '继续改造它'))));
  });
  fill(saveBox, name, el('div', { class: 'row' }, el('button', { class: 'primary', disabled: off, id: 'rmxSave', onclick: () => save(false) }, many ? L(`Save ${R.ids.length} new`, `另存 ${R.ids.length} 个`) : L('Save as new', '另存为新素材')),
    el('button', { disabled: off || linked, title: linked ? L('Linked assets are read-only', '链接素材是只读的') : L('The current state is kept as a version', '当前状态会保留为历史版本'), onclick: () => save(true) }, L('Update original', '更新原素材')),
    el('button', { disabled: off, onclick: () => guard(async () => { const n = await ask(L('Save these steps as a look', '把这些步骤存为风格'), { label: L('Name', '名称'), value: R.name }); if (!n?.trim()) return; await post('/api/remix/presets', { name: n, chain: R.chain }); R.ops = await api('/api/remix/ops'); drawLooks(); toast(L('Look saved', '风格已保存')); }) }, L('Save look', '存为风格'))), out);
}

// ------------------------------------------------------------------ AI redraw
function aiCard() {
  const A = R.ai, p = el('textarea', { rows: 3, placeholder: L('e.g. turn the wooden staff into a crystal staff, add frost on the armour', '例如：把木杖换成水晶杖，盔甲结霜'), 'aria-label': L('What should change', '想怎么改') }); p.value = A.prompt; p.oninput = () => { A.prompt = p.value; };
  const holder = el('div', {}), out = el('div', {});
  loadProfiles().then(() => { const g = generatorSelect(A.provider, { mock: false }); g.onchange = () => { A.provider = g.value; }; fill(holder, g); });
  const st = el('input', { type: 'range', min: 0.1, max: 1, step: 0.05, value: A.strength, 'aria-label': L('Strength', '改动幅度') }), sv = el('span', { class: 'fval' }, Math.round(A.strength * 100) + '%'); st.oninput = () => { A.strength = +st.value; sv.textContent = Math.round(A.strength * 100) + '%'; };
  const ws = select([[512, '512'], [768, '768'], [1024, '1024'], [1536, '1536']], A.work_size, { 'aria-label': L('Working size', '绘制尺寸') }); ws.onchange = () => { A.work_size = +ws.value; };
  return el('details', { class: 'card aicard' }, el('summary', {}, el('b', {}, L('AI redraw', 'AI 改图')), el('span', { class: 'small muted' }, L(' — describe the change in words', ' — 用一句话描述改动'))), p,
    el('div', { class: 'pf' }, el('label', {}, L('Generator', '生成服务')), holder), el('div', { class: 'pf' }, el('label', {}, L('Strength', '改动幅度')), el('div', { class: 'rng' }, st, sv)),
    el('div', { class: 'pf' }, el('label', { title: L('SD 1.5 models: 512–768. Newer models: 1024.', 'SD 1.5 模型用 512–768，新模型用 1024。') }, L('Working size', '绘制尺寸')), ws), el('div', { class: 'pf' }, toggle(A.keep_palette, v => { A.keep_palette = v; }, L('Keep the original palette', '沿用原调色板'))),
    el('div', { class: 'row' }, el('button', { class: 'primary', onclick: () => guard(async () => { if (!A.prompt.trim()) throw new Error(L('Write what should change', '请写下想改什么'));
      const job = await post(pathOf('/remix/ai'), { assets: R.ids, prompt: A.prompt, provider_id: A.provider, strength: A.strength, chain: R.chain, keep_palette: A.keep_palette, params: { work_size: A.work_size } });
      fill(out, jobLine(job, async j => { if (j.status !== 'succeeded') return; await refreshProject(); fill(out, el('div', { class: 'minis' }, ...j.result.asset_ids.map(id => asset(id) ? el('button', { class: 'mini big', title: asset(id).name, onclick: () => window.studioShowTab('library', { select: id }) }, liveThumb(asset(id))) : null)), el('button', { class: 'small', onclick: () => guard(() => renderRemix(root, { assets: [j.result.asset_id] })) }, L('Remix the result', '继续改造它'))); })); }) }, R.ids.length > 1 ? L(`Redraw ${R.ids.length} (${R.ids.length} calls)`, `重绘 ${R.ids.length} 个（${R.ids.length} 次调用）`) : L('Redraw (1 call)', '重绘（1 次调用）'))),
    el('p', { class: 'small muted' }, L('Up to 16 frames are drawn together and return to the same place, size and timing. Steps above are applied afterwards. The original stays.', '最多 16 帧会合成一张一起重绘，位置、尺寸和时长保持不变；上面的步骤在重绘后执行，原素材不受影响。')), out);
}
document.addEventListener('keydown', (e) => { if (!root?.classList.contains('active') || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'z' || e.target.closest('textarea,input:not([type=range]):not([type=checkbox]):not([type=color])')) return; e.preventDefault(); e.shiftKey ? travel(R.redo, R.undo) : travel(R.undo, R.redo); });

// ------------------------------------------------------------------ 3D turnaround (TripoSR)
const T3 = { asset: '', file: null, views: 8, size: 64, pitch: 25, start: 0, colors: 32, resolution: 192, split: false };
export async function renderProp3d(r, opts = {}) {
  if (opts?.asset) { T3.asset = opts.asset; T3.file = null; }
  const envs = await api('/api/envs'), tri = envs.components.find(c => c.id === 'triposr'), ready = tri.state === 'ready';
  const cur = T3.asset && asset(T3.asset), out = el('div', {});
  const pic = el('div', { class: 'refbox checker' }, cur ? liveThumb(cur) : T3.file ? el('img', { src: URL.createObjectURL(T3.file), alt: '' }) : el('span', { class: 'muted' }, L('no picture yet', '还没有图片')));
  const f = el('input', { type: 'file', accept: 'image/png,image/webp,image/jpeg' }); f.onchange = () => { T3.file = f.files[0]; T3.asset = ''; guard(() => renderProp3d(r)); };
  const num = (k, lo, hi, step = 1) => { const i = el('input', { type: 'number', min: lo, max: hi, step, value: T3[k] }); i.onchange = () => { T3[k] = Math.min(hi, Math.max(lo, +i.value || lo)); i.value = T3[k]; }; return i; };
  const views = seg([[1, '1'], [4, '4'], [8, '8'], [16, '16']], T3.views, v => { T3.views = v; });
  const opt = () => ({ views: T3.views, size: T3.size, pitch: T3.pitch, start: T3.start, colors: T3.colors, resolution: T3.resolution, split: T3.split && [4, 8].includes(T3.views) });
  const run = (body) => guard(async () => { const job = await post(pathOf('/prop3d'), { ...opt(), ...body }); fill(out, jobLine(job, async j => { if (j.status !== 'succeeded') return; await refreshProject(); guard(() => renderProp3d(r)); toast(L('Saved to the library', '已保存到资源库')); })); });
  const props = S.data.assets.filter(a => a.prop3d);
  fill(r, pageHead(L('3D turnaround', '3D 转面'), L('One picture of an item → a 3D shape → sprites from every side', '一张道具图 → 立体模型 → 各个方向的精灵')),
    ready ? '' : el('div', { class: 'notebox' }, L('This needs TripoSR, which is not installed yet. ', '需要 TripoSR，目前还没有安装。'), el('button', { class: 'small primary', onclick: () => window.studioShowTab('envs') }, L('Install it', '去一键安装'))),
    el('div', { class: 'grid cols2' }, el('div', { class: 'card' }, el('h3', {}, L('Picture', '图片')), pic, el('div', { class: 'row' }, el('button', { onclick: () => guard(async () => { const id = await chooseAsset(); if (id) renderProp3d(r, { asset: id }); }) }, L('From the library', '从资源库选')), f),
      el('p', { class: 'small muted' }, L('Works best for solid props (chests, crates, weapons, statues) shown slightly from above. For characters use the 3D character pipeline.', '适合实心道具（宝箱、木桶、武器、雕像），略微俯视的图效果最好。角色请使用 3D 角色流水线。'))),
      el('div', { class: 'card' }, el('h3', {}, L('Sprites', '精灵')), el('div', { class: 'form' }, ...field(L('Directions', '方向数'), views), ...field(L('Size (px)', '尺寸（像素）'), num('size', 16, 512, 8)), ...field(L('Camera height (°)', '俯视角度（°）'), num('pitch', -20, 85, 5)), ...field(L('Turn first view by (°)', '首帧旋转（°）'), num('start', -180, 180, 15)), ...field(L('Colours', '颜色数'), num('colors', 4, 128)), ...field(L('Mesh detail', '模型精度'), num('resolution', 64, 384, 32)),
        ...field(L('4 / 8 directions', '4 / 8 方向时'), toggle(T3.split, v => { T3.split = v; }, L('one asset per direction', '每个方向单独存一个素材')))),
        el('div', { class: 'row' }, el('button', { class: 'primary', disabled: !ready || (!cur && !T3.file), onclick: async () => run(cur ? { asset: cur.id } : { image: await readFile(T3.file), filename: T3.file.name, name: T3.file.name.replace(/\.\w+$/, '') }) }, L('Build and draw', '建模并出图'))), out)),
    props.length ? el('div', { class: 'card', style: 'margin-top:12px' }, el('h3', {}, L('Made here', '已生成')), el('p', { class: 'small muted' }, L('The 3D shape is kept, so you can draw it again with other settings without a new 3D run.', '模型会保留，换参数重新出图不需要再次建模。')), el('div', { class: 'assets' }, ...props.map(a => el('div', { class: 'asset' }, liveThumb(a), el('div', { class: 'name', 'data-no-i18n': '' }, a.name), el('div', { class: 'row' }, el('button', { class: 'small', onclick: () => window.studioShowTab('library', { select: a.id }) }, L('Open', '打开')), el('button', { class: 'small', onclick: () => run({ mesh_from: a.id }) }, L('Draw again', '重新出图'))))))) : '');
}
