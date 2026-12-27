// Live view of local generation: picture while it is being drawn, step, speed, time left, graphics card, queue.
import { S, fill, L, pick, api, post, el, toast, guard, emit, on, badge, pageHead, tError, ago, confirmBox } from './core.js';
import { t } from './i18n.js';

export const secs = (s) => (s === null || s === undefined ? '—' : s < 60 ? L(`${Math.round(s)} s`, `${Math.round(s)} 秒`) : L(`${Math.floor(s / 60)} min ${Math.round(s % 60)} s`, `${Math.floor(s / 60)} 分 ${Math.round(s % 60)} 秒`));
const AI = ['easy_draw', 'prop3d', 'remix_ai', 'batch_actions', 'generate', 'batch_generate', 'regenerate_frame', 'reference_candidates'];
export const isSetup = (j) => j.kind.startsWith('env_');
const END = ['succeeded', 'failed', 'cancelled'];

// one place asks the server, every card and the dashboard listen
const subs = new Set(); let timer = null, latest = null;
async function pull() {
  try { const was = latest?.comfy.running; latest = await api('/api/monitor'); if (was !== latest.comfy.running) emit('health'); subs.forEach(f => f(latest)); } catch (e) { /* server busy or restarting */ }
  timer = subs.size ? setTimeout(pull, document.hidden ? 4000 : 1000) : null;
}
function listen(node, fn) {
  const f = (m) => { if (!node.isConnected) { if (f.n) { subs.delete(f); return; } return; } f.n = 1; fn(m); };
  subs.add(f); if (latest && Date.now() / 1000 - latest.at < 1.5) setTimeout(() => f(latest), 0); if (!timer) timer = setTimeout(pull, 50);
}

function phase(j) {
  if (j.status === 'held') return L('Waiting for your go', '等你放行');
  if (j.status === 'queued') return L('In the queue', '排队中');
  const p = j.phase ? pick(j, 'phase') : /^(\d+\/\d+ · )?(queued|uploading|running|waiting)/.test(j.message || '') ? L('Getting ready', '正在准备') : t((j.message || '').slice(0, 90));
  return (j.pictures > 1 ? L(`Picture ${j.picture} of ${j.pictures} · `, `第 ${j.picture} / ${j.pictures} 张 · `) : '') + p;
}

export function liveView(big = false) {
  const im = el('img', { alt: L('Live preview', '实时预览') }), blank = el('div', { class: 'lvblank' }, el('i', {}), el('i', {}), el('i', {}));
  const pic = el('div', { class: 'lvpic' }, blank), title = el('b', { 'data-no-i18n': '' }), ph = el('div', { class: 'lvph', 'data-no-i18n': '' }), bar = el('i'), pct = el('span', { class: 'lvpct' }), facts = el('div', { class: 'lvfacts small', 'data-no-i18n': '' });
  const stop = el('button', { class: 'small' }, L('Stop', '停止'));
  let shown = '', id = '';
  const box = el('div', { class: 'lv' + (big ? ' big' : '') }, pic, el('div', { class: 'lvinfo' }, el('div', { class: 'row' }, title, el('span', { class: 'spacer' }), stop), ph, el('div', { class: 'row lvbar' }, el('div', { class: 'bar tall grow' }, bar), pct), facts));
  stop.onclick = () => guard(async () => { stop.disabled = true; await post(`/api/jobs/${id}/cancel`); });
  box.update = (j) => {
    if (id !== j.id) { id = j.id; shown = ''; stop.disabled = false; }
    title.textContent = j.label; ph.textContent = phase(j);
    const p = Math.round((j.progress || 0) * 100); bar.style.width = Math.max(2, p) + '%'; pct.textContent = p + '%';
    const f = [];
    if (j.steps) f.push([L('Stroke', '第几遍'), `${j.step} / ${j.steps}`]);
    if (j.per_step) f.push([L('Speed', '速度'), j.per_step >= 1 ? L(`${j.per_step} s each`, `每遍 ${j.per_step} 秒`) : L(`${(1 / j.per_step).toFixed(1)} per second`, `每秒 ${(1 / j.per_step).toFixed(1)} 遍`)]);
    if (j.left !== undefined) f.push([L('Left', '还需'), secs(j.left)]);
    f.push([L('Running for', '已用'), secs(j.seconds)]);
    if (j.model && big) f.push([L('Brush', '画笔'), j.model]);
    fill(facts, ...f.map(([a, b]) => el('span', {}, el('span', { class: 'muted' }, a + ' '), b)));
    if (j.preview && shown !== j.preview) { shown = j.preview; const n = new Image(); n.onload = () => { im.src = n.src; if (!im.isConnected) fill(pic, im); }; n.src = `/api/monitor/preview/${j.id}?n=${j.preview}`; }
    if (!j.preview && im.isConnected) fill(pic, blank);
  };
  return box;
}

/** Card that follows one job to its end. */
export function liveCard(jobId, onDone) {
  const v = liveView(), box = el('div', { class: 'card livecard' }, v); let over = false;
  const finish = async () => { over = true; const j = await api('/api/jobs/' + jobId); if (!END.includes(j.status)) { over = false; return; }   // the snapshot was older than the job
    emit('jobs'); onDone && onDone(j); };
  listen(box, (m) => { if (over) return; const j = m.running.find(x => x.id === jobId) || m.waiting.find(x => x.id === jobId); if (j) { box.seen = 1; v.update(j); fill(note, j.status === 'held' ? el('button', { class: 'small', onclick: () => window.studioShowTab('queue') }, L('Go to the queue', '去队列放行')) : null); } else guard(finish); });
  const note = el('div', {}); box.append(note);
  return box;
}

// ------------------------------------------------------------------ dashboard
const pct = (a, b) => (b ? Math.round(a / b * 100) : 0);
function gauge(label, value, max, text, tone) {
  return el('div', { class: 'gauge' }, el('div', { class: 'row' }, el('span', { class: 'muted' }, label), el('span', { class: 'spacer' }), el('b', { 'data-no-i18n': '' }, text)), el('div', { class: 'bar tall' }, el('i', { class: tone || '', style: `width:${Math.min(100, pct(value, max))}%` })));
}
function chart(hist, total) {
  const W = 600, H = 90, n = 150, NS = 'http://www.w3.org/2000/svg', s = document.createElementNS(NS, 'svg');
  s.setAttribute('viewBox', `0 0 ${W} ${H}`); s.setAttribute('preserveAspectRatio', 'none'); s.setAttribute('class', 'lvchart'); s.setAttribute('role', 'img'); s.setAttribute('aria-label', L('Load of the last minutes', '最近几分钟的负载'));
  const line = (vals, cls) => { const p = document.createElementNS(NS, 'polyline'); p.setAttribute('class', cls); p.setAttribute('points', vals.map((v, i) => `${(i + n - vals.length) / (n - 1) * W},${(H - 2 - v / 100 * (H - 4)).toFixed(1)}`).join(' ')); s.append(p); };
  for (const y of [25, 50, 75]) { const g = document.createElementNS(NS, 'line'); g.setAttribute('class', 'grid'); g.setAttribute('x1', 0); g.setAttribute('x2', W); g.setAttribute('y1', H * y / 100); g.setAttribute('y2', H * y / 100); s.append(g); }
  line(hist.map(x => x[1] || 0), 'load'); if (total) line(hist.map(x => (x[2] || 0) / total * 100), 'mem');
  return s;
}
export async function renderLive(root) {
  const main = el('div', { class: 'lvmain' }), gpu = el('div', { class: 'card' }), prog = el('div', { class: 'card' }), wait = el('div', { class: 'card' }), done = el('div', { class: 'card' });
  fill(root, pageHead(L('Live dashboard', '实时仪表盘'), L('What the local models are doing right now', '本地模型此刻在做什么')), el('div', { class: 'livegrid' }, el('div', {}, main, done), el('div', {}, gpu, prog, wait)));
  const views = new Map(); let sig = '';
  const log = el('pre', { class: 'logbox', 'data-no-i18n': '' }), logs = el('details', {}, el('summary', { class: 'small' }, L('Log of the drawing program', '画图程序的日志')), log);
  logs.ontoggle = () => { if (logs.open) { const f = async () => { if (!logs.open || !logs.isConnected) return; try { log.textContent = (await api('/api/envs/log/comfyui?lines=60')).lines.join('\n'); log.scrollTop = log.scrollHeight; } catch (e) { /* no log yet */ } setTimeout(f, 2000); }; f(); } };
  let progSig = null, waitSig = null, doneSig = null;
  listen(main, (m) => {
    // running jobs keep their node, so pictures and bars move instead of flickering
    const ids = m.running.map(j => j.id).join();
    if (ids !== sig || !main.firstChild) {
      sig = ids; for (const k of [...views.keys()]) if (!m.running.some(j => j.id === k)) views.delete(k);
      for (const j of m.running) if (!views.has(j.id)) views.set(j.id, liveView(true));
      fill(main, ...(m.running.length ? m.running.map(j => el('div', { class: 'card' }, views.get(j.id))) : [el('div', { class: 'card emptybox' }, el('b', {}, m.paused ? L('The queue is paused', '队列已暂停') : L('Nothing is running', '现在没有任务在运行')), el('p', { class: 'muted' }, m.paused ? L('Waiting jobs start when you resume it.', '点“继续”后，等待中的任务会开始。') : L('Start a drawing and watch it appear here, stroke by stroke.', '开始画一张图，就能在这里看着它一点点画出来。')), el('div', { class: 'row center' }, m.paused ? el('button', { class: 'primary', onclick: () => guard(() => post('/api/queue/resume')) }, L('Resume', '继续')) : el('button', { class: 'primary', onclick: () => window.studioShowTab('easy') }, L('Draw something', '去画一张'))))]));
    }
    m.running.forEach(j => views.get(j.id)?.update(j));
    const g = m.gpu, v = g.live, mem = m.comfy.memory;
    fill(gpu, el('h3', {}, L('Graphics card', '显卡')), el('p', { class: 'small muted', 'data-no-i18n': '' }, g.name || L('no NVIDIA card found', '没有检测到 NVIDIA 显卡')),
      v ? [gauge(L('Working', '忙碌程度'), v.load, 100, v.load + '%'), gauge(L('Memory', '显存'), v.used, v.total, `${v.used} / ${v.total} GB`, v.used / v.total > .93 ? 'warn' : ''), el('div', { class: 'row small' }, el('span', {}, L('Temperature ', '温度 '), el('b', { class: v.temp >= 85 ? 'warntext' : '' }, v.temp + ' °C')), v.power ? el('span', {}, L('Power ', '功耗 '), el('b', {}, Math.round(v.power) + ' W')) : null), m.history.length > 2 ? [chart(m.history, v.total), el('div', { class: 'small muted row' }, el('span', { class: 'kload' }, L('working', '忙碌')), el('span', { class: 'kmem' }, L('memory', '显存')))] : null].flat()
        : mem ? gauge(mem.type === 'cpu' ? L('Main memory', '内存') : L('Memory', '显存'), mem.total - mem.free, mem.total, `${(mem.total - mem.free).toFixed(1)} / ${mem.total} GB`) : el('p', { class: 'small muted' }, L('No live values.', '没有实时数据。')),
      v && v.used / v.total > .93 ? el('div', { class: 'notebox' }, L('Memory is almost full. Close games and browsers, or draw smaller.', '显存快满了：关掉游戏和浏览器，或把图画小一点。')) : null);
    const c = m.comfy, ps = JSON.stringify([c, m.tripo]);
    if (ps !== progSig) { progSig = ps; const act = (label, what, cls = '') => el('button', { class: 'small ' + cls, onclick: (e) => { e.target.disabled = true; guard(async () => { try { await post('/api/envs/' + what, { wait: 60 }); } finally { e.target.disabled = false; } }); } }, label);
      const row = (name, ok, text, btn) => el('div', { class: 'row lvprog' }, el('i', { class: 'fd ' + (ok ? 'ok' : '') }), el('div', { class: 'grow' }, el('b', {}, name), el('div', { class: 'small muted' }, text)), btn);
      fill(prog, el('h3', {}, L('Programs', '程序')), row('ComfyUI', c.running, c.running ? (c.is_mock ? L('test server', '测试服务') : L('running', '运行中') + (c.version ? ' · ' + c.version : '')) + (c.queue && c.queue.waiting ? L(` · ${c.queue.waiting} waiting`, ` · ${c.queue.waiting} 个等待`) : '') : c.installed ? L('not running', '未运行') : L('not installed', '未安装'), c.running ? (c.managed ? act(L('Stop', '停止'), 'stop') : null) : c.installed ? act(L('Start', '启动'), 'start', 'primary') : el('button', { class: 'small', onclick: () => window.studioShowTab('easy', { setup: true }) }, L('Set up', '去准备'))),
        row('TripoSR', m.tripo === 'ready', m.tripo === 'ready' ? L('ready, starts when needed', '已就绪，用到时自动启动') : L('not installed', '未安装'), m.tripo === 'ready' ? null : el('button', { class: 'small', onclick: () => window.studioShowTab('easy3d', { setup: true }) }, L('Set up', '去准备'))), c.installed ? logs : null); }
    const ws = JSON.stringify(m.waiting.map(j => [j.id, j.status]));
    if (ws !== waitSig) { waitSig = ws; fill(wait, el('div', { class: 'row' }, el('h3', {}, L('Next', '接下来')), el('span', { class: 'spacer' }), el('button', { class: 'link small', onclick: () => window.studioShowTab('queue') }, L('Queue', '队列'))), m.waiting.length ? el('div', {}, ...m.waiting.slice(0, 6).map(j => el('div', { class: 'row small lvw' }, el('span', { class: 'grow', 'data-no-i18n': '' }, j.label), j.status === 'held' ? el('button', { class: 'small primary', onclick: () => guard(() => post(`/api/jobs/${j.id}/release`)) }, L('Go', '放行')) : badge(L('waiting', '等待'), 'queued'), el('button', { class: 'x', 'aria-label': L('Cancel', '取消'), onclick: () => guard(() => post(`/api/jobs/${j.id}/cancel`)) }, '✕')))) : el('p', { class: 'small muted' }, L('Nothing is waiting.', '没有等待的任务。'))); }
    const ds = m.done.map(j => j.id + j.status).join();
    if (ds !== doneSig) { doneSig = ds; fill(done, el('h3', {}, L('Just finished', '刚完成')), ...m.done.map(j => el('div', { class: 'row small lvw' }, badge(t(j.status), j.status), el('span', { class: 'grow', 'data-no-i18n': '' }, j.label), j.error ? el('span', { class: 'errtext grow', title: j.error }, tError(j.error_code, j.error).slice(0, 80)) : null, el('span', { class: 'muted' }, `${secs(j.seconds)} · ${ago(j.finished_at)}`))), m.done.length ? null : el('p', { class: 'small muted' }, L('Nothing yet.', '还没有。'))); }
  });
}

/** Small progress pill in the top bar, on every page. */
export function initPill() {
  const pill = el('button', { class: 'pill', id: 'livePill', hidden: true, onclick: () => window.studioShowTab('live'), title: L('Open the live dashboard', '打开实时仪表盘') }), bar = el('i'), txt = el('span', { 'data-no-i18n': '' });
  pill.append(bar, txt); document.getElementById('health').before(pill);
  on('jobs-list', (jobs) => {
    const run = jobs.filter(j => j.status === 'running' && (AI.includes(j.kind) || isSetup(j))), j = run[0];
    pill.hidden = !j; if (!j) return;
    const p = Math.round((j.progress || 0) * 100); bar.style.width = p + '%';
    txt.textContent = (isSetup(j) ? L('Installing', '安装中') : L('Working', '生成中')) + ` ${p}%` + (run.length > 1 ? ` +${run.length - 1}` : '');
  });
}
