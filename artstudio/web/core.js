// Shared state + helpers for the studio UI (no framework, no build step).
import { getLang, t, tError, L, pick } from './i18n.js';
export { L, pick, isZh, tError } from './i18n.js';
export const S = { project: null, data: null, providers: [], templates: null, workflows: [], jobs: [], asset: null, listeners: {} };

export async function api(path, opts = {}) {
  const init = { method: opts.method || (opts.body ? 'POST' : 'GET'), headers: { 'X-Studio-Lang': getLang() } };
  if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers['Content-Type'] = 'application/json'; }
  const r = await fetch(path, init);
  const ct = r.headers.get('content-type') || '';
  const data = ct.includes('json') ? await r.json() : await r.blob();
  if (!r.ok) throw new Error((data && data.error) || r.statusText);
  return data;
}

export function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'html') e.innerHTML = v;
    else if (k === 'value') e.value = v;
    else if (k === 'checked') e.checked = !!v;
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}

// Replace what a box shows; empty values (null, false) are left out, as in el().
export function fill(box, ...kids) { box?.replaceChildren(...kids.flat().filter(k => k !== null && k !== undefined && k !== false)); }

export function toast(msg, err = false) {
  const box = document.getElementById('toast');
  box.textContent = t(String(msg)); box.className = 'show' + (err ? ' err' : '');
  clearTimeout(box._h); box._h = setTimeout(() => (box.className = ''), err ? 6000 : 2500);
}

export async function guard(fn) {
  try { return await fn(); } catch (e) { toast(e.message || String(e), true); console.error(e); }
}

export const on = (ev, fn) => ((S.listeners[ev] ||= []).push(fn));
export const emit = (ev, data) => (S.listeners[ev] || []).forEach(f => f(data));

export function fileUrl(asset, rel) { return `/files/${asset.project_id}/assets/${asset.id}/${rel}`; }
export function charUrl(c, rel) { return `/files/${c.project_id}/characters/${c.id}/${rel}`; }
export function exportUrl(pid, eid, rel) { return `/files/${pid}/exports/${eid}/${rel}`; }

export function badge(text, cls) { return el('span', { class: 'badge ' + (cls || text) }, text); }
export function fixtureBadge(a) { return a?.provider?.is_test_fixture ? badge('TEST FIXTURE', 'fixture') : null; }

export function readFile(file) {
  return new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(file); });
}

export function select(options, value, attrs = {}) {
  const s = el('select', attrs);
  for (const o of options) {
    const [v, label] = Array.isArray(o) ? o : [o, o];
    const opt = el('option', { value: v }, label);
    if (String(v) === String(value)) opt.selected = true;
    s.append(opt);
  }
  return s;
}

export function field(label, input) { return [el('label', {}, label), input]; }

export async function waitJob(job, onDone) {
  emit('jobs');
  if (job.status === 'held') toast(L('Waiting for your go in AI flow → Queue', '任务已提交，等你在「AI 流程 → 队列」里放行'));
  for (let i = 0; i < 9000; i++) {
    const j = await api('/api/jobs/' + job.id);
    if (['succeeded', 'failed', 'cancelled'].includes(j.status)) {
      emit('jobs');
      if (j.status === 'succeeded') { onDone && onDone(j); } else toast(`${j.label}: ${t(j.status)} — ${tError(j.error_code, j.error || '')}`, true);
      return j;
    }
    await new Promise(r => setTimeout(r, 400));
  }
}

export async function refreshProject() {
  if (!S.project) return;
  S.data = await api('/api/projects/' + S.project);
  emit('project', S.data);
}

export function assetsOfProject(filter = () => true) { return (S.data?.assets || []).filter(filter); }
export const DIRS = ['none', 'right', 'left', 'south', 'east', 'north', 'west', 'south_east', 'south_west', 'north_east', 'north_west'];

// ------------------------------------------------------------------ shared pieces for the newer pages
export const pathOf = (rest = '') => `/api/projects/${S.project}${rest}`;
export const post = (path, body = {}) => api(path, { body });
export const del = (path, body) => api(path, { method: 'DELETE', body });
export const asset = (id) => (S.data?.assets || []).find(a => a.id === id);
export const frameOf = (a, n = 0) => { const fr = (a?.animation?.frames || []).filter(f => f.status !== 'rejected'); return fr.length ? fr[Math.min(n, fr.length - 1)] : null; };
export const debounce = (fn, ms = 200) => { let h; return (...a) => { clearTimeout(h); h = setTimeout(() => fn(...a), ms); }; };
export const bytes = (n) => { for (const u of ['B', 'KB', 'MB']) { if (n < 1000) return `${n < 10 && u !== 'B' ? n.toFixed(1) : Math.round(n)} ${u}`; n /= 1000; } return `${n.toFixed(1)} GB`; };
export const store = { get(k, d) { try { return JSON.parse(localStorage.getItem('artstudio.' + k)) ?? d; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('artstudio.' + k, JSON.stringify(v)); } catch (e) { /* storage unavailable */ } } };
export function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return L('just now', '刚刚');
  if (s < 3600) return L(`${Math.floor(s / 60)} min ago`, `${Math.floor(s / 60)} 分钟前`);
  if (s < 86400) return L(`${Math.floor(s / 3600)} h ago`, `${Math.floor(s / 3600)} 小时前`);
  return new Date(ts * 1000).toLocaleDateString();
}

// Modal built on <dialog>: resolves with the value given to close(), or undefined when dismissed.
export function modal(title, build, { wide = false } = {}) {
  return new Promise(res => {
    const d = el('dialog', { class: 'dlg' + (wide ? ' wide' : ''), 'aria-label': title });
    let out;
    const close = (v) => { out = v; d.close(); };
    d.append(el('div', { class: 'dlg-h' }, el('h3', {}, title), el('button', { class: 'ghost small', 'aria-label': L('Close', '关闭'), onclick: () => close() }, '✕')), el('div', { class: 'dlg-b' }, build(close)));
    d.addEventListener('close', () => { d.remove(); res(out); });
    d.addEventListener('mousedown', e => { if (e.target === d) close(); });
    document.body.append(d);
    d.showModal();
    (d.querySelector('[autofocus]') || d.querySelector('.dlg-b input, .dlg-b textarea, .dlg-b button.primary'))?.focus();
  });
}
export function ask(title, { label = '', value = '', placeholder = '', ok = L('OK', '确定'), multiline = false, hint = '' } = {}) {
  return modal(title, close => {
    const i = el(multiline ? 'textarea' : 'input', { placeholder, 'aria-label': label || title, rows: multiline ? 3 : null });
    i.value = value;
    const f = el('form', { onsubmit: (e) => { e.preventDefault(); close(i.value); } }, label ? el('label', { class: 'small muted' }, label) : null, i,
      hint ? el('p', { class: 'small muted' }, hint) : null, el('div', { class: 'row end' }, el('button', { type: 'button', onclick: () => close() }, L('Cancel', '取消')), el('button', { class: 'primary' }, ok)));
    return f;
  });
}
export function confirmBox(title, text, { ok = L('Continue', '继续'), danger = false } = {}) {
  return modal(title, close => el('div', {}, el('p', {}, text), el('div', { class: 'row end' }, el('button', { onclick: () => close(false) }, L('Cancel', '取消')),
    el('button', { class: danger ? 'danger solid' : 'primary', autofocus: true, onclick: () => close(true) }, ok))));
}
// Toast with an action (undo).
export function toastAction(msg, label, fn) {
  const box = document.getElementById('toast');
  box.replaceChildren(document.createTextNode(msg + ' '), el('button', { class: 'small', onclick: () => { box.className = ''; guard(fn); } }, label));
  box.className = 'show';
  clearTimeout(box._h); box._h = setTimeout(() => (box.className = ''), 7000);
}

export function seg(options, value, onchange, attrs = {}) {
  const box = el('div', { class: 'seg', role: 'radiogroup', ...attrs });
  for (const [v, label, title] of options) box.append(el('button', { type: 'button', role: 'radio', 'aria-checked': String(v === value), class: v === value ? 'on' : '', title,
    onclick: (e) => { box.querySelectorAll('button').forEach(b => { b.classList.toggle('on', b === e.currentTarget); b.setAttribute('aria-checked', String(b === e.currentTarget)); }); onchange(v); } }, label));
  return box;
}
export function toggle(value, onchange, label = '') {
  const i = el('input', { type: 'checkbox', role: 'switch', checked: value, 'aria-label': label });
  i.onchange = () => onchange(i.checked);
  return el('label', { class: 'switch' }, i, el('span', { class: 'track' }), label ? el('span', {}, label) : null);
}
export const empty = (title, text, ...actions) => el('div', { class: 'emptybox' }, el('b', {}, title), text ? el('p', { class: 'muted' }, text) : null, actions.length ? el('div', { class: 'row center' }, ...actions) : null);
export const pageHead = (title, sub, ...right) => el('div', { class: 'ph' }, el('h1', {}, title), sub ? el('span', { class: 'muted' }, sub) : null, el('span', { class: 'spacer' }), ...right);

// A thumbnail that plays its animation while the pointer is on it.
export function liveThumb(a, attrs = {}) {
  const fr = (a.animation?.frames || []).filter(f => f.status !== 'rejected');
  const box = el('div', { class: 'thumb checker', ...attrs });
  if (!fr.length) { box.append('—'); return box; }
  const rest = a.type === 'effect' ? Math.floor(fr.length / 2) : 0;      // effects start and end almost empty
  const img = el('img', { src: fileUrl(a, fr[rest].file) + `?v=${a.updated_at}`, alt: '', loading: 'lazy', draggable: 'false' });
  box.append(img);
  if (fr.length > 1) {
    let h = null, i = rest;
    const tick = () => { i = (i + 1) % fr.length; img.src = fileUrl(a, fr[i].file) + `?v=${a.updated_at}`; h = setTimeout(tick, Math.max(40, fr[i].duration_ms)); };
    box.onmouseenter = () => { clearTimeout(h); h = setTimeout(tick, 60); };
    box.onmouseleave = () => { clearTimeout(h); i = rest; img.src = fileUrl(a, fr[rest].file) + `?v=${a.updated_at}`; };
  }
  return box;
}

// Generators a stage can use: built-in ones, the user's connections and saved profiles. `value` is a provider id,
// "profile:<id>" or "auto".
export const generators = (mock = true) => S.providers.filter(p => p.kind === 'image_generation' || (mock && p.id === 'mock'));
export function generatorSelect(value, { auto = true, profiles = S.profiles || [], mock = true, attrs = {} } = {}) {
  const s = el('select', { 'aria-label': L('Generator', '生成服务'), ...attrs });
  if (auto) s.append(el('option', { value: 'auto' }, L('As set in AI flow', '按 AI 流程里的设置')));
  for (const p of generators(mock)) s.append(el('option', { value: p.id, disabled: !p.status.available, title: p.status.reason || '' },
    (p.id === 'mock' ? L('Test fixtures (no AI)', '测试样本（非 AI）') : p.name) + (p.status.available ? '' : L(' — unavailable', '（不可用）')) + (p.status.details?.is_mock ? ' · MOCK' : '')));
  if (profiles.length) s.append(el('optgroup', { label: L('Profiles', '生成方案') }, ...profiles.map(p => el('option', { value: 'profile:' + p.id }, p.name))));
  s.value = value ?? 'auto';
  if (s.selectedIndex < 0) s.value = auto ? 'auto' : (generators(mock).find(p => p.status.available)?.id || '');
  return s;
}
export async function loadProfiles() { try { const f = await api('/api/flow'); S.profiles = f.profiles; S.flow = f; } catch (e) { S.profiles ||= []; } return S.profiles; }

// Form control for one described parameter ({key,label,type,default,min,max,step,choices}).
export function paramInput(p, value, onchange, extra = {}) {
  const v = value ?? p.default;
  if (p.type === 'bool') return el('div', { class: 'pf' }, toggle(!!v, onchange, pick(p, 'label')));
  let input;
  if (p.type === 'enum') { input = (p.choices.length <= 3 ? seg(p.choices.map((c, i) => [c, L(c, (p.choices_zh || p.choices)[i])]), v, onchange) : select(p.choices.map((c, i) => [c, L(c, (p.choices_zh || p.choices)[i])]), v)); if (input.tagName === 'SELECT') input.onchange = () => onchange(input.value); }
  else if (p.type === 'color') { input = el('input', { type: 'color', value: v, 'aria-label': pick(p, 'label') }); input.oninput = () => onchange(input.value); }
  else if (p.type === 'asset') input = extra.asset ? extra.asset(v, onchange) : el('span');
  else if (p.type === 'palette_map') input = extra.paletteMap ? extra.paletteMap(v, onchange) : el('span');
  else if (p.type === 'palette') return null;
  else if (p.min !== undefined) {
    const r = el('input', { type: 'range', min: p.min, max: p.max, step: p.step, value: v, 'aria-label': pick(p, 'label') });
    const n = el('input', { type: 'number', min: p.min, max: p.max, step: p.step, value: v, class: 'num', 'aria-label': pick(p, 'label') });
    r.oninput = () => { n.value = r.value; onchange(+r.value); };
    n.onchange = () => { const x = Math.min(p.max, Math.max(p.min, +n.value || 0)); n.value = r.value = x; onchange(x); };
    input = el('div', { class: 'rng' }, r, n);
  } else { input = el('input', { value: v, 'aria-label': pick(p, 'label') }); input.onchange = () => onchange(input.value); }
  return el('div', { class: 'pf' + (p.type === 'asset' || p.type === 'palette_map' ? ' stack' : '') }, el('label', { title: pick(p, 'help') }, pick(p, 'label')), input);
}

// Progress line for one job, updating until it ends. Resolves with the finished job.
export function jobLine(job, onDone) {
  const bar = el('i', { style: 'width:2%' }), msg = el('span', { class: 'small muted', 'data-no-i18n': '' }, job.message || '');
  const stop = el('button', { class: 'small', onclick: () => guard(() => post(`/api/jobs/${job.id}/cancel`)) }, L('Cancel', '取消'));
  const box = el('div', { class: 'jobline' }, el('div', { class: 'bar' }, bar), el('div', { class: 'row' }, msg, el('span', { class: 'spacer' }), stop));
  const tick = async () => {
    let j;
    try { j = await api('/api/jobs/' + job.id); } catch (e) { return; }
    bar.style.width = Math.max(2, Math.round((j.progress || 0) * 100)) + '%';
    msg.textContent = j.status === 'held' ? L('Waiting for your go in AI flow → Queue', '等待你在「AI 流程 → 队列」里放行') : j.status === 'queued' ? L('Queued', '排队中') : j.message;
    if (['succeeded', 'failed', 'cancelled'].includes(j.status)) {
      stop.remove(); emit('jobs');
      if (j.status !== 'succeeded') { msg.className = 'small errtext'; msg.textContent = j.status === 'cancelled' ? L('Cancelled', '已取消') : tError(j.error_code, j.error || ''); }
      onDone && onDone(j); return;
    }
    if (box.isConnected || !tick.n) { tick.n = 1; setTimeout(tick, 700); }
  };
  setTimeout(tick, 150);
  return box;
}

// Plays frames (images + durations) on a canvas: zoom, background, pause, single steps.
export const BGS = { checker: null, dark: '#1b1e27', light: '#f2f3f7', green: '#3a9a4a' };
export class Player {
  constructor(canvas, { zoom = 4, bg = 'checker', onFrame } = {}) { this.c = canvas; this.zoom = zoom; this.bg = bg; this.imgs = []; this.durs = []; this.i = 0; this.playing = true; this.onFrame = onFrame; this.loop = true; }
  async set(srcs, durs, loop = true) {
    this.imgs = (await Promise.all(srcs.map(s => new Promise(r => { const i = new Image(); i.onload = () => r(i); i.onerror = () => r(null); i.src = s; })))).filter(Boolean);
    this.durs = durs; this.loop = loop; if (this.i >= this.imgs.length) this.i = 0; this.run();
  }
  draw() {
    const im = this.imgs[this.i]; if (!im) return;
    const w = Math.round(im.width * this.zoom), h = Math.round(im.height * this.zoom);
    if (this.c.width !== w || this.c.height !== h) { this.c.width = w; this.c.height = h; }
    const x = this.c.getContext('2d'); x.imageSmoothingEnabled = false;
    if (BGS[this.bg]) { x.fillStyle = BGS[this.bg]; x.fillRect(0, 0, w, h); }
    else for (let yy = 0; yy < h; yy += 8) for (let xx = 0; xx < w; xx += 8) { x.fillStyle = ((xx + yy) / 8) % 2 ? '#9aa0ad' : '#7a7f8c'; x.fillRect(xx, yy, 8, 8); }
    x.drawImage(im, 0, 0, w, h);
    this.onFrame && this.onFrame(this.i);
  }
  run() {
    clearTimeout(this.h); this.draw();
    if (!this.playing || this.imgs.length < 2) return;
    const last = this.i === this.imgs.length - 1;
    this.h = setTimeout(() => { if (!this.c.isConnected) return; this.i = (this.i + 1) % this.imgs.length; this.run(); }, Math.max(20, (this.durs[this.i] || 100) + (last && !this.loop ? 500 : 0)));
  }
  step(d) { this.playing = false; clearTimeout(this.h); this.i = (this.i + d + this.imgs.length) % Math.max(1, this.imgs.length); this.draw(); }
  toggle() { this.playing = !this.playing; this.run(); return this.playing; }
}

// Pick an asset from the project (search + thumbnails).
export function chooseAsset(title = L('Choose an asset', '选择素材'), filter = () => true) {
  return modal(title, close => {
    const q = el('input', { placeholder: L('Search name or tag…', '搜索名称或标签…'), autofocus: true });
    const grid = el('div', { class: 'assets pickgrid' });
    const draw = () => {
      const w = q.value.toLowerCase().split(/\s+/).filter(Boolean);
      const lst = assetsOfProject(a => a.animation && filter(a) && w.every(x => (a.name + ' ' + (a.tags || []).join(' ')).toLowerCase().includes(x))).slice(0, 120);
      grid.replaceChildren(...lst.map(a => el('button', { class: 'asset', onclick: () => close(a.id) }, liveThumb(a), el('div', { class: 'name', 'data-no-i18n': '' }, a.name))));
      if (!lst.length) grid.append(el('p', { class: 'muted' }, L('Nothing found.', '没有找到。')));
    };
    q.oninput = debounce(draw, 120); draw();
    return el('div', {}, q, grid);
  }, { wide: true });
}
