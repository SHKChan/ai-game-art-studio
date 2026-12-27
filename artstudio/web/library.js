// Asset library: groups + collections on the left, a selectable grid in the middle, details on the right, batch bar below.
// Click selects, double click opens, Ctrl/Shift click selects several. Also: trash and disk use (renderStorage).
import { S, fill, L, api, post, del, el, toast, toastAction, guard, emit, on, badge, fixtureBadge, refreshProject, select, pathOf, asset, liveThumb, ask, confirmBox, modal, jobLine,
  store, debounce, bytes, ago, seg, empty, pageHead, exportUrl } from './core.js';
import { t } from './i18n.js';
import { openInForge } from './forge.js';
import { openSpriteEditor } from './sprite.js';

const ST = { sel: new Set(), anchor: null, lib: { favorites: [], collections: [], searches: [] }, group: 'all', q: '', type: 'all', tags: [], sort: store.get('lib.sort', 'new'),
  size: store.get('lib.size', 140), view: store.get('lib.view', 'grid'), pid: null, limit: 120, root: null, list: [], moreTags: false };
const TYPES = ['animation', 'character_sprite', 'item', 'effect', 'icon', 'tileset', 'environment', 'ui', 'concept', 'other'];
const HIDE_TAGS = ['pack', 'procedural', 'pixel-art'];

const GROUPS = () => [
  ['all', L('All assets', '全部素材'), () => true],
  ['fav', L('Favourites', '收藏'), a => ST.lib.favorites.includes(a.id)],
  ['recent', L('Last 7 days', '最近 7 天'), a => a.updated_at > Date.now() / 1000 - 7 * 86400],
  ['todo', L('Not decided', '待定'), a => ['draft', 'candidate'].includes(a.status) && a.ownership !== 'linked'],
  ['approved', L('Approved', '已通过'), a => a.status === 'approved'],
  ['rejected', L('Rejected', '已否决'), a => a.status === 'rejected'],
  ['derived', L('Remixed', '改造产物'), a => !!a.remix],
  ['linked', L('Linked from packs', '素材包链接'), a => a.ownership === 'linked'],
];

function filtered() {
  const words = ST.q.toLowerCase().split(/\s+/).filter(Boolean);
  const g = GROUPS().find(x => x[0] === ST.group);
  const col = ST.group.startsWith('c:') ? ST.lib.collections.find(c => c.id === ST.group.slice(2)) : null;
  const chr = ST.group.startsWith('ch:') ? ST.group.slice(3) : null;
  const lst = S.data.assets.filter(a => (g ? g[2](a) : col ? col.assets.includes(a.id) : chr ? a.character_id === chr : true) && (ST.type === 'all' || a.type === ST.type)
    && ST.tags.every(x => (a.tags || []).includes(x)) && words.every(w => (a.name + ' ' + a.id + ' ' + (a.tags || []).join(' ')).toLowerCase().includes(w)));
  const by = { new: (a, b) => b.updated_at - a.updated_at, old: (a, b) => a.created_at - b.created_at, name: (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }), type: (a, b) => a.type.localeCompare(b.type) || a.name.localeCompare(b.name) };
  return lst.sort(by[ST.sort] || by.new);
}

export async function renderLibrary(root, opts = {}) {
  ST.root = root;
  if (ST.pid !== S.project) { ST.pid = S.project; ST.sel.clear(); ST.group = 'all'; ST.tags = []; ST.q = ''; }
  if (S.libChar) { ST.group = 'ch:' + S.libChar; S.libChar = ''; ST.tags = []; }
  if (opts?.group) ST.group = opts.group;
  if (opts?.select) { ST.sel = new Set([opts.select]); ST.group = 'all'; }
  ST.lib = await api(pathOf('/library'));
  ST.limit = 120;
  draw();
}
const reload = async () => { await refreshProject(); if (ST.root?.classList.contains('active')) { ST.lib = await api(pathOf('/library')); draw(true); } };

function draw(keepScroll = false) {
  const root = ST.root, ms = document.getElementById('mainScroll'), top = ms.scrollTop;
  for (const id of [...ST.sel]) if (!asset(id)) ST.sel.delete(id);
  const q = el('input', { type: 'search', placeholder: L('Search name or tag…', '搜索名称或标签…'), value: ST.q, 'aria-label': L('Search', '搜索'), class: 'grow', id: 'libSearch' });
  q.oninput = debounce(() => { ST.q = q.value; ST.limit = 120; grid(); }, 150);
  const type = select([['all', L('All types', '全部类型')], ...TYPES.map(x => [x, t(x)])], ST.type, { 'aria-label': L('Type', '类型') });
  type.onchange = () => { ST.type = type.value; grid(); };
  const sort = select([['new', L('Newest first', '最近修改')], ['old', L('Oldest first', '最早创建')], ['name', L('Name', '名称')], ['type', L('Type', '类型')]], ST.sort, { 'aria-label': L('Sort', '排序') });
  sort.onchange = () => { ST.sort = sort.value; store.set('lib.sort', ST.sort); grid(); };
  const size = el('input', { type: 'range', min: 90, max: 260, step: 10, value: ST.size, 'aria-label': L('Thumbnail size', '缩略图大小'), title: L('Thumbnail size', '缩略图大小'), class: 'sizer' });
  size.oninput = () => { ST.size = +size.value; store.set('lib.size', ST.size); root.querySelector('.libgrid')?.style.setProperty('--tile', ST.size + 'px'); };
  fill(root, el('div', { class: 'lib' + (ST.sel.size === 1 ? ' insp' : '') },
    rail(), el('div', { class: 'libmain' },
      el('div', { class: 'toolbar' }, q, type, sort, size, seg([['grid', '▦', L('Grid', '网格')], ['list', '☰', L('List', '列表')]], ST.view, v => { ST.view = v; store.set('lib.view', v); grid(); })),
      el('div', { class: 'libtags' }), el('div', { class: 'libcount small muted' }), el('div', { class: 'libgridbox' })),
    el('aside', { class: 'libside' })), el('div', { class: 'batchbar', hidden: true }));
  grid(); side(); bar();
  if (keepScroll) ms.scrollTop = top;
}

function rail() {
  const item = (id, label, n, extra = {}) => {
    const b = el('button', { class: 'ri' + (ST.group === id ? ' on' : ''), onclick: () => { ST.group = id; ST.limit = 120; draw(); }, ...extra.attrs }, extra.dot ? el('i', { class: 'cdot' }) : null, el('span', { class: 'rl', 'data-no-i18n': '' }, label), el('span', { class: 'n' }, String(n)));
    if (extra.drop) {
      b.ondragover = (e) => { if (e.dataTransfer.types.includes('text/assets')) { e.preventDefault(); b.classList.add('over'); } };
      b.ondragleave = () => b.classList.remove('over');
      b.ondrop = (e) => { e.preventDefault(); b.classList.remove('over'); guard(() => extra.drop(JSON.parse(e.dataTransfer.getData('text/assets')))); };
    }
    return b;
  };
  const all = S.data.assets, ids = new Set(all.map(a => a.id));
  const box = el('nav', { class: 'rail', 'aria-label': L('Asset groups', '素材分组') });
  for (const [id, label, f] of GROUPS()) { const n = all.filter(f).length; if (n || ['all', 'fav'].includes(id)) box.append(item(id, label, n, id === 'fav' ? { drop: (x) => batch('favorite', null, x) } : {})); }
  box.append(el('div', { class: 'rh' }, el('span', {}, L('Collections', '集合')), el('button', { class: 'small ghost', title: L('New collection', '新建集合'), 'aria-label': L('New collection', '新建集合'), onclick: () => guard(() => newCollection([...ST.sel])) }, '+')));
  if (!ST.lib.collections.length) box.append(el('p', { class: 'small muted rp' }, L('Group assets for a level, a boss or a release. Drag assets here to add them.', '按关卡、Boss 或版本归组。把素材拖到集合上即可加入。')));
  for (const c of ST.lib.collections) box.append(item('c:' + c.id, c.name, c.assets.filter(x => ids.has(x)).length, { dot: true, drop: (x) => batch('collect', c.id, x),
    attrs: { oncontextmenu: (e) => { e.preventDefault(); guard(() => collectionMenu(c)); }, title: L('Right-click: rename or delete', '右键：重命名或删除') } }));
  const chars = S.data.characters.filter(c => all.some(a => a.character_id === c.id));
  if (chars.length) { box.append(el('div', { class: 'rh' }, L('Characters', '角色'))); for (const c of chars) box.append(item('ch:' + c.id, c.name, all.filter(a => a.character_id === c.id).length)); }
  if (ST.lib.searches.length) {
    box.append(el('div', { class: 'rh' }, L('Saved searches', '保存的搜索')));
    for (const s of ST.lib.searches) box.append(el('div', { class: 'ri' }, el('button', { class: 'rl link', 'data-no-i18n': '', onclick: () => { Object.assign(ST, { q: '', type: 'all', tags: [], group: 'all' }, s.filters); draw(); } }, '⌕ ' + s.name),
      el('button', { class: 'small ghost', 'aria-label': L('Remove', '移除'), onclick: () => guard(async () => { await post(pathOf('/library/searches'), { name: s.name, filters: null }); ST.lib = await api(pathOf('/library')); draw(true); }) }, '✕')));
  }
  box.append(el('div', { class: 'rh' }, L('More', '更多')),
    el('button', { class: 'ri', onclick: () => guard(findDuplicates) }, el('span', { class: 'rl' }, L('Find duplicates', '查找重复素材'))),
    el('button', { class: 'ri', onclick: () => guard(async () => { const r = await post(pathOf('/knight-sample')); toast(L(`Imported ${r.assets.length} knight animations`, `已导入 ${r.assets.length} 个骑士动画`)); await reload(); }) }, el('span', { class: 'rl' }, L('Import knight sample', '导入骑士示例'))),
    el('button', { class: 'ri', onclick: () => window.studioShowTab('storage') }, el('span', { class: 'rl' }, L('Trash & disk space', '回收站与空间'))));
  return box;
}

async function newCollection(ids = []) {
  const name = await ask(L('New collection', '新建集合'), { label: L('Name', '名称'), placeholder: L('e.g. Boss 1, Ice level', '例如：Boss 1、冰原关卡'), ok: ids.length ? L(`Create with ${ids.length} assets`, `创建并加入 ${ids.length} 个素材`) : L('Create', '创建') });
  if (!name?.trim()) return;
  const c = await post(pathOf('/library/collections'), { name, assets: ids });
  ST.lib = await api(pathOf('/library')); ST.group = 'c:' + c.id; draw();
}
async function collectionMenu(c) {
  const r = await modal(c.name, close => el('div', { class: 'row' }, el('button', { onclick: () => close('rename') }, L('Rename', '重命名')), el('button', { class: 'danger', onclick: () => close('delete') }, L('Delete collection (assets stay)', '删除集合（素材保留）'))));
  if (r === 'rename') { const n = await ask(L('Rename collection', '重命名集合'), { value: c.name }); if (n?.trim()) await post(pathOf('/library/collections'), { id: c.id, name: n }); }
  else if (r === 'delete') { await del(pathOf('/library/collections/' + c.id)); if (ST.group === 'c:' + c.id) ST.group = 'all'; } else return;
  ST.lib = await api(pathOf('/library')); draw(true);
}

function tagRow() {
  const box = ST.root.querySelector('.libtags'), c = {};
  for (const a of ST.list) for (const x of a.tags || []) if (!HIDE_TAGS.includes(x)) c[x] = (c[x] || 0) + 1;
  for (const x of ST.tags) c[x] ||= 0;
  const all = Object.entries(c).sort((a, b) => ST.tags.includes(b[0]) - ST.tags.includes(a[0]) || b[1] - a[1] || a[0].localeCompare(b[0]));
  const shown = ST.moreTags ? all.slice(0, 120) : all.slice(0, 14);
  fill(box, ...shown.map(([x, n]) => el('button', { class: 'chip' + (ST.tags.includes(x) ? ' on' : ''), 'data-no-i18n': '', onclick: () => { ST.tags = ST.tags.includes(x) ? ST.tags.filter(y => y !== x) : [...ST.tags, x]; ST.limit = 120; grid(); } }, x, el('span', { class: 'n' }, String(n)))),
    all.length > 14 ? el('button', { class: 'chip more', onclick: () => { ST.moreTags = !ST.moreTags; tagRow(); } }, ST.moreTags ? L('fewer', '收起') : L(`${all.length - 14} more`, `还有 ${all.length - 14} 个`)) : '',
    ST.tags.length || ST.q || ST.type !== 'all' ? el('button', { class: 'chip more', onclick: () => guard(async () => { const n = await ask(L('Save this search', '保存当前搜索'), { label: L('Name', '名称'), value: [ST.q, ...ST.tags].filter(Boolean).join(' ') });
      if (n?.trim()) { await post(pathOf('/library/searches'), { name: n, filters: { q: ST.q, type: ST.type, tags: ST.tags, group: ST.group } }); ST.lib = await api(pathOf('/library')); draw(true); } }) }, L('☆ save search', '☆ 保存搜索')) : '',
    ST.tags.length || ST.q || ST.type !== 'all' ? el('button', { class: 'chip more', onclick: () => { ST.tags = []; ST.q = ''; ST.type = 'all'; draw(); } }, L('✕ clear', '✕ 清除')) : '');
}

function grid() {
  ST.list = filtered();
  tagRow();
  const box = ST.root.querySelector('.libgridbox'), n = ST.list.length;
  ST.root.querySelector('.libcount').textContent = L(`${n} asset${n === 1 ? '' : 's'}`, `${n} 个素材`) + (ST.sel.size > 1 ? L(` · ${ST.sel.size} selected`, ` · 已选 ${ST.sel.size} 个`) : '');
  if (!S.data.assets.length) {
    fill(box, empty(L('No assets yet', '还没有素材'), L('Draw one in Pixel Forge, import your own files, or animate a character.', '可以在像素工坊里画一个、导入已有文件，或让角色动起来。'),
      el('button', { class: 'primary', onclick: () => window.studioShowTab('forge') }, L('Open Pixel Forge', '打开像素工坊')), el('button', { onclick: () => window.studioShowTab('import') }, L('Import files', '导入文件')))); return;
  }
  if (!n) { fill(box, empty(L('Nothing matches', '没有匹配的素材'), ST.group.startsWith('c:') ? L('This collection is empty. Drag assets onto it, or select some and choose “Add to collection”.', '这个集合还是空的。把素材拖进来，或选中后点「加入集合」。') : L('Try fewer words or tags.', '试试减少关键词或标签。'))); return; }
  const g = el('div', { class: ST.view === 'list' ? 'liblist' : 'libgrid', style: `--tile:${ST.size}px`, role: 'listbox', 'aria-multiselectable': 'true', 'aria-label': L('Assets', '素材') }, ...ST.list.slice(0, ST.limit).map(card));
  fill(box, g);
  if (n > ST.limit) {
    const more = el('button', { class: 'morebtn', onclick: () => { ST.limit += 200; grid(); } }, L(`Show more (${n - ST.limit})`, `显示更多（${n - ST.limit}）`));
    box.append(more);
    new IntersectionObserver((es, ob) => { if (es[0].isIntersecting) { ob.disconnect(); if (more.isConnected) more.click(); } }, { rootMargin: '400px' }).observe(more);
  }
}

function card(a) {
  const n = a.animation?.frames.length || 0, fav = ST.lib.favorites.includes(a.id);
  const c = el('div', { class: 'asset' + (ST.sel.has(a.id) ? ' sel' : ''), 'data-id': a.id, tabindex: '0', role: 'option', 'aria-selected': String(ST.sel.has(a.id)), draggable: 'true', title: (a.tags || []).join(' ') },
    liveThumb(a),
    el('button', { class: 'tick', tabindex: '-1', 'aria-label': L('Select', '选择'), onclick: (e) => { e.stopPropagation(); pickOne(a.id, { ctrlKey: true }); } }, '✓'),
    el('button', { class: 'star' + (fav ? ' on' : ''), tabindex: '-1', 'aria-label': L('Favourite', '收藏'), onclick: (e) => { e.stopPropagation(); guard(() => batch(fav ? 'unfavorite' : 'favorite', null, [a.id], true)); } }, fav ? '★' : '☆'),
    el('div', { class: 'name', 'data-no-i18n': '' }, a.name),
    el('div', { class: 'am' }, el('i', { class: 'sd ' + a.status, title: t(a.status) }), el('span', {}, t(a.type)), n > 1 ? el('span', {}, L(`${n} f`, `${n} 帧`)) : null, a.animation ? el('span', {}, a.animation.canvas.join('×')) : null,
      a.ownership === 'linked' ? el('span', { title: L('Linked from a pack: read-only', '来自素材包的链接：只读') }, '🔗') : null, fixtureBadge(a)));
  c.onclick = (e) => pickOne(a.id, e);
  c.ondblclick = () => emit('open-asset', a.id);
  c.onkeydown = (e) => { if (e.key === ' ') { e.preventDefault(); pickOne(a.id, { ctrlKey: true }); } };
  c.ondragstart = (e) => { const ids = ST.sel.has(a.id) ? [...ST.sel] : [a.id]; e.dataTransfer.setData('text/assets', JSON.stringify(ids)); e.dataTransfer.effectAllowed = 'copy'; };
  return c;
}

function pickOne(id, e) {
  if (e.shiftKey && ST.anchor) {
    const ids = ST.list.map(a => a.id), [i, j] = [ids.indexOf(ST.anchor), ids.indexOf(id)].sort((x, y) => x - y);
    if (i >= 0) for (const x of ids.slice(i, j + 1)) ST.sel.add(x);
  } else if (e.ctrlKey || e.metaKey || (ST.sel.size > 1 && !('clientX' in e))) { ST.sel.has(id) ? ST.sel.delete(id) : ST.sel.add(id); ST.anchor = id; }
  else { ST.sel = new Set(ST.sel.size === 1 && ST.sel.has(id) ? [] : [id]); ST.anchor = id; }
  mark();
}
function mark() {
  ST.root.querySelectorAll('.asset[data-id]').forEach(x => { const on_ = ST.sel.has(x.dataset.id); x.classList.toggle('sel', on_); x.setAttribute('aria-selected', String(on_)); });
  ST.root.querySelector('.lib').classList.toggle('insp', ST.sel.size === 1);
  ST.root.querySelector('.lib').classList.toggle('many', ST.sel.size > 1);
  side(); bar();
}

async function batch(action, value, ids = [...ST.sel], quiet = false) {
  const r = await post(pathOf('/library/batch'), { action, value, assets: ids });
  const bad = Object.values(r.failed);
  if (bad.length) toast(L(`${r.done.length} done, ${bad.length} not: `, `完成 ${r.done.length} 个，失败 ${bad.length} 个：`) + bad[0], true);
  else if (!quiet && action !== 'delete') toast(L('Done', '完成'));
  if (['favorite', 'unfavorite', 'collect', 'uncollect'].includes(action)) { ST.lib = await api(pathOf('/library')); draw(true); } else await reload();
  return r;
}
async function remove(ids = [...ST.sel]) {
  if (ids.length > 20 && !await confirmBox(L(`Move ${ids.length} assets to the trash?`, `把 ${ids.length} 个素材移到回收站？`), L('They can be put back from Trash & disk space.', '之后可以在「回收站与空间」里恢复。'), { ok: L('Move to trash', '移到回收站') })) return;
  const r = await batch('delete', null, ids);
  if (r.done.length) toastAction(L(`${r.done.length} moved to the trash.`, `已移到回收站：${r.done.length} 个。`), L('Undo', '撤销'), async () => {
    const tr = await api('/api/trash?project=' + S.project);
    await post('/api/trash/restore', { keys: tr.items.filter(x => r.done.includes(x.asset_id)).map(x => x.key) }); await reload();
  });
}
async function askTags(ids) {
  const v = await ask(L('Add tags', '添加标签'), { label: L('English words, separated by commas', '英文单词，用逗号分隔'), placeholder: 'boss, ice, level-2' });
  if (v?.trim()) await batch('tag_add', v.split(/[,，]/).map(x => x.trim()).filter(Boolean), ids);
}
async function quickExport(ids) {
  const list = ids.filter(i => asset(i)?.animation);
  await modal(L(`Export ${list.length} asset(s)`, `导出 ${list.length} 个素材`), close => {
    const name = el('input', { value: list.length === 1 ? asset(list[0]).name.replace(/[^A-Za-z0-9_-]+/g, '_').toLowerCase().replace(/^_+|_+$/g, '') || 'asset' : 'game_assets', 'aria-label': L('Name', '名称') });
    const tg = { cocos: ['atlas', 'cocos', 'gif', 'json', 'zip'], godot: ['frames', 'sheet', 'godot', 'json', 'zip'], phaser: ['atlas', 'phaser', 'json', 'zip'], png: ['frames', 'sheet', 'gif', 'zip'], all: ['frames', 'sheet', 'atlas', 'gif', 'apng', 'json', 'cocos', 'phaser', 'godot', 'zip'] };
    const s = select([['cocos', 'Cocos Creator'], ['godot', 'Godot'], ['phaser', 'Phaser / PixiJS'], ['png', L('PNG frames + sheets + GIF', 'PNG 帧 + 图表 + GIF')], ['all', L('Everything', '全部格式')]], store.get('export.target', 'cocos'));
    const out = el('div', {});
    const go = el('button', { class: 'primary', onclick: () => guard(async () => { go.disabled = true; store.set('export.target', s.value);
      const job = await post(pathOf('/export'), { asset_ids: list, name: name.value || 'game_assets', formats: tg[s.value] });
      fill(out, jobLine(job, async j => { go.disabled = false; if (j.status !== 'succeeded') return; const x = (await api(pathOf('/exports'))).find(e => e.export_id === j.result.export_id);
        if (x?.zip) fill(out, el('a', { class: 'btn primary', href: exportUrl(S.project, x.export_id, x.zip) }, L('⬇ Download ZIP', '⬇ 下载 ZIP'))); })); }) }, L('Export', '导出'));
    return el('div', {}, el('div', { class: 'form' }, el('label', {}, L('Name', '名称')), name, el('label', {}, L('For', '用于')), s), el('div', { class: 'row end' }, go), out);
  });
}
async function toProject() {
  const ps = (await api('/api/projects')).filter(p => p.id !== S.project);
  if (!ps.length) throw new Error(L('There is no other project yet', '还没有其他项目'));
  const r = await modal(L('Copy or move to another project', '复制或移动到其他项目'), close => { const s = select(ps.map(p => [p.id, p.name]), ps[0].id); return el('div', {}, s, el('div', { class: 'row end' }, el('button', { onclick: () => close(['move_to', s.value]) }, L('Move', '移动')), el('button', { class: 'primary', onclick: () => close(['copy_to', s.value]) }, L('Copy', '复制')))); });
  if (r) await batch(r[0], r[1]);
}

function bar() {
  const b = ST.root.querySelector('.batchbar'), n = ST.sel.size, ids = [...ST.sel];
  b.hidden = n < 2;
  if (n < 2) return;
  const B = (label, fn, cls = '') => el('button', { class: cls, onclick: () => guard(fn) }, label);
  const col = select([['', L('Add to collection…', '加入集合…')], ...ST.lib.collections.map(c => [c.id, c.name]), ['+', L('+ New collection', '+ 新建集合')]], '', { 'aria-label': L('Add to collection', '加入集合') });
  col.onchange = () => guard(async () => { if (col.value === '+') await newCollection(ids); else if (col.value) await batch('collect', col.value); });
  const ch = select([['', L('Character…', '归属角色…')], ['-', L('No character', '不属于角色')], ...S.data.characters.map(c => [c.id, c.name])], '', { 'aria-label': L('Character', '角色') });
  ch.onchange = () => guard(() => batch('character', ch.value === '-' ? null : ch.value));
  fill(b, el('b', {}, L(`${n} selected`, `已选 ${n} 个`)), B(L('✦ Remix', '✦ 批量改造'), () => window.studioShowTab('remix', { assets: ids }), 'primary'), B(L('Export', '导出'), () => quickExport(ids)), B(L('✓ Approve', '✓ 通过'), () => batch('decision', 'approved')),
    B(L('+ Tags', '+ 标签'), () => askTags(ids)), col, ch, B(L('Rename…', '重命名…'), async () => { const v = await ask(L('Rename selected assets', '批量重命名'), { label: L('New name', '新名称'), value: '{name}', hint: L('{name} = old name, {n} / {nn} = running number', '{name} = 原名，{n} / {nn} = 序号') }); if (v?.trim()) await batch('rename', v); }),
    B(L('To project…', '到其他项目…'), toProject), B(L('Delete', '删除'), () => remove(ids), 'danger'), el('span', { class: 'spacer' }),
    B(L('Select all', '全选'), () => { ST.sel = new Set(ST.list.map(a => a.id)); mark(); }), B('✕', () => { ST.sel.clear(); mark(); }));
}

function side() {
  const box = ST.root.querySelector('.libside');
  if (ST.sel.size !== 1) { fill(box, ); return; }
  const a = asset([...ST.sel][0]); if (!a) return;
  const linked = a.ownership === 'linked', A = a.animation, fav = ST.lib.favorites.includes(a.id);
  const B = (label, fn, attrs = {}) => el('button', { onclick: () => guard(fn), ...attrs }, label);
  const name = el('input', { value: a.name, 'aria-label': L('Name', '名称'), 'data-no-i18n': '', class: 'iname' });
  name.onchange = () => guard(() => batch('rename', name.value, [a.id], true));
  const big = liveThumb(a, { class: 'thumb checker big' }); setTimeout(() => big.onmouseenter?.(), 50); big.onmouseleave = null;
  const tags = el('div', { class: 'chips' }, ...(a.tags || []).map(x => el('span', { class: 'chip', 'data-no-i18n': '' }, x, el('button', { class: 'x', 'aria-label': L('Remove tag', '移除标签') + ' ' + x, onclick: () => guard(() => batch('tag_remove', [x], [a.id], true)) }, '✕'))), el('button', { class: 'chip more', onclick: () => guard(() => askTags([a.id])) }, '+'));
  const kids = S.data.assets.filter(x => x.derived_from?.asset_id === a.id || (x.derived_from?.others || []).includes(a.id));
  const from = [a.derived_from?.asset_id, ...(a.derived_from?.others || [])].filter(Boolean);
  const link = (id) => { const x = asset(id); return x ? el('button', { class: 'mini', title: x.name, onclick: () => { ST.sel = new Set([id]); draw(true); } }, liveThumb(x)) : null; };
  const cols = ST.lib.collections.filter(c => c.assets.includes(a.id));
  fill(box, el('div', { class: 'card' }, big, name,
    el('div', { class: 'row small' }, badge(a.status), badge(a.type, ''), linked ? badge(L('linked', '链接'), '') : null, fixtureBadge(a), el('span', { class: 'spacer' }), el('button', { class: 'star' + (fav ? ' on' : ''), 'aria-label': L('Favourite', '收藏'), onclick: () => guard(() => batch(fav ? 'unfavorite' : 'favorite', null, [a.id], true)) }, fav ? '★' : '☆')),
    el('div', { class: 'iacts' }, B(L('✦ Remix', '✦ 改造'), () => window.studioShowTab('remix', { assets: [a.id] }), { class: 'primary', disabled: !A }), B(L('Open editor', '打开编辑器'), () => emit('open-asset', a.id), { disabled: !A }),
      linked ? B(L('Make editable copy', '创建可编辑副本'), async () => { const r = await post('/api/ops/asset_fork', { project: S.project, asset: a.id }); ST.sel = new Set([r.id || a.id]); await reload(); }) : B(L('✎ Pixels', '✎ 改像素'), () => openSpriteEditor(a.id, { onClose: () => guard(reload) }), { disabled: !A }),
      a.skill && !linked ? B(L('⚡ Change the skill', '⚡ 修改技能'), () => window.studioShowTab('skills', { edit: a.id })) : null, a.prop3d ? B(L('View in 3D', '3D 查看'), () => window.studioShowTab('easy3d', { show: a.id })) : null,
      a.procedural?.builder && !linked ? B(L('↻ Pixel Forge', '↻ 像素工坊重做'), () => openInForge(a)) : null, B(L('Export', '导出'), () => quickExport([a.id]), { disabled: !A }), B(L('Duplicate', '复制一份'), () => batch('duplicate', null, [a.id])),
      A && !linked ? B(L('3D turnaround', '3D 转面'), () => window.studioShowTab('prop3d', { asset: a.id })) : null, B(L('Delete', '删除'), () => remove([a.id]), { class: 'danger' })),
    linked ? null : el('div', { class: 'row' }, B(L('✓ Approve', '✓ 通过'), () => batch('decision', 'approved', [a.id]), { class: 'small', disabled: a.status === 'approved' }), B(L('✗ Reject', '✗ 否决'), () => batch('decision', 'rejected', [a.id]), { class: 'small', disabled: a.status === 'rejected' })),
    el('h4', {}, L('Tags', '标签')), tags,
    el('h4', {}, L('Details', '信息')), el('div', { class: 'kv' }, ...[[L('Size', '尺寸'), A ? A.canvas.join(' × ') + ' px' : '—'], [L('Frames', '帧数'), A ? `${A.frames.length} · ${A.frames.reduce((s, f) => s + f.duration_ms, 0)} ms${A.loop.enabled ? L(' · loop', ' · 循环') : ''}` : '—'],
      [L('Made by', '来源'), a.skill ? L('Skill composer', '技能合成') : a.easy ? L('AI easel', 'AI 画室') : a.remix ? L('Remix', '改造台') : t(a.procedural ? 'Pixel Forge' : a.provider?.id || '')], [L('Check', '检查'), t(a.qa?.deterministic?.status || 'not_run')], [L('Changed', '修改'), ago(a.updated_at)], [L('Versions', '版本数'), String(a.versions?.length || 0)], ['ID', a.id]].flatMap(([k, v]) => [el('span', {}, k), el('span', { 'data-no-i18n': '' }, v)])),
    cols.length ? [el('h4', {}, L('Collections', '所在集合')), el('div', { class: 'chips' }, ...cols.map(c => el('span', { class: 'chip', 'data-no-i18n': '' }, c.name, el('button', { class: 'x', 'aria-label': L('Take out', '移出'), onclick: () => guard(() => batch('uncollect', c.id, [a.id], true)) }, '✕'))))] : null,
    from.length && from.some(asset) ? [el('h4', {}, L('Made from', '源素材')), el('div', { class: 'minis' }, ...from.map(link))] : null,
    kids.length ? [el('h4', {}, L(`Used for (${kids.length})`, `衍生出（${kids.length}）`)), el('div', { class: 'minis' }, ...kids.slice(0, 12).map(x => link(x.id)))] : null));
}

document.addEventListener('keydown', (e) => {
  if (!ST.root?.classList.contains('active') || e.target.closest('input,textarea,select,dialog,.sed') || document.querySelector('dialog[open], .sed')) return;
  const one = ST.sel.size === 1 ? [...ST.sel][0] : null, k = e.key;
  if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === 'a') { e.preventDefault(); ST.sel = new Set(ST.list.map(a => a.id)); mark(); }
  else if (e.ctrlKey || e.metaKey || e.altKey) return;
  else if (k === 'Escape' && ST.sel.size) { ST.sel.clear(); mark(); }
  else if (k === 'Delete' && ST.sel.size) guard(() => remove());
  else if (k === 'Enter' && one && !e.target.closest('button')) emit('open-asset', one);
  else if (k === 'f' && ST.sel.size) guard(() => batch([...ST.sel].every(x => ST.lib.favorites.includes(x)) ? 'unfavorite' : 'favorite', null, [...ST.sel], true));
  else if (k === 'r' && ST.sel.size) window.studioShowTab('remix', { assets: [...ST.sel] });
  else if (k === '/') { e.preventDefault(); document.getElementById('libSearch')?.focus(); }
  else if (['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp'].includes(k) && ST.list.length) {
    e.preventDefault();
    const g = ST.root.querySelector('.libgrid, .liblist'), cols = ST.view === 'list' ? 1 : getComputedStyle(g).gridTemplateColumns.split(' ').length;
    let i = one ? ST.list.findIndex(a => a.id === one) : -1;
    i = Math.max(0, Math.min(ST.list.length - 1, i + ({ ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols })[k]));
    ST.sel = new Set([ST.list[i].id]); ST.anchor = ST.list[i].id; mark();
    ST.root.querySelector(`.asset[data-id="${CSS.escape(ST.list[i].id)}"]`)?.scrollIntoView({ block: 'nearest' });
  }
});
on('project', () => { if (ST.root?.classList.contains('active') && ST.pid === S.project && !document.querySelector('dialog[open]') && !ST.root.contains(document.activeElement?.closest?.('input'))) draw(true); });

async function findDuplicates() {
  toast(L('Comparing pictures…', '正在比较图片…'));
  const { groups } = await api(pathOf('/library/duplicates'));
  if (!groups.length) { toast(L('No duplicates found', '没有发现重复素材')); return; }
  await modal(L(`${groups.length} group(s) of identical assets`, `发现 ${groups.length} 组完全相同的素材`), close => {
    const sel = new Set(groups.flatMap(g => g.slice(1).filter(x => !x.linked).map(x => x.id)));
    const rows = groups.map(g => el('div', { class: 'dup' }, ...g.map((x, i) => { const c = el('input', { type: 'checkbox', checked: sel.has(x.id) }); c.onchange = () => c.checked ? sel.add(x.id) : sel.delete(x.id);
      return el('label', { class: 'dupi' }, liveThumb(asset(x.id)), el('span', { class: 'small', 'data-no-i18n': '' }, x.name), el('span', { class: 'small muted' }, i ? '' : L('oldest', '最早')), c); })));
    return el('div', {}, el('p', { class: 'muted small' }, L('Ticked ones go to the trash; the oldest of each group stays.', '勾选的会移到回收站；每组默认保留最早的一个。')), ...rows, el('div', { class: 'row end' }, el('button', { class: 'danger', onclick: () => { close(); guard(() => remove([...sel])); } }, L('Move ticked to the trash', '把勾选的移到回收站'))));
  }, { wide: true });
}

// ------------------------------------------------------------------ trash + storage
export async function renderStorage(root) {
  fill(root, pageHead(L('Trash & disk space', '回收站与空间')), el('p', { class: 'muted' }, L('Loading…', '读取中…')));
  const tr = await api('/api/trash');
  const sel = new Set();
  const names = Object.fromEntries([...document.querySelectorAll('#projectSelect option')].map(o => [o.value, o.textContent.replace(/ \(\d+\)$/, '')]));
  const again = () => guard(async () => { await refreshProject(); await renderStorage(root); });
  const act = el('div', { class: 'row' });
  const upd = () => fill(act, el('button', { disabled: !sel.size, class: 'primary', onclick: () => guard(async () => { const r = await post('/api/trash/restore', { keys: [...sel] }); const b = Object.values(r.failed); toast(b.length ? b[0] : L(`${r.restored.length} put back`, `已恢复 ${r.restored.length} 个`), !!b.length); again(); }) }, L(`Put back (${sel.size})`, `恢复（${sel.size}）`)),
    el('button', { disabled: !sel.size, class: 'danger', onclick: () => guard(() => purge([...sel])) }, L('Delete for good', '彻底删除')),
    el('span', { class: 'spacer' }), tr.items.length ? el('button', { onclick: () => { const all = sel.size === tr.items.length; tr.items.forEach(x => all ? sel.delete(x.key) : sel.add(x.key)); root.querySelectorAll('.titem').forEach(x => x.classList.toggle('sel', !all)); upd(); } }, L('Select all', '全选')) : null,
    tr.items.length ? el('button', { class: 'danger', onclick: () => guard(() => purge(null)) }, L('Empty the trash', '清空回收站')) : null);
  const purge = async (keys) => {
    const n = keys ? keys.length : tr.items.length;
    if (!await confirmBox(L(`Delete ${n} asset(s) for good?`, `彻底删除 ${n} 个素材？`), L('This cannot be undone.', '此操作无法撤销。'), { ok: L('Delete for good', '彻底删除'), danger: true })) return;
    const r = await post('/api/trash/purge', { keys, all: !keys, confirm: true }); toast(L(`Deleted, ${bytes(r.freed)} freed`, `已删除，释放 ${bytes(r.freed)}`)); again();
  };
  upd();
  const space = el('div', { class: 'card' }, el('h3', {}, L('Disk space', '磁盘空间')), el('p', { class: 'muted small' }, L('Measuring…', '统计中…')));
  fill(root, pageHead(L('Trash & disk space', '回收站与空间')), el('div', { class: 'grid stor' },
    el('div', { class: 'card' }, el('h3', {}, L(`Trash (${tr.items.length})`, `回收站（${tr.items.length}）`)), act,
      tr.items.length ? el('div', { class: 'assets' }, ...tr.items.slice(0, 300).map(x => { const c = el('button', { class: 'asset titem', onclick: () => { sel.has(x.key) ? sel.delete(x.key) : sel.add(x.key); c.classList.toggle('sel', sel.has(x.key)); upd(); } },
        el('div', { class: 'thumb checker' }, x.thumb ? el('img', { src: '/api/trash/thumb?key=' + encodeURIComponent(x.key), alt: '', loading: 'lazy' }) : (x.linked ? '🔗' : '—')), el('div', { class: 'name', 'data-no-i18n': '' }, x.name), el('div', { class: 'small muted', 'data-no-i18n': '' }, `${names[x.project_id] || x.project_id} · ${ago(x.deleted_at)}`)); return c; }))
        : empty(L('The trash is empty', '回收站是空的'), L('Deleted assets wait here until you empty it.', '删除的素材会先放在这里，直到你清空。'))), space));
  const s = await api('/api/storage');
  const NAMES = { projects: [L('Assets and characters', '素材与角色')], versions: [L('Older versions of assets', '素材的历史版本')], exports: [L('Exports', '导出文件')], cache: [L('Preview cache', '预览缓存'), 'cache', L('Rebuilt when needed', '需要时会自动重建')],
    trash: [L('Trash', '回收站')], project_trash: [L('Deleted projects', '已删除的项目')], temp: [L('Temporary files', '临时文件'), 'temp', L('Left over from finished jobs', '已结束任务的残留')], jobs: [L('Job history and prompts', '任务记录与提示词'), 'jobs', L('Records older than 14 days', '清理 14 天前的记录')] };
  const max = Math.max(1, ...Object.values(s.parts));
  fill(space, el('h3', {}, L('Disk space', '磁盘空间')), el('p', { class: 'small muted' }, L(`${bytes(s.total)} used by the workspace · ${bytes(s.disk_free)} free on this drive`, `工作区占用 ${bytes(s.total)} · 磁盘剩余 ${bytes(s.disk_free)}`)),
    ...Object.entries(s.parts).filter(([k, v]) => v || k !== 'project_trash').map(([k, v]) => el('div', { class: 'sprow' }, el('div', { class: 'row' }, el('span', {}, NAMES[k][0]), el('span', { class: 'spacer' }), el('span', { class: 'mono small' }, bytes(v)),
      NAMES[k][1] ? el('button', { class: 'small', title: NAMES[k][2], disabled: !v, onclick: () => guard(async () => { const r = await post('/api/storage/cleanup', { what: [NAMES[k][1]] }); toast(L(`${bytes(r.freed)} freed`, `已释放 ${bytes(r.freed)}`)); again(); }) }, L('Clean up', '清理')) : null), el('div', { class: 'bar' }, el('i', { style: `width:${v / max * 100}%` })))),
    el('p', { class: 'small muted mono', 'data-no-i18n': '' }, s.root));
}
