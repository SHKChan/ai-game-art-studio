// Skill composer: skill A + skill B + how they meet = a new skill. Ready-made combinations first; a timeline for fine control.
import { S, fill, L, pick, api, post, el, toast, guard, badge, refreshProject, select, pathOf, asset, liveThumb, seg, toggle, pageHead, modal, chooseAsset, debounce, Player, BGS, paramInput, assetsOfProject } from './core.js';
import { t } from './i18n.js';

const K = { d: null, b: null, looks: [], recipe: 'strike_spread', a: null, bb: null, opts: {}, lookA: '', lookB: '', spec: null, hand: false, sel: null, res: null, name: '', edit: null, seq: 0, bg: 'dark', undo: [] };
let root, player, stage, line, side, saveBox, info;
const ZH = { fireball: '火球', sword_slash: '剑气斩', heal: '治疗', buff_aura: '强化光环', lightning_strike: '闪电', shield_barrier: '护盾', frost_nova: '冰霜新星', poison_cloud: '毒云', lava_burn: '岩浆灼烧', meteor: '陨石', fire_pillar: '火柱', earth_spike: '地刺', whirlpool: '漩涡', gale: '旋风', ice_field: '冰封领域', holy_judgment: '神圣审判', dark_vortex: '暗影漩涡', life_drain: '生命汲取' };
const bname = (k) => L(k.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase()), ZH[k] || k.replace(/_/g, ' '));
const sname = (s) => (s.builder ? bname(s.builder) : asset(s.asset)?.name || s.asset);
const thumb = (s) => (s.builder ? el('img', { src: `/api/forge/thumb/${s.builder}.png`, alt: '' }) : asset(s.asset) ? liveThumb(asset(s.asset)) : el('span'));
const recipe = () => K.d.recipes.find(r => r.id === K.recipe);
const defOpts = (r) => Object.fromEntries(r.options.map(o => [o.key, o.default]));

export async function renderSkills(r, opts = {}) {
  root = r;
  if (!K.d) { const [d, b, x] = await Promise.all([api('/api/skills'), api('/api/forge/builders'), api('/api/remix/ops')]); K.d = d; K.b = b.builders; K.looks = x.presets.filter(p => ["element", "mine"].includes(p.group)); }
  if (opts?.edit) { const a = await api(pathOf('/assets/' + opts.edit)); if (a.skill) { K.edit = a.id; K.name = a.name; load(a.skill); } }
  if (!K.spec) combo(K.d.combos[0], false);
  player = null;
  const cv = el('canvas', { class: 'fcanvas', 'aria-label': L('Preview', '预览') });
  stage = el('div', { class: 'fview skview' }, cv); info = el('div', { class: 'small muted', 'data-no-i18n': '' }); line = el('div', { class: 'tline' }); side = el('div', {}); saveBox = el('div', { class: 'card' });
  player = new Player(cv, { zoom: 3, bg: K.bg, onFrame: head });
  const play = el('button', { class: 'small', onclick: () => { play.textContent = player.toggle() ? L('❚❚ Pause', '❚❚ 暂停') : L('▶ Play', '▶ 播放'); } }, L('❚❚ Pause', '❚❚ 暂停'));
  const step = (d) => { player.step(d); play.textContent = L('▶ Play', '▶ 播放'); };
  const bg = select(Object.keys(BGS).map(b => [b, { checker: L('checker', '棋盘格'), dark: L('dark', '深色'), light: L('light', '浅色'), green: L('green', '绿色') }[b]]), K.bg, { 'aria-label': L('Background', '背景') }); bg.onchange = () => { K.bg = player.bg = bg.value; player.draw(); };
  fill(root, pageHead(L('Skill composer', '技能合成'), L('Combine basic skills into new ones', '把基础技能组合成新技能')),
    K.edit ? el('div', { class: 'notebox row' }, el('span', { class: 'grow' }, L('You are changing ', '正在修改：'), el('b', { 'data-no-i18n': '' }, asset(K.edit)?.name || K.edit), L('. Saving keeps the old one as a version.', '。保存后旧的会留作历史版本。')), el('button', { class: 'small', onclick: () => { K.edit = null; K.name = ''; renderSkills(root); } }, L('Make a new one instead', '改为新建'))) : null,
    el('div', { class: 'combos' }, ...K.d.combos.map(c => el('button', { class: 'combo', onclick: () => combo(c) }, el('span', { class: 'cpair' }, thumb(c.a), el('i', {}, '→'), thumb(c.b)), el('b', {}, pick(c, 'name'))))),
    el('div', { class: 'sk' }, el('div', { class: 'card skl' }, side), el('div', { class: 'skm' }, el('div', { class: 'card' }, el('div', { class: 'row' }, el('span', { class: 'spacer' }), el('button', { class: 'small', 'aria-label': L('Previous frame', '上一帧'), onclick: () => step(-1) }, '◀'), play, el('button', { class: 'small', 'aria-label': L('Next frame', '下一帧'), onclick: () => step(1) }, '▶|'), bg), stage, info), el('div', { class: 'card sktl' }, el('div', { class: 'row' }, el('h3', {}, L('Timeline', '时间轴')), el('span', { class: 'small muted' }, L('Drag a bar to change when it starts. Click it to adjust it.', '拖动色条改变出现时间，点击可以细调。')), el('span', { class: 'spacer' }), el('button', { class: 'small', id: 'skUndo', disabled: !K.undo.length, onclick: undo }, L('Undo', '撤销')), el('button', { class: 'small', onclick: addClip }, L('+ Add a skill', '+ 添加一段'))), line)), el('div', { class: 'skr' }, saveBox, el('div', { class: 'card', id: 'skClip' }))));
  drawSide(); drawSave(); drawLine(); drawClip();
  await refresh();
}

function load(spec) {
  K.spec = structuredClone(spec); K.undo = []; K.sel = null;
  const r = spec.recipe; K.hand = !r;
  if (r) { K.recipe = r.id; K.a = r.a; K.bb = r.b; K.opts = { ...r.options }; K.lookA = r.look_a || ''; K.lookB = r.look_b || ''; }
}
function combo(c, draw = true) {
  K.recipe = c.recipe; K.a = structuredClone(c.a); K.bb = structuredClone(c.b); K.opts = { ...defOpts(K.d.recipes.find(r => r.id === c.recipe)), ...c.options }; K.lookA = K.lookB = ''; K.hand = false; K.sel = null; K.spec = K.spec || { clips: [] };
  if (!K.edit) K.name = pick(c, 'name'); K.fresh = true;
  if (draw) { drawSide(); drawSave(); guard(recompose); }
}
async function recompose() { if (K.undo.length < 40 && K.spec?.clips.length) K.undo.push(JSON.stringify([K.spec, K.hand])); K.spec = await post('/api/skills/compose', { recipe: K.recipe, a: K.a, b: K.bb, options: K.opts, look_a: K.lookA, look_b: K.lookB }); K.hand = false; K.fresh = false; await refresh(); }
const recomposeSoon = debounce(() => guard(recompose), 180);
function undo() { const u = K.undo.pop(); if (!u) return; [K.spec, K.hand] = JSON.parse(u); guard(refresh); drawSide(); }

async function refresh() {
  const seq = ++K.seq;
  if (K.fresh) { K.fresh = false; K.spec = await post('/api/skills/compose', { recipe: K.recipe, a: K.a, b: K.bb, options: K.opts, look_a: K.lookA, look_b: K.lookB }); }
  try {
    const r = await post(pathOf('/skills/preview'), { spec: K.spec });
    if (seq !== K.seq || !player.c.isConnected) return;
    K.res = r; K.spec = r.spec;
    player.zoom = Math.max(1, Math.min(5, Math.floor(340 / Math.max(...r.size)))); await player.set(r.frames, r.durations, r.loop);
    info.className = 'small muted'; info.textContent = `${r.size.join('×')} px · ${r.frames.length} ${L('frames', '帧')} · ${(r.total / 1000).toFixed(2)} s` + (r.hit !== null ? ` · ${L('hits at', '命中于')} ${(r.hit / 1000).toFixed(2)} s` : '');
  } catch (e) { if (seq === K.seq) { info.className = 'errbox'; info.textContent = e.message; } }
  drawLine(); drawClip(); const u = document.getElementById('skUndo'); if (u) u.disabled = !K.undo.length;
}
const soon = debounce(() => guard(refresh), 160);
function change(fn, clip = true) { if (K.undo.length > 40) K.undo.shift(); K.undo.push(JSON.stringify([K.spec, K.hand])); fn(); if (!K.hand) { K.hand = true; delete K.spec.recipe; drawSide(); } drawLine(); if (clip) drawClip(); soon(); }

// ------------------------------------------------------------------ A + B + how
function slot(which) {
  const s = which === 'a' ? K.a : K.bb, look = which === 'a' ? 'lookA' : 'lookB';
  const lk = select([['', L('own colours', '原本颜色')], ...K.looks.map(p => [p.id, pick(p, 'name')])], K[look], { 'aria-label': L('Colours', '颜色') }); lk.onchange = () => { K[look] = lk.value; recomposeSoon(); };
  return el('div', { class: 'slot' }, el('button', { class: 'slotb', onclick: () => guard(async () => { const v = await pickSource(which === 'a' ? L('First skill', '第一个技能') : L('Second skill', '第二个技能')); if (v) { if (which === 'a') K.a = v; else K.bb = v; drawSide(); await recompose(); } }) }, el('span', { class: 'thumb' }, thumb(s)), el('span', {}, el('span', { class: 'small muted' }, which.toUpperCase()), el('b', { 'data-no-i18n': '' }, sname(s)), el('span', { class: 'small link' }, L('change', '更换')))), lk);
}
function drawSide() {
  if (!side) return;
  const r = recipe();
  fill(side, K.hand ? el('div', { class: 'notebox' }, L('Changed by hand on the timeline. Choosing something here builds it again.', '已在时间轴上手动调整；在这里重新选择会重新生成。')) : null, el('div', { class: 'slots' }, slot('a'), el('button', { class: 'small', title: L('Swap A and B', '交换 A 和 B'), 'aria-label': L('Swap A and B', '交换 A 和 B'), onclick: () => { [K.a, K.bb] = [K.bb, K.a]; [K.lookA, K.lookB] = [K.lookB, K.lookA]; drawSide(); guard(recompose); } }, '⇅'), slot('b')),
    el('h4', {}, L('How do they meet?', '怎么衔接？')), el('div', { class: 'recs' }, ...K.d.recipes.map(x => el('button', { class: 'rec' + (x.id === K.recipe ? ' on' : ''), 'aria-pressed': String(x.id === K.recipe), title: pick(x, 'text'), onclick: () => { K.recipe = x.id; K.opts = defOpts(x); drawSide(); guard(recompose); } }, pick(x, 'name')))),
    el('p', { class: 'small muted' }, pick(r, 'text')), ...r.options.map(o => paramInput(o, K.opts[o.key], v => { K.opts[o.key] = v; recomposeSoon(); })));
}
function pickSource(title) {
  return modal(title, close => {
    const mine = assetsOfProject(a => a.animation && a.type === 'effect');
    const others = Object.keys(K.b).filter(k => K.b[k].asset_type === 'effect');
    return el('div', {}, el('h4', {}, L('Basic skills', '基础技能')), el('div', { class: 'assets pickgrid sm' }, ...others.map(k => el('button', { class: 'asset', 'data-b': k, onclick: () => close({ builder: k, params: {} }) }, el('div', { class: 'thumb' }, el('img', { src: `/api/forge/thumb/${k}.png`, alt: '' })), el('div', { class: 'name', 'data-no-i18n': '' }, bname(k))))),
      ...(mine.length ? [el('h4', {}, L('Effects in this project', '项目里的特效')), el('div', { class: 'assets pickgrid sm' }, ...mine.slice(-60).reverse().map(a => el('button', { class: 'asset', onclick: () => close({ asset: a.id }) }, liveThumb(a), el('div', { class: 'name', 'data-no-i18n': '' }, a.name))))] : []),
      el('div', { class: 'row end' }, el('button', { onclick: () => guard(async () => { const id = await chooseAsset(); if (id) close({ asset: id }); }) }, L('Any other asset…', '其他素材…'))));
  }, { wide: true });
}

// ------------------------------------------------------------------ timeline
function head(i) { if (!K.res || !line) return; const at = K.res.durations.slice(0, i).reduce((a, b) => a + b, 0), h = line.querySelector('.phead'); if (h) h.style.left = `calc(130px + (100% - 130px) * ${at / span()})`; }
const span = () => Math.max(600, Math.ceil((K.res?.total || 1000) * 1.08 / 100) * 100);
function drawLine() {
  if (!line || !K.spec?.clips) return;
  const T = span(), tr = Object.fromEntries((K.res?.tracks || []).map(x => [x.id, x]));
  const marks = []; const every = T > 3000 ? 1000 : T > 1500 ? 500 : 200; for (let x = 0; x <= T; x += every) marks.push(el('i', { style: `left:${x / T * 100}%` }, (x / 1000).toFixed(1)));
  fill(line, el('div', { class: 'tmarks' }, ...marks), ...K.spec.clips.map((c, n) => {
    const x = tr[c.id] || { length: c.length || 500 }, bar = el('div', { class: 'tbar' + (c.id === K.sel ? ' on' : '') + (c.layer > 0 ? ' top' : ''), role: 'button', tabindex: 0, 'aria-label': `${sname(c.source)} ${c.start} ms`, style: `left:${c.start / T * 100}%;width:${Math.max(1.5, x.length / T * 100)}%` }, el('span', { 'data-no-i18n': '' }, sname(c.source)), c.become ? el('i', { class: 'morph', style: `width:${Math.min(100, c.become_ms / x.length * 100)}%`, title: L('changes colour into the next one', '颜色渐变为下一段') }) : null);
    const lane = el('div', { class: 'tlane' }, bar);
    bar.onpointerdown = (e) => {
      if (e.button) return; e.preventDefault(); K.sel = c.id; const x0 = e.clientX, s0 = c.start, w = lane.clientWidth; let moved = false; bar.setPointerCapture(e.pointerId);
      const at = (ev) => Math.max(0, Math.round((s0 + (ev.clientX - x0) / w * T) / 10) * 10);
      bar.onpointermove = (ev) => { if (Math.abs(ev.clientX - x0) > 3) moved = true; if (moved) bar.style.left = at(ev) / T * 100 + '%'; };
      bar.onpointerup = (ev) => { bar.onpointermove = bar.onpointerup = null; if (moved) change(() => { K.spec.clips[n].start = at(ev); }); else { drawLine(); drawClip(); } };
    };
    bar.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); K.sel = c.id; drawLine(); drawClip(); } else if (['ArrowLeft', 'ArrowRight'].includes(e.key)) { e.preventDefault(); change(() => { K.spec.clips[n].start = Math.max(0, c.start + (e.key === 'ArrowLeft' ? -20 : 20)); }); } };
    return el('div', { class: 'trow' + (c.off ? ' off' : '') }, el('div', { class: 'tname' }, el('button', { class: 'ghost small', title: c.off ? L('Show', '显示') : L('Hide', '隐藏'), 'aria-label': c.off ? L('Show', '显示') : L('Hide', '隐藏'), onclick: () => change(() => { K.spec.clips[n].off = !c.off; }) }, c.off ? '○' : '●'), el('span', { 'data-no-i18n': '', title: sname(c.source) }, sname(c.source))), lane);
  }), el('div', { class: 'phead' }), K.res?.hit != null ? el('div', { class: 'thit', style: `left:calc(130px + (100% - 130px) * ${K.res.hit / T})`, title: L('Hit', '命中') }) : null);
}
function addClip() { guard(async () => { const s = await pickSource(L('Add a skill', '添加一段')); if (!s) return; change(() => { const id = 'n' + Date.now().toString(36).slice(-4); K.spec.clips.push({ id, source: s, start: K.res?.hit || 0, layer: 0 }); K.sel = id; }); }); }

function drawClip() {
  const box = document.getElementById('skClip'); if (!box || !K.spec?.clips) return;
  const n = K.spec.clips.findIndex(c => c.id === K.sel), c = K.spec.clips[n];
  if (!c) { fill(box, el('h3', {}, L('Fine tuning', '细调')), el('p', { class: 'small muted' }, L('Click a bar on the timeline to change its place, size, speed, colours and how it appears.', '点击时间轴上的色条，可调整它的位置、大小、速度、颜色和出现方式。'))); return; }
  const set = (k) => (v) => change(() => { K.spec.clips[n][k] = v; }, false), num = (key, en, zh, min, max, step = 1, def = 0) => paramInput({ key, label: en, label_zh: zh, type: 'int', default: def, min, max, step }, c[key] ?? def, set(key));
  const look = select([['', L('own colours', '原本颜色')], ...K.looks.map(p => [p.id, pick(p, 'name')])], typeof c.look === 'string' ? c.look : ''); look.onchange = () => change(() => { K.spec.clips[n].look = look.value || null; }, false);
  const others = K.spec.clips.filter(x => x.id !== c.id), bec = select([['', L('nothing', '不变')], ...others.map(x => [x.id, sname(x.source) + (K.spec.clips.filter(y => sname(y.source) === sname(x.source)).length > 1 ? ` (${x.id})` : '')])], c.become || ''); bec.onchange = () => change(() => { K.spec.clips[n].become = bec.value || null; if (bec.value && !c.become_ms) K.spec.clips[n].become_ms = 260; });
  const moves = c.to_x !== null && c.to_x !== undefined || c.to_y !== null && c.to_y !== undefined;
  fill(box, el('div', { class: 'row' }, el('h3', { 'data-no-i18n': '' }, sname(c.source)), el('span', { class: 'spacer' }), el('button', { class: 'small', onclick: () => change(() => { const d = structuredClone(c); d.id = 'd' + Date.now().toString(36).slice(-4); d.start += 120; K.spec.clips.push(d); K.sel = d.id; }) }, L('Duplicate', '复制')), K.spec.clips.length > 1 ? el('button', { class: 'small danger', onclick: () => change(() => { K.spec.clips.splice(n, 1); K.spec.clips.forEach(x => { if (x.become === c.id) x.become = null; }); K.sel = null; }) }, L('Remove', '移除')) : null),
    num('start', 'Starts at (ms)', '出现时间（毫秒）', 0, 6000, 10), num('length', 'Lasts (ms, 0 = once)', '持续（毫秒，0=播一遍）', 0, 6000, 20), num('x', 'Place ↔', '位置 ↔', -200, 200), num('y', 'Place ↕', '位置 ↕', -200, 200), num('scale', 'Size', '大小', 0.25, 4, 0.05, 1), num('speed', 'Speed', '速度', 0.25, 4, 0.05, 1),
    el('div', { class: 'pf' }, toggle(moves, v => change(() => { K.spec.clips[n].to_x = v ? c.x + 80 : null; K.spec.clips[n].to_y = v ? c.y : null; K.spec.clips[n].repeat = v ? true : c.repeat; if (v && !c.length) K.spec.clips[n].length = 500; }), L('Flies to another place', '飞向另一个位置'))), ...(moves ? [num('to_x', 'To ↔', '终点 ↔', -200, 200), num('to_y', 'To ↕', '终点 ↕', -200, 200), num('trail', 'Trail', '拖尾', 0, 6)] : []),
    el('div', { class: 'pf' }, el('label', {}, L('Colours', '颜色')), look), el('div', { class: 'pf' }, el('label', {}, L('Turns into', '颜色变成')), bec), c.become ? num('become_ms', 'over the last (ms)', '在最后（毫秒）内', 40, 2000, 20) : null,
    el('details', {}, el('summary', { class: 'small' }, L('More', '更多')), num('grow', 'Spreads from the middle (ms)', '从中心扩散（毫秒）', 0, 2000, 20), num('fade_in', 'Fade in (ms)', '淡入（毫秒）', 0, 2000, 20), num('fade_out', 'Fade out (ms)', '淡出（毫秒）', 0, 2000, 20), num('rotate', 'Turn (°)', '旋转（°）', -180, 180, 5), num('layer', 'Layer (higher = in front)', '层级（大=在前）', -9, 9), num('opacity', 'Opacity', '不透明度', 0.05, 1, 0.05, 1),
      el('div', { class: 'pf' }, toggle(!!c.flip, set('flip'), L('Mirror', '左右翻转'))), el('div', { class: 'pf' }, el('label', {}, L('Mix with what is below', '与下层混合')), seg([['normal', L('normal', '正常')], ['add', L('glow', '发光')], ['screen', L('soft', '柔和')]], c.blend || 'normal', set('blend')))));
}

function drawSave() {
  const name = el('input', { value: K.name, id: 'skName', placeholder: L('Name of the new skill', '给新技能起个名字'), 'aria-label': L('Name', '名称') }); name.oninput = () => { K.name = name.value; };
  const go = (replace) => guard(async () => { const a = await post(pathOf('/skills/save'), { spec: K.spec, name: K.name || L('New skill', '新技能'), replace }); await refreshProject(); toast(replace ? L('Changed. The old one is kept as a version.', '已更新，旧的保留为历史版本。') : L('Saved to the library', '已存入资源库')); fill(done, el('div', { class: 'row' }, el('button', { class: 'small', onclick: () => window.studioShowTab('library', { select: a.asset_id }) }, L('Show in the library', '在资源库中查看')), el('button', { class: 'small', onclick: () => window.studioShowTab('remix', { assets: [a.asset_id] }) }, L('Remix', '去改造')))); });
  const done = el('div', {});
  fill(saveBox, el('h3', {}, L('New skill', '新技能')), name, el('div', { class: 'row' }, K.edit ? el('button', { class: 'primary', onclick: () => go(K.edit) }, L('Save the change', '保存修改')) : null, el('button', { class: K.edit ? '' : 'primary', id: 'skSave', onclick: () => go(null) }, K.edit ? L('Save as new', '另存为新技能') : L('Save', '保存')), el('span', { class: 'spacer' }), toggle(!!K.spec?.loop, v => change(() => { K.spec.loop = v; }), L('Loop', '循环'))), done);
}
