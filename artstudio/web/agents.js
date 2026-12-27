// Agent access: connect Claude Code, Codex, Cursor … over MCP, decide what they may do, see what they can do and did.
import { S, fill, L, pick, api, post, el, toast, guard, badge, toggle, seg, pageHead, ago } from './core.js';
import { t } from './i18n.js';

const copy = async (text) => { try { await navigator.clipboard.writeText(text); toast(L('Copied', '已复制')); } catch (e) { toast(L('Copy it by hand', '请手动复制'), true); } };
let client = 'claude', q = '';

export async function renderAgents(root) {
  const d = await api('/api/access'), N = d.name, q1 = (s) => (/[\s"]/.test(s) ? `"${s}"` : s);
  const entry = (extra = []) => ({ command: d.command, args: [...d.args, ...extra], env: d.env });
  const json = (o) => JSON.stringify(o, null, 2), toml = (e) => `[mcp_servers.${N}]\ncommand = ${JSON.stringify(e.command)}\nargs = ${JSON.stringify(e.args)}\nenv = { ${Object.entries(e.env).map(([k, v]) => `${k} = ${JSON.stringify(v)}`).join(', ')} }\ntool_timeout_sec = 3700`;
  const reg = Object.fromEntries(d.status.clients.map(c => [c.client, c.registered]));
  const HOW = {
    claude: { name: 'Claude Code', on: reg.claude, lead: L('Run this once in the studio folder, then start a new session:', '在工作室文件夹里运行一次，然后开新会话：'), code: `${q1(d.command)} -m artstudio mcp install --client claude` },
    codex: { name: 'Codex', on: reg.codex, lead: L('Run this once in the studio folder, then restart Codex:', '在工作室文件夹里运行一次，然后重启 Codex：'), code: `${q1(d.command)} -m artstudio mcp install --client codex`, alt: toml(entry()) },
    cursor: { name: 'Cursor', lead: L('Put this into ~/.cursor/mcp.json. Cursor shows few tools at a time, so it gets the short list; the rest is found with studio_tools.', '写入 ~/.cursor/mcp.json。Cursor 一次能显示的工具有限，所以用精简列表，其余操作通过 studio_tools 查找。'), code: json({ mcpServers: { [N]: entry(['--tools', 'core']) } }) },
    other: { name: L('Others', '其他'), lead: L('Any program that speaks MCP over stdio:', '任何支持 MCP（stdio）的程序：'), code: json({ mcpServers: { [N]: { type: 'stdio', ...entry() } } }) },
  };
  const how = el('div', {}), H = () => { const h = HOW[client]; fill(how, el('p', {}, h.lead, ' ', h.on ? badge(L('registered', '已接入'), 'approved') : null), el('pre', { class: 'logbox', 'data-no-i18n': '' }, h.code), el('div', { class: 'row' }, el('button', { class: 'primary small', onclick: () => copy(h.code) }, L('Copy', '复制')), h.alt ? el('details', {}, el('summary', { class: 'small' }, L('Or by hand (config.toml)', '或手动写入 config.toml')), el('pre', { class: 'logbox', 'data-no-i18n': '' }, h.alt)) : null)); };
  H();
  const list = el('div', { class: 'oplist' }), groups = { studio: L('Studio', '工作室'), assets: L('Assets', '素材'), forge: L('Pixel Forge', '像素工坊'), skill: L('Skill composer', '技能合成'), remix: L('Remix', '改造'), picture: L('Drawing and 3D', '画图与 3D'), motion: L('Characters and motion', '角色与动作'), char3d: L('3D characters', '3D 角色'), review: L('Review', '审核') };
  const drawTools = () => { const hit = d.tools.filter(x => (x.name + ' ' + x.what).toLowerCase().includes(q.toLowerCase())), g = {}; hit.forEach(x => (g[x.group] ||= []).push(x)); const off = new Set(d.rights.filter(r => !r.on).map(r => r.id));
    fill(list, ...Object.entries(g).map(([k, v]) => el('details', { open: !!q }, el('summary', {}, el('b', {}, groups[k] || k), el('span', { class: 'muted' }, ` ${v.length}`)), ...v.map(x => el('div', { class: 'tool' + (off.has(x.perm) ? ' off' : '') }, el('code', { 'data-no-i18n': '' }, x.name), el('span', { class: 'small muted', 'data-no-i18n': '' }, x.what), off.has(x.perm) ? badge(L('not allowed', '未允许'), 'rejected') : null))))); };
  drawTools();
  const find = el('input', { type: 'search', placeholder: L('Search operations…', '搜索操作…'), 'aria-label': L('Search operations', '搜索操作') }); find.oninput = () => { q = find.value; drawTools(); };
  const say = L('Use the AI Game Art Studio MCP tools. Call studio_guide first. Then combine lightning_strike and lava_burn into a new skill (skill_preview, then skill_create) and show it to me.', '使用 AI Game Art Studio 的 MCP 工具，先调用 studio_guide。然后把 lightning_strike 和 lava_burn 合成一个新技能（先 skill_preview，再 skill_create），给我看效果。');
  fill(root, pageHead(L('Agent access', 'Agent 接入'), L('Let Claude Code, Codex, Cursor … work in this studio', '让 Claude Code、Codex、Cursor 等直接操作这个工作室')),
    el('div', { class: 'grid two' }, el('div', { class: 'card' }, el('h3', {}, L('1. Connect', '1. 接入')), seg(Object.entries(HOW).map(([k, v]) => [k, v.name]), client, v => { client = v; H(); }), how, el('h3', { style: 'margin-top:14px' }, L('2. Try it', '2. 试一句')), el('p', { class: 'saybox' }, say), el('button', { class: 'small', onclick: () => copy(say) }, L('Copy', '复制'))),
      el('div', { class: 'card' }, el('h3', {}, L('What may agents do?', 'Agent 可以做什么？')), el('p', { class: 'small muted' }, L('Making, editing and exporting art is always allowed. Keys can never be read by an agent, and only you can change these switches.', '制作、编辑、导出素材始终允许。Agent 永远读不到密钥，这些开关也只有你能改。')),
        ...d.rights.map(r => { const s = toggle(r.on, v => guard(async () => { await post('/api/flow', { agent: { [r.id]: v } }); r.on = v; drawTools(); toast(L('Saved', '已保存')); }), pick(r, 'label')); s.dataset.right = r.id; return el('div', { class: 'rightr', title: r.tools.join(', ') }, s); }), el('p', { class: 'small muted' }, L('Want to be asked before every generation? Set “wait for my go” in the overview.', '想在每次生成前先确认？到「流程总览」打开“生成前先等我放行”。')))),
    el('div', { class: 'card', style: 'margin-top:12px' }, el('div', { class: 'row' }, el('h3', {}, L(`All operations (${d.tools.length})`, `全部操作（${d.tools.length}）`)), el('span', { class: 'spacer' }), find), list),
    d.jobs.length ? el('div', { class: 'card', style: 'margin-top:12px' }, el('h3', {}, L('Lately by agents', 'Agent 最近做的')), ...d.jobs.map(j => el('div', { class: 'row small' }, badge(t(j.status), j.status), el('span', { class: 'grow', 'data-no-i18n': '' }, j.label), el('span', { class: 'muted' }, ago(j.created_at))))) : null);
}
