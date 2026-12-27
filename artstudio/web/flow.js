// AI flow: the whole generation pipeline on one page (who does each stage, checks, limits), the queue with everything
// that was really sent, and saved profiles + prompt rules.
import { S, fill, L, pick, api, post, del, el, toast, guard, emit, on, badge, select, seg, toggle, ask, confirmBox, modal, empty, pageHead, generatorSelect, generators, loadProfiles, refreshProject, asset, liveThumb, tError, ago, store } from './core.js';
import { t } from './i18n.js';

const save = async (patch, msg = true) => { S.flow = await post('/api/flow', patch); S.profiles = S.flow.profiles; if (msg) toast(L('Saved', '已保存')); return S.flow; };

// ------------------------------------------------------------------ overview
export async function renderFlow(root) {
  S.flow = await api('/api/flow'); S.profiles = S.flow.profiles;
  const F = S.flow, D = F.defaults;
  const route = (stage) => { const s = generatorSelect(F.routes[stage] || '', { auto: false, mock: true }); s.prepend(el('option', { value: '' }, L('Not set (ask each time)', '未指定（每次选择）'))); s.value = F.routes[stage] || ''; s.id = 'route-' + stage; s.onchange = () => guard(() => save({ routes: { [stage]: s.value } }).then(() => renderFlow(root))); return s; };
  const ok = (target) => { if (!target) return null; const id = target.startsWith('profile:') ? F.profiles.find(p => 'profile:' + p.id === target)?.provider_id : target; const p = S.providers.find(x => x.id === id); return p ? p.status.available : false; };
  const dot = (target) => { const v = ok(target); return el('i', { class: 'fd ' + (v === null ? '' : v ? 'ok' : 'bad'), title: v === false ? L('Not available right now', '当前不可用') : '' }); };
  const w = select([['', L('Built-in template', '内置模板')], ...F.writers.filter(x => x.id !== 'template').map(x => [x.id, pick(x, 'name') + (x.available ? '' : L(' — unavailable', '（不可用）'))])], F.routes.prompts === 'template' ? '' : F.routes.prompts, { id: 'route-prompts' });
  w.onchange = () => guard(() => save({ routes: { prompts: w.value } }).then(() => renderFlow(root)));
  const num = (k, lo, hi) => { const i = el('input', { type: 'number', min: lo, max: hi, value: D[k], 'aria-label': k }); i.onchange = () => guard(() => save({ defaults: { [k]: +i.value } })); return i; };
  const node = (n, title, text, control, cls = '') => el('li', { class: 'fnode ' + cls }, el('div', { class: 'fn' }, String(n)), el('h3', {}, title), el('p', { class: 'small muted' }, text), control || null);
  const steps = el('ol', { class: 'fmap' },
    node(1, L('Reference picture', '参考图'), L('Upload one, or have candidates drawn from a description.', '上传一张，或按描述生成候选。'), el('div', { class: 'fsel' }, dot(F.routes.reference), route('reference')), 'ai'),
    node(2, L('Prompts', '提示词'), L('Poses and wording for every action. You can edit them before drawing.', '每个动作的分解姿势与文字，出图前可修改。'), el('div', { class: 'fsel' }, F.routes.prompts && F.routes.prompts !== 'template' ? el('i', { class: 'fd ' + (F.writers.find(x => x.id === F.routes.prompts)?.available ? 'ok' : 'bad') }) : el('i', { class: 'fd ok' }), w), 'ai'),
    node(3, L('Drawing', '生成动作'), L('One sheet per action.', '每个动作一张图。'), el('div', { class: 'fsel' }, dot(F.routes.actions), route('actions')), 'ai'),
    node(4, L('Cutting & checks', '切图与质检'), L('Runs on this computer. Bad sheets are drawn again.', '在本机完成，不合格会自动重画。'), el('div', { class: 'fparams' }, el('label', {}, L('Height px', '角色高度'), num('target_height', 16, 512)), el('label', {}, L('Colours', '颜色数'), num('palette_size', 4, 256)), el('label', {}, L('Redraws', '重画次数'), num('max_retries', 0, 5)))),
    node(5, L('Your review', '人工审查'), L('Nothing is accepted without you.', '没有你的确认不会定稿。'), el('button', { class: 'small', onclick: () => window.studioShowTab('inbox') }, L('Open review', '打开审查'))),
    node(6, L('Fixes', '修正'), L('Redraw a single frame, or change a finished asset.', '重画单帧，或改动已有素材。'), el('div', { class: 'fstack' }, el('label', {}, L('Single frame', '单帧'), el('div', { class: 'fsel' }, dot(F.routes.frames), route('frames'))), el('label', {}, L('AI redraw', 'AI 改图'), el('div', { class: 'fsel' }, dot(F.routes.remix), route('remix')))), 'ai'));
  // gate + limits
  const lim = el('input', { type: 'number', min: 0, value: F.daily_limit || '', placeholder: L('no limit', '不限'), id: 'dailyLimit', 'aria-label': L('Per day, all generators', '每天合计') });
  lim.onchange = () => guard(() => save({ daily_limit: +lim.value || 0 }));
  const each = generators(false).map(p => { const i = el('input', { type: 'number', min: 0, value: F.provider_limits[p.id] || '', placeholder: L('no limit', '不限'), 'aria-label': p.name }); i.onchange = () => { const v = { ...F.provider_limits, [p.id]: +i.value || 0 }; guard(() => save({ provider_limits: v })); };
    return el('div', { class: 'row' }, el('span', { class: 'grow', 'data-no-i18n': '' }, p.name), el('span', { class: 'small muted' }, L(`${F.usage.today[p.id] || 0} today`, `今天 ${F.usage.today[p.id] || 0}`)), i); });
  const holdText = { off: L('Jobs start at once.', '任务提交后立即开始。'), agent: L('What an agent submits waits in the queue until you let it go. Your own jobs start at once.', 'Agent 提交的生成任务会停在队列里等你放行；你自己提交的立即开始。'), all: L('Every generation waits until you have looked at the prompt and let it go.', '每次生成都先停下，等你看过提示词和参数再放行。') };
  fill(root, pageHead(L('AI flow', 'AI 流程'), L('Who does each step, and how much it may do', '每一步由谁完成、能做多少'), el('button', { onclick: () => window.studioShowTab('connections') }, L('+ Connect an API or local server', '+ 接入 API 或本地接口'))), steps,
    el('div', { class: 'grid flow3' },
      el('div', { class: 'card' }, el('h3', {}, L('Wait for my go', '生成前先等我放行')), seg([['off', L('Off', '关闭')], ['agent', L('Agent jobs', 'Agent 的任务')], ['all', L('All jobs', '全部任务')]], F.hold, v => guard(() => save({ hold: v }).then(() => renderFlow(root))), { id: 'holdSeg' }), el('p', { class: 'small muted' }, holdText[F.hold]),
        F.queue.held ? el('button', { class: 'primary', onclick: () => window.studioShowTab('queue', { filter: 'held' }) }, L(`${F.queue.held} waiting for you`, `${F.queue.held} 个等你放行`)) : null),
      el('div', { class: 'card' }, el('h3', {}, L('Daily limits (calls)', '每日上限（调用次数）')), el('div', { class: 'row' }, el('b', { class: 'grow' }, L('All together', '合计')), el('span', { class: 'small muted' }, L(`${Object.values(F.usage.today).reduce((a, b) => a + b, 0)} today`, `今天 ${Object.values(F.usage.today).reduce((a, b) => a + b, 0)}`)), lim), ...each),
      usageCard(F.usage)));
}
function usageCard(u) {
  const ids = [...new Set(u.days.flatMap(d => Object.keys(d.calls)))], tot = u.days.map(d => Object.values(d.calls).reduce((a, b) => a + b, 0)), max = Math.max(4, ...tot);
  const name = (id) => S.providers.find(p => p.id === id)?.name || id;
  return el('div', { class: 'card' }, el('h3', {}, L('Calls in the last 14 days', '近 14 天调用')), u.ok + u.failed ? el('div', {}, el('div', { class: 'ubars', role: 'img', 'aria-label': L(`${u.ok + u.failed} calls`, `${u.ok + u.failed} 次调用`) }, ...u.days.map((d, i) => el('div', { class: 'ubar', title: `${d.day}: ${tot[i]}` }, ...ids.map((id, k) => d.calls[id] ? el('i', { class: 'u' + (k % 5), style: `height:${d.calls[id] / max * 100}%` }) : null)))),
    el('div', { class: 'row small' }, ...ids.map((id, k) => el('span', { class: 'ukey', 'data-no-i18n': '' }, el('i', { class: 'u' + (k % 5) }), name(id))), el('span', { class: 'spacer' }), el('span', { class: 'muted' }, L(`${u.ok} worked · ${u.failed} failed`, `成功 ${u.ok} · 失败 ${u.failed}`)))) : el('p', { class: 'muted small' }, L('No AI calls yet. Drawing in Pixel Forge and remixing are free and never counted.', '还没有 AI 调用。像素工坊绘制和改造台的普通步骤不消耗调用，也不计数。')));
}

// ------------------------------------------------------------------ queue
const Qs = { filter: 'all', open: null, jobs: [], root: null, timer: null, sig: '' };
const FILTERS = () => [['all', L('All', '全部'), () => true], ['held', L('Waiting for you', '等你放行'), j => j.status === 'held'], ['live', L('Running / queued', '进行中'), j => ['running', 'queued'].includes(j.status)], ['failed', L('Failed', '失败'), j => j.status === 'failed'], ['ai', L('AI calls', 'AI 生成'), j => j.calls || AI.includes(j.kind)], ['done', L('Done', '已完成'), j => j.status === 'succeeded']];
const AI = ['generate', 'regenerate_frame', 'batch_generate', 'batch_actions', 'reference_candidates', 'remix_ai', 'action_prompts'];
const WHO = { agent: ['Agent', 'Agent'], studio: ['Studio', '工作室'], human: ['You', '你'] };
const STATUS = () => ({ held: L('waiting for you', '等你放行') });

export async function renderQueue(root, opts = {}) {
  Qs.root = root; Qs.sig = ''; if (opts?.filter) Qs.filter = opts.filter; if (opts?.job) { Qs.open = opts.job; Qs.filter = 'all'; }
  await loadProfiles();
  fill(root, el('div', { id: 'qHead' }), el('div', { class: 'qlistbox', id: 'qList' }));
  await pullQueue();
}
async function pullQueue() {
  clearTimeout(Qs.timer);
  if (!Qs.root?.classList.contains('active')) return;
  try {
    const [jobs, q] = await Promise.all([api('/api/jobs?limit=150'), api('/api/flow').then(f => { S.flow = f; return f.queue; })]);
    if (Qs.open) { const i = jobs.findIndex(j => j.id === Qs.open); if (i >= 0) jobs[i] = await api('/api/jobs/' + Qs.open); }
    Qs.jobs = jobs; const sig = JSON.stringify([jobs.map(j => [j.id, j.status, j.updated_at]), q, Qs.filter, Qs.open]);
    const typing = document.getElementById('qList')?.contains(document.activeElement) && document.activeElement.matches('input,textarea,select');
    if (sig !== Qs.sig && !typing) { Qs.sig = sig; drawQueue(q); }
  } catch (e) { console.warn(e); }
  Qs.timer = setTimeout(pullQueue, Qs.jobs.some(j => ['running', 'queued'].includes(j.status)) ? 1200 : 4000);
}
const repull = () => { Qs.sig = ''; return pullQueue(); };
on('jobs', () => { if (Qs.root?.classList.contains('active')) repull(); });

function drawQueue(q) {
  const fs = FILTERS();
  fill(document.getElementById('qHead'), pageHead(L('Queue & runs', '队列与运行'), L('Everything that runs, with the exact prompt and parameters sent', '所有任务，以及实际发送的提示词和参数'),
    q.held > 1 ? el('button', { class: 'primary', onclick: () => guard(async () => { for (const j of Qs.jobs.filter(j => j.status === 'held')) await post(`/api/jobs/${j.id}/release`); repull(); }) }, L(`Let all ${q.held} go`, `全部放行（${q.held}）`)) : null,
    el('button', { class: q.paused ? 'primary' : '', id: 'qPause', onclick: () => guard(async () => { await post('/api/queue/' + (q.paused ? 'resume' : 'pause')); repull(); }) }, q.paused ? L('▶ Resume queue', '▶ 继续队列') : L('❚❚ Pause queue', '❚❚ 暂停队列')),
    el('button', { onclick: () => guard(async () => { if (!await confirmBox(L('Clear finished jobs?', '清空已结束的任务记录？'), L('Only the records and stored prompts go; assets stay.', '只删除记录和留存的提示词，素材不受影响。'), { ok: L('Clear', '清空') })) return; const r = await post('/api/queue/clear', {}); toast(L(`${r.deleted} removed`, `已清除 ${r.deleted} 条`)); repull(); }) }, L('Clear finished', '清空已结束'))),
    q.paused ? el('div', { class: 'notebox' }, L('The queue is paused: running jobs finish, no new ones start (installs and downloads go on).', '队列已暂停：正在运行的会跑完，新任务不会开始（安装和下载不受影响）。')) : '',
    el('div', { class: 'row' }, ...fs.map(([k, l, f]) => el('button', { 'aria-pressed': String(Qs.filter === k), 'data-f': k, onclick: () => { Qs.filter = k; repull(); } }, l, el('span', { class: 'n' }, ' ' + Qs.jobs.filter(f).length)))));
  const lst = Qs.jobs.filter(fs.find(f => f[0] === Qs.filter)[2]);
  fill(document.getElementById('qList'), ...(lst.length ? lst.map(jobRow) : [empty(L('Nothing here', '这里没有任务'), Qs.filter === 'held' ? L('Generation jobs wait here when “Wait for my go” is on.', '开启「生成前先等我放行」后，任务会停在这里。') : '')]));
}

function jobRow(j) {
  const live = ['running', 'queued', 'held'].includes(j.status), open = Qs.open === j.id, A = (label, fn, cls = '') => el('button', { class: 'small ' + cls, onclick: (e) => { e.stopPropagation(); guard(async () => { await fn(); await repull(); }); } }, label);
  const proj = [...document.querySelectorAll('#projectSelect option')].find(o => o.value === j.project_id)?.textContent.replace(/ \(\d+\)$/, '');
  return el('div', { class: 'jobc ' + j.status + (open ? ' open' : ''), 'data-job': j.id },
    el('div', { class: 'jobh', onclick: () => { Qs.open = open ? null : j.id; repull(); } }, el('i', { class: 'caret' }, open ? '▾' : '▸'), badge(STATUS()[j.status] || t(j.status), j.status === 'held' ? 'acc' : j.status), el('b', { 'data-no-i18n': '' }, j.label), el('span', { class: 'small muted', 'data-no-i18n': '' }, [L(...(WHO[j.by] || WHO.human)), proj, ago(j.created_at), j.budget != null ? L(`${j.budget_used}/${j.budget} calls`, `调用 ${j.budget_used}/${j.budget}`) : ''].filter(Boolean).join(' · ')), el('span', { class: 'spacer' }),
      j.status === 'held' ? A(L('✓ Let it go', '✓ 放行'), () => post(`/api/jobs/${j.id}/release`), 'primary') : null, j.status === 'queued' ? A(L('↑ Next', '↑ 优先'), () => post(`/api/jobs/${j.id}/first`)) : null, live ? A(L('Cancel', '取消'), () => post(`/api/jobs/${j.id}/cancel`)) : null,
      ['failed', 'cancelled'].includes(j.status) ? A(L('Retry', '重试'), () => post(`/api/jobs/${j.id}/retry`)) : null, j.result?.asset_id && j.project_id === S.project ? el('button', { class: 'small', onclick: (e) => { e.stopPropagation(); window.studioShowTab('library', { select: j.result.asset_id }); } }, L('Show', '查看')) : null),
    j.status === 'running' ? el('div', { class: 'bar' }, el('i', { style: `width:${Math.max(2, Math.round((j.progress || 0) * 100))}%` })) : null,
    j.error ? el('div', { class: 'small errtext' }, tError(j.error_code, j.error)) : live ? el('div', { class: 'small muted', 'data-no-i18n': '' }, j.message) : null,
    open ? jobDetail(j) : null);
}
const ADVICE = { missing_models: ['The chosen model file is not on the ComfyUI server. Pick one that is installed, or download it under Environments.', '所选模型文件不在 ComfyUI 上。请选择已安装的模型，或到「环境部署」下载。'], missing_nodes: ['The workflow needs custom nodes this ComfyUI does not have.', '工作流需要的自定义节点未安装。'], unreachable: ['The server does not answer. Is it running, and is the address right?', '服务没有响应，请检查是否已启动、地址是否正确。'],
  provider_unavailable: ['This generator cannot be used right now. Choose another one below and run it again.', '该生成服务当前不可用，可在下方换一个再运行。'], timeout: ['It took longer than allowed. Raise the timeout in the settings, or make the job smaller.', '超过了时限。可在设置里调大超时，或减小任务规模。'], auth_failed: ['The API key was refused. Check it under Connections.', 'API 密钥被拒绝，请到「API 与接口」检查。'],
  rate_limited: ['The service asks for a pause. Try again in a minute.', '服务限流，请稍后再试。'], daily_limit: ['Your own daily limit is reached. Raise it in the AI flow overview.', '已到你设置的每日上限，可在流程总览里调整。'], sheet_rejected: ['The pictures did not pass the checks. Look at them below; often fewer frames or a clearer prompt helps.', '出图没有通过质检。可在下方查看原图；减少帧数或把提示词写清楚通常有效。'], budget_exceeded: ['The job used all its allowed calls.', '任务已用完允许的调用次数。'], no_reference_support: ['This generator cannot take a reference picture. Use another one for this stage.', '该服务不支持参考图，请为这一步换一个。'] };
function jobDetail(j) {
  const editable = ['held', 'queued'].includes(j.status), P = j.params || {}, ai = AI.includes(j.kind) && j.kind !== 'action_prompts', box = el('div', { class: 'jobd' });
  if (ADVICE[j.error_code]) box.append(el('div', { class: 'notebox' }, L(...ADVICE[j.error_code])));
  if (ai && !P.items) {
    const g = generatorSelect(P.provider_id || 'auto'), pr = el('textarea', { class: 'mono', rows: 4, 'aria-label': L('Parameters (JSON)', '参数（JSON）') }), note = el('input', { value: P.note || '', placeholder: L('extra wish for this run', '本次附加要求') }), b = el('input', { type: 'number', min: 1, value: j.budget ?? '' });
    pr.value = JSON.stringify(P.params || {}, null, 1);
    const body = () => { let params; try { params = JSON.parse(pr.value || '{}'); } catch (e) { throw new Error(L('The parameters are not valid JSON', '参数不是有效的 JSON')); } return { patch: { provider_id: g.value, params, ...('note' in P || note.value ? { note: note.value } : {}), ...(g.value !== P.provider_id && !g.value.startsWith('profile:') ? { workflow_id: null } : {}) }, budget: b.value || null }; };
    const hasNote = ['generate', 'regenerate_frame', 'reference_candidates'].includes(j.kind);
    box.append(el('div', { class: 'form jform' }, el('label', {}, L('Generator', '生成服务')), g, el('label', {}, L('Parameters', '参数')), pr, ...(hasNote ? [el('label', {}, L('Wish', '附加要求')), note] : []), el('label', {}, L('Max calls', '最多调用')), b),
      el('div', { class: 'row' }, editable ? el('button', { onclick: () => guard(async () => { await post(`/api/jobs/${j.id}/edit`, body()); toast(L('Changed', '已修改')); repull(); }) }, L('Save changes', '保存修改')) : null, j.status === 'held' ? el('button', { class: 'primary', onclick: () => guard(async () => { await post(`/api/jobs/${j.id}/edit`, body()); await post(`/api/jobs/${j.id}/release`); repull(); }) }, L('Save and let it go', '保存并放行')) : null,
        !editable && j.status !== 'running' ? el('button', { class: 'primary', onclick: () => guard(async () => { const n = await post(`/api/jobs/${j.id}/rerun`, body()); Qs.open = n.id; toast(L('Started again with these settings', '已按新设置重新运行')); repull(); }) }, L('Run again with these settings', '按此设置再跑一次')) : null, P.action_ids ? el('span', { class: 'small muted' }, L('Prompts of the actions are edited in Motion Studio → Prompts.', '动作提示词在「动作工作室 → 提示词」里修改。')) : null, P.prompt ? el('span', { class: 'small muted', 'data-no-i18n': '' }, P.prompt) : null));
  }
  const tr = j.trace || [];
  if (tr.length) box.append(el('h4', {}, L(`Calls (${tr.length})`, `调用记录（${tr.length}）`)), ...tr.slice().reverse().map((c, i) => el('div', { class: 'tcall' }, c.image ? el('a', { href: `/api/jobs/${j.id}/trace/${c.image}`, target: '_blank', class: 'timg checker' }, el('img', { src: `/api/jobs/${j.id}/trace/${c.image}`, alt: '', loading: 'lazy' })) : el('div', { class: 'timg' }, c.ok ? '' : '✕'),
    el('div', {}, el('div', { class: 'row small' }, badge(c.ok ? L('worked', '成功') : c.error ? L('failed', '失败') : L('running', '进行中'), c.ok ? 'ok' : c.error ? 'err' : 'run'), el('b', { 'data-no-i18n': '' }, S.providers.find(p => p.id === c.provider)?.name || c.provider), el('span', { class: 'muted', 'data-no-i18n': '' }, [c.used_model, c.workflow, c.seconds != null ? c.seconds + ' s' : '', L(`${c.references} reference(s)`, `参考图 ${c.references}`)].filter(Boolean).join(' · ')), el('span', { class: 'spacer' }), el('button', { class: 'small', onclick: () => navigator.clipboard?.writeText(c.prompt).then(() => toast(L('Prompt copied', '提示词已复制'))) }, L('Copy prompt', '复制提示词'))),
      c.error ? el('div', { class: 'small errtext', 'data-no-i18n': '' }, c.error) : null, el('details', {}, el('summary', { class: 'small', 'data-no-i18n': '' }, c.prompt.slice(0, 140) + (c.prompt.length > 140 ? '…' : '')), el('pre', { class: 'small' }, c.prompt), c.negative ? el('pre', { class: 'small muted' }, '− ' + c.negative) : null, el('pre', { class: 'small muted' }, JSON.stringify(c.used_params || c.params, null, 1)))))));
  const res = (j.result?.asset_ids || [j.result?.asset_id]).filter(x => x && asset(x));
  if (res.length) box.append(el('h4', {}, L('Results', '结果')), el('div', { class: 'minis' }, ...res.slice(0, 24).map(id => el('button', { class: 'mini big', title: asset(id).name, onclick: () => window.studioShowTab('library', { select: id }) }, liveThumb(asset(id))))));
  if (j.result?.failed && Object.keys(j.result.failed).length) box.append(el('div', { class: 'small errtext', 'data-no-i18n': '' }, Object.entries(j.result.failed).map(([k, v]) => `${k}: ${v}`).join('\n')));
  if (!box.children.length) box.append(el('p', { class: 'small muted' }, L('Nothing more recorded.', '没有更多记录。')));
  return box;
}

// ------------------------------------------------------------------ profiles + rules
export async function renderProfiles(root) {
  S.flow = await api('/api/flow'); S.profiles = S.flow.profiles; S.workflows = await api('/api/workflows');
  const F = S.flow, again = () => guard(() => renderProfiles(root));
  const rule = (scope, title, sub) => { const r = F.rules[scope] || {}, ta = (k, ph) => { const x = el('textarea', { rows: 2, placeholder: ph, 'aria-label': ph, 'data-k': k }); x.value = r[k] || ''; return x; };
    const a = ta('prefix', L('e.g. dark fantasy, hand-painted look', '例如：暗黑奇幻，手绘质感')), b = ta('suffix', L('e.g. strong rim light, 16-bit JRPG palette', '例如：强轮廓光，16 位 JRPG 配色')), c = ta('negative', L('e.g. modern clothes, guns', '例如：现代服装，枪械'));
    return el('div', { class: 'card', 'data-scope': scope }, el('h3', {}, title), el('p', { class: 'small muted' }, sub), el('div', { class: 'form' }, el('label', {}, L('Put before', '加在前面')), a, el('label', {}, L('Put after', '加在后面')), b, el('label', {}, L('Never show', '不要出现')), c), el('div', { class: 'row end' }, el('button', { class: 'primary', onclick: () => guard(() => save({ rules: { [scope]: { prefix: a.value, suffix: b.value, negative: c.value } } })) }, L('Save', '保存')))); };
  fill(root, pageHead(L('Profiles & prompt rules', '生成方案与提示词规则')),
    el('div', { class: 'card' }, el('div', { class: 'row' }, el('h3', {}, L('Generation profiles', '生成方案')), el('span', { class: 'spacer' }), el('button', { class: 'primary', id: 'newProfile', onclick: () => guard(async () => { if (await editProfile({})) again(); }) }, L('+ New profile', '+ 新建方案'))),
      el('p', { class: 'small muted' }, L('A generator with its workflow, model and parameters under one name. Pick it anywhere, or make it the default of a stage in the overview.', '把生成服务、工作流、模型和参数存成一个名字。出图时可直接选用，也可在总览里设为某一步的默认。')),
      F.profiles.length ? el('div', { class: 'profs' }, ...F.profiles.map(p => { const pv = S.providers.find(x => x.id === p.provider_id); return el('div', { class: 'profc' }, el('div', { class: 'row' }, el('b', { 'data-no-i18n': '' }, p.name), badge(pv?.status.available ? L('ready', '可用') : L('unavailable', '不可用'), pv?.status.available ? 'ok' : 'err')), el('div', { class: 'small muted', 'data-no-i18n': '' }, [pv?.name || p.provider_id, p.workflow_id].filter(Boolean).join(' · ')), el('div', { class: 'small mono', 'data-no-i18n': '' }, Object.entries(p.params).map(([k, v]) => `${k}=${v}`).join('  ')), p.note ? el('div', { class: 'small', 'data-no-i18n': '' }, p.note) : null,
        el('div', { class: 'row' }, el('button', { class: 'small', onclick: () => guard(async () => { if (await editProfile(p)) again(); }) }, L('Edit', '编辑')), el('button', { class: 'small', onclick: () => guard(async () => { if (await editProfile({ ...p, id: undefined, name: p.name + L(' copy', ' 副本') })) again(); }) }, L('Copy', '复制')), el('button', { class: 'small danger', onclick: () => guard(async () => { await del('/api/flow/profiles/' + p.id); again(); }) }, L('Delete', '删除')))); })) : empty(L('No profiles yet', '还没有方案'), L('Example: “SDXL pixel, 28 steps” for finals and a fast one for drafts.', '例如：「SDXL 像素 28 步」用于定稿，另存一个快速方案用于草稿。'))),
    el('div', { class: 'grid two', style: 'margin-top:12px' }, rule('*', L('Rules for all projects', '所有项目的规则'), L('Added to every prompt that is sent.', '会附加到每一条实际发送的提示词。')), S.project ? rule(S.project, L(`Rules for “${S.data.project.name}”`, `「${S.data.project.name}」的规则`), L('Added on top, only in this project. A good place for the art direction.', '只在当前项目叠加，适合写美术风格要求。')) : ''));
}

export async function editProfile(p) {
  const Pr = { name: '', provider_id: generators().find(x => x.status.available && x.id !== 'mock')?.id || generators()[0]?.id, workflow_id: null, params: {}, note: '', ...structuredClone(p) };
  return modal(p.id ? L('Edit profile', '编辑方案') : L('New profile', '新建方案'), close => {
    const name = el('input', { value: Pr.name, placeholder: L('e.g. SDXL pixel – final', '例如：SDXL 像素 - 定稿'), autofocus: true, 'aria-label': L('Name', '名称') }), note = el('input', { value: Pr.note, placeholder: L('optional', '可选') }), g = generatorSelect(Pr.provider_id, { auto: false, profiles: [] }), body = el('div', {});
    for (const o of g.options) o.disabled = false; g.value = Pr.provider_id;
    const draw = () => guard(async () => { fill(body, await paramForm(Pr.provider_id, Pr.workflow_id, Pr.params, (w) => { Pr.workflow_id = w; draw(); })); });
    g.onchange = () => { Pr.provider_id = g.value; Pr.workflow_id = null; Pr.params = {}; draw(); }; draw();
    return el('div', {}, el('div', { class: 'form' }, el('label', {}, L('Name', '名称')), name, el('label', {}, L('Generator', '生成服务')), g), body, el('div', { class: 'form' }, el('label', {}, L('Note', '备注')), note),
      el('div', { class: 'row end' }, el('button', { onclick: () => close() }, L('Cancel', '取消')), el('button', { class: 'primary', onclick: () => guard(async () => close(await post('/api/flow/profiles', { ...Pr, name: name.value, note: note.value }))) }, L('Save profile', '保存方案'))));
  }, { wide: true });
}

// Parameter form for a generator: the inputs of a ComfyUI workflow (with the server's own model lists), or the few
// parameters a connection understands. Writes into `params`.
const SKIP = ['prompt', 'negative_prompt', 'reference_image', 'mask_image', 'pose_image', 'video_image', 'image'];
const LABEL = { checkpoint: ['Model (checkpoint)', '模型（checkpoint）'], steps: ['Steps', '步数'], cfg: ['CFG', 'CFG'], denoise: ['Redraw strength', '重绘幅度'], sampler_name: ['Sampler', '采样器'], scheduler: ['Scheduler', '调度器'], seed: ['Seed (-1 = random)', '种子（-1 = 随机）'], width: ['Width', '宽'], height: ['Height', '高'], lora: ['LoRA', 'LoRA'], lora_strength: ['LoRA strength', 'LoRA 强度'], controlnet: ['ControlNet', 'ControlNet'], size: ['Image size', '图像尺寸'], work_size: ['Working size (AI redraw)', '绘制尺寸（AI 改图）'] };
export async function paramForm(providerId, workflowId, params, onWorkflow, cats = null) {
  const p = S.providers.find(x => x.id === providerId), box = el('div', { class: 'form pform' });
  if (!p) return box;
  const add = (k, input) => box.append(el('label', {}, LABEL[k] ? L(...LABEL[k]) : k), input);
  const put = (k, v) => { if (v === '' || v == null || Number.isNaN(v)) delete params[k]; else params[k] = v; };
  if (p.family === 'comfyui') {
    if (!S.workflows.length) S.workflows = await api('/api/workflows');
    const ws = S.workflows.filter(w => w.valid !== false && (!cats || cats.includes(w.category)));
    const w = select([['', L('Default for the step', '按步骤默认')], ...ws.map(x => [x.id, `${x.name}${x.verification === 'production-verified' ? ' ✓' : ''}`])], workflowId || '', { 'aria-label': L('Workflow', '工作流'), 'data-p': 'workflow' });
    w.onchange = () => onWorkflow(w.value || null); box.append(el('label', {}, L('Workflow', '工作流')), w);
    let lists = {};
    if (p.status.available) lists = await api(`/api/providers/${p.id}/models`).catch(() => ({}));
    const tpl = S.workflows.find(x => x.id === (workflowId || 'sd-image-to-image')), LISTS = { checkpoint: 'checkpoints', lora: 'loras', controlnet: 'controlnet', sampler_name: 'samplers', scheduler: 'schedulers', vae: 'vae' };
    for (const [k, spec] of Object.entries(tpl?.inputs || {})) {
      if (SKIP.includes(k) || ['image', 'mask'].includes(spec.type)) continue;
      const opts = lists[LISTS[k]] || [];
      let i;
      if (opts.length) { i = select([['', spec.required ? L('— choose —', '— 请选择 —') : L('workflow default', '工作流默认')], ...opts.map(o => [o, o])], params[k] ?? ''); if (params[k] && !opts.includes(params[k])) { i.prepend(el('option', { value: params[k] }, params[k] + L(' (not on the server)', '（服务器上没有）'))); i.value = params[k]; } i.onchange = () => put(k, i.value); if (k === 'checkpoint' && !params[k] && opts.length === 1) { i.value = opts[0]; put(k, opts[0]); } }
      else if (['int', 'float', 'seed'].includes(spec.type)) { i = el('input', { type: 'number', step: spec.type === 'float' ? 0.05 : 1, min: spec.type === 'seed' ? -1 : spec.minimum, max: spec.maximum, value: params[k] ?? '', placeholder: L('workflow default', '工作流默认') }); i.onchange = () => put(k, i.value === '' ? '' : +i.value); }
      else { i = el('input', { value: params[k] ?? '', placeholder: spec.type === 'model' ? L('file name on the server', '服务器上的文件名') : L('workflow default', '工作流默认') }); i.onchange = () => put(k, i.value.trim()); }
      i.title = spec.description || ''; i.dataset.p = k; add(k, i);
    }
    if (p.status.available && !(lists.checkpoints || []).length && tpl?.inputs.checkpoint) box.append(el('span', {}), el('div', { class: 'notebox small' }, L('This server has no model yet. ', '这台服务器还没有模型。'), el('button', { class: 'small', onclick: () => { document.querySelector('dialog[open]')?.close(); window.studioShowTab('envs'); } }, L('Download one', '去下载'))));
  } else {
    const keys = p.capabilities?.type === 'a1111' ? [['steps', 1], ['cfg', 0.5], ['denoise', 0.05], ['seed', 1]] : p.capabilities?.type === 'http_json' ? [['width', 1], ['height', 1], ['denoise', 0.05], ['seed', 1]] : p.capabilities?.type === 'openai_image' ? [['size', 0]] : [];
    for (const [k, st] of keys) { const i = el('input', st ? { type: 'number', step: st, value: params[k] ?? '', placeholder: L('as in the connection', '按接口设置') } : { value: params[k] ?? '', placeholder: L('as in the connection', '按接口设置') }); i.onchange = () => put(k, st && i.value !== '' ? +i.value : i.value); i.dataset.p = k; add(k, i); }
    if (!keys.length) box.append(el('span', {}), el('span', { class: 'small muted' }, L('This generator has no parameters to set.', '该生成服务没有可调参数。')));
  }
  return box;
}
