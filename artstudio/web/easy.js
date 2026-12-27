// AI easel: ComfyUI and TripoSR for beginners. One button prepares everything; then: what, which look, one sentence, draw.
// No steps, samplers, nodes. The professional names are one click away ("How was this made?") for people who want to learn.
import { S, fill, L, pick, api, post, el, toast, guard, badge, refreshProject, select, pathOf, asset, liveThumb, seg, toggle, pageHead, modal, chooseAsset, readFile, debounce, store, confirmBox, ago } from './core.js';
import { view3d } from './view3d.js';
import { liveCard } from './live.js';

const E = { st: null, pics: [], form: store.get('easy', null) || { kind: 'item', style: 'pixel', quality: 'normal', count: 2, painter: '', model: '', avoid: '' }, text: '', english: '', job: null, upd: 0 };
const keep = () => store.set('easy', E.form);
const picUrl = (p, w) => `/api/projects/${S.project}/easy/${p.id || p}.png${w ? '?w=' + w : ''}`;
const go = (tab, o) => window.studioShowTab(tab, o);
const kind = (id) => E.st.kinds.find(k => k.id === id) || E.st.kinds[0];
const style = (id) => E.st.styles.find(s => s.id === id);
const ICON = { item: 'M10 3h4v4l4 6v6a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2v-6l4-6zM6.500 14h11', character: 'M12 3a3.500 3.500 0 1 1 0 7 3.500 3.500 0 0 1 0-7zM5 21c.5-5 3-8 7-8s6.500 3 7 8', monster: 'M5 21V11a7 7 0 0 1 14 0v10l-2.500-2-2.300 2-2.200-2-2.200 2-2.300-2zM9.500 11v1M14.500 11v1M5 7 3 3M19 7l2-4',
  building: 'M4 21V10l8-6 8 6v11zM10 21v-6h4v6', scene: 'M3 5h18v14H3zM3 16l5-5 4 4 3-3 6 6M16 9h.01', icon: 'M4 4h16v16H4zM13 6l-5 7h4l-1 5 5-7h-4z' };
const icon = (id) => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true'); const p = document.createElementNS(s.namespaceURI, 'path'); p.setAttribute('d', ICON[id]); s.append(p); return s; };

// ------------------------------------------------------------------ page
export async function renderEasy(root, opts = {}) {
  const [st, list] = await Promise.all([api('/api/easy'), api(pathOf('/easy'))]);
  E.st = st; E.pics = list.pictures;
  if (opts?.text) E.text = opts.text;
  const ready = st.painters.filter(p => p.ready), busy = st.setup && ['queued', 'running'].includes(st.setup.status);
  if (!ready.length || opts?.setup || (busy && !ready.length)) { setupPage(root, 'draw', ready.length > 0); return; }
  if (!ready.some(p => p.id === E.form.painter)) E.form.painter = ready[0].id;
  const local = st.painters.find(p => p.id === 'comfyui');
  const out = el('div', { id: 'ezOut' }), gal = el('div', { id: 'ezGal' });
  fill(root, pageHead(L('AI easel', 'AI 画室'), L('Say what you want, get a picture', '用一句话说出你想要的，AI 帮你画')),
    busy ? setupCard(root, 'draw') : null,
    local.is_mock ? el('div', { class: 'notebox' }, L('This is the test server: its pictures are samples, not AI art.', '当前连接的是测试服务：它返回的是样例图，不是 AI 画的。')) : null,
    !local.ready && !busy ? el('div', { class: 'notebox row' }, el('span', { class: 'grow' }, L('Drawing with an online service right now. You can also draw for free on this computer.', '现在用的是在线服务。你也可以在自己电脑上免费画。')), el('button', { class: 'small', onclick: () => go('easy', { setup: true }) }, L('Prepare this computer', '准备本机'))) : null,
    el('div', { class: 'ez' }, el('div', { class: 'card ezform' }, form(root, out)), el('div', { class: 'ezright' }, out, gal)));
  gallery(root, gal);
  const act = (await api('/api/jobs?limit=30&project=' + S.project)).find(j => j.kind === 'easy_draw' && ['queued', 'running', 'held'].includes(j.status) && j.project_id === S.project);
  if (act) follow(root, out, act);
}

function form(root, out) {
  const F = E.form, st = E.st, k = kind(F.kind), P = st.painters.find(p => p.id === F.painter);
  const again = () => { keep(); const old = root.querySelector('.ezform'); old && fill(old, form(root, out)); };
  const ta = el('textarea', { rows: 3, id: 'ezText', placeholder: L('e.g. ', '例如：') + k.ideas[0][L(0, 1)], 'aria-label': L('Description', '描述') });
  ta.value = E.text;
  const hear = el('div', { class: 'small muted ezhear' });
  const needsEn = P.local || P.chinese === false;
  const words = debounce(() => guard(async () => {
    if (!needsEn || !/[\u3400-\u9fff]/.test(E.text)) { fill(hear); return; }
    const r = await api('/api/easy/words?text=' + encodeURIComponent(E.text));
    if (r && E.text === ta.value) fill(hear, L('For the model: ', '翻译给模型：'), el('span', { 'data-no-i18n': '' }, r.text || '—'), ' ', el('button', { class: 'link small', onclick: () => editEnglish(r.text, words) }, L('edit', '修改')),
      r.unknown.length ? el('div', { class: 'warntext' }, L('Words I do not know: ', '这些词没看懂：'), el('b', { 'data-no-i18n': '' }, r.unknown.join('、')), L('. Say it differently, or edit the English.', '。换个说法，或直接改英文。')) : null);
  }), 350);
  ta.oninput = () => { E.text = ta.value; E.english = ''; words(); btn.disabled = !E.text.trim(); };
  if (E.english) fill(hear, L('For the model: ', '翻译给模型：'), el('span', { 'data-no-i18n': '' }, E.english), ' ', el('button', { class: 'link small', onclick: () => editEnglish(E.english, words) }, L('edit', '修改'))); else words();
  const same = E.pics.filter(p => p.seconds && p.provider === F.painter && p.quality === F.quality && (!F.model || p.model === F.model)).slice(0, 4);
  const each = same.length ? Math.round(same.reduce((a, p) => a + p.seconds, 0) / same.length) : 0;
  const btn = el('button', { class: 'primary big', id: 'ezGo', disabled: !E.text.trim(), onclick: () => draw(root, out, {}) }, L('Draw', '开始画'));
  const model = P.models?.length > 1 ? select([['', L('Best for this computer', '自动选择')], ...P.models.map(m => [m.id, m.id.replace(/\.(safetensors|ckpt|sft|gguf)$/i, '')])], F.model || '') : null;
  if (model) model.onchange = () => { F.model = model.value; again(); };
  const who = st.painters.filter(p => p.ready).length > 1 ? select(st.painters.filter(p => p.ready).map(p => [p.id, pick(p, 'name')]), F.painter) : null;
  if (who) who.onchange = () => { F.painter = who.value; F.model = ''; again(); };
  const avoid = el('input', { value: F.avoid || '', placeholder: L('e.g. background, people', '例如：背景、人物') }); avoid.onchange = () => { F.avoid = avoid.value; keep(); };
  return el('div', {},
    el('h3', {}, L('What should it be?', '画什么？')),
    el('div', { class: 'ezkinds', role: 'radiogroup' }, ...st.kinds.map(x => el('button', { class: 'ezk' + (x.id === F.kind ? ' on' : ''), role: 'radio', 'aria-checked': String(x.id === F.kind), title: pick(x, 'hint'), onclick: () => { F.kind = x.id; again(); } }, icon(x.id), el('span', {}, pick(x, 'name'))))),
    el('h3', {}, L('Describe it', '描述一下')), ta, hear,
    el('div', { class: 'chips' }, el('span', { class: 'small muted' }, L('No idea? Try:', '没想法？试试：')), ...k.ideas.map(i => el('button', { class: 'chip', onclick: () => { E.text = i[L(0, 1)]; E.english = ''; again(); } }, i[L(0, 1)]))),
    el('h3', {}, L('Which look?', '什么风格？')),
    el('div', { class: 'ezstyles' }, ...st.styles.map(x => el('button', { class: 'chip big' + (x.id === F.style ? ' on' : ''), 'aria-pressed': String(x.id === F.style), onclick: () => { F.style = x.id; again(); } }, pick(x, 'name')))),
    el('div', { class: 'ezopts' }, el('div', {}, el('label', {}, L('Quality', '精细度')), seg(st.qualities.map(q => [q.id, pick(q, 'name')]), F.quality, v => { F.quality = v; again(); })),
      el('div', {}, el('label', {}, L('Pictures', '画几张')), seg([[1, '1'], [2, '2'], [4, '4']], F.count, v => { F.count = v; again(); }))),
    btn, el('div', { class: 'small muted center' }, each ? L(`about ${dur(each * F.count)}`, `大约需要 ${dur(each * F.count)}`) : st.kit.slow && P.local ? L('No NVIDIA card found: one picture may take several minutes.', '没有检测到 NVIDIA 显卡：一张图可能要几分钟。') : ''),
    el('details', { class: 'ezmore' }, el('summary', {}, L('More', '更多选项')), el('div', { class: 'form' }, el('label', {}, L('Not in the picture', '不要出现')), avoid, ...(who ? [el('label', {}, L('Drawn by', '由谁来画')), who] : []), ...(model ? [el('label', {}, L('Brush (model)', '画笔（模型）')), model] : [])),
      el('div', { class: 'row' }, el('button', { class: 'small', onclick: () => go('live') }, L('Live dashboard', '实时仪表盘')), el('button', { class: 'small', onclick: () => go('envs') }, L('Models and programs', '模型与程序')), P.local && E.st.comfy.state === 'running' && E.st.comfy.local_url ? el('a', { class: 'small', href: E.st.comfy.url, target: '_blank', rel: 'noopener' }, L('Open the professional ComfyUI', '打开专业版 ComfyUI')) : null)));
}
const dur = (s) => (s < 60 ? L(`${Math.max(1, Math.round(s))} s`, `${Math.max(1, Math.round(s))} 秒`) : L(`${Math.round(s / 60)} min`, `${Math.round(s / 60)} 分钟`));

function editEnglish(text, words) {
  modal(L('English for the model', '给模型的英文描述'), close => { const i = el('textarea', { rows: 4, autofocus: true }); i.value = text; return el('div', {}, i, el('div', { class: 'row end' }, el('button', { class: 'primary', onclick: () => close(i.value.trim()) }, L('Use this', '用这个')))); })
    .then(v => { if (v === undefined) return; E.english = v; const h = document.querySelector('.ezhear'); if (v && h) fill(h, L('For the model: ', '翻译给模型：'), el('span', { 'data-no-i18n': '' }, v), ' ', el('button', { class: 'link small', onclick: () => editEnglish(v, words) }, L('edit', '修改'))); else words(); });
}

function draw(root, out, extra) {
  const F = E.form;
  return guard(async () => {
    const job = await post(pathOf('/easy/draw'), { text: E.text, english: E.english, kind: F.kind, style: F.style, quality: F.quality, count: F.count, painter: F.painter, model: F.model, avoid: F.avoid, ...extra });
    follow(root, out, job);
  });
}

function follow(root, out, job) {
  E.job = job.id; E.last = E.last?.id === job.id ? E.last : { id: job.id, job };
  const b = document.getElementById('ezGo'); if (b) { b.disabled = true; b.textContent = L('Drawing…', '正在画…'); }
  setTimeout(() => out.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 50);
  fill(out, liveCard(job.id, async (j) => {
    if (b?.isConnected) { b.disabled = !E.text.trim(); b.textContent = L('Draw', '开始画'); }
    if (!out.isConnected) return;
    E.pics = (await api(pathOf('/easy'))).pictures;
    const g = document.getElementById('ezGal'); if (g) gallery(root, g, j.result?.pictures);
    if (j.status === 'succeeded') fill(out, j.result?.failed ? el('div', { class: 'notebox' }, L('Not all pictures were finished: ', '没有全部画完：'), j.result.failed) : null);
    else if (j.status === 'cancelled') fill(out); else fill(out, await why(root, j, { retry: () => draw(root, out, pickParams(j)), smaller: () => draw(root, out, { ...pickParams(j), small: true, quality: 'quick' }) }));
  }));
}
const pickParams = (j) => { const p = j.params; return { text: p.text, english: p.english, kind: p.kind, style: p.style, quality: p.quality, count: p.count, painter: p.provider_id, model: p.model, avoid: p.avoid, base: p.base, change: p.change }; };

// ------------------------------------------------------------------ errors with buttons
export async function why(root, job, acts = {}) {
  const w = await api('/api/easy/why/' + job.id);
  return whyBox(root, w, acts);
}
export function whyBox(root, w, acts = {}) {
  const run = (label, fn, then) => el('button', { class: 'primary small', onclick: (e) => { e.target.disabled = true; guard(async () => { try { toast(label + '…'); await fn(); then ? await then() : toast(L('Done', '完成')); } finally { e.target.disabled = false; } }); } }, label);
  const fix = (what) => () => post('/api/easy/fix', { what });
  const nav = (label, tab, o) => el('button', { class: 'small', onclick: () => go(tab, o) }, label);
  const B = {
    retry: () => acts.retry && run(L('Try again', '再试一次'), acts.retry, () => {}), smaller: () => acts.smaller && run(L('Draw it smaller', '画小一点'), acts.smaller, () => {}),
    lowvram: () => run(L('Use the memory-saving mode', '开启省显存模式'), fix('lowvram'), acts.retry || (() => toast(L('Memory-saving mode is on', '省显存模式已开启')))),
    start: () => run(L('Start it', '启动画图程序'), fix('start'), acts.retry), mirror: () => run(L('Switch to the mirror hf-mirror.com', '换镜像站 hf-mirror.com 再试'), fix('mirror'), acts.retry),
    setup: () => nav(L('Set it up', '去准备'), 'easy', { setup: true }), get_model: () => nav(L('Get a model', '下载模型'), 'easy', { setup: true }), setup3d: () => nav(L('Install TripoSR', '安装 TripoSR'), 'easy3d', { setup: true }),
    repair: () => nav(L('Repair the installation', '修复安装'), 'envs'), place: () => nav(L('Change the folder', '更换位置'), 'settings'), network: () => nav(L('Network settings', '网络与镜像设置'), 'settings'),
    connect: () => nav(L('Connections', 'API 与接口'), 'connections'), limits: () => nav(L('Open AI flow', '打开 AI 流程'), 'flow'), log: () => nav(L('Read the log', '查看日志'), 'envs'),
  };
  return el('div', { class: 'errbox why' }, el('b', {}, pick(w, 'title')), el('p', {}, pick(w, 'text')), el('div', { class: 'row' }, ...w.fixes.map(f => B[f]?.()).filter(Boolean)),
    w.error ? el('details', {}, el('summary', { class: 'small muted' }, L('Details', '详细信息')), el('pre', { class: 'small', 'data-no-i18n': '' }, w.error)) : null);
}

// ------------------------------------------------------------------ getting ready
function setupPage(root, goal, skip) {
  const st = E.st;
  const others = st.painters.filter(p => p.id !== 'comfyui' && p.id !== 'codex');
  fill(root, pageHead(goal === '3d' ? L('Picture to 3D', '图片变 3D') : L('AI easel', 'AI 画室'), goal === '3d' ? L('Prepare this computer once', '首次使用，先准备一下') : L('Prepare this computer once, then draw for free', '首次使用准备一下，之后就能在本机免费画'), skip ? el('button', { class: 'small', onclick: () => go('easy') }, L('Back', '返回')) : null),
    setupCard(root, goal),
    goal === 'draw' ? el('div', { class: 'card ezalt' }, el('h3', {}, L('No fitting graphics card?', '显卡不够好？')), el('p', { class: 'muted' }, L('Connect an online drawing service (OpenAI, Gemini …) or another computer instead. It needs a key of that service and usually costs a little per picture.', '可以改用在线画图服务（OpenAI、Gemini 等）或局域网里的另一台电脑。需要对方的密钥，通常按张收费。')), el('button', { onclick: () => go('connections') }, L('Connect a service', '接入在线服务')), others.length ? el('p', { class: 'small muted' }, L('Connected, but not available right now: ', '已接入但当前不可用：'), others.map(p => p.name).join(', ')) : null) : null);
}

function setupCard(root, goal) {
  const st = E.st, g = st.gpu, j = st.setup, busy = j && ['queued', 'running'].includes(j.status);
  const box = el('div', { class: 'card ezsetup' });
  if (busy) { progress(root, box, goal); return box; }
  const local = st.painters.find(p => p.id === 'comfyui'), S3 = goal === '3d';
  const also = { on: false };
  let kit = st.kit.pick;
  const total = el('span', { class: 'small muted' }), size = () => { const gb = (S3 ? st.need_gb.triposr : (local.need === 'install' ? st.need_gb.comfyui : 0) + st.kit.options.find(k => k.id === kit).gb + (also.on ? st.need_gb.triposr : 0)); const free = st.disk.free_gb; total.className = 'small ' + (free !== null && free < gb + 5 ? 'errtext' : 'muted'); total.textContent = L(`Downloads about ${Math.round(gb)} GB; ${free ?? '?'} GB are free on this drive.`, `约需下载 ${Math.round(gb)} GB，这个硬盘还剩 ${free ?? '?'} GB。`) + (free !== null && free < gb + 5 ? L(' That is not enough.', ' 空间不够。') : ''); };
  const start = el('button', { class: 'primary big', id: 'ezSetup', onclick: () => guard(async () => { await post('/api/easy/setup', { goals: S3 ? ['3d'] : also.on ? ['draw', '3d'] : ['draw'], kit }); E.st = await api('/api/easy'); progress(root, box, goal); }) }, S3 ? L('Install with one click', '一键安装') : local.need === 'model' ? L('Download the model', '下载画笔（模型）') : L('Prepare everything', '一键准备好'));
  const row = (ok, a, b) => el('li', { class: ok === null ? '' : ok ? 'ok' : 'warn' }, el('b', {}, a), el('span', { class: 'muted' }, b));
  const vram = g.vram_gb;
  fill(box, j?.status === 'failed' && j.why ? whyBox(root, { ...j.why, error: j.error }, { retry: async () => { await post('/api/easy/setup', { goals: j.params.goals, kit: j.params.kit }); E.st = await api('/api/easy'); progress(root, box, goal); } }) : null,
    el('div', { class: 'ezsteps' }, el('div', {}, el('h3', {}, L('Your computer', '你的电脑')), el('ul', { class: 'ezcheck' },
      row(!!g.name, L('Graphics card', '显卡'), g.name ? `${g.name} · ${vram} GB — ${vram >= 7.5 ? L('very good', '很合适') : vram >= 4 ? L('good for the light model', '适合轻快模型') : L('little memory, will be slow', '显存偏小，会比较慢')}` : L('no NVIDIA card found. It works, but a picture can take minutes.', '没有检测到 NVIDIA 显卡。能用，但一张图可能要几分钟。')),
      row(st.disk.free_gb === null ? null : st.disk.free_gb > 25, L('Disk', '硬盘'), L(`${st.disk.free_gb} GB free`, `剩余 ${st.disk.free_gb} GB`)),
      S3 ? row(st.tripo.state === 'ready' ? true : null, L('3D program', '3D 程序'), st.tripo.state === 'ready' ? L('ready', '已就绪') : L('not installed yet', '还没有安装')) : row(local.need === 'install' ? null : true, L('Drawing program', '画图程序'), local.need === 'install' ? L('ComfyUI, will be installed', 'ComfyUI，会自动安装') : L('ComfyUI is here', 'ComfyUI 已安装')))),
      S3 ? null : el('div', {}, el('h3', {}, L('Choose a brush', '选一支“画笔”')), el('div', { class: 'ezkits' }, ...st.kit.options.map(k => { const b = el('button', { class: 'ctype' + (k.id === kit ? ' on' : ''), onclick: () => { kit = k.id; box.querySelectorAll('.ezkits .ctype').forEach(x => x.classList.toggle('on', x === b)); size(); } }, el('b', {}, pick(k, 'name'), ' ', k.id === st.kit.pick ? badge(L('fits your computer', '适合你的电脑'), 'approved') : null), el('span', { class: 'small muted' }, pick(k, 'text'), ` · ${k.gb} GB`)); return b; })),
        st.tripo.state !== 'ready' ? toggle(false, v => { also.on = v; size(); }, L('Also install “picture to 3D” (TripoSR)', '顺便装上“图片变 3D”（TripoSR）')) : null)),
    st.found.length && !S3 ? el('div', { class: 'notebox row' }, el('span', { class: 'grow' }, L('A ComfyUI was found on this computer. You can use it instead of installing a new one.', '在这台电脑上找到了 ComfyUI，可以直接用它，不必重新安装。')), el('button', { class: 'small', onclick: () => go('envs') }, L('Use it', '使用已有的'))) : null,
    el('div', { class: 'row ezgo' }, start, total), el('p', { class: 'small muted' }, L('Everything goes into one folder of its own; nothing else on your computer changes. You can close this page meanwhile, and continue after an interruption.', '所有内容都装在单独的文件夹里，不影响电脑上的其他软件。期间可以离开这个页面，中断后再点一次会接着装。')));
  size();
  return box;
}
const STEP = { comfyui: ['Install the drawing program', '安装画图程序'], start: ['Start it', '启动'], triposr: ['Install picture to 3D', '安装“图片变 3D”'], 'model:sd15': ['Download the brush (SD 1.5)', '下载画笔（SD 1.5）'], 'model:sdxl': ['Download the brush (SDXL)', '下载画笔（SDXL）'], 'model:pixel-xl': ['Download the pixel-art add-on', '下载像素风插件'] };
function progress(root, box, goal) {
  const bar = el('i'), msg = el('div', { class: 'small muted', 'data-no-i18n': '' }), ul = el('ol', { class: 'ezprog' }), pct = el('b', {});
  fill(box, el('div', { class: 'row' }, el('h3', {}, L('Getting ready…', '正在准备…')), el('span', { class: 'spacer' }), pct), el('div', { class: 'bar tall' }, bar), msg, ul, el('div', { class: 'row' }, el('span', { class: 'small muted grow' }, L('You can leave this page; it goes on.', '可以离开这个页面，安装会继续。')), el('button', { class: 'small', onclick: () => guard(async () => { if (await confirmBox(L('Stop?', '停止安装？'), L('What is finished stays; you can continue later.', '已完成的部分会保留，之后可以继续。'), { ok: L('Stop', '停止') })) await post(`/api/jobs/${E.st.setup.id}/cancel`); }) }, L('Stop', '停止'))));
  const tick = async () => {
    if (!box.isConnected && tick.n) return; tick.n = 1;
    let j; try { j = await api('/api/jobs/' + E.st.setup.id); } catch (e) { setTimeout(tick, 2000); return; }
    const p = Math.round((j.progress || 0) * 100); bar.style.width = Math.max(1, p) + '%'; pct.textContent = p + '%'; msg.textContent = j.status === 'queued' ? L('Waiting for another installation', '等待其他安装完成') : j.message;
    const s = j.state || {};
    fill(ul, ...(s.steps || []).map(x => el('li', { class: (s.done || []).includes(x) ? 'done' : s.now === x ? 'now' : '' }, STEP[x] ? L(...STEP[x]) : x)));
    if (['succeeded', 'failed', 'cancelled'].includes(j.status)) { if (box.isConnected) { if (j.status === 'succeeded') toast(L('Ready!', '准备好了！')); go(goal === '3d' ? 'easy3d' : 'easy'); } return; }
    setTimeout(tick, 1000);
  };
  setTimeout(tick, 100);
}

// ------------------------------------------------------------------ pictures
function gallery(root, box, fresh = []) {
  const pics = E.pics.filter(p => p.provider !== 'upload');
  if (!pics.length) {
    fill(box, el('div', { class: 'emptybox ezempty' }, el('b', {}, L('Your pictures appear here', '画好的图会出现在这里')), el('ol', {}, el('li', {}, L('Choose what it should be', '选择画什么')), el('li', {}, L('Describe it in one sentence', '用一句话描述')), el('li', {}, L('Press “Draw”, then use the one you like', '点“开始画”，挑喜欢的用')))));
    return;
  }
  fill(box, ...pics.slice(0, E.more || 24).map(p => card(root, p, fresh.includes(p.id))), pics.length > (E.more || 24) ? el('button', { class: 'morebtn', onclick: () => { E.more = (E.more || 24) + 24; gallery(root, box); } }, L('Show more', '显示更多')) : null);
  box.className = 'ezgal';
}
function card(root, p, fresh) {
  const out = () => document.getElementById('ezOut');
  return el('div', { class: 'ezpic' + (fresh ? ' fresh' : '') }, el('button', { class: 'ezimg', 'aria-label': L('Enlarge', '放大'), onclick: () => detail(root, p) }, el('img', { src: picUrl(p, 512), alt: p.text, loading: 'lazy' })),
    el('div', { class: 'small ezcap', title: p.text, 'data-no-i18n': '' }, p.text), p.is_test_fixture ? badge('TEST FIXTURE', 'fixture') : null,
    el('div', { class: 'ezacts' }, el('button', { class: 'primary small', onclick: () => useIt(root, p) }, p.kept?.length ? L('Use again', '再次使用') : L('Use it', '用这张')), el('button', { class: 'small', onclick: () => { E.text = p.text; E.english = p.english || ''; draw(root, out(), { text: p.text, english: p.english || '', kind: p.kind, style: p.style, quality: p.quality || 'normal', count: 2, base: undefined }); } }, L('More like this', '再来几张')),
      el('button', { class: 'small', onclick: () => changeIt(root, p) }, L('Change it', '改一改')), el('button', { class: 'small', onclick: () => go('easy3d', { pic: p.id }) }, L('To 3D', '变 3D'))));
}
function detail(root, p) {
  const n = p.params || {}, row = (plain, pro, v, tip) => (v === undefined || v === null || v === '' ? [] : [el('tr', {}, el('td', {}, plain), el('td', { class: 'muted', 'data-no-i18n': '' }, pro), el('td', { 'data-no-i18n': '' }, String(v)), el('td', { class: 'small muted' }, tip))]);
  modal(p.text, close => el('div', { class: 'ezdetail' }, el('div', { class: 'checker ezbig' }, el('img', { src: picUrl(p), alt: '' })),
    el('div', { class: 'row' }, el('button', { class: 'primary', onclick: () => { close(); useIt(root, p); } }, L('Use it', '用这张')), el('button', { onclick: () => { close(); changeIt(root, p); } }, L('Change it', '改一改')), el('a', { href: picUrl(p), download: `picture-${p.id}.png` }, L('Download', '下载原图')), el('span', { class: 'spacer' }), el('button', { class: 'danger small', onclick: () => guard(async () => { await post(pathOf('/easy/delete'), { pictures: [p.id] }); close(); renderEasy(root); }) }, L('Delete', '删除'))),
    el('details', {}, el('summary', {}, L('How was this made? (learn the professional words)', '这张图是怎么画出来的？（顺便认识专业词）')), el('table', { class: 'tbl' }, el('thead', {}, el('tr', {}, ...[L('In plain words', '大白话'), L('Professional', '专业叫法'), L('Here', '这张图'), L('What it does', '作用')].map(x => el('th', {}, x)))), el('tbody', {},
      ...row(L('Brush', '画笔'), 'Checkpoint', p.model, L('decides what it can draw and how well', '决定能画什么、画得多好')), ...row(L('Style add-on', '风格插件'), 'LoRA', n.lora, L('small file that adds a look', '小文件，叠加某种风格')), ...row(L('Description', '描述'), 'Prompt', p.prompt, L('what the model reads', '模型实际读到的话')), ...row(L('Not wanted', '不要的东西'), 'Negative prompt', p.negative, L('what it should avoid', '让它避开的内容')),
      ...row(L('Strokes', '画几遍'), 'Steps', n.steps, L('more = finer and slower', '越多越精细，也越慢')), ...row(L('Obedience', '听话程度'), 'CFG', n.cfg, L('high = follows the words strictly, too high looks burnt', '越高越照着描述画，太高会过火')), ...row(L('Change', '改动幅度'), 'Denoise', n.denoise, L('0 = same picture, 1 = a new one', '0 = 不变，1 = 完全重画')), ...row(L('Luck number', '随机号'), 'Seed', p.seed, L('same number + same words = same picture', '号码和描述都相同，画出来就一样')), ...row(L('Way of drawing', '下笔方式'), 'Sampler', n.sampler_name, L('rarely worth changing', '一般不用管'))))),
    p.provider === 'comfyui' ? el('p', { class: 'small muted' }, L('The downloaded picture contains its workflow: drop it into the professional ComfyUI to see the nodes.', '下载的原图里带有工作流：把它拖进专业版 ComfyUI，就能看到背后的节点。')) : null), { wide: true });
}
function changeIt(root, p) {
  modal(L('Change this picture', '改一改这张图'), close => {
    const ta = el('textarea', { rows: 3, autofocus: true, 'aria-label': L('Description', '描述') }); ta.value = p.text; let much = 'medium';
    return el('div', {}, el('div', { class: 'srcrow' }, el('div', { class: 'thumb checker' }, el('img', { src: picUrl(p, 256), alt: '' })), el('p', { class: 'small muted grow' }, L('Describe the whole picture as it should look afterwards, not only the change.', '写出改完之后整张图的样子，不要只写改动的部分。例如把“蓝色药水”改成“红色药水”。'))), ta,
      el('div', { class: 'row' }, el('label', {}, L('How much', '改动幅度')), seg([['little', L('A little', '一点点')], ['medium', L('Medium', '中等')], ['much', L('A lot', '大改')]], much, v => { much = v; })), el('div', { class: 'row end' }, el('button', { class: 'primary', onclick: () => close({ text: ta.value, change: much }) }, L('Draw', '开始画'))));
  }).then(v => { if (v?.text.trim()) draw(root, document.getElementById('ezOut'), { ...v, english: '', kind: p.kind, style: p.style || E.form.style, base: p.id }); });
}
function useIt(root, p) {
  const k = kind(p.kind), o = { cut: k.cut, size: p.style === 'pixel' ? 64 : 0, colors: 32, pixel: p.style === 'pixel' };
  modal(L('Use this picture', '用这张图'), close => {
    const img = el('img', { alt: '' }), info = el('div', { class: 'small muted' }), name = el('input', { value: p.text.slice(0, 60), 'aria-label': L('Name', '名称') });
    const show = debounce(() => guard(async () => { const r = await post(pathOf('/easy/preview'), { picture: p.id, ...o }); img.src = r.image; img.style.width = r.pixel ? Math.min(340, Math.floor(320 / Math.max(...r.size)) * r.size[0] || r.size[0]) + 'px' : ''; img.className = r.pixel ? 'px' : '';
      fill(info, `${r.size.join('×')} px`, r.cut === 'failed' ? el('div', { class: 'warntext' }, L('The background is too busy to remove, so it stays. “More like this” often gives a cleaner one.', '背景太复杂，没能抠掉。试试“再来几张”，往往会有更干净的。')) : r.cut === 'rough' ? el('div', { class: 'warntext' }, L('Look at the edges: the background was not even.', '请留意边缘：原图背景不太均匀。')) : ''); }), 120);
    const sizes = el('div', {}), opts = () => fill(sizes, o.pixel ? [el('label', {}, L('Height', '高度')), seg([32, 48, 64, 96, 128].map(x => [x, String(x)]), o.size, v => { o.size = v; show(); }), el('label', {}, L('Colours', '颜色数')), seg([[8, '8'], [16, '16'], [32, '32'], [64, '64']], o.colors, v => { o.colors = v; show(); })] : [el('label', {}, L('Height', '高度')), seg([[0, L('original', '原图')], [512, '512'], [256, '256'], [128, '128']], o.size, v => { o.size = v; show(); })]);
    opts(); show();
    const save = (then) => () => guard(async () => { const a = await post(pathOf('/easy/keep'), { picture: p.id, name: name.value, ...o }); await refreshProject(); p.kept = [...(p.kept || []), a.asset_id]; close(); toast(L('Saved to the library', '已存入资源库')); then && then(a.asset_id); });
    return el('div', { class: 'ezuse' }, el('div', { class: 'checker ezbig' }, img), el('div', {}, info, el('label', {}, L('Name', '名称')), name, toggle(o.cut, v => { o.cut = v; show(); }, L('Remove the background', '去掉背景')), toggle(o.pixel, v => { o.pixel = v; o.size = v ? 64 : 0; opts(); show(); }, L('Make real pixels', '变成真正的像素图')), sizes,
      el('div', { class: 'ezsave' }, el('button', { class: 'primary', onclick: save() }, L('Save to the library', '存入资源库')), el('button', { onclick: save(id => go('remix', { assets: [id] })) }, L('Save and remix', '存入并去改造')), p.kind === 'character' ? el('button', { onclick: () => guard(async () => { const r = await post(pathOf('/easy/character'), { picture: p.id, name: name.value }); await refreshProject(); close(); go('wizard', { cid: r.character_id, step: 2 }); }) }, L('Let it move (walk, attack …)', '让它动起来（走路、攻击…）')) : null)));
  }, { wide: true });
}

// ------------------------------------------------------------------ picture → 3D
const D = { pic: '', asset: '', detail: 'normal', turn: null };
const DETAIL = { quick: 128, normal: 192, fine: 256 };
export async function renderEasy3d(root, opts = {}) {
  if (opts?.pic) { D.pic = opts.pic; D.asset = ''; } if (opts?.asset) { D.asset = opts.asset; D.pic = ''; } if (opts?.show) D.show = opts.show;
  const [st, list] = await Promise.all([api('/api/easy'), api(pathOf('/easy'))]);
  E.st = st; E.pics = list.pictures;
  const busy = st.setup && ['queued', 'running'].includes(st.setup.status);
  if (st.tripo.state !== 'ready' || opts?.setup) { if (!(st.tripo.state === 'ready')) { setupPage(root, '3d'); return; } }
  if (D.pic && !E.pics.some(p => p.id === D.pic)) D.pic = '';
  const out = el('div', {}), chk = el('div', { class: 'ez3chk' });
  const f = el('input', { type: 'file', accept: 'image/png,image/webp,image/jpeg', hidden: true, id: 'ez3file' });
  const upload = (file) => guard(async () => { const r = await post(pathOf('/easy/upload'), { filename: file.name, data: await readFile(file) }); renderEasy3d(root, { pic: r.picture }); });
  f.onchange = () => f.files[0] && upload(f.files[0]);
  const zone = el('div', { class: 'ezdrop' }, el('b', {}, L('Drop a picture here', '把图片拖到这里')), el('span', { class: 'small muted' }, L('one object, plain background', '一个物体，背景干净')), el('div', { class: 'row center' }, el('button', { onclick: () => f.click() }, L('Choose a file', '选择文件')), el('button', { onclick: () => guard(async () => { const id = await chooseAsset(); if (id) renderEasy3d(root, { asset: id }); }) }, L('From the library', '从资源库选'))), f);
  zone.ondragover = e => { e.preventDefault(); zone.classList.add('over'); }; zone.ondragleave = () => zone.classList.remove('over'); zone.ondrop = e => { e.preventDefault(); e.stopPropagation(); e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]); };
  const btn = el('button', { class: 'primary big', id: 'ez3Go', disabled: true, onclick: () => build() }, L('Turn it into 3D', '变成 3D'));
  const build = () => guard(async () => {
    const job = await post(pathOf('/easy/build3d'), { picture: D.pic || undefined, asset: D.asset || undefined, resolution: DETAIL[D.detail] });
    btn.disabled = true;
    fill(out, liveCard(job.id, async j => { btn.disabled = false; if (!out.isConnected) return; if (j.status === 'succeeded') { await refreshProject(); fill(out); D.show = j.result.asset_id; done(); } else fill(out, j.status === 'cancelled' ? '' : await why(root, j, { retry: build })); }));
  });
  const res = el('div', {}), done = () => fill(res, ...shapes());
  const shapes = () => { const all = S.data.assets.filter(a => a.prop3d).sort((a, b) => b.created_at - a.created_at); if (!all.length) return [el('div', { class: 'emptybox' }, el('b', {}, L('Your 3D model appears here', '3D 模型会出现在这里')), el('p', { class: 'muted' }, L('You can turn it with the mouse, download it for your game engine, or make sprites from every side.', '可以用鼠标转着看，下载到游戏引擎里用，或者生成各个方向的精灵图。')))];
    const a = all.find(x => x.id === D.show) || all[0]; return [shape(root, a, done), all.length > 1 ? el('div', { class: 'card' }, el('h3', {}, L('Earlier models', '之前的模型')), el('div', { class: 'assets' }, ...all.map(x => el('button', { class: 'asset' + (x.id === a.id ? ' sel' : ''), onclick: () => { D.show = x.id; done(); } }, liveThumb(x), el('div', { class: 'name', 'data-no-i18n': '' }, x.name))))) : null]; };
  const recent = E.pics.filter(p => p.kind !== 'scene' && p.kind !== 'icon').slice(0, 8);
  fill(root, pageHead(L('Picture to 3D', '图片变 3D'), L('One picture of a thing → a 3D model you can turn', '一张物体的图 → 可以转着看的 3D 模型')), busy ? setupCard(root, '3d') : null,
    el('div', { class: 'ez' }, el('div', { class: 'card ezform' }, el('h3', {}, L('Which picture?', '用哪张图？')), D.pic || D.asset ? chk : zone, D.pic || D.asset ? el('button', { class: 'small', onclick: () => { D.pic = D.asset = ''; renderEasy3d(root); } }, L('Another picture', '换一张')) : recent.length ? el('div', {}, el('div', { class: 'small muted' }, L('Or one you drew:', '或者选你画过的：')), el('div', { class: 'minis' }, ...recent.map(p => el('button', { class: 'mini big', title: p.text, onclick: () => renderEasy3d(root, { pic: p.id }) }, el('span', { class: 'thumb checker' }, el('img', { src: picUrl(p, 128), alt: p.text })))))) : null,
      el('div', { class: 'ezopts' }, el('div', {}, el('label', {}, L('Detail', '精细度')), seg([['quick', L('Quick', '快速')], ['normal', L('Standard', '标准')], ['fine', L('Fine', '精细')]], D.detail, v => { D.detail = v; }))), btn,
      el('p', { class: 'small muted' }, L('Good: chests, barrels, weapons, statues, food, furniture. Hard: thin blades, hair, glass, whole scenes.', '适合：宝箱、木桶、武器、雕像、食物、家具。困难：细长的剑刃、头发、玻璃、整个场景。'))), el('div', { class: 'ezright' }, out, res)));
  done();
  if (D.pic || D.asset) { fill(chk, el('p', { class: 'muted' }, L('Looking at the picture…', '正在检查图片…'))); const c = await post(pathOf('/easy/check3d'), D.pic ? { picture: D.pic } : { asset: D.asset }); btn.disabled = !c.ok;
    fill(chk, el('div', { class: 'checker ezbig small3' }, el('img', { src: c.image, alt: '' })), el('ul', { class: 'ezcheck' }, ...c.notes.map(n => el('li', { class: n.ok ? 'ok' : 'warn' }, pick(n, 'text'))))); }
  const act = (await api('/api/jobs?limit=30&project=' + S.project)).find(j => j.kind === 'prop3d' && ['queued', 'running'].includes(j.status) && j.project_id === S.project);
  if (act) fill(out, liveCard(act.id, () => renderEasy3d(root)));
}
function shape(root, a, again) {
  const cv = el('canvas', { class: 'v3d', width: 640, height: 480, tabindex: 0, 'aria-label': L('3D model, drag to turn', '3D 模型，拖动旋转') });
  const url = pathOf(`/assets/${a.id}/mesh.glb`), size = { v: 64, n: 8 };
  const box = el('div', { class: 'card' }, el('div', { class: 'row' }, el('h3', { 'data-no-i18n': '' }, a.name), a.provider?.is_test_fixture ? badge('TEST FIXTURE', 'fixture') : null, el('span', { class: 'spacer' }), el('span', { class: 'small muted' }, L('drag to turn, wheel to zoom', '拖动旋转，滚轮缩放'))), cv,
    el('div', { class: 'row' }, el('a', { class: 'btn primary', href: url, download: a.name.replace(/[^\w\u3400-\u9fff-]+/g, '_') + '.glb' }, L('Download the model (.glb)', '下载 3D 模型（.glb）')), el('span', { class: 'small muted' }, L('for Unity*, Unreal, Godot, Cocos, Blender', '可用于 Unity*、Unreal、Godot、Cocos、Blender'))),
    el('details', {}, el('summary', {}, L('Make sprites from every side', '生成各个方向的精灵图')), el('div', { class: 'ezopts' }, el('div', {}, el('label', {}, L('Directions', '方向')), seg([[4, '4'], [8, '8'], [16, '16']], size.n, v => { size.n = v; })), el('div', {}, el('label', {}, L('Size', '大小')), seg([[32, '32'], [64, '64'], [128, '128']], size.v, v => { size.v = v; }))),
      el('button', { onclick: (e) => { e.target.disabled = true; guard(async () => { const j = await post(pathOf('/prop3d'), { mesh_from: a.id, views: size.n, size: size.v }); toast(L('Drawing…', '正在生成…')); const poll = async () => { const x = await api('/api/jobs/' + j.id); if (!['succeeded', 'failed', 'cancelled'].includes(x.status)) return setTimeout(() => guard(poll), 500); await refreshProject(); if (x.status === 'succeeded') { toast(L('Sprites saved to the library', '精灵图已存入资源库')); go('library', { select: x.result.asset_id }); } else toast(x.error, true); }; poll(); }); } }, L('Make sprites', '生成')), el('button', { class: 'link small', onclick: () => go('prop3d', { asset: a.id }) }, L('all options', '全部选项'))),
    el('p', { class: 'small muted' }, L('* Unity needs the free glTFast package for .glb files.', '* Unity 需要先装免费的 glTFast 包才能导入 .glb。')));
  setTimeout(() => guard(async () => { try { await view3d(cv, url); } catch (e) { cv.replaceWith(el('div', { class: 'ezbig checker' }, liveThumb(a))); } }), 30);
  return box;
}
