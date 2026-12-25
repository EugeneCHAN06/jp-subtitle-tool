/* =============================================================
   日语字幕工具 · 前端（Material 3 Expressive）
   ============================================================= */

/* ---------- Material Web 标准组件 ---------- */
import '@material/web/button/filled-button.js';
import '@material/web/button/filled-tonal-button.js';
import '@material/web/button/outlined-button.js';
import '@material/web/button/text-button.js';
import '@material/web/iconbutton/icon-button.js';
import '@material/web/icon/icon.js';
import '@material/web/fab/fab.js';
import '@material/web/ripple/ripple.js';
import '@material/web/dialog/dialog.js';
import '@material/web/textfield/outlined-text-field.js';
import '@material/web/select/filled-select.js';
import '@material/web/select/select-option.js';
import '@material/web/switch/switch.js';
import '@material/web/checkbox/checkbox.js';
import '@material/web/progress/linear-progress.js';
import '@material/web/menu/menu.js';
import '@material/web/menu/menu-item.js';
import '@material/web/divider/divider.js';
import '@material/web/slider/slider.js';

/* ===================== 基础工具 ===================== */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const baseName = (p) => String(p || '').split(/[\\/]/).pop();
/* 取扩展名并大写（不带点）：'1.道案内.vtt' → 'VTT'
   题注标签用，比写死 'LRC/TXT' 准确 —— 扫到的可能本来就是 .srt。 */
const os_ext_upper = (p) => {
  const b = baseName(p);
  const i = b.lastIndexOf('.');
  return i > 0 ? b.slice(i + 1).toUpperCase() : '';
};
const fileUrl = (p, inline) => '/api/files?path=' + encodeURIComponent(p) + (inline ? '&inline=1' : '');
const streamUrl = (p) => '/api/stream?path=' + encodeURIComponent(p);
/* 测试专用：允许把音频源换成「不发网络请求的静音源」。
   ⚠️ 不能靠 `window.streamUrl = ...` 覆盖 —— 上面是 const 声明，
   模块内所有调用点都绑在词法作用域上，改 window 上的同名属性**完全无效**
   （症状：假音轨指向不存在的路径 → /api/stream 404 → error 事件 →
    连播逻辑自动跳下一首 → 测试里 idx 自己乱跑）。
   所以留一个模块级可写变量，wkPlayTrack 优先用它。生产环境始终是 undefined。 */
let _streamUrlOverride = null;
const audioSrc = (p) => (_streamUrlOverride ? _streamUrlOverride(p) : streamUrl(p));
const thumbUrl = (p, size = 96) => '/api/thumb?path=' + encodeURIComponent(p) + '&size=' + size;
/* 作品封面由后端解析（用户指定 > 目录图片 > 音频内嵌 > 视频抽帧），
   前端只认 folder，不用关心封面到底来自哪里。t 参数用于改完封面后强制刷新。 */
const workCoverUrl = (folder, size = 320, t) =>
  '/api/workcover?folder=' + encodeURIComponent(folder) + '&size=' + size + (t ? '&t=' + t : '');
const dirName = (p) => String(p || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop();

/* ===================== 桌面版桥接（pywebview） =====================
   桌面版把同一套界面装在原生窗口里，因此这些函数在浏览器里一律降级为
   “不可用”，由调用方回退到纯网页方案。pywebview 在页面加载后才注入
   window.pywebview，所以每次调用时都要重新检测。 */
function desktopApi() {
  const w = window.pywebview;
  return (w && w.api) ? w.api : null;
}
function isDesktop() { return !!desktopApi(); }
function isMacOS() {
  const i = state && state.info;
  if (i && i.platform) return i.platform === 'darwin';
  return /Mac|Macintosh/i.test(navigator.platform || navigator.userAgent || '');
}
function explorerLabel() {
  return isMacOS() ? '在访达中显示' : '在资源管理器打开';
}

/** 暂停页面内除 except 外的所有 <audio>/<video>，彻底避免切换作品或音视频切换时多重串音 */
function pauseOtherMedia(except) {
  document.querySelectorAll('audio, video').forEach((m) => {
    if (m !== except && !m.paused) {
      try { m.pause(); } catch (e) {}
    }
  });
}

/* ===================== 外观主题（深浅模式 + 治愈配色） ===================== */
const ACCENT_PRESETS = [
  { id: 'lavender', name: '薰衣草紫', dot: '#6750A4' },
  { id: 'sage',     name: '鼠尾草绿', dot: '#386A4D' },
  { id: 'mist',     name: '晴空雾蓝', dot: '#2D5F9A' },
  { id: 'rose',     name: '樱花浅粉', dot: '#984061' },
  { id: 'amber',    name: '暖杏琥珀', dot: '#8A5114' },
];
let _themeMql = null;

function applyThemeMode(mode) {
  const m = (mode === 'light' || mode === 'dark') ? mode : 'auto';
  try { localStorage.setItem('uiThemeMode', m); } catch (e) {}
  const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  const effective = m === 'auto' ? (prefersDark ? 'dark' : 'light') : m;
  document.documentElement.dataset.theme = effective;
  const btn = $('#btnTheme');
  if (btn) {
    const ic = $('md-icon', btn);
    if (ic) ic.textContent = m === 'auto' ? 'contrast' : (m === 'dark' ? 'dark_mode' : 'light_mode');
    btn.title = m === 'auto' ? '外观：跟随系统（点击切换）'
      : (m === 'dark' ? '外观：深色模式（点击切换）' : '外观：浅色模式（点击切换）');
  }
}

function applyAccent(id) {
  const valid = ACCENT_PRESETS.some((p) => p.id === id) ? id : 'lavender';
  try { localStorage.setItem('uiAccent', valid); } catch (e) {}
  if (valid === 'lavender') delete document.documentElement.dataset.accent;
  else document.documentElement.dataset.accent = valid;
}

function initThemeUI() {
  let savedMode = 'auto';
  let savedAccent = 'lavender';
  try {
    savedMode = localStorage.getItem('uiThemeMode') || 'auto';
    savedAccent = localStorage.getItem('uiAccent') || 'lavender';
  } catch (e) {}
  applyAccent(savedAccent);
  applyThemeMode(savedMode);
  if (!_themeMql && window.matchMedia) {
    _themeMql = window.matchMedia('(prefers-color-scheme: dark)');
    const onSys = () => {
      let cur = 'auto';
      try { cur = localStorage.getItem('uiThemeMode') || 'auto'; } catch (e) {}
      if (cur === 'auto') applyThemeMode('auto');
    };
    if (_themeMql.addEventListener) _themeMql.addEventListener('change', onSys);
  }
}

function cycleThemeMode() {
  let cur = 'auto';
  try { cur = localStorage.getItem('uiThemeMode') || 'auto'; } catch (e) {}
  const order = ['auto', 'light', 'dark'];
  const next = order[(order.indexOf(cur) + 1) % order.length];
  applyThemeMode(next);
  snack({ auto: '外观已设为：跟随系统', light: '外观已设为：浅色模式', dark: '外观已设为：深色模式' }[next]);
}

function openAccentPicker() {
  let cur = 'lavender';
  try { cur = localStorage.getItem('uiAccent') || 'lavender'; } catch (e) {}
  return openPick({
    title: '选择主题色',
    okLabel: '完成',
    render: (b) => {
      const paint = () => {
        b.innerHTML = `<div class="accent-grid">${ACCENT_PRESETS.map((p) => `
          <button type="button" class="accent-opt${p.id === cur ? ' active' : ''}" data-acc="${p.id}">
            <span class="accent-dot" style="background:${p.dot}"></span>
            <span>${p.name}</span>
          </button>`).join('')}</div>`;
        b.querySelectorAll('.accent-opt').forEach((btn) => {
          btn.addEventListener('click', () => {
            cur = btn.dataset.acc;
            applyAccent(cur);
            paint();
          });
        });
      };
      paint();
    },
  });
}

/** 原生文件夹选择：返回路径 / 空串（用户取消）/ undefined（无桌面桥接） */
async function pickFolderNative(start) {
  const api = desktopApi();
  if (!api || !api.pick_folder) return undefined;
  try {
    const r = await api.pick_folder(start || '');
    return r == null ? '' : String(r);
  } catch (e) {
    return undefined;
  }
}
async function openInExplorer(path) {
  const apiObj = desktopApi();
  if (apiObj && apiObj.open_in_explorer) {
    try { return await apiObj.open_in_explorer(path || ''); } catch (e) { /* 回退 */ }
  }
  if (isMacOS() && path) {
    try {
      await postJSON('/api/reveal_in_finder', { path });
      return true;
    } catch (e) { /* 回退 */ }
  }
  return false;
}

async function api(url, opts) {
  const r = await fetch(url, opts);
  let d = {};
  try { d = await r.json(); } catch (e) { d = {}; }
  if (!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
  return d;
}
const postJSON = (url, body) => api(url, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
});

let snackTimer = null;
function snack(msg, isErr) {
  const el = $('#snackbar');
  el.textContent = msg;
  el.classList.toggle('err', !!isErr);
  el.classList.add('show');
  clearTimeout(snackTimer);
  snackTimer = setTimeout(() => el.classList.remove('show'), isErr ? 4200 : 2600);
}

/* ===================== 对话框 ===================== */
const dlg = $('#dlg');
let dlgResolve = null;

function openDialog({ title, body = '', okLabel = '确定', cancelLabel = '取消', onOk = null }) {
  $('#dlgTitle').textContent = title;
  $('#dlgBody').innerHTML = body;
  $('#dlgOk').textContent = okLabel;
  $('#dlgCancel').textContent = cancelLabel;
  $('#dlgCancel').style.display = cancelLabel ? '' : 'none';
  return new Promise((resolve) => {
    dlgResolve = resolve;
    dlgOkHandler = onOk;
    dlg.show();
  });
}
let dlgOkHandler = null;

$('#dlgOk').addEventListener('click', async () => {
  if (dlgOkHandler) {
    let r;
    try { r = await dlgOkHandler($('#dlgBody')); }
    catch (e) { snack(e.message || '操作失败', true); return; }
    if (r === false) return;          // 校验未通过 → 保持对话框
    dlg.close(); dlgResolve && dlgResolve(r);
  } else {
    dlg.close(); dlgResolve && dlgResolve(true);
  }
});
$('#dlgCancel').addEventListener('click', () => { dlg.close(); dlgResolve && dlgResolve(null); });
dlg.addEventListener('closed', () => { dlgResolve && dlgResolve(null); dlgResolve = null; });

async function confirmDialog(title, text, okLabel = '删除') {
  return openDialog({
    title, okLabel,
    body: `<div class="muted">${esc(text)}</div>`,
    onOk: () => true,
  });
}

/* ===================== 选择器对话框（目录浏览 / 封面选择共用） =====================
   使用固定 DOM + 模块级 pickState，避免反复打开时监听器累积。 */
const pickDlg = $('#dlgPick');
let pickState = null;

function openPick(spec) {
  return new Promise((resolve) => {
    pickState = { ...spec, resolve };
    $('#pickTitle').textContent = spec.title || '选择';
    $('#pickOk').textContent = spec.okLabel || '确定';
    $('#pickOk').style.display = spec.noOk ? 'none' : '';
    $('#pickBody').innerHTML = '';
    if (spec.render) spec.render($('#pickBody'));
    pickDlg.show();
  });
}

function closePick(value) {
  const s = pickState;
  pickState = null;
  try { pickDlg.close(); } catch (e) { /* ignore */ }
  if (s) s.resolve(value);
}

$('#pickCancel').addEventListener('click', () => closePick(null));
$('#pickOk').addEventListener('click', async () => {
  if (!pickState || !pickState.onOk) return closePick(true);
  let r;
  try { r = await pickState.onOk($('#pickBody')); }
  catch (e) { snack(e.message || '操作失败', true); return; }
  if (r === false) return;              // 校验未通过 → 保持对话框
  closePick(r);
});
$('#pickBody').addEventListener('click', (e) => {
  if (pickState && pickState.onClick) pickState.onClick(e);
});
pickDlg.addEventListener('closed', () => {
  fsStopDemo();
  if (pickState) { pickState.resolve(null); pickState = null; }
});

/**
 * 目录选择器：手机/平板没有原生文件夹选择器，靠逐级浏览进入。
 * 解析为选中的目录路径；取消返回 null。
 */
async function openFolderPicker({ title = '选择文件夹', start = '', okLabel = '选用此文件夹' } = {}) {
  let cur = start || '';
  let token = 0;
  const load = async (body, p) => {
    const my = ++token;
    body.innerHTML = `
      <div class="browse-path" id="brPath">${p ? esc(p) : '此电脑'}</div>
      <div class="browse-list" id="brList">${emptyState('hourglass_empty', '读取中…')}</div>
      <div class="muted small" id="brHint">选择一个「母文件夹」：它下面每个子文件夹都会成为一部作品。</div>`;
    try {
      const d = await api('/api/browse' + (p ? '?path=' + encodeURIComponent(p) : ''));
      if (my !== token) return;
      cur = d.path || '';
      const hint = $('#brHint', body);
      if (hint) {
        hint.textContent = d.is_root
          ? '选择一个「母文件夹」：它下面每个子文件夹都会成为一部作品。'
          : `当前文件夹内有 ${d.audio_count || 0} 个音频（只统计本级）。若这是母文件夹，直接点“选用此文件夹”。`;
      }
      const rows = [];
      if (!d.is_root) {
        rows.push(`<button class="br" data-go="${esc(d.parent || '')}">
          <md-icon>arrow_upward</md-icon><span class="br-name">上一级</span></button>`);
      }
      rows.push(...(d.dirs || []).map((x) => `<button class="br" data-go="${esc(x.path)}">
        <md-icon>${d.is_root ? 'storage' : 'folder'}</md-icon>
        <span class="br-name">${esc(x.name)}</span></button>`));
      const list = $('#brList', body);
      if (list) {
        list.innerHTML = rows.length ? rows.join('')
          : emptyState('folder_off', '这里没有子文件夹');
      }
    } catch (e) {
      const list = $('#brList', body);
      if (list) list.innerHTML = emptyState('error', '打不开这个文件夹', e.message);
      if (my === token) cur = p;
    }
  };
  return openPick({
    title, okLabel,
    render: (body) => load(body, start || ''),
    onClick: (e) => {
      const b = e.target.closest('[data-go]');
      if (!b) return;
      load($('#pickBody'), b.dataset.go || '');
    },
    onOk: () => {
      if (!cur) { snack('请先进入一个具体文件夹，再点“选用此文件夹”', true); return false; }
      return cur;
    },
  });
}

/* ===================== 复用的片段 ===================== */
function listItem({ icon, primary, supporting = '', trailing = 'chevron_right', nav = '', act = '', extra = '' }) {
  return `<button class="list-item" ${nav ? `data-nav="${esc(nav)}"` : ''} ${act ? `data-act="${esc(act)}"` : ''}>
    <md-ripple></md-ripple>
    <span class="leading"><md-icon>${esc(icon)}</md-icon></span>
    <span class="texts">
      <span class="primary">${esc(primary)}</span>
      ${supporting ? `<span class="supporting">${esc(supporting)}</span>` : ''}
    </span>
    ${extra}
    ${trailing ? `<md-icon class="trailing">${esc(trailing)}</md-icon>` : ''}
  </button>`;
}

function emptyState(icon, title, text = '') {
  return `<div class="empty-state">
    <md-icon>${esc(icon)}</md-icon>
    <div class="t">${esc(title)}</div>
    ${text ? `<div class="muted small">${esc(text)}</div>` : ''}
  </div>`;
}

function thumbHTML(cover, name) {
  if (cover) {
    return `<span class="thumb"><img src="/api/thumb?path=${encodeURIComponent(cover)}&size=96"
      alt="" style="width:100%;height:100%;object-fit:cover" loading="lazy"></span>`;
  }
  return `<span class="thumb"><md-icon>music_note</md-icon></span>`;
}

/* ===================== 导航 / 路由 ===================== */
const ROUTE_META = {
  play:      { title: '播放',  rail: 'play' },
  translate: { title: '翻译',  rail: 'translate' },
  autotrans: { title: 'AI自动翻译', rail: 'autotrans' },
  favorite:  { title: '收藏',  rail: 'favorite' },
  settings:  { title: '设置',  rail: 'settings' },
};
const viewport = $('#viewport');
const pages = new Map();
const stack = [];          // [{key, spec}]
const builtOnce = new Set();   // 已经执行过 build 的页面 key
let animating = false;

function registerStaticPages() {
  $$('.page[data-key]').forEach((el) => pages.set(el.dataset.key, el));
}

function currentPageEl() {
  return stack.length ? pages.get(stack[stack.length - 1].key) : null;
}

function setTopbar() {
  const top = stack[stack.length - 1];
  if (!top) return;
  $('#topbarTitle').textContent = top.spec.title || ROUTE_META[top.key]?.title || '播放';
  const isRoot = stack.length <= 1;
  $('#btnMenu').innerHTML = `<md-icon>${isRoot ? 'menu' : 'arrow_back'}</md-icon>`;
  $('#btnMenu').setAttribute('aria-label', isRoot ? '展开或折叠导航栏' : '返回');
  // 侧边导航栏选中态跟随最底层路由
  const railRoute = stack[0].spec.rail || ROUTE_META[stack[0].key]?.rail || stack[0].key;
  $$('.rail-item').forEach((b) => b.classList.toggle('selected', b.dataset.route === railRoute));
  // 窄屏底部导航栏同步同一选中态
  $$('.nav-item').forEach((b) => b.classList.toggle('selected', b.dataset.route === railRoute));
}

/* from：显式指定“正在离开”的页面元素。
   调用方若在本函数之前已经改写了 stack，必须把旧页面元素通过 from 传进来，
   否则 currentPageEl() 会返回新页面自身，导致 prev !== el 判断恒假、
   旧页面永远不会被移除 .active（会与后续页面按 DOM 顺序互相覆盖）。 */
function showPage(key, spec, { direction = 'forward', from } = {}) {
  let el = pages.get(key);
  if (!el) {
    el = document.createElement('section');
    el.className = 'page';
    el.dataset.key = key;
    viewport.appendChild(el);
    pages.set(key, el);
    spec.build(el);
    builtOnce.add(key);
  } else if (spec.refresh || !builtOnce.has(key)) {
    /* 静态页面在 registerStaticPages() 中已预先注册，此处 el 必然存在。
       若只依赖 !el 判断，静态页面的 build 将永远不会执行（设置页/翻译页会空白），
       因此这里补一个“首次进入必定构建”的条件；后续进入仍只在 refresh 时重建，
       以保留翻译页的任务进度与设置页未保存的编辑。 */
    spec.build(el);
    builtOnce.add(key);
  }
  const prev = from === undefined ? currentPageEl() : from;
  const inCls = direction === 'back' ? 'anim-in-left' : 'anim-in-right';
  const outCls = direction === 'back' ? 'anim-out-right' : 'anim-out-left';
  el.classList.remove('anim-in-left', 'anim-in-right', 'anim-out-left', 'anim-out-right');
  if (prev && prev !== el) {
    prev.classList.remove('active');
    prev.classList.add(outCls);
    setTimeout(() => prev.classList.remove(outCls), 400);
  }
  el.classList.add('active', inCls);
  setTimeout(() => el.classList.remove(inCls), 400);
  animating = true;
  setTimeout(() => { animating = false; onPageScrolled(); }, 380);
  return el;
}

function goRoot(key, spec) {
  if (stack.length === 1 && stack[0].key === key) {
    // 已在该页：重新载入内容
    spec.refresh = true;
    showPage(key, spec, { direction: 'forward' });
    stack[0].spec = spec;
    setTopbar(); bindScrolled(elScroll());
    return;
  }
  const prevEl = currentPageEl();   // 必须在改写 stack 之前取
  stack.length = 0;
  stack.push({ key, spec });
  showPage(key, spec, { direction: 'forward', from: prevEl });
  setTopbar();
  const el = pages.get(key);
  bindScrolled(el && el.querySelector('.page-inner'));
  if (spec.after) spec.after(el);
}

function push(key, spec) {
  const prevEl = currentPageEl();   // 必须在 push 之前取
  stack.push({ key, spec });
  showPage(key, spec, { direction: 'forward', from: prevEl });
  setTopbar();
  bindScrolled(elScroll());
  if (spec.after) spec.after(pages.get(key));
}

function back() {
  if (stack.length <= 1) return;
  const leaving = stack.pop();
  const leavingEl = pages.get(leaving.key);   // 正在离开的页面元素
  const top = stack[stack.length - 1];
  showPage(top.key, { ...top.spec, refresh: false }, { direction: 'back', from: leavingEl });
  setTopbar();
  bindScrolled(elScroll());
}

function elScroll() {
  const el = currentPageEl();
  return el ? el.querySelector('.page-inner') : null;
}

/* 顶栏滚动状态 */
let scrolledBound = null;
function onPageScrolled() {
  const inner = elScroll();
  $('#topbar').classList.toggle('scrolled', !!(inner && inner.scrollTop > 4));
}
function bindScrolled(inner) {
  if (scrolledBound) scrolledBound.removeEventListener('scroll', onPageScrolled);
  scrolledBound = inner;
  if (inner) inner.addEventListener('scroll', onPageScrolled, { passive: true });
  onPageScrolled();
}

/* 侧边导航栏展开 / 折叠 */
function toggleRail() {
  $('#app').classList.toggle('rail-expanded');
  try { localStorage.setItem('railExpanded', $('#app').classList.contains('rail-expanded') ? '1' : '0'); } catch (e) {}
}

/* ===================== 顶栏“更多”菜单 ===================== */
let moreMenu = null;
function showMoreMenu(items) {
  if (moreMenu) { moreMenu.remove(); moreMenu = null; }
  if (!items.length) return;
  moreMenu = document.createElement('md-menu');
  moreMenu.anchorElement = document.getElementById('btnMore');
  moreMenu.innerHTML = items.map((it, i) =>
    `<md-menu-item ${it.disabled ? 'disabled' : ''} data-mi="${i}">
       <div slot="headline">${esc(it.label)}</div>
     </md-menu-item>`).join('');
  document.body.appendChild(moreMenu);
  moreMenu.addEventListener('click', (e) => {
    const mi = e.target.closest('md-menu-item');
    if (!mi || mi.hasAttribute('disabled')) return;
    const it = items[+mi.dataset.mi];
    moreMenu.open = false;
    if (it && it.run) it.run();
  });
  moreMenu.addEventListener('closed', () => {
    if (moreMenu) { moreMenu.remove(); moreMenu = null; }
  });
  requestAnimationFrame(() => { moreMenu.open = true; });
}

/* ===================== 全局信息 ===================== */
const state = { info: null, settings: {}, files: [], lrcMap: {}, poll: null,
                works: [], libraryRoot: '', libraryRoots: [], libraryRelink: [] };

async function loadInfo() {
  state.info = await api('/api/info');
  state.settings = state.info.settings || {};
  renderRailStatus();
}

function renderRailStatus() {
  const i = state.info || {};
  const foot = $('#railFoot');
  const llm = i.local_llm || {};
  const dot = (ok) => `<span class="dot ${ok ? 'ok' : 'warn'}"></span>`;
  const hasMlx = !!(i.mlx_whisper && i.apple_silicon);
  const gpuOk = !!(i.cuda || hasMlx);
  const gpuLabel = hasMlx ? 'Apple GPU' : (i.cuda ? 'CUDA' : 'CPU');
  const gpuTitle = hasMlx ? 'Apple Silicon MLX GPU 加速可用' : (i.cuda ? 'CUDA 可用' : '仅 CPU 推理');
  foot.innerHTML = `
    <div class="rail-status" title="FFmpeg">
      ${dot(i.ffmpeg)}<md-icon style="font-size:16px">movie</md-icon><span>FFmpeg</span></div>
    <div class="rail-status" title="${gpuTitle}">
      ${dot(gpuOk)}<md-icon style="font-size:16px">memory</md-icon><span>${gpuLabel}</span></div>
    <div class="rail-status" title="${llm.running ? 'Ollama 运行中' : (llm.installed ? 'Ollama 已就绪（按需启动）' : 'Ollama 未安装')}">
      ${dot(llm.running || llm.installed)}<md-icon style="font-size:16px">smart_toy</md-icon><span>Qwen</span></div>`;
}

/* ===================== 侧边栏：翻译进度 ===================== */
/* 「一键翻译 / 批量翻译」是长时间后台任务，用户切到别的页面就看不着进度了。
   这里把 /api/oneshot/status 的关键字段常驻在侧边栏底部：
     运行中 → 圆环进度 + 已完成数 + 当前文件（运行中 2 秒刷新）
     空闲/完成/停止 → 一行简短状态（空闲时 15 秒刷新，几乎不占资源）
   点击整块 → 直接进「一键翻译」页看详情。 */
const RP = { timer: null, last: null };

function renderRailProgress(d) {
  const el = $('#railProgress');
  if (!el) return;
  const running = !!(d && d.running);
  const phase = (d && d.phase) || 'idle';
  const total = (d && (d.job_total || d.total)) || 0;
  const done = (d && d.progress) || 0;
  const pct = total ? Math.min(100, Math.round((done * 100) / total))
                    : (phase === 'done' ? 100 : 0);

  el.style.setProperty('--p', String(pct));
  el.classList.toggle('active', running);
  el.classList.toggle('done', !running && phase === 'done');
  el.classList.toggle('is-idle', !running && !total);

  $('#rpPct', el).textContent = pct + '%';
  let title = '翻译空闲';
  let sub = '点击查看';
  let cur = '';
  if (running) {
    title = phase === 'collect' ? '扫描作品库'
          : phase === 'title'   ? '翻译标题'
          : (phase === 'run' && d.queued) ? '排队中' : '翻译中';
    sub = total ? `${done} / ${total}` : '准备中…';
    cur = ((d.current || '').split(/[\\/]/).pop() || '');
    if (phase === 'title' && d.note) cur = d.note;
  } else if (phase === 'done') {
    title = '翻译完成';
    sub = total ? `${done} / ${total}` : '全部完成';
  } else if (phase === 'stopped') {
    title = '已停止';
    sub = total ? `${done} / ${total}` : '已停止';
  } else if (phase === 'error') {
    title = '出错了';
    sub = '点击查看';
  } else if (d && d.note) {
    sub = d.note;
  }
  $('#rpTitle', el).textContent = title;
  $('#rpSub', el).textContent = sub;
  $('#rpCur', el).textContent = cur;
  el.title = [title, sub, cur].filter(Boolean).join(' · ');

  // 手机端（窄屏没有侧边栏）：把进度画成底部导航栏顶上的一条细线
  const rs = document.documentElement.style;
  let frac = total ? (done / total) : (phase === 'done' ? 1 : 0);
  // 刚开跑（进度还是 0）时也给一小段可见的线，否则窄屏上看不出「有任务在跑」
  if (running && frac < 0.08) frac = 0.08;
  rs.setProperty('--os-frac', frac.toFixed(4));
  rs.setProperty('--os-on', running ? '1' : '0');
}

async function pollRailProgress() {
  if (RP.timer) { clearTimeout(RP.timer); RP.timer = null; }
  let d = null;
  try { d = await api('/api/oneshot/status'); } catch (e) { /* 服务暂时不可用：保持上次显示 */ }
  if (d) {
    const was = !!(RP.last && RP.last.running);
    // 任务刚好在这一刻结束 → 提示一次（若用户就停在一键翻译页，那边自己会提示）
    if (was && !d.running && !pages.get('oneshot')) {
      const t = d.job_total || d.total || 0;
      if (d.phase === 'done') snack(`一键翻译完成：${d.progress || 0} / ${t}`);
      else if (d.phase === 'stopped') snack('一键翻译已停止');
    }
    RP.last = d;
    renderRailProgress(d);
  }
  RP.timer = setTimeout(pollRailProgress, (d && d.running) ? 2000 : 15000);
}

/* ===================== 页面：播放（首页） ===================== */
function buildPlay(el) {
  /* 首页骨架已在 index.html 中，这里只做数据注入 */
}

async function refreshPlay() {
  const page = pages.get('play');
  if (!page) return;
  await refreshWorks(page);
  try {
    const d = await api('/api/library');
    $('#subAll', page).textContent = d.total ? `共 ${d.total} 个音频` : '媒体库为空';
    $('#subStar', page).textContent = d.starred ? `${d.starred} 个已加星标` : '还没有加星标的内容';

    const slot = $('[data-slot="collections"]', page) || $('#collectionsList');
    const cols = (await api('/api/collections')).items || [];
    slot.innerHTML = cols.length
      ? cols.map((c) => listItem({
          icon: 'queue_music', primary: c.name,
          supporting: c.count ? `${c.count} 项` : '空列表',
          nav: 'collection:' + c.id,
        })).join('')
      : emptyState('playlist_add', '还没有播放列表', '点击右下角按钮新建一个');
    if (!cols.length) slot.classList.remove('m3-list');

    const recent = (d.items || []).slice(-4).reverse();
    const rs = $('#recentList', page);
    if (!rs) return;
    rs.innerHTML = recent.length
      ? recent.map((it) => listItem({
          icon: 'audiotrack', primary: it.name,
          supporting: !it.exists ? '文件已移动或删除'
            : (it.work ? '来自 ' + it.work : '点击查看详情'),
          trailing: '', nav: 'media:' + encodeURIComponent(it.audio),
        })).join('')
      : emptyState('library_music', '媒体库为空', '在“翻译”页处理音频后会自动加入');
    if (!recent.length) rs.classList.remove('m3-list');
  } catch (e) {
    snack('加载媒体库失败：' + e.message, true);
  }
}

/* =====================================================================
   作品库：指定一个「母文件夹」，其下每一个一级子文件夹 = 一部作品；
   作品内容递归扫描，封面取子文件夹内图片（可自行更换）。
   ===================================================================== */
function workCardHTML(w) {
  const s = w.summary || {};
  const badges = [];
  if (s.kind === 'audio') {
    const done = s.tracks > 0 && s.ready >= s.tracks;
    badges.push(`<span class="wc-badge${done ? ' done' : ''}"><md-icon>${
      done ? 'subtitles' : 'graphic_eq'}</md-icon>${
      done ? `已配字幕 ${s.ready}/${s.tracks}`
           : `音轨 ${s.tracks}${s.ready ? ' · 字幕 ' + s.ready : ''}`}</span>`);
  } else if (s.kind === 'video') {
    badges.push(`<span class="wc-badge"><md-icon>movie</md-icon>视频 ${
      s.video_tracks || s.videos}</span>`);
  } else {
    badges.push('<span class="wc-badge"><md-icon>folder_off</md-icon>空作品</span>');
  }
  /* 「目录已移走」= 文件夹被改名/挪走了。旧记录还能救回来（历史、已配字幕、
     用户改的名字和封面都在），所以这里不放死的提示徽标，而是给一个**可点的接回入口**。
     按钮必须带 data-relink 并排在 data-nav 之前处理，否则点它只会跳进详情页。 */
  if (w.progress && w.progress.played > 0) {
    const pr = w.progress;
    if (pr.finished) {
      badges.push('<span class="wc-badge prog-done"><md-icon>check_circle</md-icon>已听完</span>');
    } else if (pr.total > 0) {
      badges.push(`<span class="wc-badge prog"><md-icon>history</md-icon>已听 ${pr.played}/${pr.total}</span>`);
    } else if (pr.last_position > 0) {
      badges.push(`<span class="wc-badge prog"><md-icon>history</md-icon>${fmtTime(pr.last_position)}</span>`);
    }
  }
  if (!w.exists) {
    const isVol = /^\/Volumes\//.test(w.folder || '');
    badges.push(`<button class="wc-badge relink" data-relink="${esc(w.folder)}"
      data-relink-name="${esc(w.name || '')}" title="${isVol ? '该作品位于未挂载的磁盘/NAS，请先在访达连接磁盘或点击接回新目录' : '这个目录已经不在了，点这里接回改名后的新目录'}">
      <md-icon>link_off</md-icon>${isVol ? '磁盘未挂载' : '目录已移走 · 接回'}</button>`);
  }
  return `<div class="work-card${w.exists ? '' : ' miss'}" data-nav="work:${encodeURIComponent(w.folder)}">
    <md-ripple></md-ripple>
    <div class="wc-cover">
      <md-icon class="ph">music_note</md-icon>
      <img src="${workCoverUrl(w.folder, 320, _SCAN_STALE.has(w.folder) ? Date.now() : undefined)}" alt="" loading="lazy" onerror="this.remove()">
      <div class="wc-badges">${badges.join('')}</div>
      <md-icon-button class="wc-star" data-wstar="${esc(w.folder)}"
        data-wstate="${w.starred ? 1 : 0}" aria-label="切换作品星标">
        <md-icon>${w.starred ? 'star' : 'star_border'}</md-icon>
      </md-icon-button>
    </div>
    <div class="wc-body">
      <div class="wc-name">${esc(w.name)}</div>
      <div class="wc-meta">${s.files || 0} 个文件 · ${esc(s.size_text || '0 B')}</div>
    </div>
  </div>`;
}

/* ===================== 作品库：多个母文件夹，每组可折叠 =====================
   一个母文件夹 = 界面上一组；组名默认取目录名，可自定义；
   折叠状态存服务端（桌面版与手机网页版共享同一份）。 */
const rootCollapsed = new Map();      // path -> bool
const rootMeta = new Map();           // path -> 分组元数据

function rootGroupHTML(g) {
  const collapsed = !!rootCollapsed.get(g.path);
  const name = esc(g.display || dirName(g.path) || g.path);
  const miss = (g.missing || []).length;
  const isUnmountedVol = !g.exists && /^\/Volumes\//.test(g.path || '');
  const volName = isUnmountedVol ? (g.path.split('/').slice(0, 3).join('/')) : '';
  const badge = g.exists
    ? `${g.count} 部`
    : (isUnmountedVol ? '磁盘未挂载' : '目录已移走');
  const sub = g.exists && g.subdirs !== g.count
    ? `<span class="rg-sub">子文件夹 ${g.subdirs}</span>` : '';
  /* 由别的母文件夹提升出来的分组：标明它属于哪个社团，避免看着像平级 */
  const parentTag = g.parent
    ? `<span class="rg-parent">在 ${esc(g.parent)} 下</span>` : '';
  /* 空分组（子目录都已各自成为母文件夹）：说明一下，免得以为出错了 */
  const emptyRow = (g.exists && !(g.works || []).length)
    ? `<div class="rg-empty"><md-icon>folder_open</md-icon>
        <span>这个母文件夹下没有作品${g.subdirs
          ? ' —— 它的子文件夹都已各自成为母文件夹，用不上的话可以移除它' : ''}</span></div>`
    : '';
  return `<section class="root-group${collapsed ? ' collapsed' : ''}"
      data-root="${esc(g.path)}">
    <div class="rg-head">
      <button class="rg-toggle" data-rg="${esc(g.path)}"
        aria-expanded="${collapsed ? 'false' : 'true'}" aria-label="折叠或展开">
        <md-icon class="rg-chev">expand_more</md-icon>
        <span class="rg-name">${name}</span>
        <span class="rg-count${g.exists ? '' : ' warn'}">${badge}</span>
        ${sub}
        ${parentTag}
      </button>
      <span class="rg-path" title="${esc(g.path)}">${esc(g.path)}</span>
      <md-icon-button data-rgmenu="${esc(g.path)}" aria-label="母文件夹操作">
        <md-icon>more_vert</md-icon>
      </md-icon-button>
    </div>
    ${isUnmountedVol ? `<div class="rg-warn"><md-icon>cloud_off</md-icon>
        <span>外置/NAS 磁盘未挂载（${esc(volName)}），请先在访达连接 NAS 后点击「重新扫描」</span>
      </div>` : (miss ? `<div class="rg-warn"><md-icon>link_off</md-icon>
        <span>有 ${miss} 部作品的目录已移走（多半是文件夹被重命名或移动）</span>
        <button class="text-action" data-relinkroot="${esc(g.path)}">一键接回</button>
      </div>` : '')}
    ${emptyRow}
    <div class="works-grid">${(g.works || []).map(workCardHTML).join('')}</div>
  </section>`;
}

function renderWorks(page, data) {
  const grid = $('#worksGrid', page);
  const empty = $('#worksEmpty', page);
  const bar = $('#libBar', page);
  if (!grid || !empty || !bar) return;
  const groups = data.roots || [];
  const works = data.works || [];

  /* 同步折叠状态（服务端为准） */
  groups.forEach((g) => rootCollapsed.set(g.path, !!g.collapsed));
  rootMeta.clear();
  groups.forEach((g) => rootMeta.set(g.path, g));

  bar.hidden = !groups.length;
  if (groups.length) {
    const total = groups.reduce((n, g) => n + (g.count || 0), 0);
    const p = $('#libRootPath', page);
    if (groups.length === 1) {
      /* 单个母文件夹：直接显示路径。CSS 用 direction:rtl 让长路径露出结尾 */
      p.textContent = groups[0].path;
      p.style.direction = 'rtl';
    } else {
      /* 多个母文件夹：这里只显示概要；rtl 会把「3 个母文件夹」重排成
         「个母文件夹 3」，所以概要用正常方向 */
      p.textContent = `${groups.length} 个母文件夹`;
      p.style.direction = 'ltr';
    }
    p.title = groups.map((g) => g.path).join('\n');
    const cnt = $('#libRootCount', page);
    if (cnt) cnt.textContent = `共 ${total} 部作品`;
    $('#btnImportRoot', page).textContent = '添加母文件夹';
  } else {
    $('#btnImportRoot', page).textContent = '添加母文件夹';
    const cnt = $('#libRootCount', page);
    if (cnt) cnt.textContent = '';
  }

  if (!works.length) {
    grid.innerHTML = '';
    empty.innerHTML = groups.length
      ? emptyState('folder_open', '这些母文件夹下还没有子文件夹',
          '把每一部作品放成一个子文件夹，再点“重新扫描”')
      : emptyState('create_new_folder', '还没有作品库',
          '指定一个母文件夹，里面的每个子文件夹都会被当成一部作品；可以加多个母文件夹');
    return;
  }
  empty.innerHTML = '';
  /* 有母文件夹分组就按组渲染；只剩散落作品时退回平铺 */
  if (groups.length) {
    grid.className = 'roots-wrap';
    grid.innerHTML = groups.map(rootGroupHTML).join('')
      + orphanGroupHTML(data);
  } else {
    grid.className = 'works-grid';
    grid.innerHTML = works.map(workCardHTML).join('');
  }
}

/* 不属于任何母文件夹的散落作品（母文件夹被移除但保留了记录） */
function orphanGroupHTML(data) {
  const known = new Set((data.roots || []).map((g) => g.path));
  const orphan = (data.works || []).filter((w) => !known.has(w.root || ''));
  if (!orphan.length) return '';
  return `<section class="root-group">
    <div class="rg-head">
      <span class="rg-toggle static">
        <md-icon class="rg-chev">expand_more</md-icon>
        <span class="rg-name">未归类作品</span>
        <span class="rg-count">${orphan.length} 部</span>
      </span>
      <span class="rg-path">原先的母文件夹已不在作品库中</span>
    </div>
    <div class="works-grid">${orphan.map(workCardHTML).join('')}</div>
  </section>`;
}

async function refreshWorks(page) {
  page = page || pages.get('play');
  if (!page) return;
  if (!$('#worksGrid', page)) return;
  try {
    const d = await api('/api/library/roots');
    state.works = d.works || [];
    state.libraryRoots = d.roots || [];
    state.libraryRoot = d.root || '';
    /* 「目录已移走」的自动接回预演结果（服务端算好，界面直接用来填候选） */
    state.libraryRelink = d.relink || [];
    renderWorks(page, d);
  } catch (e) {
    $('#worksEmpty', page).innerHTML = emptyState('error', '作品库加载失败', e.message);
  }
}

/* 折叠 / 展开一组母文件夹（本地立即生效，再写回服务端） */
async function toggleRootGroup(path, el) {
  const now = !rootCollapsed.get(path);
  rootCollapsed.set(path, now);
  const group = el && el.closest ? el.closest('.root-group') : null;
  if (group) group.classList.toggle('collapsed', now);
  if (el && el.setAttribute) el.setAttribute('aria-expanded', now ? 'false' : 'true');
  try {
    await postJSON('/api/library/roots/collapse', { path, collapsed: now });
  } catch (e) { /* 存不上也不影响本次浏览 */ }
}

/* 添加母文件夹 → 立即扫描其中所有一级子文件夹并导入为作品 */
async function importRootFolder() {
  let start = state.libraryRoot || (state.info && state.info.browse_start) || '';
  /* 桌面版优先弹系统文件夹选择框；浏览器里没有这个能力，改用逐级浏览 */
  let folder = await pickFolderNative(start);
  if (folder === undefined) {
    folder = await openFolderPicker({ title: '选择母文件夹', start });
  }
  if (!folder) return;
  try {
    const r = await postJSON('/api/library/roots/add', { path: folder });
    snack(`已添加母文件夹：识别到 ${r.subdirs} 个子文件夹` +
      (r.new ? '' : '（该文件夹已在作品库中）') +
      `，作品库共 ${r.total} 部`);
    _SCAN_STALE.clear();
    await refreshPlay();
  } catch (e) {
    snack('添加失败：' + e.message, true);
  }
}

async function rescanLibrary(path) {
  try {
    const r = await postJSON('/api/library/roots/rescan', path ? { path } : {});
    const miss = (r.missing || []).length;
    const n = (r.relinked || []).length;
    const left = (r.relink_notes || []).length;
    snack(`扫描完成：新增 ${r.added} 部` + (path ? '' : `，共 ${r.roots} 个母文件夹`) +
      (n ? `，已接回改名的 ${n} 部` : '') +
      /* 接不回的要说清「还剩几部」，否则用户以为已经全好了 */
      (left ? `，还有 ${left} 部需要手动指定目录`
            : (miss ? `，${miss} 部目录已移走` : '')));
    _SCAN_STALE.clear();
    _SCAN_STALE.clear();
    await refreshPlay();
  } catch (e) {
    snack('重新扫描失败：' + e.message, true);
  }
}

/* ===================== 目录改名后的「接回」=====================
   在资源管理器里重命名了作品文件夹 → 库里的记录指着旧路径，界面显示
   「目录已移走」、已配字幕数归零、一键翻译认不出成品（会整部重做）。

   服务端能按「名字 + 内容」猜出新目录，但**最终由用户确认**：
   GET  预演 → 列候选
   POST 执行 → 真正改库（旧记录保留 id，星标/名字/封面都不丢）
   ===================================================================== */
const RELINK_WHY = {
  content_only: '内容高度吻合，但名字完全不同 —— 可能只是同名内容的另一部作品',
  none: '',
};

/* 候选下拉里每一项的后缀标注。后台 `_relink_cand_list()` 会给 tag：
   suggest=内容推荐 / exact=名字归一键全等 / similar=名字部分像 /
   taken=该目录已被另一条记录占用（接回会把两条记录合并） / other=其余 */
const RELINK_TAG = {
  suggest: '（内容推荐）',
  exact: '（名字完全一致）',
  similar: '',
  taken: '（已被另一条记录占用）',
  other: '',
};

function relinkTagText(tag) {
  return RELINK_TAG[tag] || '';
}

function relinkReasonText(n) {
  const w = (n.why || []).filter(Boolean);
  if (n.reason === 'content_only') return RELINK_WHY.content_only;
  return w.length ? w.join('；') : '没找到名字或内容对得上的新目录';
}

/**
 * 打开「接回目录」对话框。
 * @param {string} folder 旧目录（作品记录里指的路径）
 * @param {object} hint   预演时已知的候选（后台 /api/library/roots 已经算过一遍，
 *                        直接用，避免每点一次都去 NAS 上重新扫一遍目录）
 */
async function relinkWork(folder, hint) {
  hint = hint || {};
  /* ⚠️ `plans` 形态的 hint **没有** `candidates` 字段（那是 `notes` 才有的）。
     `/api/library/relink?root=` 与 `/api/library/roots` 的预演结果都是 plans，
     直接拿来当 hint 会让下拉变成空 —— 后台明明已经自动认出新目录，
     用户界面上却一个都选不到，只能手打路径。实测 2026-11-19 踩到。
     这里统一把 `new` 补成一行「内容推荐」候选。 */
  if (hint.new && !(hint.candidates || []).length) {
    hint = Object.assign({}, hint, {
      suggest: hint.new,
      candidates: [{ name: hint.new_name || dirName(hint.new),
                     path: hint.new, tag: 'suggest' }],
    });
  }
  let picked = hint.suggest || '';
  const cands = hint.candidates || [];
  const opts = cands.map((c) => {
    const tag = relinkTagText(c.tag);
    return `<option value="${esc(c.path)}"${c.path === picked ? ' selected' : ''}>${
      esc(c.name)}${tag}</option>`;
  }).join('');
  const ok = await openDialog({
    title: '接回改名后的目录',
    okLabel: '接回',
    body: `<div class="muted small" style="margin-bottom:10px">
        这个作品原来指向：<br><code>${esc(folder)}</code><br>
        目录已经不在了。选一个改名后的新目录，历史记录、已配字幕、你改过的名字和封面都会跟过去。
      </div>
      ${opts ? `<md-outlined-select id="rlSel" label="新目录" style="width:100%"
          value="${esc(picked)}">${opts}</md-outlined-select>` : ''}
      <md-outlined-text-field id="rlPath" label="或直接填新目录路径"
        value="${esc(picked)}" style="width:100%;margin-top:12px"
        supporting-text="选好后点「接回」；目录名对得上才能确保是同一条作品"></md-outlined-text-field>
      ${hint.reason === 'content_only' ? `<div class="muted small" style="margin-top:10px">
        ⚠️ ${esc(RELINK_WHY.content_only)}</div>` : ''}
      ${(hint.why || []).some(Boolean) ? `<div class="muted small"
        style="margin-top:10px">${esc(relinkReasonText(hint))}</div>` : ''}
      ${!opts && hint.reason !== 'content_only' ? `<div class="muted small"
        style="margin-top:10px">这个母文件夹下已经没有能对上的文件夹了。如果你刚才是把目录
        <b>改名</b>，建议先回到作品库页点一下「重新扫描」，再回来操作；
        如果目录确实被删掉了，可以点下面的「移除这条记录」把它从作品库摘掉（不动磁盘文件）。</div>
        <div style="text-align:right;margin-top:10px">
          <md-text-button id="rlForget">移除这条记录</md-text-button>
        </div>` : ''}`,
    onOk: async (body) => {
      const sel = $('#rlSel', body);
      const txt = $('#rlPath', body);
      /* 下拉与输入框同步：用户点下拉 → 回填输入框；手动输入 → 以输入框为准 */
      const p = ((txt && txt.value) || (sel && sel.value) || '').trim();
      if (!p) { snack('请先选择或填写新目录', true); return false; }
      try {
        const r = await postJSON('/api/library/relink', { path: folder, new_path: p });
        const st = r.stat || {};
        const kept = (st.history_kept || 0) + (st.playlist_kept || 0)
          + (st.collection_items_kept || 0);
        let msg = r.already ? '已经指向这个目录了'
          : `已接回「${dirName(p)}」` + (st.history
              ? `，顺带修好 ${st.history} 条历史记录` : '');
        /* 目标位置上已经有同名音轨的记录了 —— 那条保留、旧的丢弃。
           必须说出来：用户会以为「接回」= 什么都没丢。 */
        if (kept) msg += `（有 ${kept} 条同名音轨的历史已被目标目录里原有的记录取代）`;
        if ((st.errors || []).length) {
          snack(msg + '；但历史路径改写失败，详情见日志', true);
        } else {
          snack(msg);
        }
        _SCAN_STALE.clear();
        await refreshPlay();
        return true;
      } catch (e) {
        snack('接回失败：' + e.message, true);
        return false;
      }
    },
  });
  /* 下拉改动 → 回填输入框（openDialog 的 onOk 只在点「接回」时跑，
     这里挂一次性的监听，对话框关掉后 DOM 一并销毁，不会累积） */
  const sel = $('#rlSel', $('#dlgBody'));
  if (sel) {
    sel.addEventListener('change', () => {
      const t = $('#rlPath', $('#dlgBody'));
      if (t) t.value = sel.value;
    });
  }
  /* 「移除这条记录」按钮（接回对话框里，只在没候选时出现）。
     openDialog 的 onOk 只处理「接回」，这个按钮自己走一遍确认再关框。 */
  const forget = $('#rlForget', $('#dlgBody'));
  if (forget) {
    forget.addEventListener('click', async () => {
      const yes = await confirmDialog('移除这条记录？',
        '这个目录在磁盘上已经不在了，没有可接回的新目录。移除只会删掉作品库里的这条记录，' +
        '不会动磁盘上的任何文件。若以后把目录恢复了，重新扫描就能再登记回来。');
      if (!yes) return;
      try {
        await postJSON('/api/work/remove', { folders: [folder] });
        snack('已移除这条记录');
        try { dlg.close(); } catch (e) { /* 已关就不管 */ }
        _SCAN_STALE.clear();
        await refreshPlay();
      } catch (e) { snack('移除失败：' + e.message, true); }
    });
  }
  return ok;
}

/** 某个母文件夹下自动匹配到的接回方案（`/api/library/roots` 已预演过） */
function relinkPlansFor(rootPath) {
  return (state.libraryRelink || []).filter((p) => p.new && p.root === rootPath);
}

/**
 * 现场取候选再开框（缓存里没有这条孤儿时用）。
 *
 * 为什么需要：`state.libraryRelink` 是 `/api/library/roots` 那一次的预演结果。
 * 用户「改完文件夹名立刻点卡片」时，那份预演是在改名**之前**算的，
 * 里面根本没有这个孤儿 → 对话框空着候选、还误说「音轨被删掉了」。
 * 这里补一次针对单条的现场预演（后端 `only` 分支，只对一个目录做 I/O，不贵）。
 */
async function relinkWorkLive(old) {
  let hint = {};
  try {
    const r = await api('/api/library/relink?only=' + encodeURIComponent(old));
    /* plans 形态的 hint 由 `relinkWork()` 自己补候选，这里原样传就行 */
    hint = (r.plans || []).find((p) => p.old === old)
      || (r.notes || []).find((n) => n.old === old)
      || {};
  } catch (e) {
    hint = {};
  }
  await relinkWork(old, hint);
}

async function relinkRoot(rootPath) {
  let plans = relinkPlansFor(rootPath);
  if (!plans.length) {
    /* 预演结果可能过期（用户刚改的名）：现场再算一次 */
    try {
      const d = await api('/api/library/relink?root=' + encodeURIComponent(rootPath));
      plans = d.plans || [];
      if (!plans.length) {
        snack('没有自动认出来的改名目录，请点卡片上的「接回」手动指定', true);
        return;
      }
    } catch (e) { snack('预演失败：' + e.message, true); return; }
  }
  const rows = plans.map((p) => `<div class="rl-row">
      <md-icon>drive_file_rename_outline</md-icon>
      <div class="rl-text">
        <div class="rl-old">${esc(p.old_name)}</div>
        <div class="rl-new"><md-icon>subdirectory_arrow_right</md-icon>${esc(p.new_name)}</div>
      </div></div>`).join('');
  await openDialog({
    title: `接回 ${plans.length} 部改名的作品`,
    okLabel: '全部接回',
    body: `<div class="muted small" style="margin-bottom:10px">
        下面这些作品在磁盘上换了名字，按「名字 + 音轨内容」核对上了新目录。
        接回后历史记录和已配字幕都会恢复，不会重新跑识别。</div>
      <div class="rl-list">${rows}</div>`,
    onOk: async () => {
      try {
        const r = await postJSON('/api/library/relink', { root: rootPath });
        const st = r.stat || {};
        const kept = (st.history_kept || 0) + (st.playlist_kept || 0)
          + (st.collection_items_kept || 0);
        let msg = `已接回 ${st.moved || 0} 部` +
          (st.merged ? `（另合并 ${st.merged} 部）` : '') +
          (st.history ? `，修好 ${st.history} 条历史记录` : '');
        if (kept) msg += `（${kept} 条同名音轨已被目标目录原有记录取代）`;
        snack(msg, (st.errors || []).length > 0);
        _SCAN_STALE.clear();
        await refreshPlay();
        return true;
      } catch (e) { snack('接回失败：' + e.message, true); return false; }
    },
  });
}

/** 应用内重命名作品的磁盘文件夹（改名后记录跟着搬，不会变成孤儿） */
async function renameWorkFolder(folder, name) {
  await openDialog({
    title: '重命名作品文件夹', okLabel: '重命名',
    body: `<md-outlined-text-field id="rwName" label="文件夹名" style="width:100%"
             value="${esc(name || dirName(folder))}"></md-outlined-text-field>
           <div class="muted small">会真的改磁盘上的文件夹名，同时把作品库里的路径、
             历史记录一起搬过去。不能带 \\ / : * ? " &lt; &gt; |，也不能借机换位置。</div>`,
    onOk: async (body) => {
      const v = ($('#rwName', body).value || '').trim();
      if (!v) { snack('名字不能为空', true); return false; }
      try {
        const r = await postJSON('/api/work/rename_folder', { folder, name: v });
        snack(r.changed ? `已重命名为「${r.name}」` : '名字没变');
        _SCAN_STALE.clear();
        if (r.changed) {
          /* 详情页的 key 就是路径，路径一变必须换路由，否则还停在旧 key 上 */
          const top = stack[stack.length - 1];
          if (top && top.key === 'work:' + folder) {
            stack.pop();
            openNav('work:' + r.folder);
            return true;
          }
        }
        await refreshPlay();
        return true;
      } catch (e) { snack('重命名失败：' + e.message, true); return false; }
    },
  });
}

async function renameRoot(path) {
  const g = rootMeta.get(path) || {};
  await openDialog({
    title: '重命名母文件夹', okLabel: '保存',
    body: `<md-outlined-text-field id="rgNewName" label="显示名" style="width:100%"
             value="${esc(g.name || '')}"></md-outlined-text-field>
           <div class="muted small">留空就用目录名；只改显示名，不会重命名磁盘上的文件夹。</div>`,
    onOk: async (body) => {
      const name = $('#rgNewName', body).value.trim();
      await postJSON('/api/library/roots/rename', { path, name });
      snack(name ? '已重命名' : '已恢复为目录名');
      await refreshPlay();
      return true;
    },
  });
}

async function removeRoot(path) {
  const g = rootMeta.get(path) || {};
  const ok = await confirmDialog('移除此母文件夹？',
    `「${g.display || dirName(path)}」及其 ${g.count || 0} 部作品会从作品库移除。` +
    '磁盘上的文件夹和文件都不会被删除，之后可以再添加回来。');
  if (!ok) return;
  try {
    await postJSON('/api/library/roots/remove', { path, purge: true });
    snack('已移除母文件夹');
    _SCAN_STALE.clear();
    await refreshPlay();
  } catch (e) { snack('移除失败：' + e.message, true); }
}

async function starWork(folder, on) {
  try {
    await postJSON('/api/work/star', { folder, starred: on });
    snack(on ? '已加入星标' : '已取消星标');
    refreshPlay();
    refreshFavorite();
    const cur = stack[stack.length - 1];
    if (cur && cur.key === 'work:' + folder) loadWork(pages.get(cur.key), folder);
  } catch (e) { snack('操作失败：' + e.message, true); }
}

/* 把一个作品文件夹提升为母文件夹：它里面的每个子文件夹各成为一部作品。

   用于「社团名 / 角色名 / 作品名」这种多层结构 —— 角色名那一层原本会被
   当成一部作品，于是同一角色的十几部作品全混在一条记录里。
   提升后：该层变成一个新的母文件夹分组，组内是按作品分好的卡片；
   原来那条作品记录由子文件夹取代（磁盘文件一律不动）。 */
async function promoteWorkToRoot(folder, name) {
  const label = name || dirName(folder);
  const ok = await confirmDialog(
    '设为母文件夹？',
    `把「${label}」当成母文件夹：它里面的每个子文件夹会各自成为一部作品。`
    + '原来那条作品记录会被这些子文件夹取代，磁盘上的文件不会移动或删除。',
    '设为母文件夹');
  if (!ok) return false;
  try {
    const r = await postJSON('/api/library/roots/promote', { folder });
    snack(`已设为母文件夹：收纳 ${r.subdirs} 部作品`);
    _SCAN_STALE.clear();
    const cur = stack[stack.length - 1];
    if (cur && cur.key === 'work:' + folder) back();
    refreshPlay();
    return true;
  } catch (e) {
    snack('设置失败：' + e.message, true);
    return false;
  }
}

/* ===================== 作品卡片右键 / 长按菜单 =====================
   桌面端右键、手机端长按，都能就地弹出一组操作 —— 其中「设为母文件夹」
   是整理「社团名 / 角色名 / 作品名」多层结构的关键入口。 */
const CTX_ITEMS = Symbol('ctxItems');

function ctxEl() {
  let el = document.getElementById('ctxMenu');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'ctxMenu';
  el.className = 'ctx-menu';
  el.hidden = true;
  document.body.appendChild(el);
  el.addEventListener('click', (e) => {
    const b = e.target.closest('[data-ci]');
    if (!b) return;
    e.stopPropagation();
    const items = el[CTX_ITEMS] || [];
    closeCtxMenu(items[+b.dataset.ci] || null);
  });
  document.addEventListener('click', (e) => {
    if (!el.hidden && !e.target.closest('#ctxMenu')) closeCtxMenu(null);
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !el.hidden) closeCtxMenu(null);
  });
  window.addEventListener('resize', () => closeCtxMenu(null));
  return el;
}

function openCtxMenu(x, y, items) {
  const el = ctxEl();
  el[CTX_ITEMS] = items;
  el.innerHTML = items.map((it, i) =>
    `<button class="ctx-item" data-ci="${i}"${it.danger ? ' data-danger="1"' : ''}>`
    + `<md-icon>${esc(it.icon || 'chevron_right')}</md-icon>`
    + `<span>${esc(it.label)}</span></button>`).join('');
  el.hidden = false;
  el.style.left = '0px';
  el.style.top = '0px';
  const r = el.getBoundingClientRect();
  /* 靠近屏幕边缘时往回收，避免菜单被裁掉 */
  const left = Math.max(6, Math.min(x, window.innerWidth - r.width - 6));
  const top = Math.max(6, Math.min(y, window.innerHeight - r.height - 6));
  el.style.left = left + 'px';
  el.style.top = top + 'px';
  return new Promise((resolve) => { el._resolve = resolve; });
}

function closeCtxMenu(value) {
  const el = document.getElementById('ctxMenu');
  if (!el || el.hidden) return;
  el.hidden = true;
  const done = el._resolve;
  el._resolve = null;
  if (done) done(value);
}

function workFromCard(card) {
  const nav = card.dataset.nav || '';
  const folder = nav.startsWith('work:') ? decodeURIComponent(nav.slice(5)) : '';
  const nm = card.querySelector('.wc-name');
  return { folder, name: nm ? nm.textContent.trim() : dirName(folder) };
}

/* 「检测字幕」：把作品文件夹里的 vtt / lrc / txt 与音频配对绑定，并报告结果。

   绑定是按文件名对齐（后端 `_sub_key`）。绑定后：
     · 作品库/播放页立刻认这份字幕（在线播放时悬浮字幕会用它）
     · 翻译页处理这些音频时**直接用这份字幕、跳过识别**
   ——所以对话框里会顺手提醒一句，避免用户以为它会去翻译。 */
async function detectWorkSubs(folder, name, page) {
  snack('正在检测字幕…');
  let d;
  try {
    d = await postJSON('/api/work/detect_subs', { folder });
  } catch (e) {
    snack('检测失败：' + e.message, true);
    return;
  }
  if (!d || !d.ok) { snack('检测失败：' + ((d && d.error) || '未知错误'), true); return; }

  const rows = (d.items || []).map((it) => `<div class="sub-bind-row">
      <span class="tag">${esc(it.kind)}</span>
      <span class="nm" title="${esc(it.audio)}">${esc(it.audio_name)}</span>
      <md-icon>arrow_right_alt</md-icon>
      <span class="nm" title="${esc(it.sub)}">${esc(it.sub_name)}</span>
    </div>`).join('');
  const list = (arr, key) => arr.map((it) =>
    `<div class="muted small sub-bind-orphan" title="${esc(it[key] || '')}">· ${esc(it[key + '_name'] || '')}</div>`).join('');
  const un = list((d.unbound_items || []).slice(0, 15), 'audio');
  const orp = list((d.orphan_items || []).slice(0, 15), 'sub');
  const more = (n, shown) => (n > shown ? `<div class="muted small">…还有 ${n - shown} 个</div>` : '');

  const body = `
    <div class="muted small" style="margin-bottom:8px">${esc(name || dirName(folder))}</div>
    <div class="sub-bind-stat">
      <span class="chip-info on"><md-icon>graphic_eq</md-icon>音频 ${d.audios}</span>
      <span class="chip-info on"><md-icon>subtitles</md-icon>已绑定 ${d.bound}</span>
      <span class="chip-info"><md-icon>report</md-icon>无字幕音频 ${d.unbound}</span>
      <span class="chip-info"><md-icon>help</md-icon>无主字幕文件 ${d.orphans}</span>
    </div>
    ${rows ? `<div class="panel-title" style="margin-top:10px">已绑定（${d.bound}）</div>${rows}`
      : '<div class="muted small" style="margin-top:10px">这个文件夹里没有可配对的 vtt / lrc / txt 字幕</div>'}
    ${un ? `<div class="panel-title" style="margin-top:10px">没有字幕的音频（${d.unbound}）</div>${un}${more(d.unbound, 15)}` : ''}
    ${orp ? `<div class="panel-title" style="margin-top:10px">找不到对应音频的字幕（${d.orphans}）</div>${orp}${more(d.orphans, 15)}` : ''}
    <div class="muted small" style="margin-top:12px">
      绑定按文件名对齐（<code>01.mp3</code> ↔ <code>01.vtt / 01.lrc / 01.txt</code>，跨子目录也认）。
      绑定后播放页会用它显示悬浮字幕；翻译时这些音频会**直接采用这份字幕、跳过识别**。</div>`;

  await openDialog({ title: '检测字幕', body, okLabel: '知道了', cancelLabel: '' });
  _SCAN_STALE.add(folder);
  refreshPlay();
  if (page) loadWork(page, folder, null, true);
  if (d.bound) snack(`已绑定 ${d.bound} 个字幕`);
  else snack('没有找到可绑定的字幕（vtt / lrc / txt）', true);
}

async function openWorkCardMenu(x, y, card) {
  const { folder, name } = workFromCard(card);
  if (!folder) return;
  const items = [
    { icon: 'subtitles', label: '检测字幕', act: 'detectsubs' },
    { icon: 'create_new_folder', label: '设为母文件夹', act: 'promote' },
    { icon: 'expand_circle_down', label: '打开作品', act: 'open' },
    { icon: 'refresh', label: '重新扫描这部作品', act: 'rescan' },
  ];
  if (isDesktop() || isMacOS()) items.push({ icon: 'folder_open', label: explorerLabel(), act: 'explorer' });
  items.push({ icon: 'content_copy', label: '复制文件夹路径', act: 'copypath' });
  items.push({ icon: 'delete_outline', label: '从作品库移除', act: 'remove', danger: true });
  const pick = await openCtxMenu(x, y, items);
  if (!pick) return;
  if (pick.act === 'detectsubs') return detectWorkSubs(folder, name);
  if (pick.act === 'promote') return promoteWorkToRoot(folder, name);
  if (pick.act === 'open') return openNav('work:' + folder);
  if (pick.act === 'rescan') { _SCAN_STALE.add(folder); return refreshPlay(); }
  if (pick.act === 'explorer') {
    return openInExplorer(folder).then((ok) => { if (!ok) copyText(folder); });
  }
  if (pick.act === 'copypath') return copyText(folder);
  if (pick.act === 'remove') return removeWork(folder);
}

/* 绑定右键 + 长按（在 viewport 上委托，卡片是动态渲染的） */
function bindWorkCardContextMenu(viewport) {
  viewport.addEventListener('contextmenu', (e) => {
    const card = e.target.closest('.work-card');
    if (!card) return;
    e.preventDefault();
    openWorkCardMenu(e.clientX, e.clientY, card);
  });

  let timer = 0;
  let start = null;
  let card = null;
  const cancel = () => { clearTimeout(timer); start = null; card = null; };
  viewport.addEventListener('touchstart', (e) => {
    const c = e.target.closest('.work-card');
    if (!c) return cancel();
    const t = e.touches[0];
    card = c;
    start = { x: t.clientX, y: t.clientY };
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!start) return;
      const x = start.x, y = start.y;
      const c2 = card;
      cancel();
      openWorkCardMenu(x, y, c2);
    }, 520);
  }, { passive: true });
  viewport.addEventListener('touchmove', (e) => {
    if (!start) return;
    const t = e.touches[0];
    if (Math.hypot(t.clientX - start.x, t.clientY - start.y) > 10) cancel();
  }, { passive: true });
  viewport.addEventListener('touchend', cancel, { passive: true });
  viewport.addEventListener('touchcancel', cancel, { passive: true });
}

/* 批量把某个母文件夹下的多个「作品」提升为母文件夹。

   典型场景：社团目录下按角色分了好几层，一个社团有 9、10 个角色目录，
   逐个右键太慢。这里列出该母文件夹下的全部作品，勾选后一次提交。
   （不做自动判断：作品自己的 Disc1/特典 子目录和角色分类目录形态一样，
     猜错会把一部作品拆散，所以只按用户勾选来。） */
async function bulkPromoteToRoots(rootPath) {
  const g = rootMeta.get(rootPath) || {};
  const works = (g.works || []).slice();
  if (!works.length) { snack('这个母文件夹下还没有作品', true); return; }
  const checked = new Set();
  return openPick({
    title: '批量设为母文件夹',
    okLabel: '设为母文件夹',
    render: (body) => {
      body.innerHTML = `
        <div class="muted small" style="margin-bottom:8px">
          勾选那些其实是「分类文件夹」的条目（例如按角色分的目录）：
          勾中的文件夹会各自成为一个新母文件夹，它们的子文件夹则成为作品。
          原作品记录会被取代，磁盘上的文件不动。</div>
        <div class="bp-list" id="bpList">
          ${works.map((w, i) => `
            <button class="bp-row" data-bp="${i}" aria-pressed="false">
              <md-icon>check_box_outline_blank</md-icon>
              <span class="bp-texts">
                <span class="bp-name">${esc(w.name)}</span>
                <span class="bp-meta">${(w.summary || {}).files || 0} 个文件</span>
              </span>
            </button>`).join('')}
        </div>
        <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:10px">
          <md-text-button id="bpAll">全选</md-text-button>
          <md-text-button id="bpNone">全不选</md-text-button>
        </div>`;
      const paint = () => {
        $$('[data-bp]', body).forEach((b) => {
          const on = checked.has(+b.dataset.bp);
          b.setAttribute('aria-pressed', on ? 'true' : 'false');
          const ic = b.querySelector('md-icon');
          if (ic) ic.textContent = on ? 'check_box' : 'check_box_outline_blank';
        });
      };
      $('#bpList', body).addEventListener('click', (e) => {
        const b = e.target.closest('[data-bp]');
        if (!b) return;
        const k = +b.dataset.bp;
        if (checked.has(k)) checked.delete(k); else checked.add(k);
        paint();
      });
      $('#bpAll', body).addEventListener('click', () => {
        works.forEach((_, i) => checked.add(i));
        paint();
      });
      $('#bpNone', body).addEventListener('click', () => {
        checked.clear();
        paint();
      });
      paint();
    },
    onOk: async () => {
      if (!checked.size) { snack('请先勾选要设为母文件夹的条目', true); return false; }
      const folders = [...checked].map((i) => works[i].folder);
      try {
        const r = await postJSON('/api/library/roots/promote', { folders });
        const bad = (r.failed || []).length;
        snack(`已把 ${r.count} 个文件夹设为母文件夹，共收纳 ${r.total_subdirs} 部作品`
          + (bad ? `（${bad} 个已跳过）` : ''));
        _SCAN_STALE.clear();
        refreshPlay();
        return true;
      } catch (e) {
        snack('批量设置失败：' + e.message, true);
        return false;
      }
    },
  });
}

async function removeWork(folder) {
  const ok = await confirmDialog('从作品库移除？',
    '只会移除作品库中的记录，磁盘上的文件夹和文件都不会被删除。');
  if (!ok) return;
  try {
    await postJSON('/api/work/remove', { folders: [folder] });
    snack('已从作品库移除');
    const cur = stack[stack.length - 1];
    if (cur && cur.key === 'work:' + folder) back();
    refreshPlay();
  } catch (e) { snack('移除失败：' + e.message, true); }
}

async function renameWork(folder, oldName) {
  await openDialog({
    title: '重命名作品', okLabel: '保存',
    body: `<md-outlined-text-field id="wkNewName" label="作品名称" style="width:100%"
             value="${esc(oldName)}"></md-outlined-text-field>
           <div class="muted small">只改显示名，不会重命名磁盘上的文件夹。</div>`,
    onOk: async (body) => {
      const name = $('#wkNewName', body).value.trim();
      if (!name) { snack('请输入名称', true); return false; }
      await postJSON('/api/work/rename', { folder, name });
      snack('已重命名');
      const cur = stack[stack.length - 1];
      if (cur && cur.key === 'work:' + folder) {
        cur.spec.title = name;
        setTopbar();
        loadWork(pages.get(cur.key), folder);
      }
      refreshPlay();
      return true;
    },
  });
}

/* 在“翻译”页打开该作品并自动扫描，方便直接开始识别/翻译 */
/* 从作品页跳到翻译页。

   翻译页是「一个任务一页」：主页空闲时直接用它（保持原来的顺手体验），
   已经有任务在跑就新开一个「翻译2」—— 多个任务可以同时跑，互不干扰。 */
function workToTranslate(folder) {
  const label = dirName(folder);
  const busy = [...TR.values()].some((t) => t.jobId);
  if (!busy) {
    const tp = pages.get('translate');
    if (!tp) return;
    const tr = trOf(tp);
    tr.folder = folder;
    tr.label = label;
    tr.jobId = '';
    tr.files = [];
    $('#folder', tp).value = folder;
    goRoot('translate', { title: '翻译', rail: 'translate', build: buildTranslate });
    doScan(tp);
    snack('已填入作品目录，正在扫描其中的音频');
    return;
  }
  const key = openTranslateTab(folder, label);
  snack(`已有翻译在跑，已新开「${trLabel(key)}」并行处理`);
}

/* =====================================================================
   作品详情页
   ===================================================================== */
const wkState = {
  folder: '', tracks: [], videos: [], idx: -1, all: false,
  order: [],        // 音轨显示/播放顺序（存 tracks 的原始下标）
  sel: new Set(),   // 多选集合（存 tracks 的原始下标）
  selMode: false,   // 多选模式开关
  queue: null,      // 本次连播的队列；null = 按 order 全放
  skipCount: 0,     // 连播中「连续跳过坏文件」的计数，超过 5 就停下别空转
  videoOrder: [],   // 视频播放顺序（目前就是自然序，保留给后续拖拽）
  subsByKey: {},    // 音轨 key → 字幕路径，视频配字幕时用
};
const _SCAN_STALE = new Set();     // 改过封面/重命名后强制刷新缩略图

/* ===================== 作品详情：分组折叠 =====================
   一部作品的详情可能有音轨几十条、图片几十张、字幕几十份，
   平铺下来要滚很久。每个区块都能收起来，状态记在浏览器里。 */
const WK_SEC_DEFAULT = { tracks: false, videos: false, images: true, subs: true, others: true };

function wkCollapseMap() {
  try {
    const m = JSON.parse(localStorage.getItem('wkCollapsed') || '{}');
    return (m && typeof m === 'object') ? m : {};
  } catch (e) { return {}; }
}

function wkToggleSec(sec) {
  const m = wkCollapseMap();
  const cur = (sec in m) ? !!m[sec] : !!WK_SEC_DEFAULT[sec];
  m[sec] = !cur;
  try { localStorage.setItem('wkCollapsed', JSON.stringify(m)); } catch (e) {}
  const el = currentPageEl();
  if (el) applyWkCollapse(el);
}

function applyWkCollapse(el) {
  const m = wkCollapseMap();
  $$('[data-sec]', el).forEach((box) => {
    const k = box.dataset.sec;
    const col = (k in m) ? !!m[k] : !!WK_SEC_DEFAULT[k];
    box.classList.toggle('collapsed', col);
  });
}

/* 视频统一在**浏览器里内联播放**（<video> 元素）。

   历史沿革：早期版本把视频甩给系统默认播放器（POST /api/open_external），
   理由是 <video> 播不了 mkv 这类容器。但那样子手机端就只能干看着，
   而且和音频的体验割裂。现在一律走页面内 <video>：
     · mp4 / webm  → 浏览器原生解码
     · mkv / avi / wmv / flv / rmvb …（Chrome 不认的容器）
                   → 自动回退到 /api/transcode 实时转封装成 mp4 再播
   系统播放器只作为兜底入口保留（详情页的「用系统播放器打开」按钮，
   以及内联播放失败时的提示）。 */
const VIDEO_PATH_RE = /\.(mp4|mkv|webm|mov|avi|m4v|ts|mts|m2ts|wmv|flv|f4v|rmvb|rm|mpg|mpeg|vob|3gp|ogv)$/i;

/* 浏览器 <video> 原生就能放的容器。其余一律走后端实时转封装。 */
const NATIVE_VIDEO_RE = /\.(mp4|m4v|webm|mov|ogv)$/i;
const isDirectPlayableVideo = (p) => NATIVE_VIDEO_RE.test(p || '');

/** 视频播放地址：能原生播就直接流；不能就交给后端转成 mp4 实时流。 */
function videoUrl(p) {
  return isDirectPlayableVideo(p)
    ? streamUrl(p)
    : '/api/transcode?path=' + encodeURIComponent(p);
}

/* 兜底入口：浏览器确实解不了的（冷门编码、损坏文件），
   仍然可以把活儿交给服务所在那台电脑的系统播放器。
   网页没权限调用本机程序，所以由后端代劳（POST /api/open_external）。 */
async function openExternalVideo(path) {
  if (!path) { snack('这个视频没有可播放的文件', true); return; }
  if (!VIDEO_PATH_RE.test(path)) {
    snack('这个是音频文件，请用页面内的播放按钮（字幕会跟着显示）', true);
    return;
  }
  try {
    const d = await postJSON('/api/open_external', { path });
    if (d.local === false) {
      snack('已在这台电脑上打开播放器（手机端看不到画面，建议用下载）');
    } else {
      snack('已用系统默认播放器打开' + (d.name ? '：' + d.name : ''));
    }
  } catch (e) {
    snack('打开系统播放器失败：' + e.message, true);
  }
}

function buildWork(el, folder) {
  el.innerHTML = `
    <div class="page-inner">
      <div class="hero">
        <button class="hero-cover" id="wkCover" aria-label="更换作品封面">
          <md-icon style="--md-icon-size:40px;font-size:40px">music_note</md-icon>
          <img id="wkCoverImg" alt="" hidden onerror="this.hidden=true">
          <span class="edit-pill"><md-icon>photo_camera</md-icon></span>
        </button>
        <div class="hero-info">
          <div class="hero-title" id="wkName">加载中…</div>
          <div class="hero-meta" id="wkMeta"></div>
          <div class="hero-chips" id="wkChips"></div>
        </div>
      </div>

      <div class="m3-list" id="wkActions"></div>

      <div id="wkFmtWrap" hidden>
        <div class="section-head">
          <span class="section-title">在线播放音质</span>
          <span class="muted small" id="wkFmtHint"></span>
        </div>
        <div class="seg" id="wkSeg">
          <button data-act="wk-fmt" data-fmt="auto">自动</button>
          <button data-act="wk-fmt" data-fmt="mp3">MP3</button>
          <button data-act="wk-fmt" data-fmt="wav">WAV</button>
          <button data-act="wk-fmt" data-fmt="lossless">无损</button>
        </div>
      </div>

      <div class="sec" data-sec="tracks" id="wkTracksWrap" hidden>
        <div class="section-head sec-head" data-sectoggle="tracks">
          <md-icon class="sec-chev">expand_more</md-icon>
          <span class="section-title" id="wkTracksTitle">音轨</span>
          <span class="sec-flex"></span>
          <button class="text-action" data-act="wk-sel-enter">多选</button>
          <button class="text-action" data-act="wk-playall">全部播放</button>
        </div>
        <div class="sec-body">
          <audio id="wkAudio" class="track-player" controls preload="none" hidden></audio>
          <!-- 选择模式工具条：只有在「多选」打开时才显示，平时不占地方 -->
          <div class="sel-bar" id="wkSelBar" hidden>
            <span class="sel-count" id="wkSelCount">已选 0 项</span>
            <span class="sec-flex"></span>
            <button class="text-action" data-act="wk-sel-all">全选</button>
            <button class="text-action" data-act="wk-sel-invert">反选</button>
            <button class="text-action" data-act="wk-sel-none">清空</button>
          </div>
          <div class="m3-list" id="wkTracks"></div>
          <div class="sel-foot" id="wkSelFoot" hidden>
            <md-filled-button data-act="wk-play-sel">
              <md-icon slot="icon">play_arrow</md-icon>播放选中
            </md-filled-button>
            <md-text-button data-act="wk-sel-exit">退出多选</md-text-button>
          </div>
        </div>
      </div>

      <div class="sec" data-sec="videos" id="wkVideosWrap" hidden>
        <div class="section-head sec-head" data-sectoggle="videos">
          <md-icon class="sec-chev">expand_more</md-icon>
          <span class="section-title" id="wkVideosTitle">视频</span>
          <span class="sec-flex"></span>
          <span class="muted small">浏览器内播放</span>
        </div>
        <div class="sec-body">
          <div id="wkVideoBox" class="video-box" hidden>
            <video id="wkVideo" controls preload="metadata" playsinline></video>
            <div class="video-head">
              <span class="video-title" id="wkVideoTitle"></span>
              <span class="sec-flex"></span>
              <md-icon-button id="wkVideoPrev" aria-label="上一个"><md-icon>skip_previous</md-icon></md-icon-button>
              <md-icon-button id="wkVideoNext" aria-label="下一个"><md-icon>skip_next</md-icon></md-icon-button>
              <md-icon-button id="wkVideoClose" aria-label="关闭播放器"><md-icon>close</md-icon></md-icon-button>
            </div>
            <div class="video-hint muted small" id="wkVideoHint"></div>
          </div>
          <div class="m3-list" id="wkVideos"></div>
        </div>
      </div>

      <div class="sec" data-sec="images" id="wkImagesWrap" hidden>
        <div class="section-head sec-head" data-sectoggle="images">
          <md-icon class="sec-chev">expand_more</md-icon>
          <span class="section-title" id="wkImagesTitle">图片</span>
          <span class="sec-flex"></span>
          <button class="text-action" data-act="wk-cover">设为封面</button>
        </div>
        <div class="sec-body">
          <div class="m3-list" id="wkImages"></div>
        </div>
      </div>

      <div class="sec" data-sec="subs" id="wkSubsWrap" hidden>
        <div class="section-head sec-head" data-sectoggle="subs">
          <md-icon class="sec-chev">expand_more</md-icon>
          <span class="section-title" id="wkSubsTitle">字幕文件</span>
          <span class="sec-flex"></span>
        </div>
        <div class="sec-body">
          <div class="m3-list" id="wkSubs"></div>
        </div>
      </div>

      <div class="sec" data-sec="others" id="wkOthersWrap" hidden>
        <div class="section-head sec-head" data-sectoggle="others">
          <md-icon class="sec-chev">expand_more</md-icon>
          <span class="section-title" id="wkOthersTitle">其它文件</span>
          <span class="sec-flex"></span>
        </div>
        <div class="sec-body">
          <div class="m3-list file-grid" id="wkOthers"></div>
        </div>
      </div>
    </div>`;
  el.id = 'page-' + el.dataset.key.replace(/[^\w-]/g, '_');
  loadWork(el, folder);
}

async function loadWork(el, folder, fmtOverride, force) {
  wkState.folder = folder;
  wkState.idx = -1;
  wkState.all = false;
  wkState.sel = new Set();
  wkState.selMode = false;
  wkState.queue = null;
  wkState.skipCount = 0;
  const q = '/api/work?folder=' + encodeURIComponent(folder)
    + (fmtOverride ? '&fmt=' + fmtOverride : '')
    + (force ? '&force=1' : '');
  let d;
  try {
    d = await api(q);
  } catch (e) {
    $('#wkName', el).textContent = '打不开这个作品';
    $('#wkMeta', el).textContent = e.message;
    return;
  }
  const w = d.work || {};
  const s = d.summary || {};
  wkState.tracks = d.tracks || [];
  wkState.videos = d.video_tracks || [];
  wkState.workProgress = d.work_progress || null;
  wkState.videoOrder = wkState.videos.map((_, i) => i);
  wkState.subsByKey = {};
  for (const t of wkState.tracks) if (t.srt) wkState.subsByKey[t.key] = t.srt;
  /* 手动排序结果按作品持久化，从 settings 里取回 */
  wkState.order = wkLoadOrder(el, (state.settings || {})['track_order:' + folder]);
  /* 提前把时长探出来（异步、串行、限量）—— 不然播放列表里每首都是 --:--，
     要等「全部播放」才预热，用户点开列表看到一片空白会以为列表坏了。
     带缓存标记，切回来不会重复探。 */
  setTimeout(() => { try { wkProbeDurations(el); } catch (e) {} }, 0);

  $('#wkName', el).textContent = w.name || dirName(folder);
  const top = stack[stack.length - 1];
  if (top && top.key === 'work:' + folder && top.spec.title !== (w.name || dirName(folder))) {
    top.spec.title = w.name || dirName(folder);
    setTopbar();
  }
  $('#wkMeta', el).textContent = folder;
  $('#wkMeta', el).title = folder;

  // 封面
  const img = $('#wkCoverImg', el);
  if (w.cover && w.cover.path) {
    img.src = workCoverUrl(folder, 480, _SCAN_STALE.has(folder) ? Date.now() : undefined);
    img.hidden = false;
  } else {
    img.hidden = true;
  }

  // 概要小标签
  const srcMap = { user: '手动指定封面', auto: '目录图片封面', embedded: '内嵌封面',
    frame: '视频抽帧封面', none: '无封面' };
  const chips = [];
  if (s.kind === 'audio') {
    chips.push(`<span class="chip-info on"><md-icon>library_music</md-icon>音轨 ${s.tracks}</span>`);
    chips.push(`<span class="chip-info${s.ready ? ' on' : ''}"><md-icon>subtitles</md-icon>字幕 ${s.ready}/${s.tracks}</span>`);
  }
  if (s.videos) chips.push(`<span class="chip-info"><md-icon>movie</md-icon>视频 ${s.video_tracks || s.videos}</span>`);
  if (s.images) chips.push(`<span class="chip-info"><md-icon>image</md-icon>图片 ${s.images}</span>`);
  chips.push(`<span class="chip-info"><md-icon>folder</md-icon>${s.files || 0} 个文件 · ${esc(s.size_text || '')}</span>`);
  chips.push(`<span class="chip-info"><md-icon>photo_size_select_actual</md-icon>${esc(srcMap[w.cover && w.cover.source] || '无封面')}</span>`);
  $('#wkChips', el).innerHTML = chips.join('');

  // 操作
  const acts = [];
  if (wkState.workProgress && wkState.workProgress.last_position > 2) {
    const wp = wkState.workProgress;
    acts.push({
      icon: 'history',
      label: `继续播放 ${fmtTime(wp.last_position)}（${wp.last_title || '上次曲目'}）`,
      act: 'wk-resume',
    });
  }
  acts.push(
    { icon: w.starred ? 'star' : 'star_border',
      label: w.starred ? '取消星标' : '加入星标', act: 'wk-star' },
    { icon: 'subtitles', label: '检测字幕（vtt / lrc / txt）', act: 'wk-detectsubs' },
    { icon: 'public', label: '去识别 / 翻译这部作品', act: 'wk-translate' },
    { icon: 'photo_camera', label: '更换封面', act: 'wk-cover' },
    { icon: 'refresh', label: '重新扫描这部作品', act: 'wk-rescan' },
    { icon: 'drive_file_rename_outline', label: '重命名作品文件夹', act: 'wk-renamefolder' },
    { icon: 'create_new_folder', label: '把这个文件夹设为母文件夹', act: 'wk-promote' },
  );
  if (isDesktop() || isMacOS()) acts.push({ icon: 'folder_open', label: explorerLabel(), act: 'wk-explorer' });
  acts.push({ icon: 'content_copy', label: '复制文件夹路径', act: 'wk-copypath' });
  acts.push({ icon: 'delete_outline', label: '从作品库移除', act: 'wk-remove' });
  $('#wkActions', el).innerHTML = acts.map((x) => listItem({
    icon: x.icon, primary: x.label, trailing: '', act: x.act,
  })).join('');

  // 音轨
  const tw = $('#wkTracksWrap', el);
  if (wkState.tracks.length) {
    tw.hidden = false;
    $('#wkTracksTitle', el).textContent = `音轨（${wkState.tracks.length}）`;
    /* 按 wkState.order 渲染 —— order 里存的是 tracks 的原始下标。
       顺序变了只动 order，不重排 tracks，这样「正在播放的是第几首」
       这类引用不会因为排序而错位。 */
    if (!wkState.order.length || wkState.order.length !== wkState.tracks.length) {
      wkState.order = wkState.tracks.map((_, i) => i);
    }
    renderTracks(el);
  } else {
    tw.hidden = true;
  }

  // 播放格式：多版本时才显示
  const multiCount = wkState.tracks.filter((t) => (t.variants || []).length > 1).length;
  const fw = $('#wkFmtWrap', el);
  fw.hidden = !multiCount;
  if (multiCount) {
    $('#wkFmtHint', el).textContent = `${multiCount} 首有不同的格式版本`;
    $$('#wkSeg button', el).forEach((b) =>
      b.classList.toggle('on', b.dataset.fmt === (d.fmt || 'auto')));
  }

  // 视频（含 mp4 / mkv / avi / webm 等，同一部片子的不同版本算一条）
  const vw = $('#wkVideosWrap', el);
  if (wkState.videos.length) {
    vw.hidden = false;
    $('#wkVideosTitle', el).textContent = `视频（${wkState.videos.length}）`;
    $('#wkVideos', el).innerHTML = wkState.videos.map((v, k) => {
      const vs = v.variants || [];
      const multi = vs.length > 1;
      const exts = [...new Set(vs.map((x) => (x.name.split('.').pop() || '').toUpperCase()))].join('/');
      const subs = [...new Set(vs.map((x) => x.sub || '根目录'))].join(' / ');
      const isOut = (v.preferred || {}).is_output;
      const direct = isDirectPlayableVideo(v.preferred.path);
      return `<div class="row-item" data-vrow="${k}">
        <span class="leading" style="flex:0 0 40px;width:40px;height:40px;border-radius:50%;
          display:flex;align-items:center;justify-content:center;
          background:var(--md-sys-color-tertiary-container);color:var(--md-sys-color-on-tertiary-container)">
          <md-icon>movie</md-icon></span>
        <div class="texts">
          <span class="primary">${esc(v.title)}</span>
          <span class="supporting">${esc(exts)} · ${esc(v.size_text || '')}${
            isOut ? ' · 本工具产出' : ''}${
            direct ? '' : ' · 需实时转封装'}${
            multi ? ` · ${vs.length} 个版本（${esc(subs)}）` : (v.sub ? ' · ' + esc(v.sub) : '')}${
            v.progress && v.progress.position > 1
              ? ` · <span class="tr-prog">已看 ${fmtTime(v.progress.position)}${v.progress.duration ? ' / ' + fmtTime(v.progress.duration) : ''}</span>`
              : ''}</span>
        </div>
        <div class="tail">
          <md-icon-button data-vplay="${k}" aria-label="在浏览器内播放">
            <md-icon>play_arrow</md-icon></md-icon-button>
          <md-icon-button data-vopen="${esc(v.preferred.path)}" aria-label="用系统默认播放器打开">
            <md-icon>open_in_new</md-icon></md-icon-button>
          <md-icon-button data-vdl="${esc(v.preferred.path)}" aria-label="下载">
            <md-icon>download</md-icon></md-icon-button>
        </div>
      </div>`;
    }).join('');
  } else {
    vw.hidden = true;
  }

  // 图片
  const iw = $('#wkImagesWrap', el);
  if ((d.images || []).length) {
    iw.hidden = false;
    $('#wkImagesTitle', el).textContent = `图片（${d.images.length}）`;
    $('#wkImages', el).innerHTML = d.images.map((i) => `
      <div class="row-item">
        <span class="thumb"><img src="${thumbUrl(i.path, 96)}" alt="" loading="lazy" style="width:100%;height:100%;object-fit:cover"></span>
        <div class="texts">
          <span class="primary">${esc(i.name)}</span>
          <span class="supporting">${i.w && i.h ? i.w + '×' + i.h + ' · ' : ''}${esc(i.size_text)}${i.is_cover ? ' · 当前封面' : ''}</span>
        </div>
        <div class="tail">
          <md-icon-button data-cvset="${esc(i.path)}" aria-label="设为封面"><md-icon>photo_camera</md-icon></md-icon-button>
          <md-icon-button data-dl="${esc(i.path)}" aria-label="下载"><md-icon>download</md-icon></md-icon-button>
        </div>
      </div>`).join('');
  } else {
    iw.hidden = true;
  }

  // 字幕文件
  const sw = $('#wkSubsWrap', el);
  if ((d.subtitles || []).length) {
    sw.hidden = false;
    $('#wkSubsTitle', el).textContent = `字幕文件（${d.subtitles.length}）`;
    $('#wkSubs', el).innerHTML = d.subtitles.map((x) => `
      <div class="row-item">
        <span class="leading" style="flex:0 0 40px;width:40px;height:40px;border-radius:50%;
          display:flex;align-items:center;justify-content:center;
          background:var(--md-sys-color-primary-container);color:var(--md-sys-color-on-primary-container)">
          <md-icon>subtitles</md-icon></span>
        <div class="texts">
          <span class="primary">${esc(x.name)}</span>
          <span class="supporting">${esc(x.rel)}</span>
        </div>
        <div class="tail">
          <md-icon-button data-dl="${esc(x.path)}" aria-label="下载"><md-icon>download</md-icon></md-icon-button>
        </div>
      </div>`).join('');
  } else {
    sw.hidden = true;
  }

  // 其它文件
  const ow = $('#wkOthersWrap', el);
  if ((d.others || []).length) {
    ow.hidden = false;
    $('#wkOthersTitle', el).textContent = `其它文件（${d.others.length}）`;
    $('#wkOthers', el).innerHTML = d.others.map((x) => `
      <div class="file-line">
        <md-icon>description</md-icon>
        <span class="fl-name" title="${esc(x.rel)}">${esc(x.name)}</span>
        <span class="fl-sub">${esc(baseName(x.rel).includes('/') ? '' : '')}</span>
        <md-icon-button data-dl="${esc(x.path)}" aria-label="下载"><md-icon>download</md-icon></md-icon-button>
      </div>`).join('');
  } else {
    ow.hidden = true;
  }

  el.dataset.folder = folder;
  el.dataset.starred = w.starred ? '1' : '0';
  applyWkCollapse(el);      // 折叠状态按区块名恢复（用户收起过的就保持收起）

  /* ⭐⭐ 给这一页的播放器挂事件监听（幂等，重复调用无副作用）。
     这两个调用**以前根本不存在** —— 函数写了却没人调，导致 #wkAudio 上
     一个监听器都没有：播完不切下一首（ended 没人听）、
     播放/暂停时悬浮字幕不跟着走（play/pause 没人听）。
     症状就是「点全部播放只播第一首，播完就停」。
     绑定放在这里最稳：此时 DOM（含 #wkAudio / #wkVideo）已经渲染完，
     且无论从哪个入口进详情页（首次打开 / 返回 / 重扫刷新）都会走到。 */
  bindTrackPlayer(el);
  bindVideoPlayer(el);
  wkBarInit();
  wkSyncBar(el);
}

/* 音轨列表渲染。

   排序 + 多选都靠重绘这个列表实现（而不是靠 DOM 拖拽）。
   列表最多也就几十条，「整块 innerHTML 重绘」比维护一堆
   拖拽中间态简单得多，也不会出现拖动过程中位置错乱。
   wkState.order[显示位次] = 原始下标；行上的 data-trow 用**原始下标**，
   所以播放高亮、字幕下载这些既有逻辑一行都不用改。 */
function renderTracks(el) {
  const box = $('#wkTracks', el);
  if (!box) return;
  const selMode = !!wkState.selMode;
  const n = wkState.order.length;

  box.innerHTML = wkState.order.map((k, pos) => {
    const t = wkState.tracks[k];
    if (!t) return '';
    const multi = (t.variants || []).length > 1;
    const ext = (t.display.ext || '').replace('.', '').toUpperCase();
    const picked = wkState.sel.has(k);
    return `<div class="track-row${picked ? ' picked' : ''}" data-trow="${k}">
      ${selMode ? `<md-checkbox data-tsel="${k}"${picked ? ' checked' : ''}
          aria-label="选择"></md-checkbox>`
        : `<span class="t-num">${pos + 1}</span>`}
      <div class="t-texts">
        <div class="t-title" title="${esc(t.title)}">${esc(t.title)}</div>
        <div class="t-meta">
          <span>${esc(ext)} · ${esc(t.display.size_text || '')}</span>
          ${t.srt ? '<span>· 已有字幕</span>' : '<span>· 无字幕</span>'}
          ${multi ? `<span>· ${t.variants.length} 个版本可选</span>` : ''}
          ${t.progress && t.progress.position > 1
            ? `<span class="tr-prog">· 已听 ${fmtTime(t.progress.position)}${t.progress.duration ? ' / ' + fmtTime(t.progress.duration) : ''}</span>`
            : ''}
        </div>
      </div>
      ${selMode ? '' : `<div class="t-move">
        <md-icon-button data-tup="${pos}" aria-label="上移"${pos === 0 ? ' disabled' : ''}>
          <md-icon>keyboard_arrow_up</md-icon></md-icon-button>
        <md-icon-button data-tdown="${pos}" aria-label="下移"${pos === n - 1 ? ' disabled' : ''}>
          <md-icon>keyboard_arrow_down</md-icon></md-icon-button>
      </div>`}
      ${t.srt ? `<md-icon-button data-tsrt="${k}" aria-label="下载字幕"><md-icon>download</md-icon></md-icon-button>` : ''}
      <md-icon-button data-tplay="${k}" aria-label="播放"><md-icon>play_arrow</md-icon></md-icon-button>
    </div>`;
  }).join('');

  if (wkState.idx >= 0) wkMarkPlaying(el, wkState.idx, false);
  const bar = $('#wkSelBar', el);
  const foot = $('#wkSelFoot', el);
  if (bar) bar.hidden = !selMode;
  if (foot) foot.hidden = !selMode;
  const cnt = $('#wkSelCount', el);
  if (cnt) cnt.textContent = `已选 ${wkState.sel.size} 项`;
}

/** 移动一位（dir=-1 上移 / 1 下移）；pos 是**显示位次** */
function wkMoveTrack(el, pos, dir) {
  const to = pos + dir;
  if (to < 0 || to >= wkState.order.length) return;
  const arr = wkState.order;
  [arr[pos], arr[to]] = [arr[to], arr[pos]];
  renderTracks(el);
  wkSaveOrder(el);
  /* 挪动后正在播的那首换了显示位次，但播放本身不受影响（存的是原始下标） */
}

/** 顺序持久化到 settings：key 用作品路径，每个作品各记各的 */
function wkSaveOrder(el) {
  const folder = el.dataset.folder;
  if (!folder) return;
  const key = 'track_order:' + folder;
  saveSetting({ [key]: wkState.order.join(',') }).catch(() => {});
}

/** 读取该作品上次保存的顺序，跟当前音轨集合对齐后返回 */
function wkLoadOrder(el, saved) {
  const n = wkState.tracks.length;
  if (!saved) return wkState.tracks.map((_, i) => i);
  const arr = String(saved).split(',').map((x) => parseInt(x, 10))
    .filter((x) => Number.isInteger(x) && x >= 0 && x < n);
  /* 去重 + 补齐：曲目被增删过时（重扫 / 重做），旧顺序里的下标会失效，
     这里把缺失的补到末尾，保证「渲染出来的条数 == 音轨条数」 */
  const seen = new Set();
  const out = [];
  for (const x of arr) { if (!seen.has(x)) { seen.add(x); out.push(x); } }
  for (let i = 0; i < n; i++) if (!seen.has(i)) out.push(i);
  return out;
}

/* 音轨播放（含「全部播放」连播 / 多选连播 / 手动排序后的顺序）

   wkState.order  —— 当前**显示与播放顺序**（存的是 tracks 里的原始下标）
   wkState.sel    —— 勾选集合（存原始下标）
   wkState.queue  —— 本次连播的播放队列；null 表示「按 order 全放」
   wkState.mode   —— 播放模式：'order' 顺序 ｜ 'one' 单曲循环 ｜ 'shuffle' 随机
   连播推进只用 order/queue 的下标，绝不用「原始下标 +1」，
   否则手动排序后会跳着播、或者把没勾的也放了。 */

/* 有效队列：显式 queue 优先，否则退回 order（再退回自然序） */
function wkQueue(el) {
  if (wkState.queue && wkState.queue.length) return wkState.queue;
  if (wkState.order && wkState.order.length) return wkState.order.slice();
  return wkState.tracks.map((_, i) => i);
}

/* 播放模式读/写（持久化到 settings，跟 track_order 一个路子） */
function wkMode() {
  const m = (state.settings || {}).play_mode;
  return (m === 'one' || m === 'shuffle') ? m : 'order';
}
function wkSetMode(el, m) {
  saveSetting({ play_mode: m }).catch(() => {});
  wkSyncBar(el);
  const label = { order: '顺序播放', one: '单曲循环', shuffle: '随机播放' }[m];
  snack(label);
}

const WK_SPEEDS = [1.0, 1.25, 1.5, 2.0, 0.75];
let wkPlaybackRate = 1.0;
try {
  const savedRate = Number(localStorage.getItem('wkPlaybackRate'));
  if (WK_SPEEDS.includes(savedRate)) wkPlaybackRate = savedRate;
} catch (e) {}

function wkApplyRate(rate) {
  wkPlaybackRate = rate;
  try { localStorage.setItem('wkPlaybackRate', String(rate)); } catch (e) {}
  const p = wkActivePage();
  const a = p && $('#wkAudio', p);
  if (a) a.playbackRate = rate;
  const v = p && $('#wkVideo', p);
  if (v) v.playbackRate = rate;
  const btn = $('#pbarSpeed');
  if (btn) {
    btn.textContent = (rate === 1 || rate === 2 ? rate.toFixed(1) : String(rate)) + 'x';
    btn.classList.toggle('on', rate !== 1.0);
  }
}

function wkSyncFloatBtn() {
  const btn = $('#pbarFloatSub');
  if (!btn) return;
  const on = fsCfg().on;
  btn.classList.toggle('on', on);
  const ic = $('md-icon', btn);
  if (ic) ic.textContent = on ? 'subtitles' : 'subtitles_off';
}

function wkPlayTrack(el, idx, chain) {
  const a = $('#wkAudio', el);
  const t = wkState.tracks[idx];
  if (!a || !t) return;
  /* 切歌前暂停其他作品页或视频播放器，杜绝多重串音 */
  pauseOtherMedia(a);
  /* ⭐ 切歌前先把**上一首**的位置落库 —— 这是「关闭前后进度丢失」最常见的场景：
     用户听完一首直接点下一首，或者连播自动切歌，上一首的位置就没机会再写了。
     必须在改 wkState.idx 之前调用（快照依赖旧的 idx），失败不影响播放。 */
  try { pbSave(true); } catch (e) { /* 进度记录失败不能影响播放 */ }
  wkState.idx = idx;
  wkState.all = !!chain;
  if (!chain) wkState.queue = null;
  else if (!wkState.queue) wkState.queue = wkState.order.slice();
  a.hidden = false;
  a.src = audioSrc(t.display.path);
  a.playbackRate = wkPlaybackRate;
  a.play().catch(() => {});
  /* 在线播放时自动浮出悬浮字幕（没字幕文件也会浮出并说明情况） */
  fsAttach(a, t.srt || '', t.display.name || t.name || '');
  wkMarkPlaying(el, idx);
  wkBarForceShow();          // 开始放新的一首 → 无条件把控制条弹出来
  wkSyncBar(el);
}

/** 高亮当前播放行并滚动进视野 */
function wkMarkPlaying(el, idx, scroll = true) {
  $$('.track-row', el).forEach((r) => {
    r.classList.toggle('playing', +r.dataset.trow === idx);
  });
  if (!scroll) return;
  const row = $(`.track-row[data-trow="${idx}"]`, el);
  if (row) row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

/** 连播推进：按 queue 找当前项的下一个。
 *
 *  boundary —— 边界策略：
 *    'stop'  （默认，自然播完）：到末尾/开头就停，返回 false
 *    'wrap'  （手动点上一首/下一首）：首项点上一首 → 跳末项，末项点下一首 → 跳首项
 *  手动切换用 wrap 是符合直觉的（用户按了按钮就是想听，不该没反应）；
 *  自然播放到末尾用 stop，避免「放完最后一首又从头开始」这种意外循环。 */
function wkPlayNext(el, delta, boundary) {
  const q = wkQueue(el);
  if (!q.length) return false;
  const at = q.indexOf(wkState.idx);
  if (at < 0) return false;
  const d = delta || 1;
  let next = at + d;
  if (next < 0 || next >= q.length) {
    if (boundary !== 'wrap') return false;
    next = (next % q.length + q.length) % q.length;
  }
  wkState.queue = q;              // 保持队列，别让 wkPlayTrack 清掉
  wkPlayTrack(el, q[next], true);
  return true;
}

/** 随机挑一首（尽量避开当前这首，单曲列表时只能挑回自己） */
function wkPlayRandom(el) {
  const q = wkQueue(el);
  if (!q.length) return false;
  if (q.length === 1) { wkPlayTrack(el, q[0], true); return true; }
  let pick = wkState.idx;
  for (let i = 0; i < 24 && pick === wkState.idx; i++) {
    pick = q[Math.floor(Math.random() * q.length)];
  }
  if (pick === wkState.idx) pick = q[(Math.max(0, q.indexOf(wkState.idx)) + 1) % q.length];
  wkState.queue = q;
  wkPlayTrack(el, pick, true);
  return true;
}

/** ⭐ 自然播放结束的统一入口（#wkAudio 的 ended 事件）
 *
 *  这是「播完自动切下一首」的唯一决策点。原来这段逻辑写在
 *  bindTrackPlayer 里的一个匿名 handler 里，但那个函数**从来没被调用过**
 *  （见 bindTrackPlayer 上方的注释），所以 ended 根本没人听 —— 症状就是
 *  「点全部播放只播第一首，播完就停」。
 *
 *  优先级：单曲循环 > 随机 > 顺序；没在连播（单曲点播）时不自动续播。 */
function wkOnEnded(el) {
  if (!wkState.all) return;                 // 单曲点播：播完就停
  const mode = wkMode();
  if (mode === 'one') {
    const a = $('#wkAudio', el);
    if (a) { a.currentTime = 0; a.play().catch(() => {}); }
    return;
  }
  if (mode === 'shuffle') {
    if (!wkPlayRandom(el)) { wkState.all = false; wkState.queue = null; wkSyncBar(el); }
    return;
  }
  if (!wkPlayNext(el, 1)) { wkState.all = false; wkState.queue = null; wkSyncBar(el); }
}

/** 手动切歌（控制条按钮 / 播放列表面板用）：一律 wrap，用户按了就要有反应 */
function wkSkip(el, delta) {
  /* 随机模式下「下一首」也走随机（符合主流播放器的直觉） */
  if (wkMode() === 'shuffle' && delta > 0) { wkPlayRandom(el); return; }
  wkPlayNext(el, delta, 'wrap');
}

function wkTogglePlay(el) {
  const a = $('#wkAudio', el);
  if (!a) return;
  if (!a.src) {
    /* 还没播过任何东西 → 从列表第一首开始连播 */
    const q = wkQueue(el);
    if (q.length) wkPlayTrack(el, q[0], true);
    return;
  }
  if (a.paused) a.play().catch(() => {}); else a.pause();
}

/* ===================== 常驻播放操作台（#pbar） =====================
   「真正的播放器」永远是作品详情页那个 #wkAudio —— 它不是全局单例，
   而是**每个作品详情页各有一个**（buildWork 生成）。控制条自己**不发声音**，
   只做两件事：① 遥控当前页的 #wkAudio；② 把它的状态镜像到条上。

   ⭐ 为什么不做成「独立全局 audio 元素」：那样切页面时标签一销毁、
   播放就断了，而且字幕浮窗（fsAttach）挂在元素实例上，换元素等于重挂一遍。
   用「遥控 + 镜像」的写法，播放本身的行为一行都不用改。

   ⭐ 当前播放器怎么找：`wkActivePage()` —— pages 里最后一张 key 以 work: 开头
   且页面元素还挂在 DOM 上的。切到设置页时控制条仍能遥控（因为详情页没被销毁，
   M3 的路由是「页面栈 + 保留 DOM」）。 */
function wkActivePage() {
  /* 优先当前栈顶（用户正看着的）；否则回退到「最近一个持有 wkAudio 的页面」 */
  const top = stack[stack.length - 1];
  const cur = top && pages.get(top.key);
  if (cur && $('#wkAudio', cur)) return cur;
  for (let i = stack.length - 1; i >= 0; i--) {
    const p = pages.get(stack[i].key);
    if (p && $('#wkAudio', p)) return p;
  }
  return null;
}

function wkBarInit() {
  const bar = $('#pbar');
  if (!bar || bar.dataset.ready === '1') return;
  bar.dataset.ready = '1';
  $('#pbarPrev', bar).addEventListener('click', () => {
    const p = wkActivePage(); if (p) wkSkip(p, -1);
  });
  $('#pbarNext', bar).addEventListener('click', () => {
    const p = wkActivePage(); if (p) wkSkip(p, 1);
  });
  $('#pbarPlay', bar).addEventListener('click', () => {
    const p = wkActivePage(); if (p) wkTogglePlay(p);
  });
  $('#pbarMode', bar).addEventListener('click', () => {
    const p = wkActivePage();
    const order = ['order', 'one', 'shuffle'];
    const next = order[(order.indexOf(wkMode()) + 1) % order.length];
    wkSetMode(p, next);
  });
  $('#pbarList', bar).addEventListener('click', () => wkBarToggleList());
  $('#pbarInfo', bar).addEventListener('click', () => wkBarToggleList());
  $('#pbarClose', bar).addEventListener('click', () => wkBarHide());
  const spd = $('#pbarSpeed', bar);
  if (spd) {
    wkApplyRate(wkPlaybackRate);
    spd.addEventListener('click', () => {
      const next = WK_SPEEDS[(WK_SPEEDS.indexOf(wkPlaybackRate) + 1) % WK_SPEEDS.length];
      wkApplyRate(next);
      snack(`播放倍速：${spd.textContent}`);
    });
  }
  const fbtn = $('#pbarFloatSub', bar);
  if (fbtn) {
    wkSyncFloatBtn();
    fbtn.addEventListener('click', () => {
      const next = !fsCfg().on;
      saveSetting({ float_sub: next ? 1 : 0 });
      fsRefresh();
      wkSyncFloatBtn();
      snack(next ? '已开启悬浮字幕' : '已关闭悬浮字幕');
    });
    fbtn.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      fsOpenPanel();
    });
  }
  /* ⭐ 召回入口：右下角悬浮圆钮（收起后才出现） */
  const fab = $('#pbarFab');
  if (fab) fab.addEventListener('click', () => wkBarReopen());
  /* ⭐ 快捷键也走同一个入口 —— 圆钮在小屏上可能被导航栏挤到，键盘更稳。
     绑在 document 上而不是 window：前者冒泡更早，且不会跟别的 window 监听抢。 */
  document.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    if (e.shiftKey) return;                 // Ctrl+Shift+C 已经被悬浮字幕设置占了
    if (!/^p$/i.test(e.key)) return;        // Ctrl+P：浏览器打印，这里抢过来当播放条开关
    const t = e.target;
    const tag = (t && t.tagName) || '';
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (t && t.isContentEditable)) return;
    if (!$('#pbar')) return;
    e.preventDefault();
    const b = $('#pbar');
    if (b.hidden) wkBarReopen(); else wkBarHide();
  });
  /* 点进度条跳转（点哪儿跳哪儿） */
  const track = $('.pbar-track', bar);
  if (track) {
    track.addEventListener('click', (e) => {
      const p = wkActivePage(); const a = p && $('#wkAudio', p);
      if (!a || !a.duration) return;
      const r = track.getBoundingClientRect();
      const ratio = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
      a.currentTime = ratio * a.duration;
      wkSyncBar(p);
    });
  }
  syncPbarReopen(bar);
}

function wkBarShow() {
  const bar = $('#pbar');
  /* ⭐ 用户主动收起过就不再自动弹出 —— 否则下一帧 timeupdate 调 wkSyncBar
     又把它显示回来，点了「收起」跟没点一样（实测就是这个症状）。
     换一首歌（wkPlayTrack 显式调 wkShowBarForce）时才重新弹出。 */
  if (bar && !bar.dataset.userHidden) bar.hidden = false;
}

/** 强制弹出（新开始播放一首时用）——清掉「用户收起」标记 */
function wkBarForceShow() {
  const bar = $('#pbar');
  if (!bar) return;
  delete bar.dataset.userHidden;
  bar.hidden = false;
  const box = $('#pbarListBox', bar);
  if (box) box.hidden = true;      // 重新弹出时列表默认收起，别顶着一片空白面板
  syncPbarReopen(bar);
}

/** ⭐ 用户点右下圆钮 / 按快捷键：重新展开控制条（与 ForceShow 等价，
 *  但语义上是「人工召回」，所以额外给个轻提示，让人确认操作生效了） */
function wkBarReopen() {
  const bar = $('#pbar');
  if (!bar) return;
  if (!bar.hidden) { snack('播放控制条已经展开了'); return; }
  wkBarForceShow();
  /* ⭐ 必须补一次（非 light 的）syncBar 把内容重画 + 状态归位：
     用圆钮召回时条里可能还是上一次的进度/图标（timeupdate 在收起期间
     只走 light 分支、不更新 title/icon），补一次就一致了。
     顺带让 syncPbarReopen 在这里就能把圆钮收掉，不用等下一次 timeupdate。 */
  wkSyncBar(wkActivePage());
}

function wkBarHide() {
  const bar = $('#pbar');
  if (!bar) return;
  bar.dataset.userHidden = '1';
  bar.hidden = true;
  const box = $('#pbarListBox', bar);
  if (box) box.hidden = true;
  syncPbarReopen(bar);
}

/* ⭐⭐ 「收起」是单向门 —— 收起来之后页面上**再没有任何东西能把它叫回来**
   （wkBarShow 会尊重 userHidden 标记、wkSyncBar 的 timeupdate 也只刷新不弹出），
   只有「开始播下一首」才会 ForceShow。用户点完收起就以为功能消失了。
   所以必须补一个**常驻的召回入口**：右下角的悬浮圆钮。
   它只在「确实有音轨加载过」且「播放条当前是收起的」时出现，
   和播放条互斥（一个显示另一个必隐藏），所以不会两个同时占屏。

   ⚠️ 判据是 hasTrack && !open，**不是** !open ——
   写成 `fab.hidden = open` 时，hasTrack=false 会让 open=false →
   fab.hidden=false → 「什么都没播过」页面上也挂着一个悬浮圆钮
   （点它只会提示"没有正在播放的曲目"）。这个反向错误靠肉眼看不出来，
   测试 [3] 就是专门盯它的。 */
function syncPbarReopen(barEl) {
  const bar = barEl || $('#pbar');
  const fab = $('#pbarFab');
  if (!bar || !fab) return;
  const p = wkActivePage();
  const a = p && $('#wkAudio', p);
  const hasTrack = !!(a && a.src && !a.hidden);
  const barOpen = hasTrack && !bar.hidden;
  fab.hidden = !hasTrack || barOpen;
  fab.dataset.hasTrack = hasTrack ? '1' : '0';
}

function wkBarToggleList() {
  const box = $('#pbarListBox');
  if (!box) return;
  box.hidden = !box.hidden;
  if (!box.hidden) {
    wkRenderList();
    /* 拉一次 /api/playlist 取每首的已听进度（走缓存；后端没上线/老接口时
       返回空表，列表照常显示 —— 只是不显示「已听」信息）。 */
    try {
      pbLoadProgressMap().then(() => {
        if ($('#pbarListBox') && !$('#pbarListBox').hidden) wkRenderList();
      }).catch(() => {});
    } catch (e) { /* ignore */ }
  }
}

/** 播放列表面板：显示当前队列（曲名 / 时长 / 高亮当前项 / 点击切歌） */
function wkRenderList() {
  const box = $('#pbarListBody');
  if (!box) return;
  const p = wkActivePage();
  const q = p ? wkQueue(p) : [];
  const cnt = $('#pbarListCount');
  if (cnt) cnt.textContent = q.length ? `${q.length} 首` : '';
  if (!p || !q.length) {
    box.innerHTML = emptyState('queue_music', '还没有播放列表');
    return;
  }
  const at = q.indexOf(wkState.idx);
  box.innerHTML = q.map((k, pos) => {
    const t = wkState.tracks[k];
    if (!t) return '';
    const cur = k === wkState.idx;
    const ext = (t.display.ext || '').replace('.', '').toUpperCase();
    /* 每行显示「已听 mm:ss / 总时长 mm:ss + 百分比进度」。
       数据源：GET /api/playlist 新增的 position/duration（老接口缺字段 → 0）；
       当前正在播的那首改用 <audio> 的实时位置（wkSyncList/timeupdate 刷新）。 */
    const pi = pbRowProg(t, k, cur);
    const sub = [ext, t.srt ? '有字幕' : '', pi.pct > 0 ? `已听 ${pi.pct}%` : '']
      .filter(Boolean).join(' · ');
    return `<div class="pbar-row${cur ? ' cur' : ''}" data-pbarrow="${k}"
        data-pdur="${pi.dur || 0}" data-ppos="${pi.pos || 0}">
      <span class="pbar-row-num">${cur ? '<md-icon>graphic_eq</md-icon>' : (pos + 1)}</span>
      <span class="pbar-row-texts">
        <span class="pbar-row-title" title="${esc(t.title)}">${esc(t.title)}</span>
        <span class="pbar-row-sub">${esc(sub)}</span>
        <span class="pbar-row-prog" title="${esc(pi.tip)}"><span class="pbar-row-prog-fill" style="width:${pi.pct}%"></span></span>
      </span>
      <span class="pbar-row-dur">${esc(pi.time)}</span>
    </div>`;
  }).join('');
  /* 点击切歌：走连播（chain=true），这样点完之后会顺着列表继续放 */
  $$('[data-pbarrow]', box).forEach((r) => {
    r.addEventListener('click', () => {
      const k = +r.dataset.pbarrow;
      wkState.queue = q;                 // 保持当前队列（可能就是「选中的那几首」）
      wkPlayTrack(p, k, true);
      wkSyncList();
    });
  });
  /* 当前项滚进视野 */
  const cur = $('.pbar-row.cur', box);
  if (cur) cur.scrollIntoView({ block: 'nearest' });
}

/** 只更新列表的高亮（不整块重绘，免得滚动位置被重置） */
function wkSyncList() {
  const box = $('#pbarListBody');
  if (!box || $('#pbarListBox').hidden) return;
  $$('[data-pbarrow]', box).forEach((r) => {
    const cur = +r.dataset.pbarrow === wkState.idx;
    r.classList.toggle('cur', cur);
    const num = $('.pbar-row-num', r);
    if (num) num.innerHTML = cur ? '<md-icon>graphic_eq</md-icon>' : (r.dataset.pos || '');
  });
  /* 当前正在播的那一行：进度用 <audio> 的实时值（暂停/切歌/打开列表时同步一次） */
  try {
    const p = wkActivePage();
    const a = p && $('#wkAudio', p);
    if (a && a.src && isFinite(a.duration) && a.duration > 0) {
      const row = $('.pbar-row.cur', box);
      if (row) pbPaintRowProgress(row, a.currentTime, a.duration);
    }
  } catch (e) { /* ignore */ }
}

/** ⭐ 状态镜像：把 #wkAudio 的状态同步到控制条。
 *  light=true 时只刷进度（timeupdate 每次调用，别干重活）。
 *  ⚠️ light 模式**不能**顺手把控制条弹出来 —— 用户点了「收起」后，
 *  timeupdate 每秒会来好几次，会把刚收起的条又显示回来。 */
/** 在播放进度条上用橙色小竖线标记有词（字幕）的时间点，方便快速跳转人声 */
function wkPaintCueTicks(dur) {
  const bar = $('#pbar');
  const track = bar && $('.pbar-track', bar);
  if (!track) return;
  let layer = $('.pbar-ticks', track);
  if (!layer) {
    layer = document.createElement('div');
    layer.className = 'pbar-ticks';
    track.appendChild(layer);
  }
  const lines = (typeof FS !== 'undefined' && Array.isArray(FS.lines)) ? FS.lines : [];
  const d = Number(dur) || 0;
  const sig = `${(typeof FS !== 'undefined' && FS.forKey) || ''}|${lines.length}|${Math.round(d)}`;
  if (layer.dataset.sig === sig) return;
  layer.dataset.sig = sig;
  layer.textContent = '';
  if (!d || !lines.length || (lines[0] && lines[0]._hint)) return;
  const width = track.getBoundingClientRect().width || 600;
  const minStep = Math.max(0.0025, 2.5 / width);
  let lastRatio = -1;
  const frag = document.createDocumentFragment();
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (!l || l._hint) continue;
    const t = Number(l.start);
    if (!Number.isFinite(t) || t < 0 || t > d) continue;
    const ratio = t / d;
    if (ratio - lastRatio < minStep) continue;
    lastRatio = ratio;
    const tick = document.createElement('span');
    tick.className = 'pbar-tick';
    tick.style.left = (ratio * 100).toFixed(3) + '%';
    frag.appendChild(tick);
  }
  layer.appendChild(frag);
}

function wkSyncBar(el, opts) {
  const bar = $('#pbar');
  if (!bar) return;
  const p = el || wkActivePage();
  const a = p && $('#wkAudio', p);
  const light = !!(opts && opts.light);

  if (!a || !a.src || a.hidden) {
    if (!light && !a) wkBarHide();
    syncPbarReopen(bar);
    return;
  }
  wkBarShow();
  syncPbarReopen(bar);

  const fill = $('#pbarFill');
  if (fill && a.duration) {
    fill.style.width = Math.min(100, (a.currentTime / a.duration) * 100).toFixed(2) + '%';
  }
  if (a.duration) wkPaintCueTicks(a.duration);
  if (!light) {
    const t = wkState.tracks[wkState.idx] || {};
    $('#pbarTitle').textContent = t.title || baseName(a.src) || '未知曲目';
    const sub = $('#pbarSub');
    if (sub) {
      const n = wkQueue(p).length;
      const pos = wkQueue(p).indexOf(wkState.idx);
      sub.textContent = t.display && t.display.ext
        ? `${t.display.ext.replace('.', '').toUpperCase()} · 第 ${pos + 1}/${n} 首`
        : `第 ${pos + 1}/${n} 首`;
    }
    const icon = $('#pbarPlay md-icon');
    if (icon) icon.textContent = a.paused ? 'play_arrow' : 'pause';
    /* 模式按钮图标随模式变化 */
    const mIcon = $('#pbarMode md-icon');
    if (mIcon) {
      const m = wkMode();
      mIcon.textContent = m === 'one' ? 'repeat_one' : (m === 'shuffle' ? 'shuffle' : 'repeat');
    }
    const mb = $('#pbarMode');
    if (mb) {
      mb.title = { order: '顺序播放', one: '单曲循环', shuffle: '随机播放' }[wkMode()];
      mb.classList.toggle('on', wkMode() !== 'order');
    }
    wkSyncFloatBtn();
    /* 封面：取作品详情页的封面图（#wkCoverImg 在页面 p 里，不是控制条里） */
    const cov = $('#wkCoverImg', p);
    const img = $('#pbarCover');
    const src = (cov && !cov.hidden && cov.src) ? cov.src : '';
    if (img) {
      img.innerHTML = src
        ? `<img src="${src}" alt="" style="width:100%;height:100%;object-fit:cover;border-radius:6px">`
        : '<md-icon>music_note</md-icon>';
    }
    wkSyncList();
  }
  const time = $('#pbarTime');
  if (time) {
    time.textContent = `${fmtTime(a.currentTime)} / ${a.duration ? fmtTime(a.duration) : '--:--'}`;
  }
}

/** 秒 → m:ss（时长未知给 --:--） */
function fmtTime(s) {
  if (!isFinite(s) || s < 0) return '--:--';
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${String(sec).padStart(2, '0')}`;
}

/* 时长缓存：列表里要显示每首的时长，但 <audio>.duration 只有加载了才知道。
   不可能为列表里每首都建一个 audio 去探测（几十条会很重），
   所以：① 播放过的记下来；② 顺便用一条轻量探测（preload=metadata，串行、限量）。
   拿不到就显示 --:--，不阻塞、不报错。 */
const wkDurCache = {};
/* 时长探测诊断（只读，__pbDebug.durDebug() 暴露给自动化测试；正常界面不显示） */
const WK_DUR_DBG = {};

function wkProbeDurations(el) {
  const p = el || wkActivePage();
  if (!p) return;
  const q = wkQueue(p);
  /* 已缓存的不再探 */
  const todo = q.filter((k) => wkDurCache[k] === undefined && wkState.tracks[k]);
  if (!todo.length) return;
  let i = 0;
  const one = () => {
    if (i >= todo.length) return;
    const k = todo[i++];
    const t = wkState.tracks[k];
    const au = document.createElement('audio');
    au.preload = 'metadata';
    /* ⚠️ 必须只结算一次：探到时长后 `au.src=''` 会再触发一次 error
       （Chrome: "Empty src attribute"），没有闸门的话第二个 error 会把
       刚拿到的真时长覆盖成 NaN —— 播放列表就永远显示 --:--（实测踩到）。 */
    let settled = false;
    const done = (v, why) => {
      if (settled) return;
      settled = true;
      wkDurCache[k] = v;
      try {
        WK_DUR_DBG[k] = {
          v: isFinite(v) ? v : String(v), why: why || '',
          rs: au.readyState, net: au.networkState,
          err: au.error ? (au.error.code + ':' + au.error.message) : '',
          src: String(au.src || '').slice(-90),
        };
      } catch (e) { /* ignore */ }
      try { au.removeAttribute('src'); au.load(); } catch (e) {}
      if ($('#pbarListBox') && !$('#pbarListBox').hidden) wkRenderList();
      setTimeout(one, 60);          // 串行 + 小间隔，别把并发连接占满
    };
    const to = setTimeout(() => done(NaN, 'timeout'), 8000);
    au.addEventListener('loadedmetadata', () => {
      clearTimeout(to);
      done(isFinite(au.duration) ? au.duration : NaN, 'meta');
    });
    au.addEventListener('error', () => { clearTimeout(to); done(NaN, 'error'); });
    au.src = audioSrc(t.display.path);
  };
  one();
}

function bindTrackPlayer(el) {
  const a = $('#wkAudio', el);
  if (!a) return;
  /* ⭐⭐ 幂等保护：loadWork 每次重载都会调到这里，而 #wkAudio 是同一张页面上
     长期存在的元素（不是每次重建）。没有这道闸，监听器会一层层叠加 ——
     播完一首歌会连推好几首、next 被调 N 次。用 dataset 标记而不是
     removeEventListener（匿名箭头函数没法移除）。 */
  if (a.dataset.wkBound === '1') return;
  a.dataset.wkBound = '1';

  /* 自然播放结束：先按当前循环模式决定去路，再清理字幕。
     ⭐ 收敛成一个 handler（原来拆成两个：一个推连播、一个清字幕），
     拆开写的话「先清字幕再决定要不要续播」顺序不明确，
     且两处都要各自判 all，容易漏。 */
  a.addEventListener('ended', () => {
    /* 自然播完：先把「听到结尾」的位置落库，再进入连播决策 */
    try { pbSave(true); } catch (e) { /* ignore */ }
    fsStop(); fsPaint(null);
    wkOnEnded(el);
  });
  a.addEventListener('error', () => {
    /* 加载/解码失败：连播中别卡死在这一首，跳到下一首继续。
       三层防呆，避免「整列表都播不了」时刷屏或空转：
         · wkSkipGuard + 1.2s 冷却 —— 同一次错误不会连跳好几首；
         · wkSkipCount 上限 —— 连续跳过太多首就停下来，别把整个列表空转一遍；
         · 跳不动（到末尾）就正常结束连播。 */
    if (a.src) snack('这个版本无法播放，可换其它格式试试', true);
    if (!wkState.all || a.dataset.wkSkipGuard) return;
    if ((wkState.skipCount || 0) >= 5) {
      wkState.all = false; wkState.queue = null; wkState.skipCount = 0;
      snack('连续多个音轨都无法播放，已停止连播', true);
      wkSyncBar(el);
      return;
    }
    a.dataset.wkSkipGuard = '1';
    wkState.skipCount = (wkState.skipCount || 0) + 1;
    const ok = wkPlayNext(el, 1);
    setTimeout(() => { delete a.dataset.wkSkipGuard; }, 1200);
    if (!ok) { wkState.all = false; wkState.queue = null; wkState.skipCount = 0; }
  });
  /* 播成功就清掉连续跳过计数 */
  a.addEventListener('playing', () => { wkState.skipCount = 0; });
  /* 在线播放时自动浮出字幕；暂停保留当前一行，播完清空 */
  a.addEventListener('play', () => { pauseOtherMedia(a); a.playbackRate = wkPlaybackRate; fsStart(); wkSyncBar(el); });
  a.addEventListener('pause', () => {
    fsStop(); wkSyncBar(el);
    /* 暂停 / 播放结束时补一次落库（force：不受 5s 节流限制） */
    try { pbSave(true); } catch (e) { /* ignore */ }
  });
  /* 拖动进度条时字幕实时跟随（见 fsBindSeekSync 注释） */
  fsBindSeekSync(a);
  a.addEventListener('loadedmetadata', () => { FS.idx = -1; wkSyncBar(el); });
  /* 进度/时长变化时刷新控制台的进度与时间显示 */
  a.addEventListener('timeupdate', () => {
    wkSyncBar(el, { light: true });
    /* 播放进度按秒落库：~5s 节流；同时顺手刷新播放列表面板当前行的进度条 */
    try { pbOnTimeUpdate(a); } catch (e) { /* ignore */ }
  });
  a.addEventListener('durationchange', () => wkSyncBar(el));
  /* 拖动/跳转播放位置后补一次落库（防抖 450ms，拖动过程中不刷库） */
  a.addEventListener('seeked', () => { try { pbOnSeeked(); } catch (e) { /* ignore */ } });
}

/* =====================================================================
   播放进度落库 · 「继续播放」 · 心跳重连（2026-11-30 改造）
   ---------------------------------------------------------------------
   后端契约见 _tool_work/PLAN.md 第 3 节。四件事：
     ① 进度按秒落库：timeupdate 每 ~5s 节流；pause / ended / 切歌 / seek /
        pagehide / beforeunload / visibilitychange(hidden) 补齐；关闭前用
        navigator.sendBeacon（Blob + application/json）保证请求能发出去。
     ② 启动续播：boot 时 GET /api/playback/state，位置有效就在首页顶部显示
        「继续播放」浮条；点它打开对应作品页 → 定位音轨 → seek 回原位置，
        并恢复 mode/queue/all。
     ③ 播放列表每行显示 mm:ss / mm:ss 与百分比进度条（数据来自 GET /api/playlist
        新增的 position/duration/updated；缺字段时容错成 0）。
     ④ 心跳每 15s GET /api/ping（AbortController 3s 超时），连续 2 次失败显示
        重连遮罩，每 3s 重试；恢复后自动 location.reload()
        （进度已落库，重载后会弹「继续播放」）。

   ⚠️ 这一整段是**旁路记录 / 辅助 UI**，不参与播放、连播、悬浮字幕、播放条
   召回的决策；所有函数都包 try/catch —— 后端接口还没上线时静默降级，
   绝不能因为「记进度失败」把正常播放搞坏。
   ===================================================================== */
const PB_SAVE_EVERY = 5000;      // timeupdate 落库节流间隔（毫秒）
const PB_RESUME_MIN = 3;         // 位置 ≤3s 不值得续播
const PB_RESUME_TAIL = 5;        // 距结尾 5s 内视为「已听完」
const PB_IGNORE_KEY = 'pbResumeIgnored';

const HB_INTERVAL = 15000;       // 心跳正常间隔
const HB_TIMEOUT = 3000;         // 单次心跳超时
const HB_RETRY = 3000;           // 掉线后的重试间隔
const HB_FAILS = 2;              // 连续失败几次弹遮罩

const PB_PROGRESS = { map: new Map(), at: 0, loading: false };

const PB = {
  inited: false,
  lastTickAt: 0,          // 上次「节流落库」时间
  lastKey: '',            // 上次落库快照指纹（audio|position.1）
  lastAt: 0,
  seekTimer: 0,           // 拖动后的防抖定时器
  lastBeaconAt: 0,
  restorePending: false,  // 续播 seek 定位期间禁止写库（防止把 0 写回去）
  resume: null,           // boot 拉到的可续播状态
  resumeTarget: null,     // 正在执行的续播目标（自动化测试探测用）
  posting: false,
  apiOk: false,           // /api/playback/state 是否可用（后端未上线时 false）
};

const HB = { inited: false, timer: 0, fails: 0, down: false, overlay: false };

/* ---------- 路径工具（Windows：忽略大小写 / 斜杠方向 / 重复分隔符） ---------- */
function pbNormPath(p) {
  return String(p || '').replace(/\//g, '\\').replace(/\\+/g, '\\').toLowerCase();
}
function pbSamePath(x, y) {
  return !!x && !!y && pbNormPath(x) === pbNormPath(y);
}
function pbDirOf(p) {
  const s = String(p || '');
  const i = Math.max(s.lastIndexOf('\\'), s.lastIndexOf('/'));
  return i > 0 ? s.slice(0, i) : '';
}

/* ===================== ① 进度快照 / 落库 ===================== */

/** 当前播放状态的快照（没有正在播放的音轨时返回 null）。
 *  字段与 PLAN §3 的 POST /api/playback/state 完全一致。 */
function pbSnapshot() {
  try {
    /* 回归测试会把音频源换成静音 blob（_streamUrlOverride）——
        那种「假音轨」绝不能写进真实播放进度，否则下次开机会弹一个假作品的
        「继续播放」。见 _test_pbar_reopen.py / _test_pbar.py。 */
    if (_streamUrlOverride) return null;
    const page = wkActivePage();
    const a = page && $('#wkAudio', page);
    if (!page || !a || !a.src) return null;
    const t = wkState.tracks[wkState.idx];
    if (!t || !t.display || !t.display.path) return null;
    const dur = (isFinite(a.duration) && a.duration > 0) ? a.duration : 0;
    const q = wkQueue(page);
    const queue = q.map((k) => {
      const tt = wkState.tracks[k];
      return (tt && tt.display && tt.display.path) ? tt.display.path : '';
    }).filter(Boolean);
    const nameEl = $('#wkName', page);
    return {
      audio: t.display.path,
      srt: t.srt || '',
      folder: page.dataset.folder || wkState.folder || pbDirOf(t.display.path),
      work: (nameEl && nameEl.textContent ? nameEl.textContent : '').trim(),
      title: t.title || t.name || baseName(t.display.path),
      position: Math.round((Number(a.currentTime) || 0) * 1000) / 1000,
      duration: Math.round(dur * 1000) / 1000,
      mode: wkMode(),
      queue,
      queue_index: q.indexOf(wkState.idx),
      all: !!wkState.all,
    };
  } catch (e) { return null; }
}

/** 把快照塞进本地进度表（让播放列表立刻显示新进度，不用等下一次 /api/playlist） */
function pbMapSet(snap) {
  try {
    if (!snap || !snap.audio) return;
    PB_PROGRESS.map.set(pbNormPath(snap.audio), {
      position: Number(snap.position) || 0,
      duration: Number(snap.duration) || 0,
      updated: '',
    });
  } catch (e) { /* ignore */ }
}

function pbPost(snap) {
  try {
    PB.posting = true;
    return fetch('/api/playback/state', {
      method: 'POST',
      /* X-Pb-Via 仅用于自动化测试区分请求通道（sendBeacon 无法带头）：
         backend 不读该头，未知请求头会被直接忽略，无副作用。 */
      headers: { 'Content-Type': 'application/json', 'X-Pb-Via': 'fetch' },
      body: JSON.stringify(snap),
    }).then((r) => {
      PB.posting = false;
      PB.apiOk = !!r.ok;
      return !!r.ok;
    }).catch(() => { PB.posting = false; PB.apiOk = false; return false; });
  } catch (e) { PB.posting = false; return Promise.resolve(false); }
}

/** 立即落库一次（自动化测试 / 手动触发用），返回 Promise<boolean> */
function pbSaveNow() {
  try {
    if (PB.restorePending) return Promise.resolve(false);
    const snap = pbSnapshot();
    if (!snap) return Promise.resolve(false);
    PB.lastKey = snap.audio + '|' + Number(snap.position || 0).toFixed(1);
    PB.lastAt = Date.now();
    PB.lastTickAt = PB.lastAt;
    pbMapSet(snap);
    return pbPost(snap);
  } catch (e) { return Promise.resolve(false); }
}

/** 落库。force=true 时不受 5s 节流限制（pause/ended/切歌/seek 用）。 */
function pbSave(force) {
  try {
    if (PB.restorePending) return;        // 续播定位中：别把 0 当成新进度写回去
    const snap = pbSnapshot();
    if (!snap) return;
    const now = Date.now();
    if (!force && (now - PB.lastTickAt) < PB_SAVE_EVERY) return;
    const key = snap.audio + '|' + Number(snap.position || 0).toFixed(1);
    /* 去重：同一首、同一位置（0.1s 精度）1.5s 内不重复发 */
    if (key === PB.lastKey && (now - PB.lastAt) < 1500) return;
    PB.lastKey = key; PB.lastAt = now; PB.lastTickAt = now;
    pbMapSet(snap);
    pbPost(snap);
  } catch (e) { /* 进度记录失败不能影响播放 */ }
}

/** 关闭/刷新前用 sendBeacon 发出去（fetch 在 unload 里可能被取消）。 */
function pbSaveBeacon() {
  try {
    if (PB.restorePending) return;
    const snap = pbSnapshot();
    if (!snap) return;
    const now = Date.now();
    if (PB.lastBeaconAt && (now - PB.lastBeaconAt) < 400) return;   // pagehide+beforeunload 双触发去重
    PB.lastBeaconAt = now;
    const body = JSON.stringify(snap);
    try {
      if (navigator.sendBeacon) {
        const blob = new Blob([body], { type: 'application/json' });
        if (navigator.sendBeacon('/api/playback/state', blob)) return;
      }
    } catch (e) { /* 落到 fetch keepalive */ }
    fetch('/api/playback/state', {
      method: 'POST', keepalive: true,
      /* X-Pb-Via 只用于测试区分「sendBeacon 通道」与「fetch 兜底」：
         backend 会过滤未知字段、也会忽略未知请求头，无副作用。 */
      headers: { 'Content-Type': 'application/json', 'X-Pb-Via': 'fetch-fallback' }, body,
    }).catch(() => {});
  } catch (e) { /* 关闭过程中的异常一律吞掉 */ }
}

/** timeupdate：节流落库 + 顺手刷新播放列表当前行的进度条 */
function pbOnTimeUpdate(a) {
  try {
    if (!a || a.paused) return;
    pbSave(false);
    pbTickList(a);
  } catch (e) { /* ignore */ }
}

/** 拖动/跳转后落库（防抖，拖动过程中不刷库） */
function pbOnSeeked() {
  try {
    clearTimeout(PB.seekTimer);
    PB.seekTimer = setTimeout(() => { try { pbSave(true); } catch (e) { /* ignore */ } }, 450);
  } catch (e) { /* ignore */ }
}

/** 列表打开时：当前行进度实时跟随 <audio> */
function pbTickList(a) {
  try {
    const box = $('#pbarListBox');
    if (!box || box.hidden) return;
    if (!a || !isFinite(a.duration) || a.duration <= 0) return;
    const body = $('#pbarListBody');
    const row = body && $('.pbar-row.cur', body);
    if (row) pbPaintRowProgress(row, a.currentTime, a.duration);
  } catch (e) { /* ignore */ }
}

/* ===================== ③ 播放列表进度（/api/playlist） ===================== */

/** 拉一次 /api/playlist 的进度表（15s 缓存；后端没上线/老接口下保持空表）。 */
async function pbLoadProgressMap(force) {
  try {
    const now = Date.now();
    if (!force && PB_PROGRESS.at && (now - PB_PROGRESS.at) < 15000) return PB_PROGRESS.map;
    if (PB_PROGRESS.loading) return PB_PROGRESS.map;
    PB_PROGRESS.loading = true;
    try {
      const d = await api('/api/playlist');
      const items = (d && Array.isArray(d.items)) ? d.items : [];
      const m = new Map();
      for (const it of items) {
        if (!it || !it.audio) continue;
        m.set(pbNormPath(it.audio), {
          position: Number(it.position) || 0,
          duration: Number(it.duration) || 0,
          updated: it.updated || '',
        });
      }
      PB_PROGRESS.map = m;
      PB_PROGRESS.at = Date.now();
    } finally { PB_PROGRESS.loading = false; }
  } catch (e) {
    /* 老接口（无 position/duration）或 404/500：保持空表，界面按 0 容错 */
  }
  return PB_PROGRESS.map;
}

function pbProgressOf(audio) {
  try { return PB_PROGRESS.map.get(pbNormPath(audio)) || null; } catch (e) { return null; }
}

/** 媒体库 / 播放列表条目后面那截「· 已听 12:34 / 30:00 (42%)」文本 */
function pbProgressText(audio) {
  try {
    const pr = pbProgressOf(audio);
    if (!pr) return '';
    const pos = Number(pr.position) || 0;
    const dur = Number(pr.duration) || 0;
    if (!(pos > 0) && !(dur > 0)) return '';
    const pct = dur > 0 ? Math.max(0, Math.min(100, Math.round(pos * 100 / dur))) : 0;
    return ` · 已听 ${fmtTime(pos)}${dur > 0 ? ' / ' + fmtTime(dur) : ''}${dur > 0 ? ` (${pct}%)` : ''}`;
  } catch (e) { return ''; }
}

/** 播放列表面板单行的进度信息：{pos,dur,pct,time,tip} */
function pbRowProg(t, k, isCur) {
  const out = { pos: 0, dur: 0, pct: 0, time: '--:--', tip: '' };
  try {
    let pos = 0, dur = 0;
    const pr = (t && t.display && t.display.path) ? pbProgressOf(t.display.path) : null;
    if (pr) { pos = Number(pr.position) || 0; dur = Number(pr.duration) || 0; }
    /* 当前正在播的那首：用 <audio> 实时值覆盖（打开列表看到的永远是最新进度） */
    if (isCur) {
      const p = wkActivePage();
      const a = p && $('#wkAudio', p);
      if (a && a.src) {
        pos = Number(a.currentTime) || 0;
        if (isFinite(a.duration) && a.duration > 0) dur = a.duration;
      }
    }
    if (!(dur > 0) && isFinite(wkDurCache[k]) && wkDurCache[k] > 0) dur = wkDurCache[k];
    if (dur > 0 && pos > dur) pos = dur;
    const pct = dur > 0 ? Math.max(0, Math.min(100, Math.round(pos * 100 / dur))) : 0;
    out.pos = pos; out.dur = dur; out.pct = pct;
    out.time = dur > 0 ? `${fmtTime(pos)} / ${fmtTime(dur)}`
      : (pos > 0 ? `${fmtTime(pos)} / --:--` : '--:--');
    out.tip = dur > 0 ? `已听 ${pct}%` : '';
  } catch (e) { /* ignore */ }
  return out;
}

function pbPaintRowProgress(row, pos, dur) {
  try {
    if (!row) return;
    pos = Number(pos) || 0; dur = Number(dur) || 0;
    if (!(dur > 0)) return;
    if (pos > dur) pos = dur;
    const pct = Math.max(0, Math.min(100, Math.round(pos * 100 / dur)));
    row.dataset.ppos = String(pos);
    row.dataset.pdur = String(dur);
    const fill = $('.pbar-row-prog-fill', row);
    if (fill) fill.style.width = pct + '%';
    const durEl = $('.pbar-row-dur', row);
    if (durEl) durEl.textContent = `${fmtTime(pos)} / ${fmtTime(dur)}`;
    const prog = $('.pbar-row-prog', row);
    if (prog) prog.title = `已听 ${pct}%`;
  } catch (e) { /* ignore */ }
}

/* ===================== ② 续播（「继续播放」浮条） ===================== */

function pbWhen(epoch) {
  try {
    const t = Number(epoch) || 0;
    if (!t) return '';
    const diff = Date.now() - t * 1000;
    if (diff < 0) return '刚刚';
    const m = Math.floor(diff / 60000);
    if (m < 1) return '刚刚';
    if (m < 60) return `${m} 分钟前`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h} 小时前`;
    const day = Math.floor(h / 24);
    if (day < 30) return `${day} 天前`;
    const d = new Date(t * 1000);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  } catch (e) { return ''; }
}

/** 状态是否值得弹「继续播放」：位置 >3s，且没播到结尾 5s 以内 */
function pbValidResume(st) {
  try {
    if (!st || typeof st !== 'object') return false;
    if (!st.audio || typeof st.audio !== 'string') return false;
    const pos = Number(st.position) || 0;
    const dur = Number(st.duration) || 0;
    if (!(pos > PB_RESUME_MIN)) return false;
    if (dur > 0 && pos >= (dur - PB_RESUME_TAIL)) return false;
    return true;
  } catch (e) { return false; }
}

/** 状态里的作品目录（老状态可能没 folder 字段 → 从音频路径推） */
function pbStateFolder(st) {
  try {
    const f = String((st && st.folder) || '').trim();
    if (f) return f;
    return pbDirOf((st && st.audio) || '');
  } catch (e) { return ''; }
}

/** 「忽略」指纹：同一首、位置差 30s 内视为同一条提示，本次不再弹 */
function pbIsIgnored(st) {
  try {
    if (!st || !st.audio) return false;
    const raw = localStorage.getItem(PB_IGNORE_KEY);
    if (!raw) return false;
    const x = JSON.parse(raw);
    if (!x || x.audio !== st.audio) return false;
    return Math.abs((Number(st.position) || 0) - (Number(x.position) || 0)) <= 30;
  } catch (e) { return false; }
}

/* 续播浮条元素：用兼容取法，避免「HTML 与 JS 的 id 口径不一致 → 浮条永不显示」。
   主 id：#resumeCard；旧别名：#resumeBar（早期草稿用的）。 */
function pbResumeEl() {
  return $('#resumeCard') || $('#resumeBar');
}

function pbBindResumeBtns() {
  try {
    const go = $('#resumeGo');
    if (go && go.dataset.bound !== '1') {
      go.dataset.bound = '1';
      go.addEventListener('click', () => { try { pbResume(); } catch (e) { /* ignore */ } });
    }
    /* 忽略按钮：主 id #resumeIgnore，别名 #resumeDismiss */
    const ig = $('#resumeIgnore') || $('#resumeDismiss');
    if (ig && ig.dataset.bound !== '1') {
      ig.dataset.bound = '1';
      ig.addEventListener('click', () => { try { pbIgnoreResume(); } catch (e) { /* ignore */ } });
    }
  } catch (e) { /* ignore */ }
}

function pbRenderResume(st) {
  try {
    const bar = pbResumeEl();
    if (!bar) return;
    const work = String(st.work || '').trim() || dirName(pbStateFolder(st)) || '上次播放';
    const track = String(st.title || '').trim() || baseName(st.audio || '');
    const title = $('#resumeTitle');
    if (title) title.textContent = work + ' · ' + track;
    const pos = Number(st.position) || 0;
    const dur = Number(st.duration) || 0;
    const modeTxt = { order: '顺序播放', one: '单曲循环', shuffle: '随机播放' }[st.mode] || '';
    const sub = $('#resumeSub');
    if (sub) {
      sub.textContent = [
        `上次听到 ${fmtTime(pos)}` + (dur > 0 ? ` / ${fmtTime(dur)}` : ''),
        modeTxt,
        pbWhen(st.updated),
      ].filter(Boolean).join(' · ');
    }
    bar.hidden = false;
    bar.dataset.audio = st.audio || '';
    /* 给内容让出顶部空间（浮条是 fixed，避免压住第一行；见 app.css） */
    try { document.body.classList.add('pb-resume'); } catch (e) { /* ignore */ }
    pbBindResumeBtns();
  } catch (e) { /* ignore */ }
}

function pbHideResume() {
  try {
    const bar = pbResumeEl();
    if (bar) bar.hidden = true;
    try { document.body.classList.remove('pb-resume'); } catch (e) { /* ignore */ }
    PB.resume = null;
  } catch (e) { /* ignore */ }
}

/** boot 时拉取：有有效位置才显示浮条；后端没实现接口时静默跳过 */
async function pbLoadResume() {
  try {
    const d = await api('/api/playback/state');
    PB.apiOk = true;
    const st = d && d.state;
    if (!pbValidResume(st)) return;
    if (pbIsIgnored(st)) return;
    PB.resume = st;
    pbRenderResume(st);
  } catch (e) {
    PB.apiOk = false;     // 404（后端未上线）/ 网络失败：不打扰用户
  }
}

function pbIgnoreResume() {
  const st = PB.resume;
  try {
    if (st) {
      localStorage.setItem(PB_IGNORE_KEY, JSON.stringify({
        audio: st.audio, position: Number(st.position) || 0, at: Date.now(),
      }));
    }
  } catch (e) { /* ignore */ }
  pbHideResume();
  snack('已忽略，本次不再提示');
}

/* ---------- 续播：打开作品页 → 定位音轨 → seek 回原位置 ---------- */

function pbFindTrackIdx(st) {
  try {
    if (!st || !st.audio) return -1;
    return pbFindTrackIdxByPath(st.audio);
  } catch (e) { return -1; }
}

function pbFindTrackIdxByPath(p) {
  try {
    if (!p) return -1;
    let i = wkState.tracks.findIndex((t) => t && t.display && pbSamePath(t.display.path, p));
    if (i >= 0) return i;
    /* 路径对不上（比如盘符从 A: 变 UNC）时退一步按文件名匹配 */
    const bn = baseName(p);
    if (!bn) return -1;
    return wkState.tracks.findIndex((t) =>
      t && pbSamePath(t.name || (t.display && t.display.name) || '', bn));
  } catch (e) { return -1; }
}

/** 等作品详情页真正 loadWork 完（路由 push 是同步的，build 是异步的） */
function pbWaitWorkPage(folder, timeout) {
  const limit = timeout || 15000;
  const key = 'work:' + folder;
  return new Promise((resolve) => {
    const t0 = Date.now();
    const tick = () => {
      try {
        const page = pages.get(key);
        const top = stack[stack.length - 1];
        if (page && top && top.key === key
            && page.dataset.folder === folder
            && wkState.folder === folder
            && wkState.tracks.length
            && $('#wkAudio', page)) {
          resolve(page);
          return;
        }
      } catch (e) { /* ignore */ }
      if (Date.now() - t0 > limit) { resolve(null); return; }
      setTimeout(tick, 100);
    };
    tick();
  });
}

/** seek 到指定位置：metadata 就绪后设置；设置后短暂禁止写库，防止把 0 写回去。
 *  返回 Promise<boolean>：定位完成（位置已写入 <audio>）后 resolve，
 *  供「继续播放」按钮与 CDP 自动化等待用。 */
function pbSeekWhenReady(a, pos) {
  return new Promise((resolve) => {
    if (!a) { PB.restorePending = false; resolve(false); return; }
    let settled = false;
    const done = (ok) => {
      if (settled) return;
      settled = true;
      /* 定位完成后再等一拍才允许落库，确保 timeupdate 读到的是新位置 */
      setTimeout(() => { PB.restorePending = false; }, 500);
      resolve(ok);
    };
    const apply = () => {
      if (settled) return;
      try {
        const dur = (isFinite(a.duration) && a.duration > 0) ? a.duration : 0;
        const target = dur > 0 ? Math.max(0, Math.min(pos, dur - 0.5)) : Math.max(0, pos);
        a.currentTime = target;
        done(true);
      } catch (e) {
        /* 忽略：有的容器此时还不能 seek，挂的兜底定时器会再试一次 */
        setTimeout(() => {
          if (settled) return;
          try {
            const dur = (isFinite(a.duration) && a.duration > 0) ? a.duration : 0;
            a.currentTime = dur > 0 ? Math.max(0, Math.min(pos, dur - 0.5)) : Math.max(0, pos);
            done(true);
          } catch (e2) { done(false); }
        }, 1200);
      }
    };
    try {
      if (a.readyState >= 1) { apply(); }
      else {
        a.addEventListener('loadedmetadata', apply, { once: true });
        a.addEventListener('canplay', apply, { once: true });
        setTimeout(apply, 8000);          // 兜底：媒体一直加载不出来也要尝试定位
        setTimeout(() => { done(false); }, 12000);   // 兜底：最长 12s 必须给测试一个答复
      }
    } catch (e) { PB.restorePending = false; resolve(false); }
  });
}

/** 点了「继续播放」（返回 Promise：定位完成/失败后 resolve，供 CDP 等待） */
async function pbResume() {
  const st = PB.resume;
  if (!st) return { ok: false, error: 'no-state' };
  const pos = Math.max(0, Number(st.position) || 0);
  const go = $('#resumeGo');
  if (go) go.disabled = true;
  try {
    const folder = pbStateFolder(st);
    if (!folder) { snack('找不到上次播放的作品目录，无法继续', true); return { ok: false, error: 'no-folder' }; }
    PB.resumeTarget = { folder, audio: st.audio || '', position: pos, idx: -1, at: Date.now() };
    /* 恢复播放模式（saveSetting 会同步更新 state.settings，wkMode() 立刻生效） */
    try {
      if (st.mode && ['order', 'one', 'shuffle'].includes(st.mode)) {
        saveSetting({ play_mode: st.mode }).catch(() => {});
      }
    } catch (e) { /* ignore */ }
    pbHideResume();
    snack(`正在打开作品并定位到 ${fmtTime(pos)}…`);
    openNav('work:' + encodeURIComponent(folder));
    const page = await pbWaitWorkPage(folder);
    if (!page) { snack('作品页加载超时，请重新打开该作品', true); return { ok: false, error: 'page-timeout' }; }
    const idx = pbFindTrackIdx(st);
    if (idx < 0) { snack('这个作品里找不到上次播放的音轨（可能已改动）', true); return { ok: false, error: 'track-not-found' }; }
    PB.resumeTarget.idx = idx;
    /* 恢复连播队列（把路径映射回当前音轨下标） */
    let queue = null;
    if (st.all !== false && Array.isArray(st.queue) && st.queue.length) {
      queue = st.queue.map((p) => pbFindTrackIdxByPath(p)).filter((k) => k >= 0);
      if (!queue.length) queue = null;
    }
    if (queue && !queue.includes(idx)) queue.push(idx);
    PB.restorePending = true;      // seek 落位前禁止写库
    wkState.queue = queue || null;
    wkPlayTrack(page, idx, st.all !== false);
    if (queue) wkState.queue = queue;   // 显式写回（wkPlayTrack 只会保 queue，不会覆盖）
    const a = $('#wkAudio', page);
    const seeked = await pbSeekWhenReady(a, pos);
    /* 浏览器拦截自动播放（没有用户手势）→ 位置已定位，提示用户按播放 */
    setTimeout(() => {
      try {
        const aa = $('#wkAudio', page);
        if (aa && aa.paused) {
          snack(`已定位到 ${fmtTime(pos)}，点播放继续（浏览器阻止了自动播放）`);
        }
      } catch (e) { /* ignore */ }
    }, 1200);
    return { ok: true, folder, idx, position: pos, seeked, paused: !!(a && a.paused) };
  } catch (e) {
    snack('继续播放失败：' + (e && e.message ? e.message : e), true);
    try { PB.restorePending = false; } catch (e2) { /* ignore */ }
    return { ok: false, error: String(e && e.message ? e.message : e) };
  } finally {
    if (go) go.disabled = false;
  }
}

/* ===================== ④ 心跳重连 ===================== */

function hbSchedule(ms) {
  try {
    clearTimeout(HB.timer);
    HB.timer = setTimeout(() => { hbPing(); }, ms);
  } catch (e) { /* ignore */ }
}

function hbShowOverlay(on) {
  try {
    const el = $('#hbOverlay');
    if (!el) return;
    el.hidden = !on;
    HB.overlay = !!on;
    try { document.body.classList.toggle('hb-down', !!on); } catch (e) { /* ignore */ }
  } catch (e) { /* ignore */ }
}

async function hbPing() {
  let ok = false;
  try {
    const ctrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    const to = ctrl ? setTimeout(() => { try { ctrl.abort(); } catch (e) {} }, HB_TIMEOUT) : 0;
    try {
      const r = await fetch('/api/ping', { signal: ctrl ? ctrl.signal : undefined, cache: 'no-store' });
      ok = !!r.ok;
      if (ok) {
        try { const d = await r.json(); if (d && d.ok === false) ok = false; } catch (e) { /* 非 JSON 也算通 */ }
      }
    } finally { if (to) clearTimeout(to); }
  } catch (e) { ok = false; }

  try {
    if (ok) {
      HB.fails = 0;
      if (HB.down) {
        /* 服务回来了：进度已在掉线前落库，直接重载（重载后会弹「继续播放」） */
        HB.down = false;
        hbShowOverlay(false);
        try { pbSaveBeacon(); } catch (e) { /* ignore */ }
        setTimeout(() => { try { location.reload(); } catch (e) { /* ignore */ } }, 350);
        return;
      }
      hbSchedule(HB_INTERVAL);
    } else {
      HB.fails += 1;
      if (HB.fails >= HB_FAILS) {
        HB.down = true;
        hbShowOverlay(true);
        hbSchedule(HB_RETRY);
      } else {
        hbSchedule(HB_INTERVAL);
      }
    }
  } catch (e) { hbSchedule(HB_INTERVAL); }
}

function hbInit() {
  if (HB.inited) return;
  HB.inited = true;
  hbSchedule(3000);       // 启动 3s 后第一次探活，之后每 15s
}

/** 注册关闭/切后台的落库监听（只注册一次） */
function pbInit() {
  if (PB.inited) return;
  PB.inited = true;
  try {
    window.addEventListener('pagehide', () => { try { pbSaveBeacon(); } catch (e) { /* ignore */ } });
    window.addEventListener('beforeunload', () => { try { pbSaveBeacon(); } catch (e) { /* ignore */ } });
    document.addEventListener('visibilitychange', () => {
      try { if (document.visibilityState === 'hidden') pbSaveBeacon(); } catch (e) { /* ignore */ }
    });
  } catch (e) { /* ignore */ }
}

/* ---- 播放进度 / 续播 / 心跳的自动化测试入口（CDP 用） ---- */
try {
  window.__pbDebug = {
    save: (force) => { pbSave(force !== false); return PB.lastKey; },
    saveNow: () => pbSaveNow(),
    beacon: () => { pbSaveBeacon(); return true; },
    snapshot: () => pbSnapshot(),
    resumeLoaded: () => PB.resume,
    validResume: (st) => pbValidResume(st),
    showResume: (st) => {
      if (!pbValidResume(st)) return false;
      PB.resume = st;
      pbRenderResume(st);
      return true;
    },
    resumeBarVisible: () => { const b = pbResumeEl(); return !!(b && !b.hidden); },
    resumeBarText: () => ({
      title: ($('#resumeTitle') || {}).textContent || '',
      sub: ($('#resumeSub') || {}).textContent || '',
    }),
    resume: () => pbResume(),
    resumeOpened: () => {
      const t = PB.resumeTarget || {};
      const page = t.folder ? pages.get('work:' + t.folder) : null;
      const a = page && $('#wkAudio', page);
      return {
        folder: t.folder || '',
        expectedIdx: (typeof t.idx === 'number' ? t.idx : -1),
        expectedPosition: Number(t.position) || 0,
        pageReady: !!(page && page.dataset.folder === t.folder),
        ready: !!(page && page.dataset.folder === t.folder && wkState.tracks.length),
        idx: wkState.idx,
        position: a ? Number(a.currentTime) || 0 : -1,
        paused: a ? !!a.paused : true,
        restorePending: PB.restorePending,
      };
    },
    ignore: () => { pbIgnoreResume(); return true; },
    ignored: (st) => {
      /* 无参调用时：浮条已隐藏（PB.resume=null）也要能查到「是否记录过忽略」 */
      if (st) return pbIsIgnored(st);
      if (PB.resume) return pbIsIgnored(PB.resume);
      try { return !!localStorage.getItem(PB_IGNORE_KEY); } catch (e) { return false; }
    },
    clearIgnored: () => { try { localStorage.removeItem(PB_IGNORE_KEY); } catch (e) {} return true; },
    progressMap: () => {
      const o = {};
      PB_PROGRESS.map.forEach((v, k) => { o[k] = v; });
      return o;
    },
    loadProgress: (force) => pbLoadProgressMap(force === true).then(() => PB_PROGRESS.map.size),
    rowProg: (k) => pbRowProg(wkState.tracks[k] || {}, k, k === wkState.idx),
    durCache: () => Object.assign({}, wkDurCache),
    durDebug: () => JSON.parse(JSON.stringify(WK_DUR_DBG)),
    progressText: (audio) => pbProgressText(audio),
    apiOk: () => PB.apiOk,
    restorePending: () => PB.restorePending,
    hb: () => {
      const b = $('#hbOverlay');
      return { fails: HB.fails, down: HB.down, overlay: !!(b && !b.hidden) };
    },
    ping: () => hbPing(),
    overlay: (on) => { hbShowOverlay(!!on); return true; },
    listRows: () => Array.from(document.querySelectorAll('#pbarListBody .pbar-row')).map((r) => ({
      k: r.dataset.pbarrow,
      pos: +r.dataset.ppos || 0,
      dur: +r.dataset.pdur || 0,
      time: (($('.pbar-row-dur', r) || {}).textContent) || '',
      pct: (($('.pbar-row-prog-fill', r) || {}).style || {}).width || '',
      sub: (($('.pbar-row-sub', r) || {}).textContent) || '',
    })),
    renderList: () => { wkRenderList(); return true; },
    openList: () => {
      const box = $('#pbarListBox');
      if (box && box.hidden) wkBarToggleList();
      return true;
    },
  };
} catch (e) { /* ignore */ }

/* ===================== 视频内联播放 =====================
   浏览器 <video> 播不了 mkv/avi/wmv 这类容器，后端 /api/transcode
   会实时把它们转封装成 mp4 流。转封装失败（编码也不兼容）时，
   提示用户改用系统播放器打开，不要给一个永远转圈的黑框。 */
const VK = { idx: -1, list: [], fallbackTried: false };

function wkPlayVideo(el, idx, chain) {
  const box = $('#wkVideoBox', el);
  const v = $('#wkVideo', el);
  const list = wkState.videos || [];
  const item = list[idx];
  if (!box || !v || !item) return;
  VK.idx = idx;
  VK.list = list;
  VK.fallbackTried = false;
  wkState.all = !!chain;
  box.hidden = false;

  const url = videoUrl(item.preferred.path);
  v.src = url;
  v.play().catch(() => {});
  $('#wkVideoTitle', el).textContent = item.title || baseName(item.preferred.path);
  const hint = $('#wkVideoHint', el);
  if (hint) {
    hint.textContent = isDirectPlayableVideo(item.preferred.path)
      ? '' : '该格式浏览器不原生支持，正在实时转封装播放（首次加载稍慢）';
  }
  /* 视频也能配字幕：mkv 内的字幕轨浏览器读不到，只认同目录的外挂 srt。
     没外挂字幕也照样调用 —— 浮窗会说明"这个视频没有外挂字幕"，
     而不是像以前那样什么都不发生（连提示都没有）。 */
  const srt = (item.preferred || {}).srt
    || (wkState.subsByKey && wkState.subsByKey[item.key]) || '';
  fsAttach(v, srt, item.title || baseName(item.preferred.path) || '');
  wkMarkPlayingVideo(el, idx);
  box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

function wkMarkPlayingVideo(el, idx) {
  $$('#wkVideos .row-item', el).forEach((r) => {
    r.classList.toggle('playing', +r.dataset.vrow === idx);
  });
}

function wkStopVideo(el) {
  const box = $('#wkVideoBox', el);
  const v = $('#wkVideo', el);
  if (v) { try { v.pause(); } catch (e) {} v.removeAttribute('src'); v.load(); }
  if (box) box.hidden = true;
  VK.idx = -1;
  fsStop(); fsPaint(null);
}

function bindVideoPlayer(el) {
  const v = $('#wkVideo', el);
  if (!v) return;
  /* 幂等：同 #wkAudio（loadWork 会重复调用），标记防重复绑定 */
  if (v.dataset.wkBound === '1') return;
  v.dataset.wkBound = '1';
  v.addEventListener('play', () => { pauseOtherMedia(v); v.playbackRate = wkPlaybackRate; fsStart(); });
  v.addEventListener('pause', () => fsStop());
  /* 拖动进度条时字幕实时跟随（见 fsBindSeekSync 注释） */
  fsBindSeekSync(v);
  v.addEventListener('ended', () => {
    fsStop(); fsPaint(null);
    if (!wkState.all) return;
    if (!wkPlayVideoNext(el, 1)) wkState.all = false;
  });
  /* 转封装/解码失败 → 提示走系统播放器，不留黑屏 */
  v.addEventListener('error', () => {
    const item = VK.list[VK.idx];
    if (!item) return;
    const hint = $('#wkVideoHint', el);
    if (hint) {
      hint.textContent = '浏览器解不了这个文件，可用右上角「用系统播放器打开」观看';
    }
    snack('这个视频无法在浏览器内播放，可改用系统播放器', true);
  });
  const close = $('#wkVideoClose', el);
  if (close) close.addEventListener('click', () => wkStopVideo(el));
  const prev = $('#wkVideoPrev', el);
  if (prev) prev.addEventListener('click', () => wkPlayVideoNext(el, -1, 'wrap'));
  const next = $('#wkVideoNext', el);
  if (next) next.addEventListener('click', () => wkPlayVideoNext(el, 1, 'wrap'));
}

/** 视频连播推进。boundary：'stop'（自然播完，默认）｜'wrap'（手动点按钮，首尾回绕） */
function wkPlayVideoNext(el, delta, boundary) {
  const q = wkState.videoOrder && wkState.videoOrder.length
    ? wkState.videoOrder : (wkState.videos || []).map((_, i) => i);
  const at = q.indexOf(VK.idx);
  if (at < 0) return false;
  let n = at + delta;
  if (n < 0 || n >= q.length) {
    if (boundary !== 'wrap') return false;
    n = (n % q.length + q.length) % q.length;
  }
  wkPlayVideo(el, q[n], true);
  return true;
}

/* ===================== 悬浮字幕（在线播放） =====================
   在线播放音轨/视频时自动浮出当前字幕。
   组合键 Ctrl+Shift+C 打开快速设置；设置页也有「悬浮字幕」区块。
   配置存 settings：float_sub / float_sub_mode / float_sub_size /
                   float_sub_pos / float_sub_offset / float_sub_bg
*/
/* label：当前播放的曲目名。没有字幕文件时拿它当提示行，
   让浮窗至少说明"正在播什么、缺的是字幕"而不是一片空白。 */
const FS = { audio: null, lines: [], idx: -1, forKey: '', raf: 0, label: '',
             pumpTimer: 0, pumpAt: 0 };
const FS_POS_KEY = 'floatSubPos';
const FS_KANA = /[\u3040-\u309f\u30a0-\u30ff\u30fc]/;
const FS_LATIN = /^[A-Za-z0-9\s'’\-.,!?…:;"()\[\]~]+$/;

function fsCfg() {
  const s = state.settings || {};
  return {
    on: !(s.float_sub === 0 || s.float_sub === '0' || s.float_sub === false),
    mode: s.float_sub_mode || 'both',
    size: Math.max(12, Math.min(72, Number(s.float_sub_size) || 24)),
    pos: s.float_sub_pos || 'bottom',
    offset: Number(s.float_sub_offset) || 0,
    /* 底色。默认 none = 无背景直显（用户要求：不要黑色底框）。
       旧配置里若已存过 dark，用户可在设置里改成「无底色」，
       也可以直接把设置项删掉回到默认。 */
    bg: s.float_sub_bg || 'none',
    /* 是否用原生独立置顶窗。默认开 —— 这正是用户要的效果。
       设成 0 则退回网页内那层 div（拍资料/录屏时可能更想要这个）。 */
    native: !(s.float_sub_native === 0 || s.float_sub_native === '0'
              || s.float_sub_native === false),
  };
}

/* ---------- 字幕解析：SRT / VTT / LRC / TXT ---------- */
function fsTime(str) {
  const m = String(str || '').match(/(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?/);
  if (!m) return null;
  return (+m[1] || 0) * 3600 + (+m[2] || 0) * 60 + (+m[3] || 0)
    + (+String(m[4] || '0').padEnd(3, '0')) / 1000;
}

/* 把一个时间块的多行拆成 日文 / 中文 / 罗马音：
   有假名 → 日文；纯汉字 → 中文；纯拉丁 → 罗马音（三行字幕的第三行） */
function fsSplit(body) {
  let jp = '', zh = '', rom = '';
  for (const raw of body) {
    const ln = String(raw).replace(/<[^>]*>/g, '').trim();
    if (!ln) continue;
    if (FS_LATIN.test(ln)) { if (!rom) rom = ln; continue; }
    if (FS_KANA.test(ln)) { if (!jp) jp = ln; else if (!zh) zh = ln; }
    else if (!zh) zh = ln;
    else if (!jp) jp = ln;
  }
  return { jp, zh, rom };
}

function fsParse(text, duration) {
  const src = String(text || '').replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
  const out = [];
  const push = (start, end, body) => {
    const s = fsSplit(body);
    if (!s.jp && !s.zh && !s.rom) return;
    out.push({ start, end, jp: s.jp, zh: s.zh, rom: s.rom });
  };
  if (/-->/.test(src)) {
    /* SRT / VTT */
    for (const block of src.split(/\n{2,}/)) {
      const ls = block.split('\n').filter((x) => x.trim() !== '');
      if (ls.length < 2) continue;
      const i = (/^\d+$/.test(ls[0].trim()) && /-->/.test(ls[1])) ? 1 : 0;
      const mm = (ls[i] || '').match(/([\d:.,]+)\s*-->\s*([\d:.,]+)/);
      if (!mm) continue;
      const st = fsTime(mm[1]), en = fsTime(mm[2]);
      if (st === null || en === null) continue;
      push(st, en, ls.slice(i + 1));
    }
  } else if (/\[\d{1,2}:\d{2}/.test(src)) {
    /* LRC：一行可带多个时间戳 */
    const marks = [];
    for (const ln of src.split('\n')) {
      const body = ln.replace(/\[[^\]]*\]/g, '').trim();
      if (!body) continue;
      for (const m of ln.matchAll(/\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]/g)) {
        marks.push({
          start: (+m[1]) * 60 + (+m[2]) + (+String(m[3] || '0').padEnd(3, '0')) / 1000,
          body,
        });
      }
    }
    marks.sort((a, b) => a.start - b.start);
    marks.forEach((m, i) => {
      const en = i + 1 < marks.length ? marks[i + 1].start : m.start + 4;
      push(m.start, en, m.body.split(/\s*\/\s*|\n/));
    });
  } else {
    /* TXT：没有时间轴，按行均分（拿到音频时长才准） */
    const rows = src.split('\n').map((x) => x.trim()).filter(Boolean);
    const total = Number(duration) > 0 ? Number(duration) : rows.length * 4;
    const step = rows.length ? total / rows.length : 4;
    rows.forEach((r, i) => push(i * step, (i + 1) * step, [r]));
  }
  out.sort((a, b) => a.start - b.start);
  return out;
}

/* ---------- 悬浮层 DOM ---------- */
function fsEl() {
  let el = document.getElementById('floatSub');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'floatSub';
  el.className = 'float-sub';
  el.hidden = true;
  el.innerHTML = '<div class="fs-handle"><md-icon>drag_indicator</md-icon>'
    + '<span>拖动移动 · 点击设置（Ctrl+Shift+C）</span></div>'
    + '<button class="fs-close" aria-label="关闭悬浮字幕" title="关闭悬浮字幕（设置里可重新打开）">'
    + '<md-icon>close</md-icon></button>'
    + '<div class="fs-body"></div>';
  document.body.appendChild(el);
  el.querySelector('.fs-close').addEventListener('click', (e) => {
    e.stopPropagation();
    saveSetting({ float_sub: 0 });
    fsHide();
    snack('悬浮字幕已关闭 · Ctrl+Shift+C 可重新打开');
  });  fsRestorePos(el);
  fsBindDrag(el);
  fsBindResize();
  return el;
}

function fsRestorePos(el) {
  let p = null;
  try { p = JSON.parse(localStorage.getItem(FS_POS_KEY) || 'null'); } catch (e) { p = null; }
  if (p && Number.isFinite(p.left) && Number.isFinite(p.top)) {
    el.style.left = p.left + 'px';
    el.style.top = p.top + 'px';
    el.style.bottom = 'auto';
    el.style.transform = 'none';
    el.classList.add('custom-pos');
  }
}

function fsResetPos() {
  const el = document.getElementById('floatSub');
  try { localStorage.removeItem(FS_POS_KEY); } catch (e) { /* ignore */ }
  if (!el) return;
  el.classList.remove('custom-pos');
  el.style.left = el.style.top = el.style.bottom = el.style.transform = '';
  fsApplyStyle(el);
}

function fsBindDrag(el) {
  let dx = 0, dy = 0, dragging = false;
  let downAt = null;
  const down = (e) => {
    if (e.target.closest('.fs-close')) return;
    dragging = true;
    el.classList.add('dragging');
    const r = el.getBoundingClientRect();
    const pt = e.touches ? e.touches[0] : e;
    dx = pt.clientX - r.left;
    dy = pt.clientY - r.top;
    downAt = { x: pt.clientX, y: pt.clientY, t: Date.now() };
    e.preventDefault();
  };
  const move = (e) => {
    if (!dragging) return;
    const pt = e.touches ? e.touches[0] : e;
    const w = el.offsetWidth, h = el.offsetHeight;
    const left = Math.max(4, Math.min(window.innerWidth - w - 4, pt.clientX - dx));
    const top = Math.max(4, Math.min(window.innerHeight - h - 4, pt.clientY - dy));
    el.style.left = left + 'px';
    el.style.top = top + 'px';
    el.style.bottom = 'auto';
    el.style.transform = 'none';
    el.classList.add('custom-pos');
    e.preventDefault();
  };
  const up = (e) => {
    if (!dragging) return;
    dragging = false;
    el.classList.remove('dragging');
    /* 几乎没移动 → 当成「点击悬浮条」，打开设置面板。
       这样即使组合键被外壳（WebView2/浏览器）拦下，也有一条可达路径。 */
    const pt = (e && (e.changedTouches ? e.changedTouches[0] : e)) || null;
    const tap = downAt && pt
      && Math.hypot(pt.clientX - downAt.x, pt.clientY - downAt.y) < 6
      && Date.now() - downAt.t < 450;
    downAt = null;
    if (tap) { fsOpenPanel(); return; }
    try {
      localStorage.setItem(FS_POS_KEY, JSON.stringify({
        left: parseFloat(el.style.left) || 0, top: parseFloat(el.style.top) || 0,
      }));
    } catch (err) { /* ignore */ }
  };
  el.addEventListener('mousedown', down);
  el.addEventListener('touchstart', down, { passive: false });
  window.addEventListener('mousemove', move);
  window.addEventListener('touchmove', move, { passive: false });
  window.addEventListener('mouseup', up);
  window.addEventListener('touchend', up);
}

/* 底部导航栏（窄屏）高度 —— 悬浮字幕必须落在它上方，否则会盖住导航 */
function fsNavHeight() {
  const nav = document.querySelector('.navbar');
  if (!nav || getComputedStyle(nav).display === 'none') return 0;
  return Math.round(nav.getBoundingClientRect().height) || 0;
}

function fsApplyStyle(el) {
  const c = fsCfg();
  el.classList.remove('pos-bottom', 'pos-top', 'bg-dark', 'bg-light', 'bg-none');
  if (!el.classList.contains('custom-pos')) {
    if (c.pos === 'top') {
      el.classList.add('pos-top');
      el.style.top = '';
      el.style.bottom = '';
    } else {
      el.classList.add('pos-bottom');
      el.style.top = '';
      /* 宽屏没有底部导航栏时交回 CSS（28px + 安全区）；窄屏则精确抬到导航栏之上 */
      const navH = fsNavHeight();
      el.style.bottom = navH ? (navH + 10) + 'px' : '';
    }
  }
  el.classList.add('bg-' + (['dark', 'light', 'none'].includes(c.bg) ? c.bg : 'none'));
  el.style.setProperty('--fs-size', c.size + 'px');
}

/* 窗口尺寸跨断点时导航栏会显隐，需要重新摆位 */
function fsBindResize() {
  if (FS.resizeBound) return;
  FS.resizeBound = true;
  let t = 0;
  window.addEventListener('resize', () => {
    clearTimeout(t);
    t = setTimeout(() => {
      const el = document.getElementById('floatSub');
      if (el && !el.hidden) fsApplyStyle(el);
    }, 150);
  });
}

/* ===================== 原生悬浮字幕窗（桌面版） =====================
   网页里的 #floatSub 有个先天限制：它被关在应用窗口内部，主窗口被别的程序
   挡住、或者被最小化，字幕就跟着看不见了。而「一边听音频一边做别的事」
   恰恰是悬浮字幕最主要的用法。

   桌面版（pywebview 外壳）因此改用 subtitle_overlay.py 提供的**真正的
   Windows 置顶分层窗口**：独立于主窗口、可透明穿透、点它也不抢焦点。
   浏览器 / 手机端继续用网页内那层 div，行为完全不变。

   设计要点：
     * 这是「显示器」的替换，不是新功能 —— 所有状态仍然只有 FS 这一份，
       fsPaint/fsShow/fsHide 是仅有的三个出口，不新增并行状态机。
     * fsPaint 每帧都会被 fsTick 调到，但内容绝大多数帧是没变的，
       所以推送前先**本地比对**，只在真变了才跨 IPC 调一次。
       不比对的话就是每秒几十次 pywebview 调用，白白卡主线程。
   ------------------------------------------------------------------ */
const FSN = {
  ready: false,      // 探测过且可用
  probed: false,
  busy: false,       // 上一次 IPC 还没回来，避免堆积
  want: null,        // 最新该显示的内容（丢帧时以它为准）
  sent: undefined,   // 上一次**真的推出去**的内容；undefined = 还没推过
  dirty: false,      // want 还没推出去
  style: '',         // 上次推过的样式序列化，变了才推
  on: true,          // 上次推过的显隐状态
  warnShown: false,
  /* 'pywebview' = 桌面版直连桥接；'http' = 网页版/托盘版走后端接口 */
  via: '',
  httpOk: false,     // 后端 /api/overlay/* 是否可用（探测结果）
};

/* ---------- 两种传输通道 ----------
   桌面版（pywebview）：window.pywebview.api.overlay_*，进程内直连，最快。
   网页版 / 托盘版 / 手机：后端 /api/overlay/*，由服务端那台机器建窗。
   两者方法名一一对应，所以下面统一成 fsnCall(name, args)。 */
async function fsnCall(name, ...args) {
  const api = desktopApi();
  const direct = api && typeof api['overlay_' + name] === 'function';
  if (direct) {
    return await api['overlay_' + name](...args);
  }
  /* 走 HTTP 兜底。注意桌面版也可能落到这里（桥接没注入时）。 */
  const body = {};
  if (name === 'push') body.line = args[0];
  else if (name === 'set_style') body.style = args[0];
  else if (name === 'place') { body.pos = args[0] ?? null; body.x = args[1] ?? null; body.y = args[2] ?? null; }
  const r = await fetch('/api/overlay/' + name.replace('set_style', 'style'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return await r.json();
}

/* 是否走原生独立置顶窗：要求「设置开了 + 桥接可用 + 探测通过」三条同时成立。
   任何一条不成立都自动退回网页内 div，绝不让用户面对一个什么都不显示的空白。 */
function fsNativeOk() {
  if (!fsCfg().native) return false;
  if (!FSN.ready) return false;
  /* pywebview 直连：方法在就一定能用 */
  const api = desktopApi();
  if (api && typeof api.overlay_push === 'function') return true;
  /* HTTP 兜底：探测通过就行 */
  return !!FSN.httpOk;
}

/* 桌面上「悬浮字幕」现在是一个独立窗口了，那条「拖动移动」的提示条
   在新外壳下没有意义（窗口本身就是可拖的，且没有点击设置的手势），隐藏掉 */
function fsnSyncHandleHint() {
  const el = document.getElementById('floatSub');
  if (el) el.classList.toggle('native-hidden', fsNativeOk());
}

async function fsnProbe(force) {
  /* ⚠️ 探测必须是可重入的。
     pywebview 注入桥接的时机和 pywebviewready 事件的到达顺序并不保证 ——
     真机上就出现过「事件先到、桥接后到」，此时探测拿到 null → 记为不可用。
     如果把这个结果缓存成永久的，后续桥接真的就绪了也再也不会重试，
     用户看到的就是「设置里没有这个开关、字幕只在窗口内显示」，
     而且刷新页面都救不回来（因为事件也不会再来一次）。
     所以：探测失败**不锁死**，只要还没成功，下一次调用就再试一遍。 */
  if (FSN.probed && FSN.ready && !force) return true;

  FSN.probed = true;

  /* ① 优先 pywebview 直连（桌面版，进程内、延迟最低） */
  const api = desktopApi();
  if (api && typeof api.overlay_available === 'function') {
    try {
      const r = await api.overlay_available();
      if (r && r.available) {
        FSN.ready = true;
        FSN.via = 'pywebview';
        fsnSyncHandleHint();
        fsRefresh();
        return true;
      }
    } catch (e) { /* 落到 HTTP 兜底 */ }
  }

  /* ② HTTP 兜底：网页版 / 托盘版 / 手机 —— 由服务端那台机器建窗。
        这是「播放音频自动开独立窗」在非桌面版下的**唯一**通路，
        以前完全没有，所以那两种启动方式下功能等于不存在。 */
  try {
    const r = await fetch('/api/overlay/status');
    if (r.ok) {
      const d = await r.json();
      /* 两个条件都要：后端所在机器有窗能力 + 这次请求来自本机
         （悬浮窗只允许本机控制，局域网访客开了开关也不会有反应）。 */
      const local = !!(state.info && state.info.local_client);
      if (d && d.available && local) {
        FSN.ready = true;
        FSN.httpOk = true;
        FSN.via = 'http';
        fsnSyncHandleHint();
        fsRefresh();
        return true;
      }
    }
  } catch (e) { /* 后端没有这个接口（老版本）→ 走 div */ }

  FSN.ready = false;
  FSN.httpOk = false;
  FSN.via = '';
  fsnSyncHandleHint();
  return false;
}

/* 样式映射：app.js 的设置 → 原生窗的 style 字典 */
function fsnStyle() {
  const c = fsCfg();
  return {
    size: c.size,
    mode: c.mode,
    bg: c.bg,
    pos: c.pos,
    /* 原生窗横跨整个屏幕，宽度上限按屏幕算（这里给 0 = 由 Python 侧定） */
    max_width: 0,
  };
}

function fsnPushStyle(force) {
  if (!fsNativeOk()) return;
  const s = JSON.stringify(fsnStyle());
  if (!force && s === FSN.style) return;
  FSN.style = s;
  Promise.resolve(fsnCall('set_style', fsnStyle())).catch(() => {});
}

/* 把要显示的行推给原生窗。
   注意 line 为 null 表示「这一时刻没有字幕」——原生窗会据此缩到最小并隐藏，
   所以这里必须能把 null 也推过去，不能简单地 return。 */
function fsnPush(line) {
  if (!fsNativeOk()) return;
  fsnPushStyle(false);
  const c = fsCfg();
  let payload = null;
  if (line) {
    const wantJp = c.mode === 'both' || c.mode === 'jp';
    const wantZh = c.mode === 'both' || c.mode === 'zh';
    payload = {
      jp: wantJp ? (line.jp || '') : '',
      zh: wantZh ? (line.zh || '') : '',
      rom: c.mode === 'both' ? (line.rom || '') : '',
    };
    if (!payload.jp && !payload.zh && !payload.rom) payload = null;
  }
  /* fsTick 每帧（~60fps）都会调到这里，但一帧字幕要显示好几秒。
     内容没变就完全不动 —— 否则就是每秒几十次跨 IPC 调用，
     白白占住主线程、还会把原生窗反复重绘成闪烁。
     FSN.sent 用序列化比较：对象引用每次都是新的，直接比对象永远不等。 */
  const key = JSON.stringify(payload);
  if (key === FSN.sent && !FSN.dirty) return;
  if (key === FSN.sent && FSN.dirty) { FSN.dirty = false; return; }
  FSN.want = payload;
  FSN.dirty = true;
  fsnFlush();
}

/* 节流：同一批同步调用合并成一次 IPC；上一次没回来就等它回来再补最新的 */
function fsnFlush() {
  if (!fsNativeOk() || FSN.busy || !FSN.dirty) return;
  const payload = FSN.want;
  FSN.dirty = false;
  FSN.sent = JSON.stringify(payload);
  FSN.busy = true;
  Promise.resolve(fsnCall('push', payload))
    .catch(() => { FSN.ready = false; FSN.httpOk = false; FSN.sent = undefined; fsnSyncHandleHint(); })
    .then(() => {
      FSN.busy = false;
      if (FSN.dirty) fsnFlush();     // 期间又变了 → 补最新那帧
    });
}

function fsnShow() {
  if (!fsNativeOk()) return;
  Promise.resolve(fsnCall('show')).catch(() => {});
}

function fsnHide() {
  if (!fsNativeOk()) return;
  Promise.resolve(fsnCall('hide')).catch(() => {});
}

/* 复位悬浮框位置：原生窗那边复位到预设位置 */
async function fsnResetPos() {
  if (!fsNativeOk()) return false;
  try {
    await fsnCall('place', fsCfg().pos, null, null);
    /* 原生窗自己会落盘新位置，把网页这边的旧记录也清掉保持一致 */
    try { localStorage.removeItem(FS_POS_KEY); } catch (e) { /* ignore */ }
    return true;
  } catch (e) {
    return false;
  }
}

/* ---------- 渲染与推进 ---------- */
function fsShow() {
  if (fsNativeOk()) { fsnSyncHandleHint(); fsnPush(FS.want); fsnShow(); return; }
  const el = fsEl();
  el.hidden = false;
  fsApplyStyle(el);
}

function fsHide() {
  if (fsNativeOk()) { fsnHide(); fsStop(); return; }
  const el = document.getElementById('floatSub');
  if (el) { el.classList.remove('show'); el.hidden = true; }
  fsStop();
}

function fsPaint(line) {
  /* 桌面版：交给原生置顶窗，网页内这层完全不参与 */
  if (fsNativeOk()) { fsnPush(line); return; }
  const el = fsEl();
  const body = el.querySelector('.fs-body');
  const c = fsCfg();
  if (!line) {
    body.innerHTML = '';
    el.classList.remove('show');
    return;
  }
  const wantJp = c.mode === 'both' || c.mode === 'jp';
  const wantZh = c.mode === 'both' || c.mode === 'zh';
  const parts = [];
  if (wantJp && line.jp) parts.push(`<div class="fs-jp">${esc(line.jp)}</div>`);
  if (wantZh && line.zh) parts.push(`<div class="fs-zh">${esc(line.zh)}</div>`);
  if (c.mode === 'both' && line.rom && (line.jp || line.zh)) parts.push(`<div class="fs-rom">${esc(line.rom)}</div>`);
  if (!parts.length && line.rom) parts.push(`<div class="fs-rom alone">${esc(line.rom)}</div>`);
  body.innerHTML = parts.join('');
  el.classList.toggle('show', parts.length > 0);
  fsApplyStyle(el);
}

function fsFind(t, hint) {
  const L = FS.lines;
  for (const k of [hint, hint + 1, hint + 2, hint - 1]) {
    if (k >= 0 && k < L.length && t >= L[k].start && t <= L[k].end) return k;
  }
  let lo = 0, hi = L.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (t < L[mid].start) hi = mid - 1;
    else if (t > L[mid].end) lo = mid + 1;
    else return mid;
  }
  return -1;
}

function fsTick() {
  const a = FS.audio;
  if (!a || !FS.lines.length || !fsCfg().on) return;
  const t = a.currentTime + fsCfg().offset / 1000;
  let i = FS.idx;
  if (i < 0 || i >= FS.lines.length || t < FS.lines[i].start || t > FS.lines[i].end) {
    i = fsFind(t, FS.idx);
  }
  if (i !== FS.idx) {
    FS.idx = i;
    fsPaint(i >= 0 ? FS.lines[i] : null);
  }
}

/* 拖动进度条 / 跳转时强制重算并重画。
   ⚠️ 为什么不能只靠 fsTick()：
     fsTick 里有一句 `if (i !== FS.idx)` 的短路 —— 只在**行号变了**才重画。
     拖动时行号经常来回落在同一行上（比如在同一句里小幅拖动、或者拖到
     紧邻的句子再拖回来），这句短路会把该有的重画吞掉。
     而且 fsTick 依赖 rAF 循环在跑：暂停状态下 rAF 已经停了（fsStart 的
     loop 见到 paused 就 return），拖动暂停中的播放器时根本没人调 fsTick。
   所以这里**无条件**把 idx 归零再算一次，并直接出图，不经过短路。 */
function fsSyncNow() {
  if (!FS.audio || !FS.lines.length) return;
  if (!fsCfg().on) return;
  FS.idx = -1;
  const t = FS.audio.currentTime + fsCfg().offset / 1000;
  const i = fsFind(t, 0);
  FS.idx = i;
  fsPaint(i >= 0 ? FS.lines[i] : null);
}

/* ---------- 字幕推进的两条驱动源 ----------
   ⭐⭐ 为什么不能只用 requestAnimationFrame：
     浏览器/WebView2 在**页面不可见**（窗口被别的程序挡住、被最小化、被切走）
     时会把 rAF 完全节流 —— 实测 1.5 秒内的回调数从 91 次掉到 **1 次**。
     而悬浮字幕最主要的用法恰恰就是「一边听音频一边做别的事」，
     此时原生置顶窗还好端端显示在最上面，**却没人往里推新字幕了** →
     用户看到的现象就是「软件不在最上图层时字幕不刷新」。

   所以推进必须有一条**不依赖页面可见性**的驱动源：
     ① `timeupdate` —— 媒体元素自己的事件，只要音频在播就会持续发
        （即使页面隐藏也照发，节流下限约 250ms，对字幕完全够用）；
     ② `setInterval` 兜底 —— 万一某个环境连 timeupdate 都掐，
        定时器仍然会跑（后台定时器会被降频，但不会像 rAF 那样归零）。
   rAF 保留，只作为「页面可见时」的高帧率补充，让画面更顺滑。
   ------------------------------------------------------------------ */
const FS_RENDER_MIN_MS = 60;   // 两次真正重算之间的最小间隔（约 16fps 上限）

/* 统一的推进入口：带节流，避免 timeupdate + interval + rAF 三路撞在一起
   把 fsTick 打成每秒几十次。 */
function fsPump() {
  const now = (typeof performance !== 'undefined' && performance.now)
    ? performance.now() : Date.now();
  if (now - (FS.pumpAt || 0) < FS_RENDER_MIN_MS) return;
  FS.pumpAt = now;
  fsTick();
}

function fsStart() {
  fsStop();
  /* ① rAF：页面可见时提供高帧率（被节流也不会出错，只是变慢） */
  const loop = () => {
    const a = FS.audio;
    if (!a || a.paused || a.ended) { FS.raf = 0; return; }
    fsPump();
    FS.raf = requestAnimationFrame(loop);
  };
  FS.raf = requestAnimationFrame(loop);
  /* ② 后台定时器兜底：不依赖页面可见性，是「窗口被挡住时仍能刷新」的关键 */
  FS.pumpTimer = setInterval(fsPump, 120);
}

function fsStop() {
  if (FS.raf) cancelAnimationFrame(FS.raf);
  FS.raf = 0;
  if (FS.pumpTimer) { clearInterval(FS.pumpTimer); FS.pumpTimer = 0; }
}

/**
 * 把「拖动进度条 → 字幕实时跟随」需要的监听一次性挂好。
 *
 * ⚠️ 之前三处播放器都**只监听 `seeked`**，而 `seeked` 是「**跳转完成**」才触发的：
 *    拖动过程中（鼠标按住不放、value 一直在变）它一次都不发，所以字幕全程
 *    停在拖动前那一行，松手才跳一下 —— 用户看到的就是「字幕不跟随进度条」。
 *
 * 现在补齐拖动全过程的三个时机：
 *   seeking   —— 跳转开始，立刻按新位置出字幕（Chrome 在拖动中会连续发）
 *   input     —— 拖动条自身的 value 变化；原生控件不冒泡，所以要带 capture
 *               捕获阶段拿，才能在下游任何 stopPropagation 之前收到
 *   seeked    —— 松手后的最终落点，兜底（保证终点一定准）
 *   timeupdate —— 位置变了就跟随。它身兼两职：
 *                a) 拖动中当「跟随」用；
 *                b) ⭐ **正常播放时是后台推进的唯一可靠来源** ——
 *                   页面被遮挡时 rAF 被浏览器节流到几乎为 0，
 *                   而 timeupdate 由媒体元素自己发，照常触发。
 *                   「窗口不在最上层字幕就停更」就是靠它修的。
 *
 * 另外暂停状态下 rAF 循环是停的，光靠 fsTick 不会有人推进 ——
 * 所以拖动相关的三个事件统一走 fsSyncNow()（无条件重算+出图）。
 */
function fsBindSeekSync(media) {
  if (!media || media.dataset.fsSeekBound === '1') return;
  media.dataset.fsSeekBound = '1';
  /* 拖动中/跳转时的强制同步：无条件重算、直接出图，不走 fsTick 的短路 */
  const sync = () => fsSyncNow();
  media.addEventListener('seeking', sync);
  media.addEventListener('seeked', sync);
  /* range 控件的 input 不冒泡到 media 元素，但在**捕获**阶段会经过它 */
  media.addEventListener('input', sync, true);
  media.addEventListener('progress', sync);
  /* timeupdate 双职责：正常播放时推进（后台不掉线），拖动时同步。
     播放中用 fsPump（带节流，跟 rAF 共用同一条路径，不会重复重算）；
     暂停中才用 fsSyncNow（此时没有推进来源，必须无条件重算）。 */
  media.addEventListener('timeupdate', () => {
    if (media.paused) sync(); else fsPump();
  });
}

/**
 * 把播放器和字幕绑起来。播放时自动浮出，没有字幕/已关闭则隐藏。
 *
 * ⚠️ 旧实现在 srtPath 为空时直接 `fsHide(); return;` —— **什么都不显示、也不提示**。
 * 用户播放一条没有字幕的音轨，看到的就是"字幕功能根本不存在"。所以现在改成：
 *   有字幕  → 正常逐行显示；
 *   没字幕  → 浮窗仍然弹出，显示一行明确的状态（歌名 / "这条音轨没有字幕"），
 *             并给出可操作的建议。至少让人知道功能在跑、缺的是什么。
 *
 * @param audioEl  当前 <audio> 元素
 * @param srtPath  该音轨对应的字幕文件绝对路径（可空）
 * @param label    这条音轨的显示标题（无字幕时拿来当提示，可空）
 */
async function fsAttach(audioEl, srtPath, label) {
  FS.audio = audioEl || null;
  const c = fsCfg();
  if (!FS.audio) { fsHide(); return; }
  FS.label = label || FS.label || '';
  if (!c.on) {
    fsHide();
    // 即使悬浮字幕关着，仍静默加载时间轴以便在进度条上画出人声橙色竖线
    if (!srtPath) {
      FS.forKey = '';
      FS.lines = [];
      if (typeof wkPaintCueTicks === 'function') wkPaintCueTicks(FS.audio.duration || 0);
      return;
    }
    if (FS.forKey !== srtPath || !FS.lines.length) {
      FS.forKey = srtPath;
      FS.lines = [];
      FS.idx = -1;
      try {
        const r = await fetch(fileUrl(srtPath, true));
        if (r.ok) {
          const text = await r.text();
          const dur = Number.isFinite(FS.audio.duration) ? FS.audio.duration : 0;
          FS.lines = fsParse(text, dur);
        }
      } catch (e) { /* ignore */ }
    }
    if (typeof wkPaintCueTicks === 'function' && FS.audio && FS.audio.duration) {
      wkPaintCueTicks(FS.audio.duration);
    }
    return;
  }

  /* ---- 没有字幕文件：不再静默隐藏，改为浮出一行状态 ---- */
  if (!srtPath) {
    if (FS.forKey === '__nols__' + FS.label && !FS.lines.length) {
      fsShow(); fsTick(); fsStart(); return;
    }
    FS.forKey = '__nols__' + FS.label;
    FS.lines = [];
    FS.idx = -1;
    FS.lines = [{
      start: 0, end: Number.POSITIVE_INFINITY,
      jp: FS.label || '', zh: '这条音轨还没有字幕', rom: '',
      _hint: true,
    }];
    fsShow();
    fsPaint(FS.lines[0]);
    fsStart();
    return;
  }

  if (FS.forKey === srtPath && FS.lines.length && !FS.lines[0]._hint) {
    fsShow(); fsTick(); fsStart(); return;
  }
  FS.forKey = srtPath;
  FS.lines = [];
  FS.idx = -1;
  fsShow();
  fsPaint(null);
  try {
    const r = await fetch(fileUrl(srtPath, true));
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const text = await r.text();
    const dur = Number.isFinite(FS.audio.duration) ? FS.audio.duration : 0;
    FS.lines = fsParse(text, dur);
    if (!FS.lines.length) {
      FS.lines = [{
        start: 0, end: Number.POSITIVE_INFINITY,
        jp: FS.label || '', zh: '字幕文件是空的（没有时间轴内容）', rom: '',
        _hint: true,
      }];
      fsPaint(FS.lines[0]);
      snack('字幕文件里没有可用的时间轴内容', true);
      return;
    }
    fsShow();
    fsTick();
    fsStart();
    if (typeof wkPaintCueTicks === 'function' && FS.audio && FS.audio.duration) {
      wkPaintCueTicks(FS.audio.duration);
    }
  } catch (e) {
    FS.lines = [{
      start: 0, end: Number.POSITIVE_INFINITY,
      jp: FS.label || '', zh: '字幕加载失败：' + e.message, rom: '',
      _hint: true,
    }];
    fsPaint(FS.lines[0]);
    snack('字幕加载失败：' + e.message, true);
  }
}

/* 设置变化后立即生效（字号/语言/位置/背景/开关） */
function fsRefresh() {
  const c = fsCfg();
  wkSyncFloatBtn();
  if (fsNativeOk()) {
    fsnSyncHandleHint();
    if (!c.on) { fsnHide(); return; }
    fsnPushStyle(true);
    if (FS.audio && FS.lines.length) {
      FS.idx = -1;
      /* 重新按当前模式渲染这一时刻该显示的行，然后推过去 */
      fsTick();
      fsnShow();
      if (!FS.audio.paused) fsStart();
    } else {
      fsnPush(null);
    }
    return;
  }
  const el = document.getElementById('floatSub');
  if (!el) return;
  if (!c.on) { fsHide(); return; }
  fsApplyStyle(el);
  if (FS.audio && FS.lines.length) {
    fsShow();
    FS.idx = -1;
    fsTick();
    if (!FS.audio.paused) fsStart();
  } else {
    fsPaint(null);
  }
}

/* ---------- 快速设置（组合键 Ctrl+Shift+C） ---------- */
function fsFormHTML() {
  const c = fsCfg();
  /* 原生窗现在**不再只属于桌面版**：网页版/托盘版只要能连到本机后端，
     也能让服务端那台机器弹独立置顶窗（走 /api/overlay/*）。
     所以门控改成「探测通过就行」，不再要求 isDesktop()。 */
  const nativeRow = FSN.ready ? formRow({
    label: '用独立窗口显示',
    supporting: '字幕会浮在**所有**窗口之上（包括本程序之外的程序），窗口被挡住或最小化也不影响。'
      + '关掉则只在窗口内部显示',
    control: `<md-switch id="fsNative"${c.native ? ' selected' : ''}></md-switch>`,
  }) : '';
  return nativeRow + formRow({
    label: '播放时显示悬浮字幕',
    supporting: '在线播放音轨/视频时自动浮出当前字幕',
    control: `<md-switch id="fsOn"${c.on ? ' selected' : ''}></md-switch>`,
  }) + formRow({
    label: '显示语言',
    control: `<md-filled-select id="fsMode"></md-filled-select>`,
  }) + formRow({
    label: '字号',
    supporting: '拖动即时预览，松开即保存',
    /* 从「只有 10 档预设的下拉框」改成滑块：
       下拉框里能选的只有那几个固定值，用户想调成 26px 就没辙，
       而且拖的时候看不到实际效果，只能反复开关面板试 ——
       体感就是「根本调不了」。滑块 + 实时预览才是这里该有的形态。 */
    control: `<div class="fs-size-ctl">
      <md-slider id="fsSize" min="12" max="72" step="1"
        value="${c.size}" labeled ticks></md-slider>
      <span class="fs-size-val" id="fsSizeVal">${c.size} px</span>
    </div>`,
    wide: true,
  }) + formRow({
    label: '默认位置',
    supporting: '拖动悬浮框可自由摆放，拖动后以手放的位置为准',
    control: `<md-filled-select id="fsPos"></md-filled-select>`,
  }) + formRow({
    label: '底色',
    control: `<md-filled-select id="fsBg"></md-filled-select>`,
  }) + formRow({
    label: '时间偏移',
    supporting: '字幕比声音早出现就调成负数，晚出现就调成正数（毫秒）',
    control: `<md-outlined-text-field id="fsOffset" type="number" suffix-text="ms"
      style="width:150px"></md-outlined-text-field>`,
  }) + formRow({
    label: '悬浮框位置',
    supporting: FS.lines.length ? `已载入字幕 ${FS.lines.length} 行` : '还没有正在播放的字幕',
    control: `<div style="display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap">
      <md-text-button id="fsReset">复位到默认位置</md-text-button>
      <md-text-button id="fsTest">试一下</md-text-button></div>`,
    wide: true,
  });
}

function fsFillForm(scope) {
  const c = fsCfg();
  fillSelect($('#fsMode', scope), [
    { value: 'both', label: '中日双语' },
    { value: 'jp', label: '只要日文' },
    { value: 'zh', label: '只要中文' },
  ], c.mode);
  /* 字号现在是滑块，赋值不能走 fillSelect；这里只刷新数值显示 */
  fillSizeControl(scope, c.size, false);
  fillSelect($('#fsPos', scope), [
    { value: 'bottom', label: '底部居中' },
    { value: 'top', label: '顶部居中' },
  ], c.pos);
  fillSelect($('#fsBg', scope), [
    { value: 'none', label: '无底色（直接显示，推荐）' },
    { value: 'dark', label: '深色半透明' },
    { value: 'light', label: '浅色半透明' },
  ], c.bg);
  const off = $('#fsOffset', scope);
  if (off) setTimeout(() => { off.value = String(c.offset); }, 0);
}

/* 字号滑块的赋值。useCfg=true 时才把值从设置里读回来（拖动中不要回读，
   否则中途会跳回旧值把正在拖的手感打断）。 */
function fillSizeControl(scope, size, useCfg) {
  const el = $('#fsSize', scope);
  const lab = $('#fsSizeVal', scope);
  const v = Math.max(12, Math.min(72, Math.round(Number(useCfg ? fsCfg().size : size) || 24)));
  if (el) {
    /* md-slider 的 value 是 number 类型，字符串会被判为非法值 */
    if (Number(el.value) !== v) el.value = v;
  }
  if (lab) lab.textContent = v + ' px';
}

function fsBindForm(scope, onChange) {
  const sw = $('#fsOn', scope);
  if (sw) sw.addEventListener('change', () => {
    saveSetting({ float_sub: sw.selected ? 1 : 0 });
    fsRefresh();
    if (onChange) onChange();
  });
  const nv = $('#fsNative', scope);
  if (nv) nv.addEventListener('change', () => {
    saveSetting({ float_sub_native: nv.selected ? 1 : 0 });
    /* 切换显示方式要先把另一边收干净，否则会出现「两层同时显示」 */
    const el = document.getElementById('floatSub');
    if (el) { el.classList.remove('show'); el.hidden = true; }
    fsnHide();
    fsRefresh();
    snack(nv.selected ? '改用独立置顶窗口显示' : '改回窗口内显示');
    if (onChange) onChange();
  });
  const bind = (sel, key, cast) => {
    const el = $(sel, scope);
    if (!el) return;
    el.addEventListener('change', () => {
      saveSetting({ [key]: cast ? cast(el.value) : el.value });
      fsRefresh();
      if (onChange) onChange();
    });
  };
  bind('#fsMode', 'float_sub_mode');
  bind('#fsPos', 'float_sub_pos');
  bind('#fsBg', 'float_sub_bg');

  /* 字号滑块：input 事件高频，拖动中只改预览；change 才是落盘时机。
     这样拖动全程看得见效果，又不会每秒写几十次数据库。 */
  const fsSize = $('#fsSize', scope);
  if (fsSize) {
    const apply = (persist) => {
      const v = Math.max(12, Math.min(72, Math.round(Number(fsSize.value) || 24)));
      const lab = $('#fsSizeVal', scope);
      if (lab) lab.textContent = v + ' px';
      /* 预览：直接改悬浮框的 CSS 变量 + 推给原生窗。
         不经过 saveSetting，所以不会触发整页重建、拖动不会卡。 */
      const el = document.getElementById('floatSub');
      if (el) el.style.setProperty('--fs-size', v + 'px');
      if (fsNativeOk()) {
        FSN.style = '';                    // 强制下一帧重推样式
        fsnPushStyle(true);
      }
      if (persist) {
        saveSetting({ float_sub_size: v });
        fsRefresh();
        if (onChange) onChange();
      }
    };
    fsSize.addEventListener('input', () => apply(false));
    fsSize.addEventListener('change', () => apply(true));
  }
  const off = $('#fsOffset', scope);
  if (off) {
    off.addEventListener('change', () => {
      const v = Math.max(-10000, Math.min(10000, Number(off.value) || 0));
      off.value = String(v);
      saveSetting({ float_sub_offset: v });
      FS.idx = -1;
      fsRefresh();
    });
  }
  const rst = $('#fsReset', scope);
  if (rst) rst.addEventListener('click', async () => {
    /* 原生窗模式下位置由 Python 侧持久化，复位也要走那条路 */
    const done = await fsnResetPos().catch(() => false);
    if (!done) fsResetPos();
    snack('悬浮框已复位');
  });
  const tst = $('#fsTest', scope);
  if (tst) tst.addEventListener('click', () => fsDemo());
}

/* 预览：没有字幕在播时也能看效果（7 秒后自动恢复真实字幕） */
function fsDemo() {
  const demo = [
    { jp: 'おやすみなさい、いい夢を。', zh: '晚安，做个好梦。', rom: 'oyasuminasai, ii yume wo.' },
    { jp: 'ゆっくり休んでくださいね。', zh: '好好休息吧。', rom: 'yukkuri yasunde kudasai ne.' },
  ];
  const wasPlaying = !!(FS.audio && !FS.audio.paused && FS.lines.length);
  fsStop();
  clearInterval(FS.demo);
  let i = 0;

  if (fsNativeOk()) {
    /* 原生窗在独立窗口里，先把它叫出来再推内容 */
    fsnPushStyle(true);
    fsnPush(demo[0]);
    fsnShow();
    FS.demo = setInterval(() => {
      i = (i + 1) % demo.length;
      fsnPush(demo[i]);
    }, 2200);
    clearTimeout(FS.demoEnd);
    FS.demoEnd = setTimeout(() => {
      clearInterval(FS.demo);
      FS.demo = 0;
      if (wasPlaying) { FS.idx = -1; fsTick(); fsStart(); }
      else { fsnPush(null); fsnHide(); }
    }, 7000);
    return;
  }

  const el = fsEl();
  el.hidden = false;
  fsApplyStyle(el);
  fsPaint(demo[0]);
  FS.demo = setInterval(() => {
    i = (i + 1) % demo.length;
    fsPaint(demo[i]);
  }, 2200);
  clearTimeout(FS.demoEnd);
  FS.demoEnd = setTimeout(() => {
    clearInterval(FS.demo);
    FS.demo = 0;
    if (wasPlaying) { FS.idx = -1; fsShow(); fsTick(); fsStart(); }
    else fsPaint(null);
  }, 7000);
}

/* 组合键 Ctrl+Shift+C → 打开悬浮字幕快速设置 */
function fsOpenPanel() {
  const body = $('#pickBody');
  const el = fsEl();
  el.hidden = false;
  if (!FS.audio || FS.audio.paused) fsDemo();   // 没在播放就先给个预览，方便调
  return openPick({
    title: '悬浮字幕',
    okLabel: '完成',
    render: (b) => {
      b.innerHTML = `<div class="m3-list surface-form" id="fsForm">${fsFormHTML()}</div>
        <div class="muted small" style="margin-top:10px">
          播放音轨/视频时会自动浮出字幕；直接拖动悬浮框可随意摆放。</div>`;
      const scope = $('#fsForm', b) || b;
      fsFillForm(scope);
      fsBindForm(scope);
    },
  });
}

/* 停掉预览；若确实在预览中，把画面交还给真实字幕 */
function fsStopDemo() {
  const wasDemo = !!FS.demo;
  if (FS.demo) { clearInterval(FS.demo); FS.demo = 0; }
  if (FS.demoEnd) { clearTimeout(FS.demoEnd); FS.demoEnd = 0; }
  if (!wasDemo) return;
  if (FS.audio && FS.lines.length) {
    FS.idx = -1;
    fsShow();
    fsTick();
    if (!FS.audio.paused) fsStart();
  } else {
    fsPaint(null);
  }
}

function fsBindHotkey() {
  window.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || !e.shiftKey) return;
    if (e.altKey) return;
    if (!/^c$/i.test(e.key)) return;
    const t = e.target;
    const tag = (t && t.tagName) || '';
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag) || (t && t.isContentEditable)) return;
    e.preventDefault();
    fsOpenPanel();
  });
}

/* 更换封面：选择作品文件夹内的任意一张图片（也可手填路径） */
async function openCoverPicker(folder) {
  let choice;
  let items = [];
  const load = async (body) => {
    body.innerHTML = `<div class="muted small" id="cvSrc">读取中…</div>
      <div class="grid-pick" id="cvGrid">${emptyState('hourglass_empty', '读取中…')}</div>
      <md-outlined-text-field id="cvPath" label="或手动填写图片路径"
        placeholder="C:/.../cover.jpg" style="width:100%"></md-outlined-text-field>
      <div class="muted small">点选作品文件夹里的图片；也可以直接填任意图片路径。</div>`;
    try {
      const d = await api('/api/work/images?folder=' + encodeURIComponent(folder));
      items = d.items || [];
      const srcMap = { user: '手动指定', auto: '自动挑选（目录内图片）',
        embedded: '音频内嵌封面', frame: '视频抽帧', none: '暂无封面' };
      const hint = $('#cvSrc', body);
      if (hint) hint.textContent = '当前：' + (srcMap[d.source] || d.source || '未知');
      const grid = $('#cvGrid', body);
      if (!grid) return;
      grid.innerHTML = items.length
        ? items.map((i, k) => `<button class="pick-cell${i.is_cover ? ' sel' : ''}" data-cv="${k}">
            <img src="${esc(i.url)}" alt="" loading="lazy">
            <span class="cap" title="${esc(i.name)}">${esc(i.name)}</span>
            <span class="tick"><md-icon>check</md-icon></span>
          </button>`).join('')
        : emptyState('image_not_supported', '这个作品文件夹里没有图片',
            '把图片放进作品文件夹，或直接填写图片路径');
    } catch (e) {
      body.innerHTML = emptyState('error', '读取图片失败', e.message);
    }
  };
  return openPick({
    title: '更换作品封面',
    okLabel: '保存封面',
    render: (body) => load(body),
    onClick: (e) => {
      const c = e.target.closest('[data-cv]');
      if (!c) return;
      const body = $('#pickBody');
      $$('.pick-cell', body).forEach((x) => x.classList.remove('sel'));
      c.classList.add('sel');
      choice = items[+c.dataset.cv].path;
      const pf = $('#cvPath', body);
      if (pf) pf.value = '';
    },
    onOk: async () => {
      const manual = ($('#cvPath') ? $('#cvPath').value : '').trim();
      const val = manual || choice;
      if (!val) { snack('请选择一张图片，或填写图片路径', true); return false; }
      await postJSON('/api/work/cover', { folder, cover: val });
      _SCAN_STALE.add(folder);
      snack('封面已更新');
      const cur = stack[stack.length - 1];
      if (cur && cur.key === 'work:' + folder) loadWork(pages.get(cur.key), folder);
      return true;
    },
  });
}


/* ===================== 页面：媒体库列表（下钻） ===================== */
function buildLibraryList(el, mode) {
  const starred = mode === 'starred';
  el.innerHTML = `
    <div class="page-inner">
      <div class="search-bar">
        <md-outlined-text-field id="libSearch" label="搜索音频文件名"
          placeholder="输入关键字过滤"></md-outlined-text-field>
      </div>
      <div class="m3-list" id="libList">${emptyState('hourglass_empty', '加载中…')}</div>
    </div>`;
  const input = $('#libSearch', el);
  let t = null;
  input.addEventListener('input', () => {
    clearTimeout(t);
    t = setTimeout(() => loadLib(el, starred, input.value.trim()), 220);
  });
  loadLib(el, starred, '');
}

async function loadLib(el, starred, q) {
  const box = $('#libList', el);
  try {
    const d = await api(`/api/library?starred=${starred ? 1 : 0}&q=${encodeURIComponent(q)}`);
    const items = d.items || [];
    if (!items.length) {
      box.classList.remove('m3-list');
      box.innerHTML = q
        ? emptyState('search_off', '没有匹配的结果', `没有文件名包含“${q}”`)
        : emptyState(starred ? 'star_border' : 'library_music',
            starred ? '还没有加星标的内容' : '媒体库为空',
            starred ? '在列表里点星标图标即可收藏' : '在“翻译”页处理音频后会自动加入');
      return;
    }
    /* 每行补一截「已听 mm:ss / mm:ss」——进度来自 /api/playlist 新字段，
       老接口没有 → pbProgressText 返回空串，界面与原来完全一致 */
    await pbLoadProgressMap();
    box.classList.add('m3-list');
    box.innerHTML = items.map((it) => `
      <div class="row-item" data-nav="media:${encodeURIComponent(it.audio)}">
        <md-ripple></md-ripple>
        ${thumbHTML(it.cover, it.name)}
        <div class="texts">
          <span class="primary">${esc(it.name)}</span>
          <span class="supporting">${it.work ? esc(it.work) + ' · ' : ''}${
            it.exists ? (it.srt ? '有字幕' : '无字幕') : '文件已移动或删除'}${
            pbProgressText(it.audio)}</span>
        </div>
        <div class="tail">
          <md-icon-button data-star="${esc(it.audio)}" aria-label="切换星标">
            <md-icon>${it.starred ? 'star' : 'star_border'}</md-icon>
          </md-icon-button>
        </div>
      </div>`).join('');
  } catch (e) {
    box.innerHTML = emptyState('error', '加载失败', e.message);
  }
}

/* ===================== 页面：收藏夹详情 ===================== */
function buildCollection(el, cid) {
  el.innerHTML = `
    <div class="page-inner">
      <div class="section-head">
        <span class="section-title" id="collHead">加载中…</span>
      </div>
      <div class="m3-list" id="collList">${emptyState('hourglass_empty', '加载中…')}</div>
    </div>
    <md-fab class="page-fab" data-act="coll-add" aria-label="添加条目">
      <md-icon slot="icon">add</md-icon>
    </md-fab>`;
  loadCollection(el, cid);
}

async function loadCollection(el, cid) {
  const box = $('#collList', el);
  try {
    const cols = (await api('/api/collections')).items || [];
    const meta = cols.find((c) => c.id === cid);
    $('#collHead', el).textContent = meta ? `${meta.name}（${meta.count}）` : '播放列表';
    const items = (await api('/api/collections/items?id=' + cid)).items || [];
    if (!items.length) {
      box.classList.remove('m3-list');
      box.innerHTML = emptyState('playlist_play', '这个播放列表还是空的', '点右下角按钮从媒体库添加');
      return;
    }
    /* 播放列表每行补「已听 mm:ss / mm:ss」进度（数据来自 /api/playlist 新字段） */
    await pbLoadProgressMap();
    box.classList.add('m3-list');
    box.innerHTML = items.map((it) => `
      <div class="row-item" data-nav="media:${encodeURIComponent(it.audio)}">
        <md-ripple></md-ripple>
        ${thumbHTML(it.cover, it.name)}
        <div class="texts">
          <span class="primary">${esc(it.name)}</span>
          <span class="supporting">${it.exists ? '在列表中' : '文件已移动或删除'}${
            pbProgressText(it.audio)}</span>
        </div>
        <div class="tail">
          <md-icon-button data-star="${esc(it.audio)}" aria-label="切换星标">
            <md-icon>${it.starred ? 'star' : 'star_border'}</md-icon>
          </md-icon-button>
          <md-icon-button data-collrm="${esc(it.audio)}" data-cid="${cid}" aria-label="从列表移除">
            <md-icon>remove_circle_outline</md-icon>
          </md-icon-button>
        </div>
      </div>`).join('');
  } catch (e) {
    box.innerHTML = emptyState('error', '加载失败', e.message);
  }
}

/* ===================== 页面：媒体详情 ===================== */
function buildMedia(el, audio) {
  el.innerHTML = `
    <div class="page-inner">
      <div class="panel" style="align-items:center;text-align:center;gap:14px">
        <div id="mdCover" class="thumb" style="width:220px;height:220px;border-radius:var(--md-sys-shape-corner-large);margin-top:6px">
          <md-icon style="font-size:48px">music_note</md-icon>
        </div>
        <div id="mdTitle" style="font-size:20px;line-height:26px;font-weight:500;word-break:break-all"></div>
        <div id="mdMeta" class="muted small"></div>
        <div id="mdVidHint" class="muted small" hidden></div>
        <audio id="mdAudio" controls preload="none"></audio>
      </div>
      <div class="m3-list" id="mdActions"></div>
    </div>`;
  loadMedia(el, audio);
}

async function loadMedia(el, audio) {
  let item = null;
  try {
    const d = await api('/api/library?q=' + encodeURIComponent(baseName(audio)));
    item = (d.items || []).find((x) => x.audio === audio) || null;
  } catch (e) { /* ignore */ }

  const starred = item ? item.starred : 0;
  $('#mdTitle', el).textContent = item ? item.name : baseName(audio);
  $('#mdMeta', el).textContent = item
    ? (item.exists ? (item.srt ? '音频与字幕就绪' : '只有音频，没有字幕') : '文件已移动或删除')
    : '该音频不在媒体库中';
  if (item && item.cover) {
    $('#mdCover', el).innerHTML =
      `<img src="${fileUrl(item.cover, true)}" alt="" style="width:100%;height:100%;object-fit:cover">`;
  }
  /* 音频：留在页面内播（带悬浮字幕）；视频：交给系统默认播放器。
     <audio> 元素播 mp4 只有声音没画面，所以视频条目不再塞进音频元素。 */
  const a = $('#mdAudio', el);
  const isVideo = VIDEO_PATH_RE.test(audio);
  if (isVideo) {
    a.hidden = true;
    a.removeAttribute('src');
    const hint = $('#mdVidHint', el);
    if (hint) {
      hint.hidden = false;
      hint.textContent = '这是视频文件，点下面的「用系统播放器打开」在本机播放器里观看';
    }
  } else {
    a.hidden = false;
    a.src = streamUrl(audio);
    const hint = $('#mdVidHint', el);
    if (hint) hint.hidden = true;
  }

  const actions = [];
  if (isVideo) {
    actions.push({ icon: 'play_circle', label: '用系统播放器打开', act: 'media-openvid' });
  }
  actions.push({ icon: starred ? 'star' : 'star_border', label: starred ? '取消星标' : '加星标', act: 'media-star' });
  if (item && item.srt) actions.push({ icon: 'subtitles', label: '下载字幕 (SRT)', act: 'media-srt' });
  actions.push({ icon: 'folder_open', label: '在“翻译”页打开所在目录', act: 'media-goto' });
  if (item) actions.push({ icon: 'delete_outline', label: '从媒体库移除', act: 'media-remove' });

  $('#mdActions', el).innerHTML = actions.map((x) => listItem({
    icon: x.icon, primary: x.label, trailing: '', act: x.act,
  })).join('');
  el.dataset.audio = audio;
  el.dataset.starred = starred ? '1' : '0';
  el.dataset.srt = (item && item.srt) || '';
  bindMediaPlayer(a, el.dataset.srt);
}

/* 媒体库详情页的播放器：同一套悬浮字幕，播放时自动浮出 */
function bindMediaPlayer(a, srt) {
  if (!a) return;
  a.dataset.srtPath = srt || '';
  if (a.dataset.fsBound === '1') return;
  a.dataset.fsBound = '1';
  const path = () => a.dataset.srtPath || '';
  a.addEventListener('play', () => fsAttach(a, path()));
  a.addEventListener('pause', () => fsStop());
  /* 拖动进度条时字幕实时跟随（见 fsBindSeekSync 注释） */
  fsBindSeekSync(a);
  a.addEventListener('ended', () => { fsStop(); fsPaint(null); });
}

/* ===================== 页面：收藏 ===================== */
function buildFavorite(el) {
  el.innerHTML = `
    <div class="page-inner">
      <div class="section-head"><span class="section-title">已加星标的作品</span></div>
      <div class="works-grid" id="favWorks"></div>
      <div id="favWorksEmpty"></div>
      <div class="section-head"><span class="section-title">已加星标的音频</span></div>
      <div class="m3-list" id="favSlot">${emptyState('hourglass_empty', '加载中…')}</div>
      <div class="section-head"><span class="section-title">历史记录</span></div>
      <div class="m3-list" id="histSlot">${emptyState('hourglass_empty', '加载中…')}</div>
    </div>`;
  refreshFavorite(el);
}

async function refreshFavorite(el) {
  el = el || pages.get('favorite');
  if (!el) return;
  /* 已加星标的作品 */
  try {
    const d = await api('/api/library/root');
    const ws = (d.works || []).filter((w) => w.starred);
    const g = $('#favWorks', el), em = $('#favWorksEmpty', el);
    if (g && em) {
      g.innerHTML = ws.map(workCardHTML).join('');
      em.innerHTML = ws.length ? ''
        : emptyState('star_border', '还没有星标作品', '在作品卡片右上角点星标即可收藏');
    }
  } catch (e) {
    const em = $('#favWorksEmpty', el);
    if (em) em.innerHTML = emptyState('error', '星标作品加载失败', e.message);
  }
  try {
    const d = await api('/api/library?starred=1');
    const items = d.items || [];
    const box = $('#favSlot', el);
    if (!items.length) {
      box.classList.remove('m3-list');
      box.innerHTML = emptyState('star_border', '还没有收藏', '在媒体库列表点星标图标即可加入这里');
    } else {
      box.classList.add('m3-list');
      box.innerHTML = items.map((it) => `
        <div class="row-item" data-nav="media:${encodeURIComponent(it.audio)}">
          <md-ripple></md-ripple>
          ${thumbHTML(it.cover, it.name)}
          <div class="texts">
            <span class="primary">${esc(it.name)}</span>
            <span class="supporting">${it.srt ? '有字幕' : '无字幕'}</span>
          </div>
          <div class="tail">
            <md-icon-button data-star="${esc(it.audio)}" aria-label="取消星标">
              <md-icon>star</md-icon>
            </md-icon-button>
          </div>
        </div>`).join('');
    }
  } catch (e) {
    $('#favSlot', el).innerHTML = emptyState('error', '加载失败', e.message);
  }
  try {
    const h = (await api('/api/history')).items || [];
    const hb = $('#histSlot', el);
    if (!h.length) {
      hb.classList.remove('m3-list');
      hb.innerHTML = emptyState('history', '还没有历史记录', '处理过的音频会记录在这里');
    } else {
      hb.classList.add('m3-list');
      const tags = { srt: 'SRT', mp3: 'MP3', mp4: 'MP4', mkv: 'MKV' };
      hb.innerHTML = h.slice(0, 40).map((it) => {
        const links = Object.keys(tags).filter((k) => it[k])
          .map((k) => `<md-text-button data-dl="${esc(it[k])}">${tags[k]}</md-text-button>`).join('');
        return `<div class="row-item">
          <span class="leading" style="flex:0 0 40px;width:40px;height:40px;border-radius:50%;
            display:flex;align-items:center;justify-content:center;
            background:var(--md-sys-color-primary-container);color:var(--md-sys-color-on-primary-container)">
            <md-icon>history</md-icon></span>
          <div class="texts">
            <span class="primary">${esc(it.title || baseName(it.audio))}</span>
            <span class="supporting">${esc(it.date || '')}</span>
          </div>
          <div class="tail">${links}</div>
        </div>`;
      }).join('');
    }
  } catch (e) {
    $('#histSlot', el).innerHTML = emptyState('error', '加载失败', e.message);
  }
}

/* ===================== 页面：翻译 ===================== */
function fillSelect(sel, options, value) {
  /* 目标值若不在候选里（例如历史配置把某个引擎的模型与另一个引擎配在了一起，
     如 engine=Whisper 却存着 model='reazonspeech-espnet-v2 (Conformer)'），
     必须回退到首项：否则 md-filled-select 无匹配 option，会显示为空白。 */
  let want = value;
  if (want === undefined || want === null || !options.some((o) => o.value === want)) {
    want = options.length ? options[0].value : undefined;
  }
  const hasValue = want !== undefined;
  /* md-filled-select 的 value setter 走的是内部 md-menu 已收集到的 option
     （源码：set value -> select() -> this.options -> this.menu.items）。
     刚写完 innerHTML 时 slot 还没投影，options 为空，同步赋值会被丢弃，
     随后 updateValueAndDisplayText() 找不到选中项又把 value 清成 ''。
     官方文档给出的可靠做法是直接在目标 option 上标注 selected，不依赖时序。 */
  sel.innerHTML = options.map((o) =>
    `<md-select-option value="${esc(o.value)}"${hasValue && o.value === want ? ' selected' : ''}>` +
    `<div slot="headline">${esc(o.label)}</div></md-select-option>`
  ).join('');
  if (hasValue) {
    /* 兜底：组件完成一次渲染后再赋一次 value，
       覆盖 selected 属性在首次 upgrade 时未生效的边界情况。 */
    const apply = () => { if (sel.value !== want) sel.value = want; };
    requestAnimationFrame(() => { apply(); setTimeout(apply, 0); });
  }
}

function modelOptionsFor(engine) {
  const info = state.info || {};
  /* 后端历史上 engine_models 曾以 [value, label] 元组（JSON 数组）下发，
     而 whisper_models 是 {value,label} 对象。这里统一归一化，两种形状都能吃。 */
  const norm = (arr) => (arr || []).map((o) =>
    Array.isArray(o) ? { value: o[0], label: o[1] ?? o[0] } : o);
  if (engine === 'SenseVoice' || engine === 'ReazonSpeech') {
    return norm((info.engine_models || {})[engine]);
  }
  return norm(info.whisper_models);
}

/* =====================================================================
   翻译页：多个任务并行（翻译 / 翻译2 / 翻译3 …）

   每个翻译页是一份独立的页面实例，各持有自己的文件夹、文件列表、
   进度轮询与任务 id；导航栏上各占一项，同时跑互不干扰。
   页面元素用 cloneNode 从静态那页复制，因此**查询一律要限定 root**
   （$('#x', el)），否则会串到别的实例上。
   ===================================================================== */
const TR = new Map();        // key -> 页级状态
let trSeq = 1;               // 已用到的翻译页编号

function translateKey(n) { return n <= 1 ? 'translate' : 'translate:' + n; }

function trIndexOf(key) {
  const m = /^translate:(\d+)$/.exec(key || '');
  return m ? +m[1] : 1;
}

function trOf(el) {
  const key = (el && el.dataset && el.dataset.key) || 'translate';
  let tr = TR.get(key);
  if (!tr) {
    tr = { key, n: trIndexOf(key), el: el || null, jobId: '', folder: '', label: '',
           files: [], lrcMap: {}, poll: null, preview: null, image: '' };
    TR.set(key, tr);
  }
  if (el) tr.el = el;
  return tr;
}

function trAll() { return [...TR.values()].sort((a, b) => a.n - b.n); }

function trLabel(key) {
  const tr = TR.get(key);
  if (tr && tr.label) return tr.label;
  const n = trIndexOf(key);
  return n <= 1 ? '翻译' : '翻译' + n;
}

/* 导航栏（宽屏侧栏 + 窄屏底部栏）各加一项 */
function addTranslateNav(key, label) {
  const n = trIndexOf(key);
  const text = n <= 1 ? '翻译' : '翻译' + n;      // 编号固定，符合「翻译2/翻译3」的预期
  const hint = label ? `${text} · ${label}` : text;  // 具体在处理哪个作品放到悬停提示里
  if (!$(`.rail-item[data-route="${key}"]`)) {
    const b = document.createElement('button');
    b.className = 'rail-item';
    b.dataset.route = key;
    b.setAttribute('aria-label', hint);
    b.title = hint;
    b.innerHTML = '<md-ripple></md-ripple><span class="rail-indicator"></span>'
      + '<md-icon class="rail-icon">translate</md-icon>'
      + `<span class="rail-label">${esc(text)}</span>`;
    $('#rail .rail-items').appendChild(b);
  }
  if (!$(`.nav-item[data-route="${key}"]`)) {
    const b = document.createElement('button');
    b.className = 'nav-item';
    b.dataset.route = key;
    b.setAttribute('aria-label', hint);
    b.title = hint;
    b.innerHTML = '<md-ripple></md-ripple>'
      + '<span class="nav-indicator"><md-icon>translate</md-icon></span>'
      + `<span class="nav-label">${esc(text)}</span>`;
    $('#navbar .nav-items').appendChild(b);
  }
}

function renameTranslateNav(key, label) {
  const n = trIndexOf(key);
  const text = n <= 1 ? '翻译' : '翻译' + n;
  const hint = label ? `${text} · ${label}` : text;
  $$(`.rail-item[data-route="${key}"]`).forEach((b) => {
    b.setAttribute('aria-label', hint);
    b.title = hint;
    const s = $('.rail-label', b);
    if (s) s.textContent = text;
  });
  $$(`.nav-item[data-route="${key}"]`).forEach((b) => {
    b.setAttribute('aria-label', hint);
    b.title = hint;
  });
}

/* 新开一个翻译页，返回它的 key */
function newTranslateTab(folder, label) {
  let n = 2;
  while (pages.has(translateKey(n)) || TR.has(translateKey(n))) n += 1;
  if (n > trSeq) trSeq = n;
  const key = translateKey(n);
  const base = pages.get('translate');
  const el = base.cloneNode(true);
  el.id = 'page-translate-' + n;
  el.dataset.key = key;
  el.classList.remove('active', 'anim-in-left', 'anim-in-right', 'anim-out-left', 'anim-out-right');
  /* 克隆会连同主翻译页的绑定标记一起复制过来（会把 bindTranslateControls 挡在门外），
     这里清掉。真正的守卫是 WeakSet，不信这个属性。 */
  el.removeAttribute('data-tr-bound');
  viewport.appendChild(el);
  pages.set(key, el);
  builtOnce.delete(key);        // 首次进入时执行 build
  /* 清掉模板带过来的上一轮内容。
     **必须在 appendChild 之后设置** —— md-* 是自定义元素，游离状态下还没
     upgrade，此时设的 value 会在 upgrade 时被 attribute 覆盖掉。 */
  const setHTML = (id, html) => { const x = $('#' + id, el); if (x) x.innerHTML = html; };
  const setText = (id, t) => { const x = $('#' + id, el); if (x) x.textContent = t; };
  setHTML('fileList', '<div class="empty-hint">尚未扫描。填入文件夹路径后点击“扫描”。</div>');
  setHTML('results', '<div class="empty-hint">暂无结果</div>');
  setHTML('coverPick', '');
  setHTML('subSourceList', '');
  const ssBox = $('#subSourceBox', el);
  if (ssBox) ssBox.hidden = true;
  setText('log', '');
  setText('fileCount', '');
  setText('lrcHint', '');
  setText('progressText', '0 / 0');
  setText('jobState', '空闲');
  /* 标题 / 进度条 / 全选也会被 clone 带过来，一并清掉 */
  const titleFld = $('#title', el);
  if (titleFld) titleFld.value = '';
  const allBox = $('#selAll', el);
  if (allBox) allBox.checked = false;
  const stop = $('#stopBtn', el);
  if (stop) stop.hidden = true;
  const bar = $('#bar', el);
  if (bar) { bar.value = 0; bar.max = 1; }
  const tr = trOf(el);
  tr.folder = folder || '';
  tr.label = label || '';
  const fld = $('#folder', el);
  if (fld) fld.value = tr.folder;
  addTranslateNav(key, label);
  return key;
}

/* 关掉一个翻译页（任务还在跑就请求停止） */
async function closeTranslateTab(key) {
  const tr = TR.get(key);
  if (!tr) return;
  if (tr.jobId) {
    try { await postJSON('/api/job/close', { job: tr.jobId }); } catch (e) { /* ignore */ }
  }
  if (tr.poll) { clearTimeout(tr.poll); tr.poll = null; }
  TR.delete(key);
  const el = pages.get(key);
  if (el) { el.remove(); pages.delete(key); }
  builtOnce.delete(key);
  $$(`.rail-item[data-route="${key}"]`).forEach((b) => b.remove());
  $$(`.nav-item[data-route="${key}"]`).forEach((b) => b.remove());
  if (stack.some((s) => s.key === key)) {
    goRoot('translate', { title: '翻译', rail: 'translate', build: buildTranslate });
  } else if (stack.length && stack[0].key === key) {
    goRoot('play', { title: '播放', rail: 'play', build: buildPlay, refresh: true, after: refreshPlay });
  }
  setTopbar();
}

/* 切到某个翻译页；没有就现开一个 */
function openTranslateTab(folder, label) {
  const key = newTranslateTab(folder, label);
  goRoot(key, { title: trLabel(key), rail: key, build: buildTranslate,
                refresh: false, after: (el) => afterTranslateOpen(el) });
  return key;
}

/* 进入翻译页后：回填文件夹、拉一次资源预览、必要时续上进度轮询 */
function afterTranslateOpen(el) {
  const tr = trOf(el);
  const fld = $('#folder', el);
  /* 以页级状态为权威值强制同步一次：
     克隆出来的输入框是自定义元素，在 upgrade、页面重建等时机可能被
     其它实例的值串掉（表现为「点 A 作品的翻译，进去却是 B 作品」）。 */
  if (fld && tr.folder) fld.value = tr.folder;
  const folder = (fld && fld.value.trim()) || tr.folder;
  if (folder) {
    if (!tr.files.length) doScan(el);       // 还没扫描过就扫一次
    else { renderFiles(el); loadFolderPreview(el); }
  }
  if (tr.jobId) resumePolling(el);
}

/* ===================== 封面与字幕预览 ===================== */

/* 拉当前文件夹里的图片与已有字幕，刷新预览面板 */
async function loadFolderPreview(el) {
  const tr = trOf(el);
  const input = $('#folder', el);
  const folder = ((input && input.value.trim()) || tr.folder || '').trim();
  if (!folder) return;
  try {
    const d = await api('/api/folder/assets?folder=' + encodeURIComponent(folder));
    tr.preview = d;
    renderFolderPreview(el, d);
  } catch (e) { /* 预览不是关键路径，失败静默 */ }
}

function renderFolderPreview(el, d) {
  const imgs = d.images || [];
  const cover = d.cover || (imgs[0] ? imgs[0].path : '');
  const img = $('#previewCover', el);
  const ph = $('.preview-cover .ph', el);
  if (img) {
    if (cover) {
      img.src = fileUrl(cover, true);
      img.hidden = false;
      if (ph) ph.hidden = true;
    } else {
      img.hidden = true;
      img.removeAttribute('src');
      if (ph) ph.hidden = false;
    }
  }
  const hint = $('#previewHint', el);
  if (hint) {
    hint.textContent = cover
      ? '当前封面：' + baseName(cover)
      : (imgs.length ? '还没设封面，从下面挑一张' : '这个文件夹里没有图片');
  }
  const box = $('#subPreview', el);
  const pv = d.preview || { lines: [] };
  if (box) {
    if (pv.lines && pv.lines.length) {
      /* 已有字幕：显示开头若干行（后端给 24 行），带行号，方便和 SRT 对照。
         含假名的行判为日文原声、其余判为中文，分两个颜色层级，双行字幕一眼能分开。 */
      const total = pv.total && pv.total > pv.lines.length
        ? `（共 ${pv.total} 条，显示前 ${pv.lines.length} 条）` : `（共 ${pv.total || pv.lines.length} 条）`;
      box.innerHTML = `<div class="sub-preview-name">已有字幕 · ${esc(pv.name)} ${total}</div>`
        + pv.lines.map((t, i) => {
            const isJa = /[\u3040-\u309f\u30a0-\u30ff]/.test(t);
            return `<div class="sub-preview-line ${isJa ? 'is-ja' : 'is-zh'}">`
              + `<span class="sp-no">${i + 1}</span>${esc(t)}</div>`;
          }).join('');
    } else {
      /* 还没字幕（翻译前的常态）：列出待处理的音频，别让面板空着。
         优先用扫描结果 tr.files —— 它是递归找到的，而文件夹里的一级列表
         常常是空的（音频多半放在 mp3/ 这类子目录里）。 */
      const trFiles = trOf(el).files || [];
      const aud = trFiles.length ? trFiles.map((f) => ({ name: baseName(f) }))
                                 : (d.audios || []);
      box.innerHTML = aud.length
        ? `<div class="sub-preview-name">还没有字幕 · 待翻译音频 ${aud.length} 个</div>`
          + aud.slice(0, 24).map((a, i) =>
              `<div class="sub-preview-line"><span class="sp-no">${i + 1}</span>${esc(a.name)}</div>`).join('')
          + (aud.length > 24 ? `<div class="sub-preview-line"><span class="sp-no"></span>…还有 ${aud.length - 24} 个</div>` : '')
        : '<div class="muted small">还没有扫描出音频，点上面的「扫描」试试</div>';
    }
  }
  const title = $('#coverPickTitle', el);
  if (title) title.hidden = !imgs.length;
  const pick = $('#coverPick', el);
  if (pick) {
    pick.innerHTML = imgs.map((im, i) =>
      `<button class="cover-thumb${im.path === cover ? ' on' : ''}" data-cimg="${i}"
         title="${esc(im.name)}"><img src="${fileUrl(im.path, true)}" alt=""
         loading="lazy" onerror="this.parentElement.remove()"></button>`).join('');
  }
}

/* 点缩略图 → 立刻预览 + 落库为作品封面 */
/* 点缩略图 → 立刻预览 + 落库为作品封面 */
async function pickFolderCover(el, idx) {
  const tr = trOf(el);
  const input = $('#folder', el);
  const folder = ((input && input.value.trim()) || tr.folder || '').trim();
  if (!folder) { snack('先填写文件夹路径', true); return; }
  let im = (tr.preview && (tr.preview.images || [])[idx]) || null;
  /* 以服务器刚返回的列表为准：tr.preview 可能是上一次扫描留下的
     （自动扫描与手动扫描会打架），拿旧列表里的图片去设新文件夹的封面，
     后端会判「只能选该作品文件夹内的图片」——这就是「第二个翻译页设封面报错」的由来。 */
  try {
    const d = await api('/api/folder/assets?folder=' + encodeURIComponent(folder));
    tr.preview = d;
    const fresh = (d.images || [])[idx];
    if (fresh) im = fresh;
    renderFolderPreview(el, d);
  } catch (e) { /* 拿不到就用本地这份，后面后端还会再校验一次 */ }
  if (!im) { snack('这个文件夹里没有这张图片，重新扫描一下试试', true); return; }
  const img = $('#previewCover', el);
  if (img) { img.src = fileUrl(im.path, true); img.hidden = false; }
  const ph = $('.preview-cover .ph', el);
  if (ph) ph.hidden = true;
  $$('.cover-thumb', el).forEach((b, i) => b.classList.toggle('on', i === idx));
  const hint = $('#previewHint', el);
  if (hint) hint.textContent = '当前封面：' + im.name;
  try {
    await postJSON('/api/work/cover', { folder, cover: im.path });
    if (tr.preview) tr.preview.cover = im.path;
    _SCAN_STALE.add(folder);
    /* 顺手把这张图填进「封面图片路径」：产物（MP3 封面 / MP4 画面）也用同一张，
       否则只有作品卡片换封面，生成出来的 MP4 还是音频自带的那张。 */
    const coverFld = $('#cover', el);
    if (coverFld) coverFld.value = im.path;
    snack('已设为封面（产物也会用这张图）');
    refreshPlay();
  } catch (e) {
    snack('设为封面失败：' + e.message, true);
  }
}

/* 翻译页里点缩略图选封面：单独委托，不掺进主 click 处理 */
function bindTranslateCoverPick() {
  viewport.addEventListener('click', (e) => {
    const thumb = e.target.closest('[data-cimg]');
    if (!thumb) return;
    const page = e.target.closest('.page');
    if (!page || !(page.dataset.key || '').startsWith('translate')) return;
    pickFolderCover(page, +thumb.dataset.cimg);
  });
}

/* 刷新后把还在跑的任务接回来（否则导航栏上的「翻译2」会凭空消失） */
async function restoreTranslateTabs() {
  let jobs = [];
  try { jobs = (await api('/api/jobs')).jobs || []; } catch (e) { return; }
  /* 只接回**还在跑**的任务：已结束的任务若也接回来，
     主翻译页的 tr.jobId 就一直残留，之后每次「去翻译」都会以为「已有任务在跑」
     而多开一个「翻译2」。 */
  jobs = jobs.filter((j) => j && j.running);
  if (!jobs.length) return;
  jobs.forEach((j, i) => {
    const key = i === 0 ? 'translate' : newTranslateTab(j.folder, j.label);
    const el = pages.get(key);
    if (!el) return;
    const tr = trOf(el);
    tr.jobId = j.id;
    if (j.folder) tr.folder = j.folder;
    if (j.label) tr.label = j.label;
    const f = $('#folder', el);
    if (f && j.folder) f.value = j.folder;
    if (i > 0) renameTranslateNav(key, tr.label);
    startPolling(el);
  });
}

function buildTranslate(el) {
  const info = state.info || {};
  const s = state.settings || {};
  const tr = trOf(el);

  /* 「关闭这个翻译页」只在第 2 个及以后的翻译页出现（主翻译页常驻） */
  const closeBtn = $('#closeTabBtn', el);
  if (closeBtn) {
    closeBtn.hidden = tr.n <= 1;
    closeBtn.onclick = () => closeTranslateTab(tr.key);
  }
  const coverBtn = $('#previewCoverBtn', el);
  if (coverBtn) {
    coverBtn.onclick = () => {
      const pick = $('#coverPick', el);
      if (pick && pick.children.length) pick.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      else snack('这个文件夹里没有图片可选', true);
    };
  }
  // 回填已有的文件夹与预览（页面重建后不丢）；以页级状态为准
  if (tr.folder && $('#folder', el)) $('#folder', el).value = tr.folder;
  if (tr.files.length) renderFiles(el);
  if (tr.preview) renderFolderPreview(el, tr.preview);
  else if (tr.folder) setTimeout(() => loadFolderPreview(el), 0);

  // 识别
  const engine = $('#engine', el), model = $('#model', el), device = $('#device', el);
  /* 用目标引擎值直接推导模型列表，不要读 engine.value 回值：
     fillSelect 的赋值是延后生效的，此处同步读到的还是旧值。 */
  const defaultEngine = (info.rec_engines && info.rec_engines[0] && info.rec_engines[0].value) || 'Faster-Whisper';
  const engineVal = s.engine || defaultEngine;
  fillSelect(engine, info.rec_engines || [], engineVal);
  fillSelect(model, modelOptionsFor(engineVal), s.model || 'large-v3-turbo');
  fillSelect(device, (info.device_options || ['auto']).map((v) => ({
    value: v,
    label: v === 'auto' ? '自动检测'
      : v === 'mlx' ? 'Apple Silicon GPU (MLX)'
      : v === 'cuda' ? 'CUDA (NVIDIA)' : 'CPU',
  })), s.device || 'auto');

  engine.addEventListener('change', () => {
    const opts = modelOptionsFor(engine.value);
    fillSelect(model, opts, opts[0] && opts[0].value);
    updateEngineHint(el, engine.value);
  });
  updateEngineHint(el, engineVal);

  // 翻译引擎
  const te = $('#tengine', el);
  const llm = info.local_llm || {};
  const tOpts = [{ value: 'DeepSeek API', label: 'DeepSeek API（云端）' }];
  if (llm.installed || llm.running) tOpts.push({ value: 'Qwen2.5 本地', label: 'Qwen2.5 本地（Ollama）' });
  /* 同样不要依赖 te.value 的回读：用显式变量跟踪当前意图值 */
  let teVal = s.translate_engine || 'DeepSeek API';
  fillSelect(te, tOpts, teVal);
  const lm = $('#localModel', el);
  fillSelect(lm, (llm.models || []).map((m) => ({ value: m, label: m })), llm.best || llm.default);
  const syncTE = () => {
    const isLocal = teVal === 'Qwen2.5 本地';
    $('#dsKeyWrap', el).hidden = isLocal;
    $('#localModelWrap', el).hidden = !isLocal;
    const lh = $('#localHint', el);
    if (lh) lh.textContent = llm.running
      ? `Ollama 运行中，可用模型 ${(llm.models || []).length} 个`
      : 'Ollama 未运行，开始处理时会自动启动';
  };
  te.addEventListener('change', () => { teVal = te.value; syncTE(); });
  syncTE();

  // 输出 / 字幕模式
  // 兜底必须是「双语（中日）」而不是「三行」：三行会带上罗马音行，
  // 设置里万一缺这个键，默认值不该把罗马音悄悄打开。
  fillSelect($('#mode', el), (info.subtitle_modes || []).map((v) => ({ value: v, label: v })),
    s.subtitle_mode || s.mode || '双语（中日）');

  // 开关回填
  const setSw = (id, v) => { const x = $('#' + id, el); if (x) x.selected = !!v; };
  setSw('genMp3', s.gen_mp3 === undefined ? true : s.gen_mp3);
  setSw('genMkv', s.gen_mkv === undefined ? true : s.gen_mkv);
  setSw('genMp4', s.gen_mp4 === undefined ? true : s.gen_mp4);
  setSw('hardSub', s.use_hard_sub === undefined ? true : s.use_hard_sub);
  setSw('addRomaji', s.add_romaji);
  setSw('keepAwake', s.keep_awake === undefined ? true : s.keep_awake);
  setSw('autoTitle', s.auto_title);
  setSw('llmFallback', s.llm_fallback === undefined ? true : s.llm_fallback);

  // 文本字段回填
  const setVal = (id, v) => { const x = $('#' + id, el); if (x && v !== undefined && v !== null) x.value = v; };
  setVal('key', s.key);
  setVal('context', s.context);
  setVal('fontSize', s.font_size || 24);
  setVal('folder', s.last_folder);
  /* 标题是页级状态（多翻译页各翻各的作品），不要用共享设置里的值覆盖 */
  if (tr.title) setVal('title', tr.title);

  // 日志/进度初值
  $('#log', el).textContent = '';

  /* 克隆出来的翻译页也要能用扫描/开始/全选 —— 每个页面各绑一次 */
  bindTranslateControls(el);

  /* 处理模式：页级状态优先，其次沿用上次的选择 */
  applyTrMode(el, tr.mode || savedTrMode(), false);
  renderSubSource(el, tr.subs || [], tr.lrcMap || {});

  syncFileCount(el);
}

function updateEngineHint(el, engineValue) {
  /* engineValue 可显式传入：fillSelect 的赋值是延后生效的，
     初始化阶段直接读 DOM 会拿到空值，从而显示错误的提示文案。 */
  const e = engineValue !== undefined ? engineValue : $('#engine', el).value;
  const hint = $('#engineHint', el);
  if (!hint) return;
  if (e === 'MLX-Whisper') hint.textContent = 'MLX-Whisper 原生调用 Apple Silicon GPU（Metal 加速），Mac 上识别速度最快、最省电';
  else if (e === 'SenseVoice') hint.textContent = 'SenseVoice 无原生时间轴，会按标点/停顿切句后按长度分配时长（CPU 推理）';
  else if (e === 'ReazonSpeech') hint.textContent = 'ReazonSpeech v2 原生逐句时间轴，日语识别准确率最高，速度较慢（CPU 推理）';
  else if (e === 'Whisper') hint.textContent = 'OpenAI Whisper（torch），速度较慢';
  else hint.textContent = isMacOS() ? 'Faster-Whisper（CTranslate2 CPU 推理，稳定通用）' : 'Faster-Whisper 支持 GPU 加速，速度最快';
}

function collectTranslateOptions(el) {
  const v = (id) => { const x = $('#' + id, el); return x ? (x.value || '') : ''; };
  const sw = (id) => { const x = $('#' + id, el); return x ? !!x.selected : false; };
  const tr = trOf(el);
  const mode = tr.mode === 'bind' ? 'bind' : 'trans';
  /* 绑定模式：只把用户勾上的那几份字幕下发，不要让后端按全局 lrc_map 乱认；
     识别翻译模式：依然带上 lrc_map 作为兜底（扫到的就用，没扫到才跑识别）。 */
  const subMap = {};
  if (mode === 'bind') {
    tr.subs.forEach((s) => { if ((tr.subsSel || {})[s.audio]) subMap[s.audio] = tr.subsSel[s.audio]; });
  }
  return {
    /* 模式是本次任务的总开关，后端据此决定要不要跑识别/翻译。
       注意不要占用 `mode` 这个键 —— 它是「字幕模式」（双语/三行/仅中文），
       会经 _keymap 落到共享设置的 subtitle_mode 上。 */
    proc_mode: mode,
    bind_only: mode === 'bind',
    engine: $('#engine', el).value, model: $('#model', el).value, device: $('#device', el).value,
    translate_engine: $('#tengine', el).value,
    local_model: $('#localModel', el) ? $('#localModel', el).value : '',
    key: v('key'), context: v('context'),
    gen_mp3: sw('genMp3'), gen_mkv: sw('genMkv'), gen_mp4: sw('genMp4'),
    hard_sub: sw('hardSub'), mode: $('#mode', el).value, add_romaji: sw('addRomaji'),
    keep_awake: sw('keepAwake'), keep_awake_display: true, keep_awake_auto_off: true,
    font_size: parseInt(v('fontSize'), 10) || 24,
    font_color: '#000000', outline_color: '#FFFFFF', ratio: '原始',
    alignment: 2, margin_v: 50, margin_h: 0,
    cover: v('cover'), out_dir: v('outDir'), title: v('title'),
    last_folder: v('folder'),
    lrc_map: mode === 'bind' ? subMap : tr.lrcMap,
    job: tr.jobId,
  };
}

async function doScan(el) {
  const tr = trOf(el);
  const folder = $('#folder', el).value.trim();
  if (!folder) { snack('请输入文件夹路径', true); return; }
  const btn = $('#btnScan', el);
  btn.disabled = true;
  try {
    const d = await postJSON('/api/scan', { folder });
    tr.files = d.files || [];
    tr.displayMap = d.display_map || {};
    tr.lrcMap = d.lrc_map || {};
    tr.subs = d.subs || [];
    /* 默认全部勾上：扫描出来的就是按同名配好的，用户基本是「全都要」 */
    tr.subsSel = {};
    tr.subs.forEach((s) => { tr.subsSel[s.audio] = s.sub; });
    tr.folder = folder;
    renderFiles(el);
    renderSubSource(el, tr.subs, tr.lrcMap);
    const nSub = tr.subs.length;
    $('#lrcHint', el).textContent = nSub
      ? `已自动配对 ${nSub} 个字幕文件（.srt / .vtt / .lrc / .txt 按同名配对）` : '';
    if (!tr.files.length) snack('该目录下没有找到音频文件', true);
    else snack(`找到 ${tr.files.length} 个音频文件`);
    // 记住路径
    await postJSON('/api/settings', { settings: { last_folder: folder } }).catch(() => {});
    loadFolderPreview(el);          // 顺带刷新封面 / 字幕预览
    /* 开了「自动翻译标题」且标题还空着 → 用作品目录名翻一个中文标题 */
    const autoSw = $('#autoTitle', el);
    if (autoSw && autoSw.selected && tr.files.length && !(tr.title || '').trim()) {
      translateTitle(el, true);
    }
  } catch (e) {
    snack('扫描失败：' + e.message, true);
  } finally {
    btn.disabled = false;
  }
}

function renderFiles(el) {
  const tr = trOf(el);
  const box = $('#fileList', el);
  if (!tr.files.length) {
    $('#fileCount', el).textContent = '';
    box.innerHTML = `<div class="empty-hint">尚未扫描。填入文件夹路径后点击“扫描”。</div>`;
    syncFileCount(el);
    return;
  }
  box.innerHTML = tr.files.map((f, i) => {
    const key = baseName(f).replace(/\.(mp3|wav|m4a|flac|aac|ogg|opus|wma|ape)$/i, '');
    const sp = tr.lrcMap[key] || '';
    const sub = sp ? os_ext_upper(sp) : '';
    const dispName = (tr.displayMap && tr.displayMap[f]) || baseName(f);
    return `<div class="file-row">
      <label class="check-field grow">
        <md-checkbox class="fcb" value="${i}" checked touch-target="wrapper"></md-checkbox>
        <span class="name" title="${esc(f)}">${esc(dispName)}</span>
      </label>
      ${sub ? `<span class="tag">${esc(sub)}</span>` : ''}
    </div>`;
  }).join('');
  syncFileCount(el);
}

function selectedFiles(el) {
  const tr = trOf(el);
  return $$('.fcb', el).filter((c) => c.checked).map((c) => tr.files[+c.value]).filter(Boolean);
}

/* 全选 / 已选计数同步。
   注意：md-checkbox 的属性叫 checked，**不是 selected**（md-switch 才是 selected）——
   原先误用 e.target.selected 拿到 undefined，于是「全选」点了等于全不选。
   另外本地这版 md-checkbox 没有 indeterminate（半选）属性，改用它旁边的文案提示。 */
function syncFileCount(el) {
  const tr = trOf(el);
  const boxes = $$('.fcb', el);
  const total = tr.files.length;
  const sel = boxes.filter((c) => c.checked).length;
  const cnt = $('#fileCount', el);
  if (cnt) cnt.textContent = total ? `共 ${total} 个 · 已选 ${sel} 个` : '';
  const all = $('#selAll', el);
  if (!all) return;
  const full = total > 0 && sel === total;
  all.checked = full;
  const label = all.closest('label');
  const span = label && label.querySelector('span');
  if (span) span.textContent = full ? '取消全选' : '全选';
  const partial = sel > 0 && sel < total;
  if (span && partial) span.textContent = `全选（当前 ${sel}/${total}）`;
}

function setAllFiles(el, on) {
  const boxes = $$('.fcb', el);
  if (!boxes.length) { syncFileCount(el); return; }
  boxes.forEach((c) => { c.checked = !!on; });
  syncFileCount(el);
}

/* ============ 处理模式：绑定字幕 / 识别翻译 ============
   绑定模式 = 只拿现成的字幕文件（.srt/.vtt/.lrc/.txt）出成品，不跑识别也不跑翻译；
   识别翻译 = 跑 ASR + 机器翻译。
   两种模式彼此排斥：绑定模式下把「语音识别」「翻译」两个面板整块藏掉，
   识别翻译模式下把「字幕文件」区块藏掉，免得用户看到一堆用不上的选项。

   模式是**页级状态**（克隆出来的「翻译2」各选各的），存在 tr.mode 里，
   同时写 localStorage 作为新开页面的默认值。 */
const TR_MODE_KEY = 'tr_mode';

function savedTrMode() {
  try { return localStorage.getItem(TR_MODE_KEY) === 'bind' ? 'bind' : 'trans'; }
  catch (e) { return 'trans'; }
}

function applyTrMode(el, mode, persist) {
  const m = mode === 'bind' ? 'bind' : 'trans';
  const tr = trOf(el);
  tr.mode = m;

  const bind = $('#modeBind', el);
  const trans = $('#modeTrans', el);
  if (bind) bind.selected = (m === 'bind');
  if (trans) trans.selected = (m === 'trans');

  /* 识别 + 翻译两面板：绑定模式整块隐藏 */
  $$('#panelAsr, #panelMt', el).forEach((p) => { p.hidden = (m === 'bind'); });
  /* 字幕绑定区块：识别翻译模式下隐藏（空字幕时的回退提示仍会显示） */
  const sbox = $('#subSourceBox', el);
  if (sbox) sbox.hidden = (m === 'trans');

  const hint = $('#modeHint', el);
  if (hint) {
    hint.textContent = m === 'bind'
      ? '只绑定现有字幕文件（.srt/.vtt/.lrc/.txt），不跑识别与翻译。扫描后自动按同名配对。'
      : '跑语音识别 + 机器翻译，生成双语字幕。已在「输出」里选好引擎与模型。';
  }
  const th = $('#titleHint', el);
  if (th) {
    th.textContent = m === 'bind'
      ? '标题会写进 MP3 歌词与历史记录；绑定模式下标题按 part name 的译文生成'
      : '标题会写进 MP3 歌词与历史记录；翻译引擎用上面「翻译」面板的设置';
  }
  if (persist !== false) {
    try { localStorage.setItem(TR_MODE_KEY, m); } catch (e) { /* ignore */ }
  }
}

function bindTrMode(el) {
  const bind = $('#modeBind', el);
  const trans = $('#modeTrans', el);
  /* md-filter-chip 的选中互斥要自己做：一个一个取消，
     点「已选中的那颗」不切换（M3 的 filter chip 语义）。 */
  if (bind) bind.addEventListener('click', () => {
    if (trOf(el).mode === 'bind') return;
    applyTrMode(el, 'bind');
    refreshSubSource(el);
  });
  if (trans) trans.addEventListener('click', () => {
    if (trOf(el).mode === 'trans') return;
    applyTrMode(el, 'trans');
    refreshSubSource(el);
  });
}

/* 切换模式后重画「字幕文件」区块的配对提示 */
function refreshSubSource(el) {
  const tr = trOf(el);
  renderSubSource(el, tr.subs || [], tr.lrcMap || {});
}

/* 「字幕文件」区块：列出扫描结果里已配对的字幕文件。
   绑定模式下这是主角（用户要确认绑的是哪一份），
   识别翻译模式下整块隐藏（用户也可以什么都不选）。 */
function renderSubSource(el, subs, lrcMap) {
  const box = $('#subSourceBox', el);
  if (!box) return;
  const tr = trOf(el);
  const bind = tr.mode === 'bind';
  /* 识别翻译模式且没有任何字幕可绑 → 完全不需要这一块 */
  if (!bind && !(subs && subs.length)) { box.hidden = true; return; }
  box.hidden = false;

  const body = $('#subSourceList', el);
  if (!body) return;
  if (!subs || !subs.length) {
    body.innerHTML = '<div class="empty-hint">没找到可绑定的字幕文件。'
      + '请把 .srt / .vtt / .lrc / .txt 放到与音频同名（或音频所在目录）的位置后重新扫描。</div>';
    return;
  }
  const sel = tr.subsSel || {};     // {音频basename: 字幕路径}
  body.innerHTML = subs.map((s, i) => {
    const on = sel[s.audio] === s.sub;
    return `<div class="subsrc-row">
      <label class="check-field grow">
        <md-checkbox class="scb" value="${i}" ${on ? 'checked' : ''} touch-target="wrapper"></md-checkbox>
        <span class="name" title="${esc(s.sub)}">${esc(s.audio)}</span>
      </label>
      <span class="tag">${esc(s.ext.toUpperCase().replace('.', ''))}</span>
      <span class="muted small">${esc(baseName(s.sub))}</span>
    </div>`;
  }).join('');
}

/* 每个翻译页（含克隆出来的「翻译2」）各自绑定一次控件。
   守卫必须用 WeakSet，**不能用 dataset 标记** —— 克隆页是 cloneNode 出来的，
   `data-tr-bound="1"` 会跟着被复制，于是克隆页一进门就以为「已绑定」直接返回，
   表现就是「翻译2 的扫描/开始/全选全是死的」。 */
const trBoundEls = new WeakSet();

function bindTranslateControls(el) {
  if (trBoundEls.has(el)) return;
  trBoundEls.add(el);
  el.dataset.trBound = '1';       // 仅作为诊断标记，不参与判断

  const scan = $('#btnScan', el);
  if (scan) scan.addEventListener('click', () => doScan(el));

  /* 处理模式：绑定字幕 / 识别翻译（互斥，藏掉用不上的面板） */
  bindTrMode(el);

  const start = $('#startBtn', el);
  if (start) start.addEventListener('click', () => doStart(el));

  const stop = $('#stopBtn', el);
  if (stop) stop.addEventListener('click', async () => {
    const tr = trOf(el);
    /* 必须带 job：不带 job 的后端语义是「停掉全部在跑的任务」，
       那样在第 2 个翻译页上点停止会把别的任务一起干掉。
       本页没有任务时直接提示，不发请求。 */
    if (!tr.jobId) { snack('这个翻译页还没有运行中的任务', true); return; }
    stop.disabled = true;
    try {
      await postJSON('/api/stop', { job: tr.jobId });
      snack('已请求停止，将在当前文件结束后停止');
    } catch (e) {
      snack(e.message, true);
    } finally {
      stop.disabled = false;
    }
  });

  /* 全选：md-checkbox 用 .checked。
     不直接读 all.checked 作为意图 —— 自定义元素在 change 事件里
     checked 可能还没落定，按「当前是否已全选」来推断更稳。 */
  const all = $('#selAll', el);
  if (all) all.addEventListener('change', () => {
    const boxes = $$('.fcb', el);
    const sel = boxes.filter((c) => c.checked).length;
    const alreadyAll = boxes.length > 0 && sel === boxes.length;
    setAllFiles(el, !alreadyAll);
  });

  const list = $('#fileList', el);
  if (list) {
    list.addEventListener('change', (e) => {
      if (e.target.classList && e.target.classList.contains('fcb')) syncFileCount(el);
    });
    /* 点行内空白也能勾选（点 label / 复选框本身时交给原生行为，避免翻两次） */
    list.addEventListener('click', (e) => {
      if (e.target.closest('label') || e.target.closest('md-checkbox')) return;
      const row = e.target.closest('.file-row');
      if (!row) return;
      const cb = $('.fcb', row);
      if (!cb) return;
      cb.checked = !cb.checked;
      syncFileCount(el);
    });
  }

  const clearLog = $('#btnClearLog', el);
  if (clearLog) clearLog.addEventListener('click', () => { $('#log', el).textContent = ''; });

  /* 字幕文件列表：勾选 = 这条音轨绑这份字幕（绑定模式下就是「处理哪些」的开关） */
  const sbox = $('#subSourceList', el);
  if (sbox) sbox.addEventListener('change', (e) => {
    if (!e.target.classList || !e.target.classList.contains('scb')) return;
    const tr2 = trOf(el);
    const s = (tr2.subs || [])[+e.target.value];
    if (!s) return;
    if (!tr2.subsSel) tr2.subsSel = {};
    if (e.target.checked) tr2.subsSel[s.audio] = s.sub;
    else delete tr2.subsSel[s.audio];
  });

  /* 标题翻译 */
  const trBtn = $('#btnTrTitle', el);
  if (trBtn) trBtn.addEventListener('click', () => translateTitle(el, false));
  const titleFld = $('#title', el);
  if (titleFld) titleFld.addEventListener('input', () => { trOf(el).title = titleFld.value; });

  /* 输出开关：写回共享设置 */
  const swMap = { genMp3: 'gen_mp3', genMkv: 'gen_mkv', genMp4: 'gen_mp4',
    hardSub: 'use_hard_sub', addRomaji: 'add_romaji', keepAwake: 'keep_awake',
    autoTitle: 'auto_title', llmFallback: 'llm_fallback' };
  Object.keys(swMap).forEach((id) => {
    const x = $('#' + id, el);
    if (x) x.addEventListener('change', () => saveSetting({ [swMap[id]]: !!x.selected }));
  });
}

/* 「翻译标题」：把作品名 / 第一个文件名翻成中文填进标题栏 */
function titleSourceText(el) {
  const tr = trOf(el);
  const typed = (($('#title', el) || {}).value || '').trim();
  /* 手填过就翻手填的，否则优先作品目录名，再退到第一个文件名 */
  const hasCJK = /[\u4e00-\u9fff]/.test(typed);
  if (typed && !hasCJK) return typed;
  if (tr.folder) return dirName(tr.folder);
  const sel = selectedFiles(el);
  if (sel.length) return baseName(sel[0]).replace(/\.[^.]+$/, '');
  return typed;
}

async function translateTitle(el, silent) {
  const src = titleSourceText(el);
  if (!src) {
    if (!silent) snack('先扫描文件夹，或在标题里填上要翻译的内容', true);
    return;
  }
  const tr = trOf(el);
  const btn = $('#btnTrTitle', el);
  if (btn) btn.disabled = true;
  try {
    const d = await postJSON('/api/translate_title', {
      text: src,
      folder: tr.folder || '',
      engine: ($('#tengine', el) || {}).value || 'DeepSeek API',
      local_model: ($('#localModel', el) || {}).value || '',
      context: ($('#context', el) || {}).value || '',
      key: ($('#key', el) || {}).value || '',
      job: tr.jobId || '',
    });
    if (d && d.title) {
      const fld = $('#title', el);
      if (fld) fld.value = d.title;
      tr.title = d.title;
      snack((silent ? '标题已自动翻译：' : '标题已翻译：') + d.title);
    } else if (!silent) {
      snack('翻译失败，标题保留原文', true);
    }
  } catch (e) {
    if (!silent) snack('翻译失败：' + e.message, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function doStart(el) {
  const tr = trOf(el);
  const sel = selectedFiles(el);
  if (!sel.length) { snack('请先选择要处理的文件', true); return; }
  const opts = collectTranslateOptions(el);
  const btn = $('#startBtn', el);
  btn.disabled = true;
  try {
    const label = tr.label || tr.folder || `${sel.length} 个文件`;
    const r = await postJSON('/api/process', {
      files: sel, options: opts, job: tr.jobId, folder: tr.folder, label,
    });
    if (r && r.job) tr.jobId = r.job;
    if (!tr.label) { tr.label = label; renameTranslateNav(tr.key, tr.label); }
    $('#stopBtn', el).hidden = false;
    $('#results', el).innerHTML = `<div class="empty-hint">${r && r.queued
      ? '已排队，等前面的任务跑完会自动开始' : '处理中…'}</div>`;
    if (r && r.queued) {
      snack(`已加入队列（前面还有 ${Math.max((r.queue_pos || 1) - 1, 0)} 个任务，`
            + `当前并行 ${r.active}/${r.max_concurrent}），轮到时自动开始`);
    }
    startPolling(el);
  } catch (e) {
    btn.disabled = false;
    snack('启动失败：' + e.message, true);
  }
}

function startPolling(el) {
  const tr0 = trOf(el);
  if (tr0.poll) { clearTimeout(tr0.poll); tr0.poll = null; }
  const tick = async () => {
    const tr = trOf(el);
    try {
      const q = tr.jobId ? '?job=' + encodeURIComponent(tr.jobId) : '';
      const d = await api('/api/status' + q);
      const bar = $('#bar', el);
      const total = d.total || 0;
      bar.max = total || 1;
      bar.value = d.progress || 0;
      $('#progressText', el).textContent = `${d.progress} / ${total}`;
      /* 三种状态：排队中 / 处理中 / 结束 */
      const ahead = Math.max((d.queue_pos || 1) - 1, 0);
      $('#jobState', el).textContent = d.queued
        ? (ahead > 0
          ? `排队中（前面还有 ${ahead} 个 · 并行 ${d.active || 0}/${d.max_concurrent || 2}）`
          : `等待空闲位（并行 ${d.active || 0}/${d.max_concurrent || 2}）`)
        : (d.running
          ? (d.current ? '处理中：' + d.current : '处理中')
          : (d.stopped ? '已停止' : (d.error ? '错误' : (d.progress ? '已完成' : '空闲'))));
      const log = $('#log', el);
      const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
      log.textContent = (d.logs || []).join('\n');
      if (atBottom) log.scrollTop = log.scrollHeight;
      renderResults(el, d.results || []);
      if (d.running) {
        tr.poll = setTimeout(tick, 1000);
      } else {
        tr.poll = null;
        $('#startBtn', el).disabled = false;
        $('#stopBtn', el).hidden = true;
        if (d.error) snack('处理出错：' + d.error, true);
        else if (d.stopped) snack('任务已停止');
        else if (d.progress) snack('处理完成');
        /* 字幕/封装产出后，播放页与收藏页要能立刻反映「已配字幕」 */
        refreshPlay(); refreshFavorite();
        loadFolderPreview(el);
      }
    } catch (e) {
      tr.poll = setTimeout(tick, 2000);
    }
  };
  tr0.poll = setTimeout(tick, 500);
}

/* 页面重新进入时，把还在跑的任务的轮询接上 */
function resumePolling(el) {
  const tr = trOf(el);
  if (tr.jobId && !tr.poll) startPolling(el);
}

function stopPolling(el) {
  const tr = el ? trOf(el) : null;
  if (tr && tr.poll) { clearTimeout(tr.poll); tr.poll = null; }
}

function renderResults(el, results) {
  const box = $('#results', el);
  if (!results.length) { box.innerHTML = `<div class="empty-hint">暂无结果</div>`; return; }
  const tags = { srt: 'SRT', mp3: 'MP3', mp4: 'MP4', mkv: 'MKV' };
  box.innerHTML = results.map((r, ri) => {
    const outs = r.outputs || {};
    const dl = Object.keys(tags).filter((k) => outs[k])
      .map((k) => `<md-text-button data-dl="${esc(outs[k])}">下载${tags[k]}</md-text-button>`).join('');
    const pl = Object.keys(tags).filter((k) => outs[k] && (k === 'mp3' || k === 'mp4'))
      .map((k) => `<md-text-button data-play="${esc(outs[k])}" data-kind="${k}">播放${tags[k]}</md-text-button>`).join('');
    return `<div class="result-row" data-ri="${ri}">
      <span class="name" title="${esc(r.file)}">${esc(baseName(r.file))}</span>
      <span class="tail">${dl}${pl}</span>
      <div class="result-player" hidden></div>
    </div>`;
  }).join('');
}

/* ===================== 页面：设置 ===================== */
function formRow({ label, supporting = '', control, wide = false }) {
  return `<div class="form-row">
    <div class="texts">
      <div class="primary">${esc(label)}</div>
      ${supporting ? `<div class="supporting">${esc(supporting)}</div>` : ''}
    </div>
    <div class="ctl ${wide ? 'wide' : ''}">${control}</div>
  </div>`;
}

/* ---------- 外网访问（内网穿透） ----------
   后端用 Cloudflare 快速隧道把本机服务暴露到公网：
   不需要注册账号、不需要域名、自带 HTTPS，代价是域名每次重启都会变，
   而且「网址一公开就等于谁都能访问」—— 所以公网请求必须过访问密码。
   局域网访问不受影响，仍然免密。 */
async function buildRemoteSection(el) {
  const box = $('#setRemote', el);
  if (!box) return;
  box.innerHTML = '<div class="supporting" style="padding:14px 16px">正在读取状态…</div>';

  let d = {};
  try { d = await api('/api/remote/status'); }
  catch (e) { d = { error: e.message }; }
  if (!box.isConnected) return;

  const running = !!d.running;
  const url = d.url || '';
  const pw = d.password || '';
  const ts = d.tailscale || {};
  const s = state.settings || {};
  const mono = 'font-family:Consolas,ui-monospace,monospace;font-size:13.5px;' +
               'line-height:19px;word-break:break-all;text-align:right';
  const btnRow = 'display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end;margin-top:8px';
  const copyBtn = (text, label) =>
    `<md-outlined-button data-copy="${esc(text)}">${esc(label)}</md-outlined-button>`;

  let rows = '';

  if (running) {
    rows += formRow({
      label: '当前状态',
      supporting: '已开启 · 已运行 ' + (d.uptime >= 60 ? Math.round(d.uptime / 60) + ' 分钟' : '不到 1 分钟'),
      control: '<md-filled-button id="remStop">关闭外网访问</md-filled-button>',
      wide: true,
    });
    rows += formRow({
      label: '公网网址',
      supporting: '在外面用手机浏览器打开。注意：重启隧道后会换一个新网址',
      control: `<div style="${mono}">${esc(url)}</div>
                <div style="${btnRow}">${copyBtn(url, '复制网址')}${
                  pw ? copyBtn(url + '/?k=' + pw, '复制免密链接') : ''}</div>`,
      wide: true,
    });
  } else if (d.starting) {
    rows += formRow({
      label: '当前状态',
      supporting: '正在建立隧道…首次运行 cloudflared 会先做网络自检，可能要 30 秒以上',
      control: '<md-filled-button id="remStart" disabled>正在启动…</md-filled-button>',
      wide: true,
    });
  } else {
    const why = d.error ? ('上次出错：' + d.error)
      : (d.available === false ? '找不到 cloudflared（应放在 bin/ 目录）' : '未开启 · 局域网访问不受影响');
    rows += formRow({
      label: '当前状态',
      supporting: why,
      control: '<md-filled-button id="remStart">开启外网访问</md-filled-button>',
      wide: true,
    });
  }

  rows += formRow({
    label: '访问密码',
    supporting: '从公网进来的请求需要这个密码；局域网 / 本机访问不需要',
    control: `<div style="${mono}">${esc(pw || '（只有本机能看，从公网打开看不到）')}</div>
              <div style="${btnRow}">${pw ? copyBtn(pw, '复制密码') : ''}
              <md-outlined-button id="remRotate">换一个密码</md-outlined-button></div>`,
    wide: true,
  });

  rows += formRow({
    label: 'Tailscale（备选）',
    supporting: ts.ip ? '已登录 · 地址固定不变，且不用密码'
      : (ts.installed ? '已安装但没登录' : '没装。装了它就能用固定地址外网访问，最省心'),
    control: ts.url
      ? `<div style="${mono}">${esc(ts.url)}</div>`
      : '<div class="supporting" style="text-align:right">可选：tailscale.com 装手机端 + 电脑端</div>',
    wide: true,
  });

  rows += formRow({
    label: '开机自动开启',
    supporting: '服务启动后自动把隧道开起来，省得每次手动点（隧道常开时网址才不会变）',
    control: `<md-switch id="remAuto"${s.auto_tunnel ? ' selected' : ''}>启用</md-switch>`,
  });

  box.innerHTML = rows;

  /* ---- 事件 ---- */
  const onCopy = async (t) => {
    try { await navigator.clipboard.writeText(t); snack('已复制'); }
    catch (e) {
      /* http 页面下 clipboard API 不可用，退回老办法 */
      const ta = document.createElement('textarea');
      ta.value = t; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); snack('已复制'); }
      catch (e2) { snack('复制失败，请手动选中', true); }
      ta.remove();
    }
  };
  box.querySelectorAll('[data-copy]').forEach((b) => {
    b.addEventListener('click', () => onCopy(b.dataset.copy || ''));
  });

  const startBtn = $('#remStart', box);
  if (startBtn) startBtn.addEventListener('click', async () => {
    startBtn.disabled = true;
    startBtn.textContent = '正在建立隧道…';
    snack('正在建立隧道，通常 10~40 秒（首次会先做网络自检）');
    try {
      await postJSON('/api/remote/start', {});
    } catch (e) {
      snack('开启失败：' + e.message, true);
      buildRemoteSection(el);
      return;
    }
    /* 后端异步建隧道，这里轮询等域名出现（最多约 2 分钟） */
    let done = false;
    for (let i = 0; i < 60; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      let s = {};
      try { s = await api('/api/remote/status'); } catch (e) { continue; }
      if (s.running) { snack('外网访问已开启：' + s.url); done = true; break; }
      if (!s.starting) {
        snack('建隧道失败：' + (s.error || '未知原因'), true);
        done = true;
        break;
      }
    }
    if (!done) snack('隧道还没建起来，稍后到设置页看看状态', true);
    buildRemoteSection(el);
  });

  const stopBtn = $('#remStop', box);
  if (stopBtn) stopBtn.addEventListener('click', async () => {
    stopBtn.disabled = true;
    try { await postJSON('/api/remote/stop', {}); snack('已关闭外网访问'); }
    catch (e) { snack('关闭失败：' + e.message, true); }
    buildRemoteSection(el);
  });

  const autoSw = $('#remAuto', box);
  if (autoSw) autoSw.addEventListener('change', () => {
    saveSetting({ auto_tunnel: !!autoSw.selected });
    snack(autoSw.selected ? '以后服务启动时会自动开启外网访问' : '已关闭自动开启');
  });

  const rotBtn = $('#remRotate', box);
  if (rotBtn) rotBtn.addEventListener('click', async () => {
    const yes = await openDialog({
      title: '换一个访问密码？',
      body: '换掉之后，所有已经登录过的设备都要重新输入新密码（包括你自己的手机）。',
      okLabel: '换密码',
    });
    if (!yes) return;
    try {
      const r = await postJSON('/api/auth/rotate', {});
      snack('新密码：' + r.password + '（已复制）');
      onCopy(r.password);
    } catch (e) { snack('换密码失败：' + e.message, true); }
    buildRemoteSection(el);
  });
}

async function saveSetting(patch) {
  Object.assign(state.settings, patch);
  try { await postJSON('/api/settings', { settings: patch }); }
  catch (e) { snack('保存设置失败：' + e.message, true); }
}

function buildSettings(el) {
  const info = state.info || {};
  const s = state.settings || {};
  const llm = info.local_llm || {};

  /* 识别默认值 */
  $('#setRec', el).innerHTML =
    formRow({ label: '识别引擎', control: `<md-filled-select id="sEngine"></md-filled-select>` }) +
    formRow({ label: '识别模型', control: `<md-filled-select id="sModel"></md-filled-select>` }) +
    formRow({ label: '计算设备', supporting: isMacOS() ? 'MLX-Whisper 自动调用 Apple Silicon GPU，Faster-Whisper 走 CPU' : 'Faster-Whisper 可走 GPU，其余引擎为 CPU',
      control: `<md-filled-select id="sDevice"></md-filled-select>` });

  /* 翻译默认值 */
  const tOpts = [{ value: 'DeepSeek API', label: 'DeepSeek API（云端）' }];
  if (llm.installed || llm.running) tOpts.push({ value: 'Qwen2.5 本地', label: 'Qwen 本地（Ollama）' });
  $('#setTrans', el).innerHTML =
    formRow({ label: '翻译引擎', control: `<md-filled-select id="sTE"></md-filled-select>` }) +
    formRow({ label: 'DeepSeek API Key', supporting: '仅保存在本机共享数据库',
      control: `<md-outlined-text-field id="sKey" type="password" label="sk-..."></md-outlined-text-field>`, wide: true }) +
    formRow({ label: '本地模型', control: `<md-filled-select id="sLocalModel"></md-filled-select>` }) +
    formRow({ label: '翻译上下文', supporting: '帮助模型把握语气，可留空',
      control: `<md-outlined-text-field id="sContext" label="如：恋爱向 ASMR 作品"></md-outlined-text-field>`, wide: true }) +
    formRow({ label: '字幕模式', control: `<md-filled-select id="sMode"></md-filled-select>` }) +
    formRow({ label: '默认生成产物',
      supporting: '关闭不需要的格式可显著加快处理速度',
      control: `<div style="display:flex;gap:14px;flex-wrap:wrap;align-items:center">
        <label class="check-field"><md-switch id="sMp3"></md-switch><span>MP3</span></label>
        <label class="check-field"><md-switch id="sMkv"></md-switch><span>MKV</span></label>
        <label class="check-field"><md-switch id="sMp4"></md-switch><span>MP4</span></label>
        <label class="check-field"><md-switch id="sHard"></md-switch><span>硬字幕</span></label></div>`, wide: true }) +
    formRow({ label: '默认添加罗马音行', control: `<md-switch id="sRomaji"></md-switch>` });

  /* 作品库（母文件夹可以有多个，每个是一组作品） */
  const roots = info.library_roots || [];
  const rootRows = roots.length
    ? roots.map((r) => `<div class="root-item" data-root="${esc(r.path)}">
        <md-icon class="ri-ic">${r.exists ? 'folder' : 'folder_off'}</md-icon>
        <div class="ri-text">
          <div class="ri-name">${esc(r.display || dirName(r.path))}
            <span class="muted small">· ${r.count || 0} 部${r.exists ? '' : ' · 目录已移走'}</span>
          </div>
          <div class="ri-path" title="${esc(r.path)}">${esc(r.path)}</div>
        </div>
        <md-icon-button data-rrename="${esc(r.path)}" aria-label="重命名此母文件夹">
          <md-icon>edit</md-icon></md-icon-button>
        <md-icon-button data-rremove="${esc(r.path)}" aria-label="移除此母文件夹">
          <md-icon>delete_outline</md-icon></md-icon-button>
      </div>`).join('')
    : '<div class="muted small" style="padding:14px 4px">还没有添加母文件夹</div>';
  $('#setLibrary', el).innerHTML =
    formRow({ label: '母文件夹',
      supporting: '每个一级子文件夹会被当成一部作品，内容递归扫描；可以添加多个母文件夹',
      control: `<div style="text-align:right">${roots.length} 个</div>` }) +
    formRow({ label: '作品总数',
      control: `<div style="text-align:right">${info.works_count || 0} 部</div>` }) +
    `<div class="root-list">${rootRows}</div>` +
    formRow({ label: '操作',
      supporting: '重新扫描会遍历全部母文件夹，把新增的子文件夹补进作品库',
      control: `<div style="display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap">
        <md-text-button id="btnPickRoot">添加母文件夹</md-text-button>
        <md-filled-tonal-button id="btnRescanSet">重新扫描全部</md-filled-tonal-button></div>`, wide: true }) +
    formRow({ label: '在线播放音质',
      supporting: '同一首曲子有多个格式版本时优先播放哪一个',
      control: `<md-filled-select id="sPlayFmt"></md-filled-select>` });

  /* 跨设备进度同步（与 iPad / 安卓 / PC 共用 _ASMR播放器同步.txt） */
  const setSync = $('#setSync', el);
  if (setSync) {
    setSync.innerHTML =
      formRow({ label: '同步状态',
        supporting: '启动时自动只读拉取一次；点击「立即双向同步」将拉取最新进度并写回本机进度',
        control: `<div style="display:flex;gap:8px;align-items:center;justify-content:flex-end;flex-wrap:wrap">
          <span class="muted small" id="sSyncInfo">读取中…</span>
          <md-filled-tonal-button id="btnSyncNow">立即双向同步</md-filled-tonal-button></div>`, wide: true }) +
      formRow({ label: '启动时自动拉取进度', supporting: '仅读取同步文档/远端进度，不在播放中频繁写 NAS',
        control: `<md-switch id="sSyncBoot"></md-switch>` }) +
      formRow({ label: '远端同步服务地址（可选）',
        supporting: '如 NAS 的 http://192.168.1.100:8010；留空则直接读写作品目录内的 _ASMR播放器同步.txt',
        control: `<md-outlined-text-field id="sSyncBridge" label="http://192.168.1.100:8010"></md-outlined-text-field>`, wide: true });
    const sb = $('#sSyncBoot', setSync);
    if (sb) {
      sb.selected = s.sync_on_boot !== 0 && s.sync_on_boot !== false;
      sb.addEventListener('change', () => saveSetting({ sync_on_boot: sb.selected ? 1 : 0 }));
    }
    const su = $('#sSyncBridge', setSync);
    if (su) {
      su.value = s.sync_bridge_url || '';
      su.addEventListener('change', () => saveSetting({ sync_bridge_url: su.value.trim() }));
    }
    const sbtn = $('#btnSyncNow', setSync);
    if (sbtn) sbtn.addEventListener('click', () => runProgressSync(true, false));
    api('/api/sync/status').then((st) => {
      const inf = $('#sSyncInfo', setSync);
      if (inf) inf.textContent = st.at ? `最近同步 ${st.at} · ${st.text || ''}` : (st.text || '尚未同步');
    }).catch(() => {});
  }

  /* 悬浮字幕（在线播放） */
  $('#setFloat', el).innerHTML = fsFormHTML();

  /* 电源 */
  $('#setPower', el).innerHTML =
    formRow({ label: '同时翻译的任务数',
      supporting: '超出这个数量的任务会排队，前面的跑完自动接上（默认 2，识别很吃 CPU，调高会互相拖慢）',
      control: `<md-filled-select id="sParallel" style="min-width:120px"></md-filled-select>`, wide: true }) +
    formRow({ label: '运行时阻止电脑休眠', supporting: '处理音频期间系统不会休眠，避免长任务被中断',
      control: `<md-switch id="sAwake"></md-switch>` }) +
    formRow({ label: '同时保持屏幕常亮', supporting: '关闭则只阻止休眠，屏幕仍可自动熄灭',
      control: `<md-switch id="sAwakeDisplay"></md-switch>` });

  /* 本地模型 */
  $('#setLocal', el).innerHTML =
    formRow({ label: 'Ollama 状态',
      supporting: llm.running ? `运行中 · ${(llm.models || []).length} 个模型` : (llm.installed ? '已安装（未运行，点击启动或开始翻译时自动拉起）' : '未安装'),
      control: `<div style="display:flex;gap:8px;justify-content:flex-end">
        <md-text-button id="btnLlmRefresh">刷新</md-text-button>
        <md-filled-tonal-button id="btnLlmStart">启动服务</md-filled-tonal-button></div>`, wide: true }) +
    formRow({ label: '当前模型', supporting: '自动优先选用已安装的最强 Qwen 模型',
      control: `<div style="text-align:right">${esc(llm.best || llm.default || '—')}</div>` }) +
    formRow({ label: '安装提示', supporting: '如需补充模型，可在终端执行：ollama pull qwen2.5:7b-instruct-q8_0',
      control: `<md-text-button id="btnCopyCmd">复制命令</md-text-button>` });

  /* 外网访问（内网穿透）——内容是异步拉的，不阻塞其余设置的渲染 */
  buildRemoteSection(el);

  /* 关于 */
  const dot = (v) => `<span class="dot ${v ? 'ok' : 'warn'}"></span>`;
  const hasMlx = !!(info.mlx_whisper && info.apple_silicon);
  const gpuOk = !!(info.cuda || hasMlx);
  const gpuDesc = hasMlx ? 'Apple Silicon GPU (MLX) 可用' : (info.cuda ? 'CUDA 可用' : '仅 CPU');
  const envDesc = isDesktop()
    ? (isMacOS() ? '原生 macOS 桌面应用（WKWebView + 原生悬浮字幕窗）' : '桌面窗口（WebView2），支持系统文件夹选择')
    : '浏览器 / 手机网页版';
  $('#setAbout', el).innerHTML =
    formRow({ label: 'FFmpeg', control: `<div style="text-align:right">${dot(info.ffmpeg)}${info.ffmpeg ? '可用' : '未找到'}</div>` }) +
    formRow({ label: 'mkvmerge', control: `<div style="text-align:right">${dot(info.mkvmerge)}${info.mkvmerge ? '可用' : '未找到（可选，FFmpeg 已内置封装）'}</div>` }) +
    formRow({ label: 'GPU 加速', control: `<div style="text-align:right">${dot(gpuOk)}${gpuDesc}</div>` }) +
    formRow({ label: '共享数据库', supporting: '桌面版与网页版共用同一份数据',
      control: `<div style="text-align:right;word-break:break-all">~/.subtitle_tool/subtitle.db</div>`, wide: true }) +
    formRow({ label: '运行环境',
      supporting: envDesc,
      control: `<div style="text-align:right">${isDesktop() ? 'macOS 桌面版' : '网页版'}</div>` });

  /* ---- 绑定事件 ---- */
  const se = $('#sEngine', el), sm = $('#sModel', el), sd = $('#sDevice', el);
  /* 同 buildTranslate：模型列表由目标引擎值推导，避免读回尚未生效的 se.value */
  const defaultSe = (info.rec_engines && info.rec_engines[0] && info.rec_engines[0].value) || 'Faster-Whisper';
  const seVal = s.engine || defaultSe;
  fillSelect(se, info.rec_engines || [], seVal);
  fillSelect(sm, modelOptionsFor(seVal), s.model || 'large-v3-turbo');
  fillSelect(sd, (info.device_options || ['auto']).map((v) => ({
    value: v,
    label: v === 'auto' ? '自动检测'
      : v === 'mlx' ? 'Apple Silicon GPU (MLX)'
      : v === 'cuda' ? 'CUDA (NVIDIA)' : 'CPU',
  })), s.device || 'auto');
  se.addEventListener('change', () => {
    const o = modelOptionsFor(se.value);
    const first = (o[0] && o[0].value) ?? '';
    fillSelect(sm, o, first);
    /* 不要读 sm.value：fillSelect 的赋值是延后生效的，此刻还是旧值/空值，
       会把空模型写进配置。直接用刚选定的首个模型值。 */
    saveSetting({ engine: se.value, model: first });
  });
  sm.addEventListener('change', () => saveSetting({ model: sm.value }));
  sd.addEventListener('change', () => saveSetting({ device: sd.value }));

  const ste = $('#sTE', el), slm = $('#sLocalModel', el);
  fillSelect(ste, tOpts, s.translate_engine || 'DeepSeek API');
  fillSelect(slm, (llm.models || []).map((m) => ({ value: m, label: m })), s.local_model || llm.best || llm.default);
  ste.addEventListener('change', () => saveSetting({ translate_engine: ste.value }));
  slm.addEventListener('change', () => saveSetting({ local_model: slm.value }));

  const sk = $('#sKey', el);
  sk.value = s.key || '';
  sk.addEventListener('change', () => saveSetting({ key: sk.value.trim() }));
  const sc = $('#sContext', el);
  sc.value = s.context || '';
  sc.addEventListener('change', () => saveSetting({ context: sc.value }));
  const smode = $('#sMode', el);
  fillSelect(smode, (info.subtitle_modes || []).map((v) => ({ value: v, label: v })),
    s.subtitle_mode || s.mode || '双语（中日）');
  smode.addEventListener('change', () => saveSetting({ subtitle_mode: smode.value }));

  /* 作品库：母文件夹 / 重新扫描 / 在线播放音质 */
  const spf = $('#sPlayFmt', el);
  fillSelect(spf, [
    { value: 'auto', label: '自动（优先 MP3，体积小更流畅）' },
    { value: 'mp3', label: 'MP3' },
    { value: 'wav', label: 'WAV' },
    { value: 'lossless', label: '无损（FLAC / APE / WAV）' },
  ], s.play_format || 'auto');
  spf.addEventListener('change', () => saveSetting({ play_format: spf.value }));

  /* 悬浮字幕 */
  fsFillForm(el);
  fsBindForm(el);

  const bpr = $('#btnPickRoot', el);
  if (bpr) bpr.addEventListener('click', async () => {
    await importRootFolder();
    try {
      state.info = await api('/api/info');
      state.settings = state.info.settings || {};
    } catch (e) { /* ignore */ }
    buildSettings(el);
  });
  const brs = $('#btnRescanSet', el);
  if (brs) brs.addEventListener('click', async () => {
    await rescanLibrary();
    try {
      state.info = await api('/api/info');
      state.settings = state.info.settings || {};
    } catch (e) { /* ignore */ }
    buildSettings(el);
  });
  /* 每个母文件夹右侧的重命名 / 移除按钮 */
  el.querySelectorAll('[data-rrename]').forEach((b) => {
    b.addEventListener('click', async () => {
      await renameRoot(b.dataset.rrename);
      try {
        state.info = await api('/api/info');
        state.settings = state.info.settings || {};
      } catch (e) { /* ignore */ }
      buildSettings(el);
    });
  });
  el.querySelectorAll('[data-rremove]').forEach((b) => {
    b.addEventListener('click', async () => {
      await removeRoot(b.dataset.rremove);
      try {
        state.info = await api('/api/info');
        state.settings = state.info.settings || {};
      } catch (e) { /* ignore */ }
      buildSettings(el);
    });
  });

  const bindSw = (id, key, def) => {
    const x = $('#' + id, el);
    x.selected = s[key] === undefined ? !!def : !!s[key];
    x.addEventListener('change', () => saveSetting({ [key]: !!x.selected }));
  };
  bindSw('sMp3', 'gen_mp3', true); bindSw('sMkv', 'gen_mkv', true);
  bindSw('sMp4', 'gen_mp4', true); bindSw('sHard', 'use_hard_sub', true);
  bindSw('sRomaji', 'add_romaji', false);

  /* 电源：立即生效 */
  const sAwake = $('#sAwake', el), sAwakeD = $('#sAwakeDisplay', el);
  sAwake.selected = s.keep_awake === undefined ? true : !!s.keep_awake;
  sAwakeD.selected = s.keep_awake_display === undefined ? true : !!s.keep_awake_display;
  const pushAwake = async () => {
    const enabled = !!sAwake.selected, display = !!sAwakeD.selected;
    sAwakeD.disabled = !enabled;
    try {
      await postJSON('/api/keepawake', { enabled, display });
      snack(enabled ? (display ? '已开启防休眠（屏幕保持常亮）' : '已开启防休眠') : '已关闭防休眠');
    } catch (e) { snack('设置失败：' + e.message, true); }
  };
  sAwake.addEventListener('change', pushAwake);
  sAwakeD.addEventListener('change', pushAwake);
  sAwakeD.disabled = !sAwake.selected;

  /* 同时翻译的任务数（1~3，默认 2）：立即生效，排队的任务会按新上限接上 */
  const sPar = $('#sParallel', el);
  fillSelect(sPar, [
    { value: '1', label: '1 个（最省 CPU）' },
    { value: '2', label: '2 个（推荐）' },
    { value: '3', label: '3 个（更快，但互相拖慢）' },
  ], String(s.max_parallel || 2));
  sPar.addEventListener('change', async () => {
    try {
      const r = await postJSON('/api/settings', { settings: { max_parallel: parseInt(sPar.value, 10) || 2 } });
      snack(`同时翻译的任务数已改为 ${(r && r.max_concurrent) || sPar.value} 个`);
    } catch (e) { snack('设置失败：' + e.message, true); }
  });

  /* 本地模型操作 */
  $('#btnLlmRefresh', el).addEventListener('click', async () => {
    try {
      await api('/api/info').then((d) => { state.info = d; state.settings = d.settings || {}; });
      buildSettings(el);
      renderRailStatus();
      snack('状态已刷新');
    } catch (e) { snack('刷新失败：' + e.message, true); }
  });
  $('#btnLlmStart', el).addEventListener('click', async () => {
    snack('正在启动 Ollama 服务，请稍候…');
    try {
      const d = await api('/api/llm/start', { method: 'POST' });
      snack(d.ok ? 'Ollama 服务已启动' : ('启动失败：' + (d.error || '未知原因')), !d.ok);
      state.info = await api('/api/info');
      buildSettings(el);
      renderRailStatus();
    } catch (e) { snack('启动失败：' + e.message, true); }
  });
  $('#btnCopyCmd', el).addEventListener('click', async () => {
    const cmd = 'ollama pull qwen2.5:7b-instruct-q8_0';
    try { await navigator.clipboard.writeText(cmd); snack('已复制：' + cmd); }
    catch (e) { snack(cmd); }
  });
}

/* ===================== 事件绑定 ===================== */
function bindGlobal() {
  /* 顶层路由：侧边导航栏（宽屏）与底部导航栏（窄屏）共用 */
  const goRoute = (r) => {
    const builds = {
      play: { title: '播放', rail: 'play', build: buildPlay, refresh: true, after: refreshPlay },
      translate: { title: '翻译', rail: 'translate', build: buildTranslate,
                   after: (el) => afterTranslateOpen(el) },
      autotrans: { title: 'AI自动翻译', rail: 'autotrans', build: buildAutoTrans,
                   after: (el) => { if (AT.data && AT.data.running) pollAt(el); } },
      favorite: { title: '收藏', rail: 'favorite', build: buildFavorite, refresh: true, after: () => refreshFavorite() },
      settings: { title: '设置', rail: 'settings', build: buildSettings },
    };
    if (builds[r]) { goRoot(r, builds[r]); return; }
    /* 动态的翻译页（翻译2 / 翻译3 …）：一个任务一页 */
    if (/^translate:\d+$/.test(r)) {
      goRoot(r, { title: trLabel(r), rail: r, build: buildTranslate,
                  after: (el) => afterTranslateOpen(el) });
    }
  };
  /* 导航项用事件委托：翻译2 / 翻译3 是运行时才加进来的，逐个绑定会漏掉 */
  document.addEventListener('click', (e) => {
    const b = e.target.closest('.rail-item, .nav-item');
    if (!b || !b.dataset.route) return;
    goRoute(b.dataset.route);
  });

  /* 作品库：手动同步进度 / 导入母文件夹 / 重新扫描 */
  const syncBtn = $('#btnSyncProgress');
  if (syncBtn) syncBtn.addEventListener('click', () => runProgressSync(true, false));
  const imp = $('#btnImportRoot');
  if (imp) imp.addEventListener('click', importRootFolder);
  const rs = $('#btnRescan');
  if (rs) rs.addEventListener('click', rescanLibrary);

  /* 顶栏 */
  $('#btnMenu').addEventListener('click', () => {
    if (stack.length > 1) back(); else toggleRail();
  });
  /* 首页“新建播放列表”文字按钮（与 FAB 同一动作） */
  const btnNewColl = $('#btnNewColl');
  if (btnNewColl) btnNewColl.addEventListener('click', () => newCollection());

  /* 顶栏：外观主题切换 + 治愈配色选择 */
  const btnTheme = $('#btnTheme');
  if (btnTheme) btnTheme.addEventListener('click', () => cycleThemeMode());
  const btnAccent = $('#btnAccent');
  if (btnAccent) btnAccent.addEventListener('click', () => openAccentPicker());

  /* 顶栏 ✨：一键翻译 */
  const btnOs = $('#btnOneshot');
  if (btnOs) btnOs.addEventListener('click', () => startOneshotFlow());
  $('#btnMore').addEventListener('click', () => {
    const top = stack[stack.length - 1];
    if (!top) return;
    const key = top.key;
    const items = [];
    if (key === 'play') {
      items.push({ label: '一键翻译（未翻译的全部翻完）', run: () => startOneshotFlow() });
      items.push({ label: '刷新媒体库', run: () => { refreshPlay(); snack('已刷新'); } });
      items.push({ label: '添加母文件夹', run: importRootFolder });
      if ((state.libraryRoots || []).length) {
        items.push({ label: '重新扫描全部母文件夹', run: () => rescanLibrary() });
      }
      items.push({ label: '新建播放列表', run: newCollection });
    } else if (key.startsWith('work:')) {
      const folder = decodeURIComponent(key.slice(5));
      const wp = pages.get(key);
      items.push({ label: '重命名作品', run: () => renameWork(folder, (wp && wp.dataset.name) || '') });
      items.push({ label: '更换封面', run: () => openCoverPicker(folder) });
      items.push({ label: '恢复自动挑选封面', run: async () => {
        try {
          await postJSON('/api/work/cover', { folder, cover: '' });
          _SCAN_STALE.add(folder);
          snack('已恢复为自动挑选封面');
          loadWork(wp, folder);
        } catch (e) { snack('操作失败：' + e.message, true); }
      } });
      items.push({ label: '重新扫描这部作品', run: () => loadWork(wp, folder, null, true) });
      items.push({ label: '复制文件夹路径', run: () => copyText(folder) });
    } else if (key === 'translate') {
      items.push({ label: '停止当前任务', run: async () => {
        try { await api('/api/stop', { method: 'POST' }); snack('已请求停止'); }
        catch (e) { snack(e.message, true); }
      } });
      items.push({ label: '清空日志', run: () => { $('#log').textContent = ''; } });
      items.push({ label: '重新扫描', run: () => doScan(pages.get('translate')) });
    } else if (key === 'favorite') {
      items.push({ label: '刷新', run: () => { refreshFavorite(); snack('已刷新'); } });
    } else if (key === 'settings') {
      items.push({ label: '重新载入设置', run: async () => {
        state.info = await api('/api/info'); state.settings = state.info.settings || {};
        buildSettings(pages.get('settings')); snack('设置已重新载入');
      } });
    } else if (key.startsWith('library:')) {
      const starred = key.endsWith('starred');
      items.push({ label: '刷新', run: () => loadLib(pages.get(key), starred, $('#libSearch').value.trim()) });
    } else if (key.startsWith('collection:')) {
      const cid = +key.split(':')[1];
      items.push({ label: '重命名播放列表', run: () => renameCollection(cid) });
      items.push({ label: '删除播放列表', run: () => deleteCollection(cid) });
    } else if (key.startsWith('media:')) {
      items.push({ label: '刷新', run: () => loadMedia(pages.get(key), decodeURIComponent(key.slice(6))) });
    }
    showMoreMenu(items);
  });

  /* 全局委托：各页面的 data-nav / data-act / data-star / 下载 / 播放 */
  viewport.addEventListener('click', (e) => {
    const page = pages.get(stack[stack.length - 1] && stack[stack.length - 1].key);
    /* 作品详情：区块折叠头（里面的 data-act 按钮不触发折叠） */
    const sect = e.target.closest('[data-sectoggle]');
    if (sect && !e.target.closest('[data-act]')) {
      wkToggleSec(sect.dataset.sectoggle);
      return;
    }
    /* 作品库：母文件夹分组的折叠 / 组操作菜单 */
    const rgt = e.target.closest('[data-rg]');
    if (rgt) { toggleRootGroup(rgt.dataset.rg, rgt); return; }
    const rgm = e.target.closest('[data-rgmenu]');
    if (rgm) {
      const path = rgm.dataset.rgmenu;
      const g = rootMeta.get(path) || {};
      showMoreMenu([
        { label: '批量设为母文件夹…', run: () => bulkPromoteToRoots(path) },
        { label: '重命名此母文件夹', run: () => renameRoot(path) },
        { label: '重新扫描此母文件夹', run: () => rescanLibrary(path) },
        { label: '复制文件夹路径', run: () => copyText(path) },
        { label: explorerLabel(), run: () => openInExplorer(path).then((ok) => {
            if (!ok) copyText(path); }) },
        { label: '移除这个母文件夹', run: () => removeRoot(path) },
      ]);
      return;
    }
    /* 作品卡片上的「接回」（目录改名）：必须早于 data-nav，
       否则点它只会跳进那个已经打不开的作品页 */
    const rlk = e.target.closest('[data-relink]');
    if (rlk) {
      const old = rlk.dataset.relink;
      const hint = (state.libraryRelink || []).find((p) => p.old === old);
      /* 缓存里没这条 = 预演是在改名**之前**算的（`state.libraryRelink` 只在
         页面加载/刷新时更新）。这时**必须现场再算一次**，否则对话框里
         一个候选都没有，还会误报「音轨可能在磁盘上被删掉了」——
         实测 2026-11-19：改完名字立刻点卡片，用户完全找不到新目录。 */
      if (hint) { relinkWork(old, hint); return; }
      relinkWorkLive(old);
      return;
    }
    const rlroot = e.target.closest('[data-relinkroot]');
    if (rlroot) { relinkRoot(rlroot.dataset.relinkroot); return; }
    /* 作品卡片上的星标：必须早于 data-nav 判断，否则会连带跳转进详情 */
    const wstar = e.target.closest('[data-wstar]');
    if (wstar) {
      starWork(wstar.dataset.wstar, wstar.dataset.wstate !== '1');
      return;
    }
    /* 音轨：排序 / 多选勾选 —— 必须早于 data-tplay，
       否则点复选框会连带触发播放 */
    const tup = e.target.closest('[data-tup]');
    if (tup && page) { wkMoveTrack(page, +tup.dataset.tup, -1); return; }
    const tdown = e.target.closest('[data-tdown]');
    if (tdown && page) { wkMoveTrack(page, +tdown.dataset.tdown, 1); return; }
    const tsel = e.target.closest('[data-tsel]');
    if (tsel && page) {
      const k = +tsel.dataset.tsel;
      if (wkState.sel.has(k)) wkState.sel.delete(k); else wkState.sel.add(k);
      renderTracks(page);
      return;
    }
    /* 作品内的音轨播放 / 字幕下载 */
    const tplay = e.target.closest('[data-tplay]');
    if (tplay && page) {
      const k = +tplay.dataset.tplay;
      const a = $('#wkAudio', page);
      if (wkState.idx === k && a && !a.paused && !a.hidden) { a.pause(); wkSyncBar(page); return; }
      wkPlayTrack(page, k, false);
      return;
    }
    const tsrt = e.target.closest('[data-tsrt]');
    if (tsrt && page) {
      const t = wkState.tracks[+tsrt.dataset.tsrt];
      if (t && t.srt) window.location.href = fileUrl(t.srt);
      else snack('这条音轨没有字幕', true);
      return;
    }
    /* 视频：默认在浏览器内播放；右键菜单里才提供「系统播放器打开」 */
    const vplay = e.target.closest('[data-vplay]');
    if (vplay && page) {
      const k = +vplay.dataset.vplay;
      if (VK.idx === k) {                 // 再点一次 = 收起
        const v = $('#wkVideo', page);
        if (v && !v.paused) { v.pause(); return; }
      }
      wkPlayVideo(page, k, false);
      return;
    }
    /* 视频：用系统默认播放器打开（兜底，浏览器解不了时用） */
    const vopen = e.target.closest('[data-vopen]');
    if (vopen) { openExternalVideo(vopen.dataset.vopen); return; }
    const vdl = e.target.closest('[data-vdl]');
    if (vdl) { window.location.href = fileUrl(vdl.dataset.vdl); return; }
    /* 列表里的图片一键设为封面 */
    const cvset = e.target.closest('[data-cvset]');
    if (cvset && page) {
      (async () => {
        try {
          await postJSON('/api/work/cover',
            { folder: page.dataset.folder, cover: cvset.dataset.cvset });
          _SCAN_STALE.add(page.dataset.folder);
          snack('已设为作品封面');
          loadWork(page, page.dataset.folder);
        } catch (err) { snack('设置封面失败：' + err.message, true); }
      })();
      return;
    }
    const star = e.target.closest('[data-star]');
    if (star) { toggleStar(star.dataset.star, pages.get(stack[stack.length - 1].key)); return; }
    const collrm = e.target.closest('[data-collrm]');
    if (collrm) { removeFromCollection(+collrm.dataset.cid, collrm.dataset.collrm); return; }
    const dl = e.target.closest('[data-dl]');
    if (dl) { window.location.href = fileUrl(dl.dataset.dl); return; }
    const pl = e.target.closest('[data-play]');
    if (pl) { toggleInlinePlayer(pl); return; }
    const act = e.target.closest('[data-act]');
    if (act) { handleAct(act); return; }
    const nav = e.target.closest('[data-nav]');
    if (nav) { openNav(nav.dataset.nav); return; }
  });

  /* 注意：翻译页的控件（扫描/开始/停止/全选）**不能**在这里只绑主翻译页 ——
     克隆出来的「翻译2 / 翻译3」也要能用，绑定统一放在 bindTranslateControls()，
     由 buildTranslate() 对每个翻译页各调一次。 */
}

function handleAct(actEl) {
  const act = actEl.dataset.act;
  const top = stack[stack.length - 1];
  const page = pages.get(top && top.key);
  const audio = page && page.dataset.audio;
  /* folder 优先从路由 key 解析：key 就是 work:<完整路径>，一定是最新的；
     dataset.folder 是异步 loadWork 里写的，作品刚打开就点按钮时可能还是上一个作品的值 */
  let folder = page && page.dataset.folder;
  if (top && top.key && top.key.startsWith('work:')) {
    folder = decodeURIComponent(top.key.slice(5));
  }
  if (act === 'new-collection') return newCollection();
  if (act === 'coll-add') return addToCollection(+top.key.split(':')[1]);

  /* ---------- 作品相关 ---------- */
  if (act === 'wk-resume') {
    const wp = wkState.workProgress;
    if (!wp || !wp.last_audio) return;
    const targetAudio = wp.last_audio;
    const seekPos = Math.max(0, Number(wp.last_position) || 0);
    const tIdx = wkState.tracks.findIndex((t) =>
      (t.display && t.display.path === targetAudio)
      || (t.variants || []).some((v) => v.path === targetAudio));
    if (tIdx >= 0) {
      wkPlayTrack(page, tIdx, true);
      const a = $('#wkAudio', page);
      if (a && seekPos > 1) {
        const applySeek = () => { try { a.currentTime = seekPos; } catch (e) {} };
        if (a.readyState >= 1) applySeek();
        else a.addEventListener('loadedmetadata', applySeek, { once: true });
      }
      snack(`已从 ${fmtTime(seekPos)} 继续播放`);
      return;
    }
    const vIdx = wkState.videos.findIndex((v) =>
      (v.preferred && v.preferred.path === targetAudio)
      || (v.variants || []).some((x) => x.path === targetAudio));
    if (vIdx >= 0 && typeof wkPlayVideo === 'function') {
      wkPlayVideo(page, vIdx, true);
      const v = $('#wkVideo', page);
      if (v && seekPos > 1) {
        const applySeek = () => { try { v.currentTime = seekPos; } catch (e) {} };
        if (v.readyState >= 1) applySeek();
        else v.addEventListener('loadedmetadata', applySeek, { once: true });
      }
      snack(`已从 ${fmtTime(seekPos)} 继续播放视频`);
      return;
    }
    snack('找不到上次播放的音轨或视频文件', true);
    return;
  }
  if (act === 'wk-cover') return openCoverPicker(folder);
  if (act === 'wk-star') return starWork(folder, page.dataset.starred !== '1');
  if (act === 'wk-detectsubs') {
    const nm = $('#wkName', page) ? $('#wkName', page).textContent.trim() : '';
    return detectWorkSubs(folder, nm, page);
  }
  if (act === 'wk-translate') return workToTranslate(folder);
  if (act === 'wk-rescan') {
    _SCAN_STALE.add(folder);
    return loadWork(page, folder, null, true);
  }
  if (act === 'wk-renamefolder') {
    const nm = $('#wkName', page) ? $('#wkName', page).textContent.trim() : '';
    return renameWorkFolder(folder, nm || dirName(folder));
  }
  if (act === 'wk-promote') {
    const nm = $('#wkName', page) ? $('#wkName', page).textContent.trim() : '';
    return promoteWorkToRoot(folder, nm);
  }
  if (act === 'wk-remove') return removeWork(folder);
  if (act === 'wk-copypath') return copyText(folder);
  if (act === 'wk-explorer') {
    return openInExplorer(folder).then((ok) => { if (!ok) copyText(folder); });
  }
  if (act === 'wk-playall') {
    /* 空列表要明确提示，别静默什么都不做（原来 queue[0] 是 undefined 时
       wkPlayTrack 直接 return，用户完全看不出发生了什么） */
    const q = wkState.order.length ? wkState.order.slice()
      : wkState.tracks.map((_, i) => i);
    if (!q.length) { snack('这部作品没有可播放的音轨', true); return; }
    wkState.queue = q;
    wkState.all = true;
    /* 顺便预热每首的时长，列表里就能显示时长（异步，不阻塞播放） */
    wkProbeDurations(page);
    return wkPlayTrack(page, q[0], true);
  }
  /* ---------- 音轨多选 / 排序 ---------- */
  if (act === 'wk-sel-enter') {
    wkState.selMode = true;
    wkState.sel = new Set();
    renderTracks(page);
    return;
  }
  if (act === 'wk-sel-exit') {
    wkState.selMode = false;
    wkState.sel = new Set();
    renderTracks(page);
    return;
  }
  if (act === 'wk-sel-all') {
    wkState.sel = new Set(wkState.tracks.map((_, i) => i));
    renderTracks(page);
    return;
  }
  if (act === 'wk-sel-none') {
    wkState.sel = new Set();
    renderTracks(page);
    return;
  }
  if (act === 'wk-sel-invert') {
    const inv = new Set();
    wkState.tracks.forEach((_, i) => { if (!wkState.sel.has(i)) inv.add(i); });
    wkState.sel = inv;
    renderTracks(page);
    return;
  }
  if (act === 'wk-play-sel') {
    /* 按**当前显示顺序**播选中项：先把 order 过滤成只含勾选的，
       再交给连播队列，这样连播不会跑到没勾的歌上去。 */
    const picked = wkState.order.filter((k) => wkState.sel.has(k));
    if (!picked.length) { snack('还没有选中任何音轨', true); return; }
    wkState.queue = picked;
    wkState.selMode = false;
    wkState.sel = new Set();
    renderTracks(page);
    wkProbeDurations(page);
    return wkPlayTrack(page, picked[0], true);
  }
  if (act === 'wk-rename') return renameWork(folder, page.dataset.name || dirName(folder));
  if (act === 'wk-autocover') {
    return postJSON('/api/work/cover', { folder, cover: '' }).then(() => {
      _SCAN_STALE.add(folder);
      snack('已恢复为自动挑选封面');
      loadWork(page, folder);
    }).catch((e) => snack('操作失败：' + e.message, true));
  }
  if (act === 'wk-fmt') {
    const fmt = actEl.dataset.fmt;
    const label = { auto: '自动（推荐）', mp3: 'MP3', wav: 'WAV', lossless: '无损' }[fmt] || fmt;
    return saveSetting({ play_format: fmt }).then(() => {
      snack('在线播放将优先使用：' + label);
      loadWork(page, folder, fmt);
    });
  }

  /* ---------- 媒体详情 ---------- */
  if (act === 'media-openvid') return openExternalVideo(audio);
  if (act === 'media-star') return toggleStar(audio, page);
  if (act === 'media-srt') {
    if (page.dataset.srt) window.location.href = fileUrl(page.dataset.srt);
    else snack('该条目没有字幕', true);
    return;
  }
  if (act === 'media-goto') {
    const dir = audio.replace(/[\\/][^\\/]*$/, '');
    const tp = pages.get('translate');
    $('#folder', tp).value = dir;
    goRoot('translate', { title: '翻译', rail: 'translate', build: buildTranslate });
    snack('已填入目录，点“扫描”即可');
    return;
  }
  if (act === 'media-remove') return removeFromLibrary(audio);
}

/* 复制文本到剪贴板（手机浏览器在非 HTTPS 下可能没有 clipboard API，用兜底方案） */
async function copyText(text) {
  if (!text) return;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    snack('已复制：' + baseName(text));
  } catch (e) {
    snack('复制失败，路径：' + text, true);
  }
}

function openNav(nav) {
  if (nav.startsWith('library:')) {
    const mode = nav.split(':')[1];
    const key = 'library:' + mode;
    const starred = mode === 'starred';
    push(key, {
      title: starred ? '已加星标' : '全部',
      rail: 'play',
      refresh: true,          /* 每次进入重新拉取，避免显示陈旧列表 */
      build: (el) => buildLibraryList(el, mode),
    });
  } else if (nav.startsWith('collection:')) {
    const cid = +nav.split(':')[1];
    push('collection:' + cid, {
      title: '播放列表', rail: 'play',
      refresh: true,
      build: (el) => buildCollection(el, cid),
    });
    api('/api/collections').then((d) => {
      const m = (d.items || []).find((c) => c.id === cid);
      if (m) { stack[stack.length - 1].spec.title = m.name; setTopbar(); }
    }).catch(() => {});
  } else if (nav.startsWith('media:')) {
    const audio = decodeURIComponent(nav.slice(6));
    push('media:' + audio, {
      title: baseName(audio), rail: 'play',
      refresh: true,
      build: (el) => buildMedia(el, audio),
    });
  } else if (nav.startsWith('work:')) {
    /* 作品库卡片 → 作品详情页。
       folder = 母文件夹下的一级子文件夹（即“一部作品”）。 */
    const folder = decodeURIComponent(nav.slice(5));
    push('work:' + folder, {
      title: dirName(folder) || folder, rail: 'play',
      refresh: true,
      build: (el) => buildWork(el, folder),
    });
  }
}

async function toggleStar(audio, page) {
  if (!audio) return;
  try {
    const d = await api('/api/library?q=' + encodeURIComponent(baseName(audio)));
    const it = (d.items || []).find((x) => x.audio === audio);
    if (!it) { snack('该条目不在媒体库中', true); return; }
    await postJSON('/api/star', { audio, starred: !it.starred });
    snack(it.starred ? '已取消星标' : '已加星标');
    const cur = stack[stack.length - 1];
    const key = cur.key;
    if (key.startsWith('library:')) loadLib(pages.get(key), key.endsWith('starred'), $('#libSearch').value.trim());
    else if (key.startsWith('collection:')) loadCollection(pages.get(key), +key.split(':')[1]);
    else if (key.startsWith('media:')) loadMedia(pages.get(key), audio);
    refreshPlay(); refreshFavorite();
  } catch (e) { snack('操作失败：' + e.message, true); }
}

async function removeFromLibrary(audio) {
  const ok = await confirmDialog('从媒体库移除？',
    '只会从媒体库移除记录，不会删除磁盘上的音频文件。');
  if (!ok) return;
  try {
    await postJSON('/api/library/remove', { audios: [audio] });
    snack('已从媒体库移除');
    back(); refreshPlay(); refreshFavorite();
  } catch (e) { snack('移除失败：' + e.message, true); }
}

async function newCollection() {
  const r = await openDialog({
    title: '新建播放列表',
    okLabel: '创建',
    body: `<md-outlined-text-field id="newCollName" label="名称" style="width:100%"
             placeholder="例如：想反复听的音声"></md-outlined-text-field>`,
    onOk: async (body) => {
      const name = $('#newCollName', body).value.trim();
      if (!name) { snack('请输入名称', true); return false; }
      const d = await postJSON('/api/collections/create', { name });
      snack('已创建：' + name);
      refreshPlay();
      return d.id;
    },
  });
  return r;
}

async function renameCollection(cid) {
  const cols = (await api('/api/collections')).items || [];
  const meta = cols.find((c) => c.id === cid);
  if (!meta) return;
  const r = await openDialog({
    title: '重命名播放列表', okLabel: '保存',
    body: `<md-outlined-text-field id="rnName" label="名称" style="width:100%"
             value="${esc(meta.name)}"></md-outlined-text-field>`,
    onOk: async (body) => {
      const name = $('#rnName', body).value.trim();
      if (!name) { snack('请输入名称', true); return false; }
      await postJSON('/api/collections/rename', { id: cid, name });
      snack('已重命名');
      const cur = stack[stack.length - 1];
      if (cur.key === 'collection:' + cid) { cur.spec.title = name; setTopbar(); }
      refreshPlay();
      return true;
    },
  });
  return r;
}

async function deleteCollection(cid) {
  const ok = await confirmDialog('删除这个播放列表？',
    '只会删除列表本身，媒体库中的音频和磁盘文件不受影响。');
  if (!ok) return;
  try {
    await postJSON('/api/collections/delete', { id: cid });
    snack('已删除播放列表');
    const cur = stack[stack.length - 1];
    if (cur.key === 'collection:' + cid) back();
    refreshPlay();
  } catch (e) { snack('删除失败：' + e.message, true); }
}

async function addToCollection(cid) {
  const lib = (await api('/api/library')).items || [];
  const cur = (await api('/api/collections/items?id=' + cid)).items || [];
  const inList = new Set(cur.map((x) => x.audio));
  const avail = lib.filter((x) => !inList.has(x.audio));
  if (!avail.length) { snack('媒体库里没有可添加的条目'); return; }
  await openDialog({
    title: '添加到播放列表', okLabel: '添加',
    body: `<div class="muted small">从媒体库中选择要加入的音频（可多选）</div>
      <div style="max-height:320px;overflow:auto;display:flex;flex-direction:column;gap:4px">
        ${avail.map((x, i) => `<div class="file-row">
          <label class="check-field grow">
            <md-checkbox class="addcb" value="${i}" touch-target="wrapper"></md-checkbox>
            <span class="name">${esc(x.name)}</span>
          </label></div>`).join('')}
      </div>`,
    onOk: async (body) => {
      const picks = $$('.addcb', body).filter((c) => c.checked)
        .map((c) => avail[+c.value]).filter(Boolean).map((x) => x.audio);
      if (!picks.length) { snack('请至少选择一项', true); return false; }
      await postJSON('/api/collections/add', { id: cid, audios: picks });
      snack(`已添加 ${picks.length} 项`);
      loadCollection(pages.get('collection:' + cid), cid);
      refreshPlay();
      return true;
    },
  });
}

async function removeFromCollection(cid, audio) {
  try {
    await postJSON('/api/collections/remove', { id: cid, audios: [audio] });
    snack('已从列表移除');
    loadCollection(pages.get('collection:' + cid), cid);
    refreshPlay();
  } catch (e) { snack('移除失败：' + e.message, true); }
}

function toggleInlinePlayer(btn) {
  const row = btn.closest('.result-row');
  const holder = $('.result-player', row);
  if (!holder) return;
  if (!holder.hidden) { holder.hidden = true; holder.innerHTML = ''; return; }
  const kind = btn.dataset.kind;
  holder.hidden = false;
  holder.innerHTML = '';
  const el = document.createElement(kind === 'mp4' ? 'video' : 'audio');
  el.controls = true; el.autoplay = true;
  el.addEventListener('play', () => pauseOtherMedia(el));
  el.src = streamUrl(btn.dataset.play);
  pauseOtherMedia(el);
  holder.appendChild(el);
}

/* ===================== AI 自动翻译 =====================
   独立的一页「全自动流水线」：给出文件夹 → 识别 → 翻译 → 分类 → 出视频。
   与「一键翻译」的区别：
     * 目录来源不限于作品库 —— 直接输入/选择任意文件夹，新下载的作品
       不必先登记进库就能开跑（后端 extra_dirs）；
     * 本页有**自己的设置区**（识别引擎 / 翻译引擎 / 保存位置 / 字幕模式 /
       产物布局），改完即存，下次进来还是它；
     * 「保存位置」决定产物落哪儿，而不是固定在音源同目录。
   底层复用同一套 one-shot 引擎与断点续跑，所以两页不会互相打架。 */
const AT = { data: null, poll: null, busy: false };

/* 本页设置的存储键：都写在全局 settings 里，带 at_ 前缀，
   与「设置」页共用一个 KV，但互不覆盖。 */
const AT_KEYS = ['at_dirs', 'at_engine', 'at_translate', 'at_out_dir',
                 'at_mode', 'at_layout', 'at_scope', 'at_key'];

/* 识别引擎选项（与设置页同源，取后端 /api/info 暴露的那份）。
   注意字段名是 rec_engines，且元素是 {value,label} 对象，不是裸字符串。 */
function atEngineOptions() {
  const r = (state.info && state.info.rec_engines) || [];
  if (r.length) return r;
  return [{ value: 'ReazonSpeech', label: 'ReazonSpeech（日语·ESPNet）' }];
}
function atModelOptions(eng) {
  const info = state.info || {};
  /* Whisper 系的模型列表在 whisper_models 里（ENGINE_MODELS 只覆盖另外两个引擎），
     取错了会让「识别模型」下拉框空掉。 */
  if (eng === 'MLX-Whisper' || eng === 'Faster-Whisper' || eng === 'Whisper') {
    return info.whisper_models || [];
  }
  const map = info.engine_models || {};
  return map[eng] || [];
}
function atTranslateOptions() {
  const r = (state.info && state.info.translate_engines) || [];
  if (r.length) return r;
  return [{ value: 'Qwen2.5 本地', label: 'Qwen2.5 本地（Ollama）' }];
}

/* ---------- 目录清单：可加多条，逐条可删 ---------- */
function atDirs() {
  const raw = (state.settings && state.settings.at_dirs) || '';
  return String(raw).split('\n').map((x) => x.trim()).filter(Boolean);
}
function renderAtDirs(el) {
  const box = $('#atDirs', el);
  if (!box) return;
  const dirs = atDirs();
  const rows = dirs.length ? dirs.map((d, i) => `
    <div class="root-item" data-atdir="${esc(d)}">
      <md-icon class="ri-ic">folder</md-icon>
      <div class="ri-text">
        <div class="ri-name">${esc(dirName(d) || d)}</div>
        <div class="ri-path" title="${esc(d)}">${esc(d)}</div>
      </div>
      <md-icon-button data-atdel="${i}" aria-label="移除这个目录">
        <md-icon>delete_outline</md-icon></md-icon-button>
    </div>`).join('')
    : '<div class="muted small" style="padding:12px 4px">还没有添加目录 —— 用下面的输入框粘贴路径，或点「选择文件夹」</div>';

  box.innerHTML = `
    <div class="form-row wide-row">
      <div class="ctl wide" style="display:flex;gap:8px;flex-wrap:wrap">
        <md-outlined-text-field id="atDirInput" label="粘贴文件夹路径，如 D:\\Media\\SeriesA\\Work01"
          style="flex:1 1 320px;min-width:220px"></md-outlined-text-field>
        <md-text-button id="atPick">选择文件夹</md-text-button>
        <md-filled-tonal-button id="atAdd">添加</md-filled-tonal-button>
      </div>
    </div>
    <div class="root-list">${rows}</div>
    ${dirs.length ? `<div class="form-row"><div class="texts"><div class="supporting">
      共 ${dirs.length} 个目录。每个目录按「一部作品」处理；目录里的音频会被递归扫描，
      已配字幕的直接绑定，没有字幕的走识别 + 翻译。</div></div>
      <div class="ctl"><md-text-button id="atClearDirs">全部清空</md-text-button></div></div>` : ''}`;

  const inp = $('#atDirInput', box);
  const addDir = async (v) => {
    const d = String(v || '').trim().replace(/^"|"$/g, '');
    if (!d) { snack('请先填写或选择文件夹路径', true); return; }
    const cur = atDirs();
    if (cur.some((x) => x.toLowerCase() === d.toLowerCase())) { snack('这个目录已经在列表里了'); return; }
    cur.push(d);
    await saveSetting({ at_dirs: cur.join('\n') });
    renderAtDirs(el);
    snack('已添加：' + (dirName(d) || d));
  };
  $('#atAdd', box).addEventListener('click', () => addDir(inp ? inp.value : ''));
  if (inp) inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') addDir(inp.value); });
  $('#atPick', box).addEventListener('click', async () => {
    const r = await pickFolderNative((inp && inp.value) || '');
    if (r === undefined) { snack('网页版没有原生选目录，请手动粘贴路径', true); return; }
    if (!r) return;
    await addDir(r);
  });
  const clr = $('#atClearDirs', box);
  if (clr) clr.addEventListener('click', async () => {
    await saveSetting({ at_dirs: '' });
    renderAtDirs(el);
  });
  $$('[data-atdel]', box).forEach((b) => b.addEventListener('click', async () => {
    const cur = atDirs();
    cur.splice(+b.dataset.atdel, 1);
    await saveSetting({ at_dirs: cur.join('\n') });
    renderAtDirs(el);
  }));
}

/* ---------- 本页独立设置区 ---------- */
function renderAtSettings(el) {
  const box = $('#atSettings', el);
  if (!box) return;
  const s = state.settings || {};
  const optVal = (o) => (typeof o === 'string' ? o : (o && o.value) || '');
  const engOpts = atEngineOptions();
  const eng = s.at_engine || optVal(engOpts[0]) || 'MLX-Whisper';
  const tr = s.at_translate || 'Qwen2.5 本地';

  const optHtml = (arr, cur) => arr.map((o) => {
    const v = (typeof o === 'string') ? o : o.value;
    const l = (typeof o === 'string') ? o : o.label;
    return `<md-select-option value="${esc(v)}"${v === cur ? ' selected' : ''}>
      <div slot="headline">${esc(l)}</div></md-select-option>`;
  }).join('');

  const models = atModelOptions(eng);
  const curModel = (typeof s.at_model === 'string' && s.at_model) ? s.at_model : optVal(models[0]);

  box.innerHTML =
    formRow({ label: '识别引擎', supporting: '把日语语音转成文字。ReazonSpeech 专为日语，效果最好',
      control: `<md-filled-select id="atEngine">${optHtml(atEngineOptions(), eng)}</md-filled-select>` }) +
    formRow({ label: '识别模型', supporting: '跟随识别引擎',
      control: `<md-filled-select id="atModel">${optHtml(models.length ? models : [curModel], curModel)}</md-filled-select>` }) +
    formRow({ label: '翻译引擎', supporting: '把日语翻译成中文。本地免费离线；云端质量更稳但需要 Key',
      control: `<md-filled-select id="atTranslate">${optHtml(atTranslateOptions(), tr)}</md-filled-select>` }) +
    formRow({ label: 'API Key', supporting: '选云端翻译引擎时必填；只保存在本机，不会外传',
      control: `<md-outlined-text-field id="atKey" type="password" label="sk-..."></md-outlined-text-field>`, wide: true }) +
    formRow({ label: '保存位置', supporting: '成品（MP4 / MKV / MP3）放哪里。留空 = 与音频同一个文件夹',
      control: `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        <md-outlined-text-field id="atOutDir" label="留空 = 与音频同目录" style="min-width:260px;flex:1 1 260px"></md-outlined-text-field>
        <md-text-button id="atOutPick">选择</md-text-button>
        <md-text-button id="atOutClear">清空</md-text-button>
      </div>`, wide: true }) +
    formRow({ label: '字幕模式', supporting: '成品字幕里保留哪些行',
      control: `<md-filled-select id="atMode">${optHtml(OS_MODES, s.at_mode || '双语（中日）')}</md-filled-select>` }) +
    formRow({ label: '产物布局', supporting: '视频归档 = 只出 MP4，平铺在作品主目录下，命名 p1，1 译文.mp4',
      control: `<md-filled-select id="atLayout">${optHtml([
        { value: '', label: '常规：与音频同目录，出 MP3 + MKV + MP4' },
        { value: 'archive', label: '视频归档：只出 MP4，平铺在作品主目录' },
      ], s.at_layout || '')}</md-filled-select>` }) +
    formRow({ label: '处理范围', supporting: '断点续跑适合上次中断过的批次',
      control: `<md-filled-select id="atScope">${optHtml([
        { value: 'todo', label: '只做还没翻译的' },
        { value: 'resume', label: '补跑缺的成品（断点续跑）' },
        { value: 'redo', label: '全部重做（覆盖旧产物）' },
      ], s.at_scope || 'todo')}</md-filled-select>` });

  // 回填。Key 只在本机才拿得到（后端对非本机请求不下发），
  // 手机/网页端只显示「已配置」提示，避免出现一个看起来是空的输入框把人误导。
  const setV = (id, v) => { const n = $('#' + id, box); if (n && v != null) n.value = v; };
  const keyNode = $('#atKey', box);
  if (keyNode && s.key) keyNode.value = s.key;
  if (keyNode && !s.key && s.key_set) {
    keyNode.placeholder = '已配置（不显示明文）';
    keyNode.setAttribute('supporting-text', '已配置；如需更换请在本机桌面版修改');
  }
  setV('atOutDir', s.at_out_dir || '');

  // 联动：换识别引擎 → 模型列表跟着换
  const engSel = $('#atEngine', box);
  if (engSel) engSel.addEventListener('change', async () => {
    const nv = engSel.value;
    const ms = atModelOptions(nv);
    await saveSetting({ at_engine: nv, at_model: optVal(ms[0]) });
    renderAtSettings(el);
  });
  const bind = (id, key, transform) => {
    const n = $('#' + id, box);
    if (!n) return;
    const ev = (n.localName === 'md-outlined-text-field') ? 'change' : 'change';
    n.addEventListener(ev, async () => {
      const v = transform ? transform(n.value) : n.value;
      await saveSetting({ [key]: v });
      if (id === 'atTranslate') renderAtSettings(el);
    });
  };
  bind('atModel', 'at_model');
  bind('atTranslate', 'at_translate');
  bind('atMode', 'at_mode');
  bind('atLayout', 'at_layout');
  bind('atScope', 'at_scope');

  const keyF = $('#atKey', box);
  if (keyF) keyF.addEventListener('change', () => saveSetting({ key: keyF.value }));
  const outF = $('#atOutDir', box);
  if (outF) outF.addEventListener('change', () => saveSetting({ at_out_dir: outF.value }));
  const op = $('#atOutPick', box);
  if (op) op.addEventListener('click', async () => {
    const r = await pickFolderNative((outF && outF.value) || '');
    if (r === undefined) { snack('网页版没有原生选目录，请手动粘贴路径', true); return; }
    if (!r) return;
    if (outF) outF.value = r;
    await saveSetting({ at_out_dir: r });
    snack('保存位置已设为：' + r);
  });
  const oc = $('#atOutClear', box);
  if (oc) oc.addEventListener('click', async () => {
    if (outF) outF.value = '';
    await saveSetting({ at_out_dir: '' });
    snack('已改为「与音频同目录」');
  });
}
/* 云端 Key 与「设置」页共用同一个字段（settings.key），无需额外同步 */

/* ---------- 开始运行 ---------- */
async function atStart(el) {
  if (AT.busy) { snack('正在提交，请稍候…'); return; }
  const dirs = atDirs();
  if (!dirs.length) { snack('请先添加至少一个文件夹', true); return; }
  const s = state.settings || {};
  const tr = s.at_translate || 'Qwen2.5 本地';
  if (tr === 'DeepSeek API' && !String(s.key || '').trim()) {
    snack('选了 DeepSeek 云端翻译，请先在上面填 API Key', true);
    return;
  }
  AT.busy = true;
  try {
    snack('正在统计要处理的内容…');
    const payload = {
      extra_dirs: dirs,
      mode: s.at_mode || '双语（中日）',
      layout: s.at_layout || '',
      force: (s.at_scope === 'redo'),
      complete_only: (s.at_scope === 'resume'),
      out_dir: s.at_out_dir || '',
      engine: s.at_engine || '',
      model: s.at_model || '',
      translate: s.at_translate || '',
    };
    let plan = null;
    try { plan = await postJSON('/api/oneshot/plan', payload); }
    catch (e) { snack('统计失败：' + e.message, true); return; }

    const est = plan.estimate || {};
    const ok = await openDialog({
      title: '开始 AI 自动翻译',
      body: `<div class="muted small" style="line-height:1.8">
        将处理 <b>${plan.total_works || 0}</b> 个目录里的 <b>${plan.total_files || 0}</b> 个音频
        （音频总长约 ${est.audio_hours || '?'} 小时，预计 ${est.hours || '?'} 小时）。<br>
        其中 <b>${plan.total_bind || 0}</b> 个有现成 <b>.srt</b> → 直接绑定；
        <b>${plan.total_asr || 0}</b> 个要走识别 + 翻译。<br>
        识别：<b>${esc(s.at_engine || 'ReazonSpeech')}</b>　
        翻译：<b>${esc(tr)}</b>　
        字幕：<b>${esc(s.at_mode || '双语（中日）')}</b><br>
        保存位置：<b>${esc(s.at_out_dir || '（与音频同目录）')}</b><br>
        <br>过程中可以随时停止 —— 下次选「补跑缺的成品」会接着做剩下的。
      </div>`,
      okLabel: '开始',
    });
    if (!ok) return;
    try { await postJSON('/api/oneshot/start', payload); }
    catch (e) { snack('启动失败：' + e.message, true); return; }
    snack('已启动，任务会一直跑下去（可以关掉这个窗口）');
    startAtPoll(el);
  } finally {
    AT.busy = false;
  }
}

/* ---------- 运行状态区 ---------- */
function renderAtRun(el) {
  const box = $('#atRun', el);
  if (!box) return;
  const d = AT.data || {};
  const total = d.job_total || d.total || 0;
  const done = d.progress || 0;
  const running = !!d.running;
  box.innerHTML = `
    <div class="form-row wide-row">
      <div class="ctl wide">
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <md-filled-button id="atGo"${running ? ' disabled' : ''}>
            <md-icon slot="icon">auto_awesome</md-icon>开始
          </md-filled-button>
          <md-filled-tonal-button id="atStop"${running ? '' : ' hidden'}>
            <md-icon slot="icon">stop</md-icon>停止
          </md-filled-tonal-button>
          <md-text-button id="atRefresh">刷新进度</md-text-button>
        </div>
        <div style="margin-top:14px">
          <md-linear-progress id="atBar" value="${done}" max="${total || 1}"></md-linear-progress>
        </div>
        <div class="row between" style="margin-top:8px">
          <span class="muted" id="atPhase">${esc(osPhaseText(d))}</span>
          <span class="muted" id="atCount">${done} / ${total}</span>
        </div>
        <div class="muted small" id="atNote">${esc(atNoteText(d))}</div>
      </div>
    </div>`;
  $('#atGo', box).addEventListener('click', () => atStart(el));
  $('#atStop', box).addEventListener('click', async () => {
    try { await postJSON('/api/oneshot/stop', {}); snack('已请求停止，当前文件处理完就停'); }
    catch (e) { snack(e.message, true); }
  });
  $('#atRefresh', box).addEventListener('click', () => pollAt(el, true));
}
function atNoteText(d) {
  if (!d || !d.running) return d && d.phase === 'done' ? '全部完成 🎉' : '';
  const nw = (d.works || []).length;
  let t = nw ? `共 ${nw} 个目录 · ${d.job_total || d.total || 0} 个音频` : '';
  if (d.max_concurrent) t += ` · 并行 ${d.active || 0}/${d.max_concurrent}`;
  if (d.chunks > 1) t += ` · 分 ${d.chunks} 片同时跑`;
  return t;
}

function renderAtWorks(el) {
  const box = $('#atWorks', el);
  if (!box) return;
  const d = AT.data || {};
  const ws = d.works || [];
  if (!ws.length) {
    box.innerHTML = `<div class="empty-hint">${esc((d && d.note) || '还没有开始')}</div>`;
    const h = $('#atWorkHead', el); if (h) h.textContent = '';
    return;
  }
  const finished = ws.filter((w) => w.count && (w.done || 0) >= w.count).length;
  const h = $('#atWorkHead', el);
  if (h) h.textContent = `已完成 ${finished} / ${ws.length}`;
  box.innerHTML = ws.map((w) => {
    const dn = w.done || 0, tt = w.count || 0;
    return `<div class="os-row${tt && dn >= tt ? ' ok' : ''}">
      <span class="os-name">${esc(w.name)}</span>
      <span class="muted small">${dn}/${tt}</span>
    </div>`;
  }).join('');
}

function renderAtLog(el) {
  const log = $('#atLog', el);
  if (!log) return;
  const d = AT.data || {};
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  log.textContent = (d.logs || []).join('\n');
  if (atBottom) log.scrollTop = log.scrollHeight;
}

function renderAutoTrans(el) {
  renderAtDirs(el);
  renderAtSettings(el);
  renderAtRun(el);
  renderAtWorks(el);
  renderAtLog(el);
}

async function pollAt(el, immediate) {
  if (AT.poll) { clearTimeout(AT.poll); AT.poll = null; }
  const tick = async () => {
    let d = null;
    try { d = await api('/api/oneshot/status'); }
    catch (e) {
      if (el && pages.get('autotrans') === el) {
        const p = $('#atPhase', el); if (p) p.textContent = '连不上服务…';
      }
      AT.poll = setTimeout(tick, 3000);
      return;
    }
    AT.data = d;
    if (el && pages.get('autotrans') === el) {
      renderAtRun(el); renderAtWorks(el); renderAtLog(el);
    }
    if (d.running) AT.poll = setTimeout(tick, 2000);
    else {
      AT.poll = null;
      refreshPlay();
      if (d.phase === 'done') snack('AI 自动翻译完成：' + (d.progress || 0) + ' / ' + (d.job_total || d.total || 0));
    }
  };
  if (immediate) { tick(); return; }
  AT.poll = setTimeout(tick, 300);
}

function startAtPoll(el) {
  AT.data = AT.data || {};
  pollAt(el, true);
}

function buildAutoTrans(el) {
  renderAutoTrans(el);
  if (!AT.data) {
    // 首次进入：先拉一次状态（可能已经有任务在跑）
    api('/api/oneshot/status').then((d) => {
      AT.data = d;
      if (pages.get('autotrans') === el) { renderAtRun(el); renderAtWorks(el); renderAtLog(el); }
      if (d.running) pollAt(el);
    }).catch(() => {});
  } else if (AT.data.running) {
    pollAt(el);
  }
}

/* ===================== 一键翻译 =====================
   把作品库里「还没翻译」的音轨一次性跑完：
   每部作品的当前封面当视频画面，ReazonSpeech 识别 + Qwen 翻译 +
   翻译标题，逐个产出 SRT / MP3 / MKV / MP4（硬字幕），成品直接进媒体库。
   已产出字幕的下次自动跳过，所以随时可以停下来、之后再接着做。 */
const OS = { data: null, poll: null };
const OS_MODES = ['三行（中日+罗马音）', '双语（中日）', '仅中文'];

function osPhaseText(d) {
  if (!d) return '准备中…';
  const ahead = Math.max((d.queue_pos || 1) - 1, 0);
  if (d.phase === 'collect') return '正在扫描作品库…';
  if (d.phase === 'title') return d.note || '正在翻译作品标题…';
  if (d.phase === 'run') {
    if (d.queued) return ahead > 0 ? `排队中（前面还有 ${ahead} 个任务）` : '等待空闲位…';
    return d.current ? '正在处理：' + d.current : '正在处理…';
  }
  if (d.phase === 'done') return '全部完成 🎉';
  if (d.phase === 'stopped') return '已停止（下次再按一次会接着做剩下的）';
  if (d.phase === 'error') return '出错：' + (d.error || '未知原因');
  return d.note || '未开始';
}

function buildOneshot(el) {
  el.innerHTML = `<div class="page-inner">
    <div class="panel">
      <div class="panel-title">一键翻译</div>
      <md-linear-progress id="osBar" value="0" max="1"></md-linear-progress>
      <div class="row between" style="margin-top:8px">
        <span class="muted" id="osPhase">准备中…</span>
        <span class="muted" id="osCount">0 / 0</span>
      </div>
      <div class="muted small" id="osNote"></div>
      <div class="row mid" style="margin-top:10px">
        <md-filled-tonal-button id="osStop">
          <md-icon slot="icon">stop</md-icon>停止
        </md-filled-tonal-button>
        <md-text-button id="osRefresh">刷新</md-text-button>
        <md-text-button id="osAgain">再跑一次</md-text-button>
      </div>
      <div class="muted small">识别 ReazonSpeech ／ 翻译 Qwen 本地 ／ 自动翻译标题 ／
        封面用各作品的当前封面；产物取决于启动时选的<b>产物布局</b>
        （常规 = MP3+MKV+MP4 与音频同目录；视频归档 = 只出 MP4，
        平铺在作品主目录下、命名 <b>p1，1 译文.mp4</b>）</div>
    </div>

    <div class="panel">
      <div class="panel-title">作品进度 <span class="muted small" id="osWorkHead"></span></div>
      <div class="m3-list" id="osWorks"></div>
    </div>

    <div class="panel grow-panel">
      <div class="panel-title">日志</div>
      <div class="log" id="osLog"></div>
    </div>
  </div>`;
  $('#osStop', el).addEventListener('click', async () => {
    try {
      await postJSON('/api/oneshot/stop', {});
      snack('已请求停止，当前文件处理完后停下');
    } catch (e) { snack(e.message, true); }
  });
  $('#osRefresh', el).addEventListener('click', () => pollOneshot(el, true));
  $('#osAgain', el).addEventListener('click', () => startOneshotFlow());
}

function renderOneshot(el, d) {
  const total = d.job_total || d.total || 0;
  const done = d.progress || 0;
  const bar = $('#osBar', el);
  bar.max = total || 1;
  bar.value = done;
  $('#osPhase', el).textContent = osPhaseText(d);
  $('#osCount', el).textContent = `${done} / ${total}`;
  const nw = (d.works || []).length;
  $('#osNote', el).textContent = nw
    ? `共 ${nw} 部作品 · ${total} 个音频`
      + (d.running && d.max_concurrent ? ` · 并行 ${d.active || 0}/${d.max_concurrent}` : '')
      + (d.chunks > 1 ? ` · 分 ${d.chunks} 片同时跑` : '')
    : '';
  $('#osStop', el).hidden = !d.running;

  const box = $('#osWorks', el);
  const ws = d.works || [];
  if (!ws.length) {
    box.innerHTML = `<div class="empty-hint">${esc(d.note || '还没有开始')}</div>`;
  } else {
    const finished = ws.filter((w) => w.count && (w.done || 0) >= w.count).length;
    $('#osWorkHead', el).textContent = `已完成 ${finished} / ${ws.length} 部`;
    box.innerHTML = ws.map((w) => {
      const dn = w.done || 0, tt = w.count || 0;
      return `<div class="os-row${tt && dn >= tt ? ' ok' : ''}">
        <span class="os-name">${esc(w.name)}</span>
        <span class="muted small">${dn}/${tt}</span>
      </div>`;
    }).join('');
  }

  const log = $('#osLog', el);
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  log.textContent = (d.logs || []).join('\n');
  if (atBottom) log.scrollTop = log.scrollHeight;
}

async function pollOneshot(el, immediate) {
  if (OS.poll) { clearTimeout(OS.poll); OS.poll = null; }
  const tick = async () => {
    let d = null;
    try {
      d = await api('/api/oneshot/status');
    } catch (e) {
      OS.poll = setTimeout(tick, 3000);
      return;
    }
    OS.data = d;
    if (el && (pages.get('oneshot') === el)) renderOneshot(el, d);
    if (d.running) OS.poll = setTimeout(tick, 2000);
    else {
      OS.poll = null;
      refreshPlay();
      if (d.phase === 'done') snack('一键翻译完成：' + (d.progress || 0) + ' / ' + (d.job_total || d.total || 0));
    }
  };
  if (immediate) { tick(); return; }
  OS.poll = setTimeout(tick, 300);
}

function openOneshotPage() {
  const key = 'oneshot';
  if (pages.get(key)) {
    push(key, { title: '一键翻译', rail: 'play', build: buildOneshot,
                after: (el) => pollOneshot(el) });
    return;
  }
  push(key, { title: '一键翻译', rail: 'play', build: buildOneshot,
              after: (el) => pollOneshot(el) });
}

/* 首页顶栏 ✨：先统计 → 确认 → 开跑 */
async function startOneshotFlow() {
  if (OS.data && OS.data.running) { openOneshotPage(); return; }
  snack('正在统计未翻译的内容…');
  let plan = null;
  try {
    plan = await postJSON('/api/oneshot/plan', {});
  } catch (e) {
    snack('统计失败：' + e.message, true);
    return;
  }
  if (!plan.total_files) {
    snack('没有需要翻译的内容，全部都已经翻译过了 🎉');
    return;
  }
  const cur = (state.settings && state.settings.subtitle_mode) || '双语（中日）';
  const modeOpts = OS_MODES.map((m) => `<option${m === cur ? ' selected' : ''}>${esc(m)}</option>`).join('');
  const rootRows = (plan.roots || []).map((r) => `
    <label class="check-field">
      <md-checkbox class="osRoot" checked></md-checkbox>
      <span>${esc(r.name)}　<span class="muted small">${r.works} 部 / ${r.files} 个音频</span></span>
    </label>`).join('');
  const est = plan.estimate || {};
  const body = `
    <div class="muted small" style="line-height:1.7">
      会处理 <b>${plan.total_works}</b> 部作品里的 <b>${plan.total_files}</b> 个未翻译音频
      （音频总长约 ${est.audio_hours || '?'} 小时，预计需要 ${est.hours || '?'} 小时左右）。<br>
      其中 <b>${plan.total_bind || 0}</b> 个有现成 <b>.srt</b> → <b>直接绑定</b>（不跑识别/翻译）；
      另外 <b>${plan.total_asr || 0}</b> 个要走 ReazonSpeech 识别 + 通义千问翻译。<br>
      视频画面用每部作品的<b>当前封面</b>（在作品详情页设过就用你设的那张）。<br>
      处理中随时可以停止 —— 下次选「<b>补跑缺的成品</b>」再按一次会自动接着做剩下的。
    </div>
    <div style="margin:12px 0 6px"><span class="muted small">字幕模式</span>
      <select id="osMode" style="margin-left:8px;padding:6px 8px;border-radius:8px;
        border:1px solid var(--md-sys-color-outline);background:transparent;color:inherit">
        ${modeOpts}</select>
    </div>
    <div style="margin:6px 0 10px"><span class="muted small">处理范围</span>
      <select id="osScope" style="margin-left:8px;padding:6px 8px;border-radius:8px;
        border:1px solid var(--md-sys-color-outline);background:transparent;color:inherit">
        <option value="todo">只做未翻译的（上面统计的范围）</option>
        <option value="resume">补跑缺的成品（断点续跑，适合上次中断过）</option>
        <option value="redo">全部重做（覆盖旧字幕与成品）</option>
      </select>
    </div>
    <div style="margin:6px 0 10px"><span class="muted small">产物布局</span>
      <select id="osLayout" style="margin-left:8px;padding:6px 8px;border-radius:8px;
        border:1px solid var(--md-sys-color-outline);background:transparent;color:inherit">
        <option value="">常规：与音频同目录，出 MP3 + MKV + MP4</option>
        <option value="archive">视频归档：只出 MP4，平铺在作品主目录下（命名 p1，1 译文.mp4）</option>
      </select>
    </div>
    <div style="max-height:260px;overflow:auto;border-top:1px solid var(--md-sys-color-outline-variant)">
      ${rootRows || '<div class="muted small" style="padding:8px 0">没有可用的母文件夹</div>'}
    </div>`;
  await openDialog({
    title: '一键翻译',
    body,
    okLabel: '开始翻译',
    onOk: async (bodyEl) => {
      // md-checkbox 身上不带路径，按序号取（与 plan.roots 同序）
      const picked = [];
      $$('.osRoot', bodyEl).forEach((c, i) => {
        if (c.checked && plan.roots[i]) picked.push(plan.roots[i].path);
      });
      if (!picked.length) { snack('请至少勾选一个母文件夹', true); return false; }
      const mode = (($('#osMode', bodyEl) || {}).value) || cur;
      const scope = (($('#osScope', bodyEl) || {}).value) || 'todo';
      const layout = (($('#osLayout', bodyEl) || {}).value) || '';
      const force = scope === 'redo';
      const completeOnly = scope === 'resume';
      try {
        await postJSON('/api/oneshot/start', {
          roots: picked, mode, layout, force, complete_only: completeOnly,
        });
      } catch (e) {
        snack('启动失败：' + e.message, true);
        return false;
      }
      snack(layout === 'archive'
        ? '已启动（视频归档：只出 MP4，成品进作品主目录）'
        : (force ? '已启动（全部重做，会覆盖旧产物）'
                 : (completeOnly ? '已启动（断点续跑，只补缺的成品）'
                                 : '一键翻译已启动，可以关掉这个窗口，任务会继续跑')));
      setTimeout(() => { openOneshotPage(); }, 200);
      return true;
    },
  });
}

/* ===================== 启动 ===================== */
/* boot() 是否已全部跑完。**必须声明在 boot 之前** —— `let` 有暂时性死区，
   放在后面虽然因为 boot 是异步而侥幸不炸，但那是靠时序侥幸，不该依赖。 */
let BOOTED = false;

/* ===================== 跨设备进度同步（对齐 iPad 方案） ===================== */
let _syncBusy = false;
async function runProgressSync(push = true, silent = false) {
  if (_syncBusy) return;
  _syncBusy = true;
  const btn = $('#btnSyncProgress');
  const setBtn = $('#btnSyncNow');
  if (btn) { btn.disabled = true; btn.textContent = '同步中…'; }
  if (setBtn) setBtn.disabled = true;
  try {
    const res = await postJSON('/api/sync/run', { push: !!push });
    const lbl = $('#syncTimeLabel');
    if (lbl && res.at) lbl.textContent = `· 同步 ${res.at}`;
    const inf = $('#sSyncInfo');
    if (inf) inf.textContent = `最近同步 ${res.at || ''} · ${res.text || ''}`;
    if (!silent) {
      snack(`进度同步完成：${res.text || '已是最新'}`);
    }
    /* 拉取到新进度后静默刷新作品库角标与首页续播浮条 */
    try { await refreshWorks(pages.get('play')); } catch (e) {}
    try { await pbLoadResume(); } catch (e) {}
  } catch (e) {
    if (!silent) snack('进度同步失败：' + e.message, true);
  } finally {
    _syncBusy = false;
    if (btn) { btn.disabled = false; btn.textContent = '手动同步进度'; }
    if (setBtn) setBtn.disabled = false;
  }
}

async function boot() {
  initThemeUI();
  registerStaticPages();

  // 侧边导航栏展开状态
  try { if (localStorage.getItem('railExpanded') === '1') $('#app').classList.add('rail-expanded'); } catch (e) {}

  bindGlobal();
  fsBindHotkey();          // Ctrl+Shift+C：悬浮字幕快速设置
  bindWorkCardContextMenu(viewport);   // 作品卡片右键 / 长按菜单
  bindTranslateCoverPick();            // 翻译页：点图片设为封面
  /* ⭐ 控制条是**常驻**的，初始化必须在这里无条件做一次 ——
     不能只在 loadWork 尾部初始化：那样用户不打开作品页时，
     控制条上的按钮全是死的（点了没反应）。
     wkBarInit 自带幂等标记，重复调用无副作用。 */
  wkBarInit();

  try {
    await loadInfo();
  } catch (e) {
    snack('无法连接服务：' + e.message, true);
  }
  /* 探测原生悬浮字幕窗。
     ⚠️ 以前这一步**只**写在 pywebviewready 监听器里 —— 而网页版/托盘版
     根本没有 pywebview，那个事件永远不会触发，于是探测从不执行，
     「用独立窗口显示」的开关永远不出现、播放音频也不会弹独立窗。
     用户平时用的正是网页版/托盘版，所以他看到的就是「这个功能还没做」。
     现在改成启动时无条件探测一次（HTTP 通道后端已经支持）。 */
  fsProbeOnBoot();
  restoreTranslateTabs();   // 把还在跑的翻译任务接回导航栏

  // 侧边栏常驻的「翻译进度」：点击进一键翻译页
  try { $('#railProgress').addEventListener('click', () => openOneshotPage()); } catch (e) {}
  pollRailProgress();

  // 首页
  stack.length = 0;
  stack.push({ key: 'play', spec: { title: '播放', rail: 'play', build: buildPlay, after: refreshPlay } });
  const play = pages.get('play');
  play.classList.add('active');
  bindScrolled($('.page-inner', play));
  setTopbar();
  refreshPlay();

  /* ---- 播放进度 / 续播 / 心跳重连（2026-11-30 改造） ----
     pbInit：注册 pagehide/beforeunload/visibilitychange 落库；
     pbLoadResume：GET /api/playback/state，有有效位置就在首页顶部弹「继续播放」；
     hbInit：每 15s GET /api/ping，连续失败显示重连遮罩、恢复后自动重载。
     全部容错 —— 后端 /api/playback/* 还没实现时这里静默跳过，不影响启动。 */
  try { pbInit(); } catch (e) { /* ignore */ }
  try { hbInit(); } catch (e) { /* ignore */ }
  try { await pbLoadResume(); } catch (e) { /* ignore */ }
  /* 启动自动只读拉取一次跨设备同步进度（与 iPad 策略一致，不写盘） */
  try {
    if ((state.settings || {}).sync_on_boot !== 0 && (state.settings || {}).sync_on_boot !== false) {
      runProgressSync(false, true);
    }
  } catch (e) { /* ignore */ }

  // 若已有任务在跑（例如刷新页面），自动接管进度
  try {
    const st = await api('/api/status');
    if (st.running) {
      const tp = pages.get('translate');
      goRoot('translate', { title: '翻译', rail: 'translate', build: buildTranslate });
      $('#stopBtn', tp).hidden = false;
      $('#startBtn', tp).disabled = true;
      startPolling(tp);
    }
  } catch (e) { /* ignore */ }

  // 设置页里的防休眠状态与服务器保持一致
  const kw = (state.info && state.info.keepawake) || {};
  if (kw.enabled) snack('防休眠已开启');

  // 一键翻译还在跑（例如刷新了页面）→ 提示入口，进度不丢
  try {
    const d = await api('/api/oneshot/status');
    if (d.running) {
      OS.data = d;
      snack(`一键翻译正在运行（${d.progress || 0}/${d.job_total || d.total || 0}），点顶栏 ✨ 查看`);
      pollOneshot(null);
    }
  } catch (e) { /* ignore */ }

  /* ⭐ 这里是 boot 的**真正**结尾（前面两次 await 之后的收尾都做完了）。
     自动化测试要等这个位置才能安全导航 —— 详见 __wkDebug.booted。 */
  BOOTED = true;
}
/* 桌面版：pywebview 注入桥接后再刷新一次界面，让依赖桌面能力的入口显示出来
   （例如作品详情里的“在资源管理器打开”、设置页的运行环境） */
window.addEventListener('pywebviewready', () => {
  document.body.classList.add('desktop');
  const st = pages.get('settings');
  if (st) { try { buildSettings(st); } catch (e) { /* ignore */ } }
  /* 探测原生悬浮字幕窗：可用就把悬浮层切到「独立置顶窗口」模式。
     探测完成前先按网页内 div 跑，探测到可用了 fsRefresh 会无缝接管。 */
  fsnProbeWithRetry();
});

/* 启动时探测（网页版/托盘版/桌面版都走这里）。
   桌面版的 pywebview 桥接会晚一点注入，所以这里先探一次（HTTP 通道兜住
   网页版/托盘版），pywebviewready 到达时还会再探一次覆盖成直连通道。 */
function fsProbeOnBoot() {
  try { fsnProbeWithRetry(6); } catch (e) { /* ignore */ }
}

/* 探测原生悬浮字幕窗。桥接可能比 pywebviewready 事件晚到，
   所以失败时按退避重试几次 —— 探测本来就是「可能这次还不行」的事，
   不能让一次时机不对就把这个能力永久判死。

   ⚠️ 探测成功后要**重建设置页/快速面板**：`#fsNative` 那行是
   `FSN.ready ? ... : ''` 条件渲染的，探测是异步的，第一次渲染时它多半还是
   false。不重建的话，即使用户明明能用独立窗，「用独立窗口显示」这个开关
   也永远不会出现 —— 看起来就像这个功能没做。 */
function fsnProbeWithRetry(tries = 8) {
  let n = 0;
  const tick = () => {
    fsnProbe(true).then((ok) => {
      if (ok) {
        fsnRerenderForms();
        return;
      }
      if (n >= tries) return;
      n += 1;
      setTimeout(tick, 400 * n);       // 0.4s, 0.8s, 1.2s … 退避
    }).catch(() => {});
  };
  tick();
}

/* 探测结果变了 → 把带 fsNative 开关的界面重新渲染一遍。
   设置页和快速设置面板都算，哪个开着就刷哪个。 */
function fsnRerenderForms() {
  try {
    const st = pages.get('settings');
    if (st && st.isConnected) buildSettings(st);
  } catch (e) { /* ignore */ }
  try {
    const panel = document.getElementById('fsNative');
    if (!panel && document.getElementById('pickBody')) {
      /* 快速设置面板开着 → 用最新配置重画它的表单 */
      const pb = $('#pickBody');
      if (pb && pb.dataset.fsPanel === '1') fsOpenPanel();
    }
  } catch (e) { /* ignore */ }
}

/* app.js 是 ES module，里面的函数**不是**全局的。
   挂一个只读句柄出来，便于在开发者工具里检查悬浮字幕状态、
   也便于自动化测试从外部驱动（否则只能靠 DOM 反推，很容易误判）。
   暴露的都是只读查询 + 一个手动探测，不会绕开正常流程。 */
try {
  window.__fsDebug = {
    cfg: fsCfg,
    nativeOk: fsNativeOk,
    nativeState: () => ({ ready: FSN.ready, probed: FSN.probed,
                          busy: FSN.busy, sent: FSN.sent, style: FSN.style,
                          via: FSN.via, httpOk: FSN.httpOk }),
    /* 没有字幕文件时浮窗会显示一行提示 —— 用它确认那是**提示**而不是真字幕 */
    isHint: () => !!(FS.lines[0] && FS.lines[0]._hint),
    attach: fsAttach,
    probe: fsnProbe,
    probeRetry: fsnProbeWithRetry,
    /* 直接改配置并让悬浮层立刻生效。绕开设置界面，
       方便在开发者工具里调试、也让自动化测试能驱动样式变化。 */
    configure: (patch) => {
      saveSetting(patch || {});
      fsRefresh();
      return fsCfg();
    },
    paint: () => FS.lastPaint || null,
    demo: fsDemo,
    reset: fsnResetPos,
    push: fsnPush,
    show: fsnShow,
    hide: fsnHide,
    lines: () => FS.lines.length,
    /* ---- 以下为自动化测试入口（_test_seek_sync.py 用）----
       拖动进度条同步这件事，靠「读代码 + 手拖」都难以稳定验证：
       手拖要 NAS 上的真音频，而代码里那句 `if (i !== FS.idx)` 的短路
       又只在特定时序下才暴露。所以把内部状态的开合口留出来，
       让脚本能造出「同一行内小幅拖动」这种精确场景。 */
    setLines: (audioEl, list) => {
      FS.audio = audioEl || null;
      FS.lines = list || [];
      FS.idx = -1;
      FS.forKey = '__test__';
    },
    sync: fsSyncNow,
    tick: fsTick,
    pump: fsPump,
    startAdvance: fsStart,
    stopAdvance: fsStop,
    time: () => (FS.audio ? FS.audio.currentTime : -1),
    openPanel: fsOpenPanel,
    forceIdx: (n) => { FS.idx = n; },
    idx: () => FS.idx,
    renderText: () => {
      const el = document.getElementById('floatSub');
      const b = el && el.querySelector('.fs-body');
      return b ? b.textContent.trim() : '';
    },
    /* 无底色时应该**没有**背景矩形/阴影 —— 用来验证"去掉黑底框" */
    bgProbe: () => {
      const el = document.getElementById('floatSub');
      if (!el) return null;
      const cs = getComputedStyle(el);
      return { cls: el.className, background: cs.backgroundColor,
               boxShadow: cs.boxShadow, fontSize: cs.getPropertyValue('--fs-size') };
    },
  };

  /* ---- 播放功能测试入口（_test_pbar.py 用）----
     播放/连播/控制条这条链的验证难点：
       · 真音频在 NAS 上，跑测试要拉网（慢且不稳定）；
       · 「自然播完」要么等整首歌（几分钟），要么手动改 currentTime 到末尾
         （受 duration 精度影响，时好时坏）。
     所以把「造队列 / 派发 ended / 读状态」这几个口子留出来 ——
     测试可以注入假音轨、用 blob 静音源、直接派 ended，确定性地验证决策逻辑。 */
  window.__wkDebug = {
    /* ⭐ 启动是否**真的**结束 —— 测试必须先等它变 true 再开始驱动 UI。
       原因：boot() 在设好首页栈之后还要 `await /api/status` 和
       `await /api/oneshot/status`，最后才把首页栈定下来（stack 被重置）。
       在那之前导航到别的页，boot 收尾时会把栈**重置回 play**，
       于是作品的 #wkAudio 还在 DOM 里、但 wkActivePage() 已经找不到它了
       （症状：playAll/skip 静默返回 false、播放列表显示「还没有播放列表」）。
       真实用户点不出这个问题（他不可能在 boot 未完时点卡片），
       但自动化脚本会 —— 所以留一个明确的就绪位。 */
    booted: () => BOOTED === true,
    state: () => ({
      idx: wkState.idx, all: wkState.all, mode: wkMode(),
      queue: wkState.queue, order: wkState.order,
      tracks: wkState.tracks.map((t) => t.title),
    }),
    /* app.js 是 type="module"，模块里的变量在**全局作用域看不见** ——
       CDP / 控制台直接写 wkState.idx 会 ReferenceError。
       所有需要从外部读的量都必须从这里出去。 */
    idx: () => wkState.idx,
    all: () => wkState.all,
    mode: wkMode,
    setMode: (m) => { saveSetting({ play_mode: m }); return wkMode(); },
    playing: (page) => {
      const p = page || wkActivePage();
      const a = p && $('#wkAudio', p);
      return a ? { paused: a.paused, src: !!a.src, t: a.currentTime } : null;
    },
    /* 造一批假音轨（不碰真文件），供纯逻辑验证 */
    setTracks: (titles, page) => {
      wkState.tracks = (titles || []).map((ti, i) => ({
        key: 'test' + i, title: ti, name: 't' + i + '.mp3', srt: '',
        display: { path: 'C:/__test__/t' + i + '.mp3', ext: '.mp3', name: 't' + i + '.mp3' },
      }));
      wkState.order = wkState.tracks.map((_, i) => i);
      wkState.queue = null;
      wkState.idx = -1;
      wkState.all = false;
      return wkState.tracks.length;
    },
    /* 找一个持有 #wkAudio 的页面（测试时不用真的导航到作品页） */
    page: wkActivePage,
    /* 诊断：把路由栈开出来（测试断言用，正常不读） */
    stackKeys: () => stack.map((s) => s.key),
    pagesKeys: () => Array.from(pages.keys()),
    /* 打开某个作品的详情页 —— 测试用它把 #wkAudio 造出来。
       ⚠️ 真实用户的路径是「点作品卡片」，那属于 viewport 的**委托点击**：
       viewport 是 .app 的直接子元素，卡片在它内部，事件能冒泡到。
       但测试要是直接 `document.querySelector('[data-nav=...]').click()`，
       当前栈顶若不是 play 页，卡片就不在 DOM 里 → querySelector 拿到 null。
       所以这里自己去找卡片、找不到就直接调 openNav（和卡片点击同一入口）。 */
    openWork: (folder) => {
      const nav = 'work:' + folder;
      const cards = document.querySelectorAll('[data-nav]');
      for (const c of cards) {
        if (c.dataset.nav === nav) { c.click(); return Promise.resolve('card'); }
      }
      openNav(nav);
      return Promise.resolve('direct');
    },
    /* 等页面构建完（loadWork 是异步的） */
    ready: (folder) => {
      const p = pages.get('work:' + folder);
      return !!(p && $('#wkAudio', p) && p.dataset.folder === folder);
    },
    /* 当前作品页里的真实音轨标题（用于确认 loadWork 跑完了） */
    realTracks: () => wkState.tracks.map((t) => t.title),
    realOrder: () => wkState.order.slice(),
    playAll: (page) => {
      const p = page || wkActivePage();
      if (!p) return false;
      wkState.queue = wkState.order.slice();
      wkState.all = true;
      wkPlayTrack(p, wkState.queue[0], true);
      return true;
    },
    play: (i, page) => {
      const p = page || wkActivePage();
      if (!p) return false;
      wkState.queue = wkState.order.slice();
      wkState.all = true;
      wkPlayTrack(p, i, true);
      return true;
    },
    /* 派发「自然播完」——不等真实时长，直接驱动决策逻辑 */
    fireEnded: (page) => {
      const p = page || wkActivePage();
      const a = p && $('#wkAudio', p);
      if (!a) return false;
      a.dispatchEvent(new Event('ended'));
      return true;
    },
    skip: (delta, page) => { const p = page || wkActivePage(); return p ? wkSkip(p, delta) : false; },
    syncBar: (page) => wkSyncBar(page || wkActivePage()),
    /* ---- 播放进度 / 续播（Lead 终验 E2E 用；2026-11-30 改造） ----
       浮条容器 #resumeCard、继续按钮 #resumeGo、忽略按钮 #resumeDismiss。
       ⚠️ 这些入口也一律返回 Promise —— 原因同下面的「播放条收起/召回」：
       CDP Runtime.evaluate 对同步 undefined 会序列化成 {}，断言会假失败。 */
    resumeInfo: () => {
      const bar = document.getElementById('resumeCard') || document.getElementById('resumeBar');
      const st = PB.resume || {};
      return {
        visible: !!(bar && !bar.hidden),
        position: Number(st.position) || 0,
        audio: st.audio || '',
        work: st.work || '',
        duration: Number(st.duration) || 0,
      };
    },
    clickResume: () => {
      const btn = document.getElementById('resumeGo');
      if (!btn) return Promise.resolve({ ok: false, error: 'no-button' });
      /* 直接走 pbResume()，它会在「作品页加载 + seek 定位」完成后才 resolve，
         比点按钮再轮询更确定；按钮仍保留（真实用户点它走同一函数）。 */
      return pbResume();
    },
    saveProgressNow: () => pbSaveNow(),
    playbackState: () => {
      const p = wkActivePage();
      const a = p && $('#wkAudio', p);
      const t = wkState.tracks[wkState.idx] || {};
      return {
        audioPath: (t.display && t.display.path) || '',
        position: a ? (Number(a.currentTime) || 0) : -1,
        duration: (a && isFinite(a.duration)) ? a.duration : 0,
        paused: a ? !!a.paused : true,
        idx: wkState.idx,
        all: !!wkState.all,
        mode: wkMode(),
      };
    },
    resumeOpened: () => window.__pbDebug.resumeOpened(),
    /* ---- 播放条的收起 / 召回（测试用）----
       ⚠️ 所有「会触发 DOM 变化」的入口都**同步返回 Promise**：
       CDP 的 Runtime.evaluate 用 awaitPromise 取值时，同步返回值会走
       「手写 JSON 序列化」，而 `undefined` 会被序列化成 `{}`（不是 null！），
       于是 `=== true` / `=== false` 全部落空，测试会得到一堆假失败。
       返回 Promise 就改走「按值返回」，类型是干净的。 */
    barHidden: () => Promise.resolve(!!($('#pbar') && $('#pbar').hidden)),
    fabHidden: () => Promise.resolve(!!($('#pbarFab') && $('#pbarFab').hidden)),
    hideBar: () => { wkBarHide(); return Promise.resolve(true); },
    reopenBar: () => { wkBarReopen(); return Promise.resolve(true); },
    clickFab: () => {
      const f = $('#pbarFab');
      if (!f) return Promise.resolve(false);
      f.click();
      /* 等一帧再返回 —— wkBarReopen 里 snack/布局是异步生效的 */
      return new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true))));
    },
    /* 让 <audio> 能加载：把音频源换成**运行时生成的静音 blob**，
       避免真去请求 NAS（测试环境可能不通网、假路径还会 404 触发 error 跳过）。

       ⭐ 为什么不能用几秒的短静音：一加载就播完，会**自然触发 ended**
       → 连播逻辑自己往前推，测试还没派发事件 idx 就变了，确定性全丢。
       所以造 30 秒静音 wav 的 blob URL（够长，测试跑完也播不到头）。 */
    useSilentSource: () => {
      const rate = 8000, sec = 30;
      const n = rate * sec * 2;
      const buf = new ArrayBuffer(44 + n);
      const v = new DataView(buf);
      const wr = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
      wr(0, 'RIFF'); v.setUint32(4, 36 + n, true); wr(8, 'WAVE');
      wr(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true);
      v.setUint16(22, 1, true); v.setUint32(24, rate, true);
      v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true);
      v.setUint16(34, 16, true); wr(36, 'data'); v.setUint32(40, n, true);
      const url = URL.createObjectURL(new Blob([buf], { type: 'audio/wav' }));
      _streamUrlOverride = () => url;
      return url.slice(0, 40);
    },
    /* 还原真实音频源 */
    useRealSource: () => { _streamUrlOverride = null; return true; },
  };
} catch (e) { /* ignore */ }

boot();
