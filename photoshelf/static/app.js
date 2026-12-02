'use strict';
/* ============================================================
   photoshelf · 纯本地照片筛选台 —— 前端（原生 JS，无依赖、无外网）
   契约：../API.md（含「增量 v1.1」）
   ============================================================ */
(function () {

  /* ---------------- 常量 ---------------- */

  var KIND_LABELS = { portrait: '人像', landscape: '风景' };
  var SPECIAL_LABELS = { star: '星空', timelapse: '延时', bracket: '包围', manual: '素材' };

  // 一级分类桶（顺序即 tab 顺序）
  var BUCKETS = [
    { key: 'landscape', label: '风景' },
    { key: 'portrait', label: '人像' },
    { key: 'star', label: '星空' },
    { key: 'timelapse', label: '延时' },
    { key: 'unknown', label: '未分类' },
    { key: 'delete', label: '建议删除', danger: true }
  ];
  var BUCKET_KEYS = BUCKETS.map(function (b) { return b.key; });
  var BUCKET_LABEL = {};
  BUCKETS.forEach(function (b) { BUCKET_LABEL[b.key] = b.label; });

  var FLAG_META = {
    over_subject: { label: '主体过曝', short: '过曝', cls: 'w-over', sev: 30 },
    over_global: { label: '高光溢出', short: '高光', cls: 'w-over', sev: 18 },
    dark: { label: '欠曝', short: '欠曝', cls: 'w-dark', sev: 30 },
    crush: { label: '暗部死黑', short: '死黑', cls: 'w-dark', sev: 18 },
    soft: { label: '低锐度', short: '低锐', cls: 'w-soft', sev: 25 },
    burst_alt: { label: '连拍备选', short: '备选', cls: 'w-alt', sev: 0 },
    dup: { label: '完全重复', short: '重复', cls: 'w-dup', sev: 35 },
    eyes_closed: { label: '闭眼', short: '闭眼', cls: 'w-face', sev: 26 },
    no_face: { label: '找不到清晰人脸', short: '无脸', cls: 'w-face', sev: 20 },
    face_soft: { label: '脸部虚', short: '脸虚', cls: 'w-soft', sev: 16 },
    expression_bad: { label: '表情崩', short: '表情', cls: 'w-face', sev: 18 }
  };

  // 桶内二次筛选：同一类别内 OR，类别之间 AND
  var CHIP_GROUPS = [
    { cat: 'suggest', chips: [
      { id: 'suggest', label: '建议删除' }
    ] },
    { cat: 'burst', chips: [
      { id: 'best', label: '连拍最优' },
      { id: 'alt', label: '连拍备选' }
    ] },
    { cat: 'problem', chips: [
      { id: 'over', label: '主体过曝' },
      { id: 'dark', label: '欠曝' },
      { id: 'soft', label: '低锐度' },
      { id: 'dup', label: '重复' }
    ] },
    { cat: 'status', chips: [
      { id: 'kept', label: '已保留' }
    ] },
    // 视觉上四枚排在同一个芯片组里；语义类别见下方 CHIP_CAT
    { cat: 'rating', chips: [
      { id: 'star3', label: '★≥3', needRating: true },
      { id: 'star4', label: '★≥4', needRating: true },
      { id: 'star5', label: '★=5', needRating: true },
      { id: 'unrated', label: '未评分' }
    ] },
    { cat: 'face', chips: [
      { id: 'face_hi', label: '人脸≥70', needFace: true },
      { id: 'face_lo', label: '人脸<60', needFace: true }
    ] }
  ];
  // 语义类别：同类 OR、跨类 AND。
  // 「未评分」故意单独一类 → 与 ★≥3/★≥4/★=5 跨类 AND（同时选中 = 空集）；
  // 视觉顺序仍由 CHIP_GROUPS 决定（它排在星级芯片后面，不多加竖线）。
  var CHIP_CAT = {
    suggest: 'suggest',
    best: 'burst', alt: 'burst',
    over: 'problem', dark: 'problem', soft: 'problem', dup: 'problem',
    kept: 'status',
    star3: 'rating', star4: 'rating', star5: 'rating',
    unrated: 'unrated',
    face_hi: 'face', face_lo: 'face'
  };
  var CHIP_DEFS = [];
  CHIP_GROUPS.forEach(function (g) {
    g.chips.forEach(function (c) {
      CHIP_DEFS.push({
        id: c.id, label: c.label,
        cat: CHIP_CAT[c.id] || g.cat,
        needFace: !!c.needFace, needRating: !!c.needRating
      });
    });
  });
  var CHIP_BY_ID = {};
  CHIP_DEFS.forEach(function (c) { CHIP_BY_ID[c.id] = c; });

  // 一行常驻 7 枚；其余折叠到「更多筛选」
  var CHIP_COMMON_IDS = ['suggest', 'best', 'alt', 'soft', 'kept', 'star4'];
  var CHIP_MORE_IDS = ['over', 'dark', 'dup', 'star3', 'star5', 'unrated', 'face_hi', 'face_lo'];
  var CHIP_COMMON = CHIP_COMMON_IDS.map(function (id) { return CHIP_BY_ID[id]; }).filter(Boolean);
  var CHIP_MORE = CHIP_MORE_IDS.map(function (id) { return CHIP_BY_ID[id]; }).filter(Boolean);

  var STAGE_LABELS = {
    queued: '排队中', metrics: '分析指标', special: '识别素材',
    classify: '模型分类', faces: '人脸评分', thumbs: '生成缩略图', done: '完成'
  };

  var ACTION_LABELS = {
    keep: '保留', unkeep: '取消保留', delete: '删除', open_ps: 'PS 打开 JPG',
    open_ps_raw: 'PS 打开 RAW', open_dpp: 'DPP 打开', open_dir: '打开文件夹',
    move_special: '移到素材', rate: '打星', sync_xmp: '同步到 PS', pull_xmp: '从 PS 读回',
    ps_five_star: '5★ 批量送 PS'
  };

  // 删除粒度（v1.1 B）
  var DELETE_MODES = {
    both: { label: 'JPG+RAW', tip: '同时删 JPG + RAW' },
    jpg: { label: 'JPG', tip: '只删 JPG（CR3 保留）' },
    raw: { label: 'RAW', tip: '只删 CR3（JPG 保留）' }
  };

  // 字号档位（相对上一版中档）：小 1.0 / 中 1.15（默认）/ 大 1.3
  var FS_LEVELS = {
    small: { mult: '1', label: '小' },
    mid: { mult: '1.15', label: '中' },
    large: { mult: '1.3', label: '大' }
  };
  var FS_KEY = 'photoshelf.fontLevel';

  var POLL_MS = 800;

  // ?preview=1 → 只渲染副屏预览视图（同一份 app.js）
  var PREVIEW = /(?:^|[?&])preview=1(?:&|$)/.test(location.search);
  if (PREVIEW) document.documentElement.classList.add('preview-mode');

  // 窗口 / 同步相关常量
  var SYNC_NAME = 'photoshelf-sync';
  var SYNC_LS_KEY = 'photoshelf-sync-msg';
  var PV_NAME = 'photoshelf-preview';
  var POLL_RETRY_MS = 1200;
  var POLL_MAX_FAILS = 6;

  /* ---------------- 状态 ---------------- */

  var state = {
    tools: [],
    dates: [],
    root: '',
    server: '',
    date: null,
    data: null,
    photos: [],
    byId: new Map(),
    groupList: [],       // [{id, best, spread, uniform, photos, sharpSpread, bestId, n}]
    groupOf: new Map(),
    filtered: [],        // 桶 + 筛选 + 排序后的照片
    groupBlocks: [],     // 左栏连拍组块（含编号 n）
    singles: [],         // 右栏单张
    view: [],            // 视觉顺序的扁平列表（键盘 / 多选 / 详情都用它）
    indexById: new Map(),// id -> view 下标
    selected: new Set(),
    multi: false,        // 多选模式（默认关：点卡片 = 单选预览）
    cursor: -1,
    lastClick: -1,
    bucket: 'landscape',
    serverBuckets: null,
    bucketsDirty: false,
    filters: new Set(),
    query: '',
    sort: 'time',
    deleteMode: 'both',
    detailOpen: true,
    fontLevel: 'mid',
    loading: false,
    loadErr: null,
    seq: 0,
    job: null
  };

  var el = {};

  /* ---------------- 小工具 ---------------- */

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function num(v, dflt) {
    var n = Number(v);
    return isFinite(n) ? n : (dflt === undefined ? 0 : dflt);
  }

  function clamp(v, a, b) { return v < a ? a : (v > b ? b : v); }

  function fmtFnum(v) {
    var n = Number(v);
    if (!isFinite(n) || n <= 0) return '—';
    return 'f/' + String(n.toFixed(1)).replace(/\.0$/, '');
  }

  function fmtShutter(et) {
    var v = Number(et);
    if (!isFinite(v) || v <= 0) return '—';
    if (v >= 1) return (Math.round(v * 10) / 10) + 's';
    return '1/' + Math.round(1 / v) + 's';
  }

  function fmtDT(s) {
    return String(s || '').replace(/^(\d{4}):(\d{2}):(\d{2})/, '$1-$2-$3');
  }

  function fmtEta(s) {
    var v = Number(s);
    if (!isFinite(v) || v <= 0) return '';
    if (v < 60) return Math.round(v) + ' 秒';
    return Math.floor(v / 60) + ' 分 ' + Math.round(v % 60) + ' 秒';
  }

  // metrics 里的 white_clip / white_clip_c / black_clip 已是百分数（0~100）
  function pct(v, digits) {
    var n = Number(v);
    if (!isFinite(n)) return '—';
    return n.toFixed(digits == null ? 2 : digits) + '%';
  }

  function hasFlag(p, f) { return (p.flags || []).indexOf(f) >= 0; }

  // ---- 芯片可用性（单一判定源：渲染置灰与点击拦截都用它） ----
  function hasFaceData() {
    return state.photos.some(function (p) { return p.face && p.face.score != null; });
  }
  function hasRatedPhoto() {
    return state.photos.some(function (p) { return ratingOf(p) > 0; });
  }
  // 返回空字符串 = 可用；否则返回置灰原因（点击时也用它弹提示）
  function chipDisabledReason(id) {
    var def = CHIP_BY_ID[id];
    if (!def) return '';
    if (def.needRating && !hasRatedPhoto()) {
      return '该日期还没有打过星级的照片（可用「从 PS 读回」同步 Camera Raw 的星级）';
    }
    if (def.needFace && !hasFaceData()) return '该日期没有可用的人脸评分数据';
    return '';
  }

  // 拍摄时间（后端给 ts 秒级时间戳；缺失时用 EXIF 的 dt 兜底解析）
  function tsOf(p) {
    if (!p) return null;
    if (p.ts != null && isFinite(Number(p.ts))) return Number(p.ts);
    if (p.dt) {
      var m = /^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/.exec(String(p.dt));
      if (m) {
        var d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]);
        var t = d.getTime();
        if (isFinite(t)) return Math.floor(t / 1000);
      }
    }
    return null;
  }

  function timeLabel(p) {
    var ts = tsOf(p);
    if (ts == null) return '';
    var d = new Date(ts * 1000);
    if (!isFinite(d.getTime())) return '';
    return String(d.getHours()).padStart(2, '0') + ':' +
      String(d.getMinutes()).padStart(2, '0') + ':' +
      String(d.getSeconds()).padStart(2, '0');
  }

  // 时长文案：42秒 / 2分10秒 / 2分；0 或无效 → 空
  function fmtSpan(sec) {
    var v = Number(sec);
    if (!isFinite(v) || v <= 0) return '';
    v = Math.round(v);
    if (v < 60) return v + '秒';
    var mm = Math.floor(v / 60), ss = v % 60;
    return mm + '分' + (ss ? ss + '秒' : '');
  }

  // 星级（0-5，缺省按 0；可能来自 PS 的 XMP）
  function ratingOf(p) {
    if (!p || !p.user || p.user.rating == null) return 0;
    return clamp(Math.round(Number(p.user.rating) || 0), 0, 5);
  }

  function severityOf(p) {
    var s = 0;
    var flags = p.flags || [];
    for (var i = 0; i < flags.length; i++) {
      var m = FLAG_META[flags[i]];
      if (m) s += m.sev;
    }
    var mt = p.metrics || {};
    // 阈值对齐 scripts/qa.py 的 CFG：over_subject 3%、over_global 8%、dark_black 20%、crush 25%、soft 1.15
    var wcc = num(mt.white_clip_c, 0);
    if (wcc >= 3) s += Math.min(15, Math.round(wcc * 2));
    var wc = num(mt.white_clip, 0);
    if (wc >= 8) s += Math.min(10, Math.round(wc));
    var bc = num(mt.black_clip, 0);
    if (bc >= 20) s += Math.min(12, Math.round(bc / 4));
    if (mt.acut_max != null && num(mt.acut_max, 99) < 1.15) s += 8;
    return clamp(s, 0, 100);
  }

  function sharpSpreadPct(photos) {
    var vals = [];
    for (var i = 0; i < (photos || []).length; i++) {
      var v = Number(photos[i].metrics && photos[i].metrics.acut_max);
      if (isFinite(v) && v > 0) vals.push(v);
    }
    if (vals.length < 2) return 0;
    var mx = Math.max.apply(null, vals);
    var mn = Math.min.apply(null, vals);
    return mx > 0 ? ((mx - mn) / mx) * 100 : 0;
  }

  /* ---------------- DOM 缓存 ---------------- */

  function cacheEls() {
    ['toasts', 'rootLabel', 'bucketTabs', 'chips', 'filterHint', 'searchInput', 'sortSelect',
      'indexBtn', 'helpBtn', 'progress', 'progressFill', 'progressText', 'refreshDatesBtn',
      'dateList', 'sideFoot', 'gridInfo', 'selectAllBtn', 'invertBtn', 'clearSelBtn',
      'detailToggleBtn', 'splitScroll', 'split', 'colGroups', 'groupsBody', 'groupsEmpty',
      'groupsCount', 'colSingles', 'singlesBody', 'singlesEmpty', 'singlesCount', 'gridEmpty',
      'detail', 'detailTitle', 'detailBody', 'detailCloseBtn', 'actionbar', 'abCount', 'abBtns',
      'delSeg', 'abDelete', 'abSync', 'abPull', 'abFiveStar', 'fontCtl', 'lightbox', 'lbName', 'lbImg', 'helpModal', 'helpCloseBtn',
      'multiBtn', 'retouchBtn', 'retouchModal', 'retouchList', 'retouchStats', 'retouchHint',
      'retouchCancel', 'retouchGo', 'castBtn',
      'chipMore', 'chipMoreBtn', 'chipMenu', 'chipMoreCount',
      'abMore', 'abMoreBtn', 'abMenu', 'abMenuTools',
      'filmModal', 'filmStock', 'filmPaper', 'filmLongEdge', 'filmQuality', 'filmOutName', 'filmStats', 'filmCancel', 'filmGo',
      'pv', 'pvImg', 'pvName', 'pvMeta', 'pvCount', 'pvStars', 'pvPrev', 'pvNext', 'pvFull', 'pvBack', 'pvHint', 'pvWait'
    ].forEach(function (id) { el[id] = document.getElementById(id); });
  }

  /* ---------------- 字号档位 ---------------- */

  function loadFontLevel() {
    try {
      var v = localStorage.getItem(FS_KEY);
      return FS_LEVELS[v] ? v : 'mid';
    } catch (e) { return 'mid'; }
  }

  function applyFontLevel(level) {
    if (!FS_LEVELS[level]) level = 'mid';
    var cfg = FS_LEVELS[level];
    var root = document.documentElement;
    root.style.setProperty('--fs-mult', cfg.mult);
    root.setAttribute('data-fs', level);   // 大档走紧凑化 CSS
    if (el.fontCtl) {
      var btns = el.fontCtl.querySelectorAll('.fc-btn');
      for (var i = 0; i < btns.length; i++) {
        btns[i].classList.toggle('is-on', btns[i].getAttribute('data-fs') === level);
      }
    }
    state.fontLevel = level;
  }

  function setFontLevel(level) {
    if (!FS_LEVELS[level]) return;
    try { localStorage.setItem(FS_KEY, level); } catch (e) { }
    applyFontLevel(level);
  }


  /* ---------------- 双屏：BroadcastChannel 同步 + 副屏窗口 ---------------- */

  var sync = { bc: null };
  var castWin = null;
  var castWatch = 0;
  var previewState = null;     // 预览窗口当前显示的消息
  var PREVIEW_KEYS = { x: 'shelfPreviewX', y: 'shelfPreviewY', w: 'shelfPreviewW', h: 'shelfPreviewH' };

  function initSync() {
    if (typeof BroadcastChannel === 'function') {
      try {
        sync.bc = new BroadcastChannel(SYNC_NAME);
        sync.bc.onmessage = function (ev) { onSyncMessage(ev.data); };
        return;
      } catch (e) { sync.bc = null; }
    }
    // 降级：同源 localStorage 事件
    window.addEventListener('storage', function (ev) {
      if (ev.key !== SYNC_LS_KEY || !ev.newValue) return;
      var msg = null;
      try { msg = JSON.parse(ev.newValue); } catch (e) { return; }
      if (msg) onSyncMessage(msg);
    });
  }

  function sendSync(msg) {
    if (sync.bc) {
      try { sync.bc.postMessage(msg); return; } catch (e) { }
    }
    try {
      msg.__n = Date.now() + Math.random();
      localStorage.setItem(SYNC_LS_KEY, JSON.stringify(msg));
    } catch (e) { }
  }

  function onSyncMessage(msg) {
    if (!msg || !msg.type) return;
    if (PREVIEW) { onPreviewMessage(msg); return; }
    if (msg.type === 'hello') { publishPreviewCursor(); return; }
    if (msg.type === 'nav') { moveCursor(msg.dir === 'prev' ? -1 : 1); return; }
    if (msg.type === 'rate') {
      if (!msg.id) return;
      ratePhoto(msg.id, num(msg.arg, 0));
      return;
    }
  }

  // 主窗口：把当前光标状态广播给副屏
  function publishPreviewCursor() {
    if (PREVIEW) return;
    var p = currentPhoto();
    if (!p || !state.date) return;
    sendSync({
      type: 'cursor',
      date: state.date,
      id: p.id,
      index: state.cursor,
      total: state.view.length,
      rating: ratingOf(p),
      kind: p.kind || null,
      dt: p.dt || null,
      ts: (typeof p.ts === 'number') ? p.ts : null,
      cleaned: !!p.jpg_cleaned
    });
  }

  /* ---- 主窗口：打开 / 聚焦副屏窗口 ---- */

  function castLeft() {
    try {
      if (window.screen && typeof screen.availLeft === 'number' && typeof screen.availWidth === 'number') {
        return screen.availLeft + screen.availWidth;
      }
    } catch (e) { }
    return 0;
  }

  function storedNum(key, dflt) {
    var v = num(localStorage.getItem(key), NaN);
    return isFinite(v) ? v : dflt;
  }

  function isCastOpen() { return !!(castWin && !castWin.closed); }

  function updateCastBtn() {
    if (!el.castBtn) return;
    var on = isCastOpen();
    el.castBtn.classList.toggle('is-on', on);
    el.castBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
    el.castBtn.title = on
      ? '副屏预览已打开（点击聚焦窗口）'
      : '把当前照片投到副屏（新窗口只显示大图；再点一次聚焦窗口）';
  }

  function rememberCastGeometry() {
    try {
      var x = castWin.screenX, y = castWin.screenY, w = castWin.outerWidth, h = castWin.outerHeight;
      if (isFinite(x)) localStorage.setItem(PREVIEW_KEYS.x, String(Math.round(x)));
      if (isFinite(y)) localStorage.setItem(PREVIEW_KEYS.y, String(Math.round(y)));
      if (isFinite(w) && w >= 500) localStorage.setItem(PREVIEW_KEYS.w, String(Math.round(w)));
      if (isFinite(h) && h >= 350) localStorage.setItem(PREVIEW_KEYS.h, String(Math.round(h)));
    } catch (e) { }
  }

  function watchCastWindow() {
    if (castWatch) return;
    castWatch = setInterval(function () {
      if (!castWin || castWin.closed) {
        castWin = null;
        clearInterval(castWatch);
        castWatch = 0;
        updateCastBtn();
        return;
      }
      rememberCastGeometry();
    }, 800);
  }

  function openCast() {
    if (isCastOpen()) {
      try { castWin.focus(); } catch (e) { }
      updateCastBtn();
      return;
    }
    var left = castLeft();
    var w = Math.max(900, storedNum(PREVIEW_KEYS.w, 1400));
    var h = Math.max(600, storedNum(PREVIEW_KEYS.h, 950));
    var x = storedNum(PREVIEW_KEYS.x, left);
    var y = Math.max(0, storedNum(PREVIEW_KEYS.y, 0));
    var feat = 'width=' + Math.round(w) + ',height=' + Math.round(h) +
      ',left=' + Math.round(x) + ',top=' + Math.round(y);
    var win = null;
    try { win = window.open('/?preview=1', PV_NAME, feat); } catch (e) { win = null; }
    if (!win) {
      toast('浏览器拦住了弹窗：允许本站弹窗后再点「投到副屏」', 'warn', 4500);
      return;
    }
    castWin = win;
    setTimeout(function () {
      if (!castWin || castWin.closed) return;
      try { castWin.moveTo(Math.round(x), Math.round(y)); } catch (e) { }
      try { castWin.resizeTo(Math.round(w), Math.round(h)); } catch (e) { }
      try { castWin.focus(); } catch (e) { }
    }, 300);
    // 系统可能把“主屏右侧”的窗口压回/压扁（没有副屏时）：检测不到就退回主屏居中
    setTimeout(function () {
      if (!castWin || castWin.closed) return;
      var sx = null, sw = null;
      try { sx = castWin.screenX; sw = castWin.outerWidth; } catch (e) { return; }
      var offScreen = (isFinite(x) && isFinite(sx) && Math.abs(sx - x) > 200);
      var squashed = !isFinite(sw) || sw < 500;
      if (!offScreen && !squashed) return;
      try { castWin.moveTo(60, 60); } catch (e) { }
      try { castWin.resizeTo(1400, 950); } catch (e) { }
      try { castWin.focus(); } catch (e) { }
    }, 900);
    updateCastBtn();
    watchCastWindow();
    setTimeout(publishPreviewCursor, 700);   // hello 之外的双保险
  }

  /* ---- 预览窗口（?preview=1） ---- */

  function previewSize() {
    var w = Math.round((window.innerWidth || 1600) * 2);
    return Math.min(3200, Math.max(2400, w));
  }

  function previewImgURL(date, id) {
    return '/preview/' + encodeURIComponent(date) + '/' + encodeURIComponent(id) +
      '.jpg?size=' + previewSize();
  }

  function pvStarsHTML(rating) {
    var html = '';
    for (var n = 1; n <= 5; n++) {
      html += '<button type="button" class="pv-star' + (n <= rating ? ' on' : '') +
        '" data-rate="' + n + '" title="' + n + ' 星' + (n === rating ? '（再点取消）' : '') + '">★</button>';
    }
    return html;
  }

  function renderPreviewMsg(msg) {
    if (!msg || !msg.date || !msg.id) return;
    previewState = msg;
    if (el.pvWait) el.pvWait.hidden = true;
    if (el.pv) el.pv.hidden = false;
    var url = previewImgURL(msg.date, msg.id);
    if (el.pvImg && el.pvImg.getAttribute('src') !== url) {
      el.pvImg.setAttribute('src', url);
      el.pvImg.setAttribute('data-size', String(previewSize()));
    }
    if (el.pvName) el.pvName.textContent = msg.id;
    if (el.pvMeta) {
      var bits = [];
      if (msg.kind && KIND_LABELS[msg.kind]) bits.push(KIND_LABELS[msg.kind]);
      if (msg.cleaned) bits.push('精修');
      if (msg.dt) bits.push(fmtDT(msg.dt));
      else if (msg.ts) bits.push(new Date(msg.ts * 1000).toLocaleString());
      el.pvMeta.textContent = bits.join(' · ');
    }
    if (el.pvCount) {
      el.pvCount.textContent = '第 ' + (num(msg.index, 0) + 1) + ' / ' + num(msg.total, 0) + ' 张';
    }
    if (el.pvStars) {
      el.pvStars.innerHTML = pvStarsHTML(num(msg.rating, 0));
      el.pvStars.setAttribute('data-rating', String(num(msg.rating, 0)));
    }
    document.title = '预览 · ' + msg.id;
  }

  function onPreviewMessage(msg) {
    if (msg.type === 'cursor') renderPreviewMsg(msg);
  }

  function pvNav(dir) {
    sendSync({ type: 'nav', dir: dir });
  }

  function pvRate(n) {
    if (!previewState) return;
    var cur = num(previewState.rating, 0);
    sendSync({ type: 'rate', id: previewState.id, arg: cur === n ? 0 : n });
  }

  function pvToggleFullscreen() {
    try {
      if (document.fullscreenElement) document.exitFullscreen();
      else document.documentElement.requestFullscreen();
    } catch (e) { }
  }

  function pvBackToMain() {
    try { window.moveTo(0, 0); } catch (e) { }
    try { window.resizeTo(1400, 950); } catch (e) { }
  }

  // 预览窗口自己按记忆位置/尺寸摆好（有的环境里 opener 调 moveTo/resizeTo 不生效）
  function pvApplyGeometry() {
    var x = num(localStorage.getItem(PREVIEW_KEYS.x), NaN);
    var y = num(localStorage.getItem(PREVIEW_KEYS.y), NaN);
    var w = num(localStorage.getItem(PREVIEW_KEYS.w), NaN);
    var h = num(localStorage.getItem(PREVIEW_KEYS.h), NaN);
    if (isFinite(w) && w >= 600) { try { window.resizeTo(Math.round(w), Math.round(isFinite(h) && h >= 400 ? h : w * 0.68)); } catch (e) { } }
    else { try { window.resizeTo(1400, 950); } catch (e) { } }
    if (isFinite(x) && isFinite(y)) { try { window.moveTo(Math.round(x), Math.round(y)); } catch (e) { } }
    else {
      var left = 0;
      try { left = (screen.availLeft || 0) + (screen.availWidth || 0); } catch (e) { }
      try { window.moveTo(left, 0); } catch (e) { }
    }
  }

  function initPreviewMode() {
    initSync();
    setTimeout(pvApplyGeometry, 120);
    if (el.castBtn) el.castBtn.hidden = true;
    if (el.pvPrev) el.pvPrev.addEventListener('click', function () { pvNav('prev'); });
    if (el.pvNext) el.pvNext.addEventListener('click', function () { pvNav('next'); });
    if (el.pvFull) el.pvFull.addEventListener('click', pvToggleFullscreen);
    if (el.pvBack) el.pvBack.addEventListener('click', pvBackToMain);
    if (el.pvStars) {
      el.pvStars.addEventListener('click', function (e) {
        var b = e.target.closest('.pv-star');
        if (!b) return;
        pvRate(num(b.getAttribute('data-rate'), 0));
      });
    }
    document.addEventListener('keydown', function (e) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      var k = e.key;
      if (k === 'ArrowLeft' || k === 'j' || k === 'J') { e.preventDefault(); pvNav('prev'); return; }
      if (k === 'ArrowRight' || k === 'k' || k === 'K') { e.preventDefault(); pvNav('next'); return; }
      if (k === 'f' || k === 'F') { e.preventDefault(); pvToggleFullscreen(); return; }
      var d = null;
      if (/^Digit[0-5]$/.test(e.code || '')) d = Number(e.code.slice(5));
      else if (/^[0-5]$/.test(k || '')) d = Number(k);
      if (d !== null) { e.preventDefault(); pvRate(d); }
    });
    var t = 0;
    window.addEventListener('resize', function () {
      if (t) clearTimeout(t);
      t = setTimeout(function () {
        t = 0;
        if (!previewState || !el.pvImg) return;
        el.pvImg.setAttribute('src', previewImgURL(previewState.date, previewState.id));
        el.pvImg.setAttribute('data-size', String(previewSize()));
      }, 400);
    });
    if (el.pvImg) {
      el.pvImg.addEventListener('error', function () {
        if (el.pvWait) { el.pvWait.hidden = false; el.pvWait.textContent = '预览图加载失败'; }
      });
    }
    // 向主窗口要一次当前状态
    sendSync({ type: 'hello' });
    setTimeout(function () { sendSync({ type: 'hello' }); }, 800);
    updateCastBtn();
  }

  /* ---------------- fetch 封装 ---------------- */

  function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    return fetch(path, init).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        if (text) { try { data = JSON.parse(text); } catch (e) { data = null; } }
        if (!res.ok) {
          var msg = (data && (data.error || data.message)) || ('HTTP ' + res.status + ' ' + (res.statusText || ''));
          throw new Error(msg);
        }
        if (data && data.ok === false) throw new Error(data.error || '请求失败');
        return data;
      });
    }, function (err) {
      throw new Error('无法连接后端（' + (err && err.message ? err.message : '网络错误') + '）');
    });
  }

  /* ---------------- toast ---------------- */

  function toast(msg, type, ttl) {
    if (!el.toasts) return;
    var text = String(msg);
    var kids = el.toasts.children;
    for (var i = 0; i < kids.length; i++) {
      if (!kids[i]._gone && kids[i].getAttribute('data-msg') === text) {
        clearTimeout(kids[i]._timer);
        kids[i].classList.remove('is-out');
        kids[i]._timer = setTimeout(function (n) { return function () { removeToast(n); }; }(kids[i]),
          ttl || (type === 'err' ? 9000 : 5200));
        return;
      }
    }
    var node = document.createElement('div');
    node.className = 'toast toast-' + (type || 'info');
    node.setAttribute('data-msg', text);
    node.innerHTML = '<span class="toast-msg">' + esc(text) + '</span>' +
      '<button class="toast-x" type="button" aria-label="关闭">✕</button>';
    node.querySelector('.toast-x').addEventListener('click', function () { removeToast(node); });
    el.toasts.appendChild(node);
    while (el.toasts.children.length > 6) removeToast(el.toasts.firstElementChild);
    node._timer = setTimeout(function () { removeToast(node); }, ttl || (type === 'err' ? 9000 : 5200));
  }

  function removeToast(node) {
    if (!node || node._gone) return;
    node._gone = true;
    clearTimeout(node._timer);
    if (!node.parentNode) return;
    node.classList.add('is-out');
    setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 200);
  }

  /* ---------------- 数据整理 ---------------- */

  // 分类桶推导（v1.3：bucket 不再有 delete；建议删除是独立标记 del_suggest）
  function deriveBucket(p) {
    if (!p) return 'unknown';
    if (p.special === 'star') return 'star';
    var et = p.exif ? Number(p.exif.et) : NaN;
    if (isFinite(et) && et >= 8) return 'star';
    if (p.special === 'timelapse') return 'timelapse';
    if (p.kind === 'portrait') return 'portrait';
    if (p.kind === 'landscape') return 'landscape';
    return 'unknown';
  }

  // 组内首末帧的时间跨度（后端没给 span_s 时兜底）
  function spanFromPhotos(photos) {
    var ts = (photos || []).map(tsOf).filter(function (v) { return v != null; });
    if (ts.length < 2) return 0;
    return Math.max.apply(null, ts) - Math.min.apply(null, ts);
  }

  function bestIdOf(g) {
    if (!g || !g.photos || !g.photos.length) return null;
    if (g.best) {
      for (var i = 0; i < g.photos.length; i++) if (g.photos[i].id === g.best) return g.best;
    }
    var best = null, bestV = -Infinity;
    g.photos.forEach(function (p) {
      var v = num(p.metrics && p.metrics.acut_max, 0) * 100 + num(p.score, 0);
      if (v > bestV) { bestV = v; best = p; }
    });
    return best ? best.id : null;
  }

  function indexPhotos() {
    state.byId = new Map();
    state.groupOf = new Map();
    state.groupList = [];

    for (var i = 0; i < state.photos.length; i++) {
      var p = state.photos[i];
      p.flags = Array.isArray(p.flags) ? p.flags : [];
      p.metrics = p.metrics || {};
      p.user = p.user || { keep: false, deleted: false, rating: 0 };
      p._sev = severityOf(p);
      if (p.id) state.byId.set(p.id, p);
    }

    // 连拍组（先建组，bucket 推导要用组内锐度差）
    var rawGroups = (state.data && state.data.groups) || [];
    rawGroups.forEach(function (g) {
      var obj = { id: g.id, best: g.best, spread: g.spread, uniform: !!g.uniform, photos: [] };
      (g.files || []).forEach(function (fid) {
        var ph = state.byId.get(fid);
        if (ph) { ph._group = obj; obj.photos.push(ph); }
      });
      if (obj.photos.length) {
        obj.sharpSpread = sharpSpreadPct(obj.photos);
        obj.bestId = bestIdOf(obj);
        obj.kind = g.kind === 'similar' ? 'similar' : 'burst';
        obj.spanS = (g.span_s != null) ? Number(g.span_s) : spanFromPhotos(obj.photos);
        state.groupList.push(obj);
        state.groupOf.set(g.id, obj);
      }
    });

    // bucket + 建议删除：优先用后端字段；老索引用 bucket==='delete' 兼容
    for (var k = 0; k < state.photos.length; k++) {
      var q = state.photos[k];
      q._delSuggest = (q.del_suggest === true) || (q.bucket === 'delete');
      var b = q.bucket;
      if (!b || b === 'delete' || b === 'suggest' || !BUCKET_LABEL[b]) b = deriveBucket(q);
      q._bucket = b;
    }

    // 组内 n（第 N 组）按组序号，稳定
    state.groupList.forEach(function (g, idx) { g.seq = idx + 1; });
  }

  function localBucketCounts() {
    var out = {};
    BUCKET_KEYS.forEach(function (k) { out[k] = 0; });
    out.delete = 0;
    state.photos.forEach(function (p) {
      if (p._bucket && p._bucket !== 'delete') {
        if (out[p._bucket] == null) out[p._bucket] = 0;
        out[p._bucket]++;
      }
      if (p._delSuggest) out.delete++;
    });
    return out;
  }

  function bucketCounts() {
    if (state.serverBuckets && !state.bucketsDirty) {
      var out = {};
      BUCKET_KEYS.forEach(function (k) {
        if (k === 'delete') return;                       // 建议删除不是桶
        out[k] = num(state.serverBuckets[k], 0);
      });
      // 新索引用 suggest_delete；老索引只有 delete
      var sv = state.serverBuckets;
      out.delete = (sv.suggest_delete != null) ? num(sv.suggest_delete, 0) : num(sv.delete, 0);
      return out;
    }
    return localBucketCounts();
  }

  function deleteReason(p) {
    var why = [];
    if (hasFlag(p, 'over_subject')) why.push('主体过曝');
    if (hasFlag(p, 'dark')) why.push('欠曝');
    if (hasFlag(p, 'dup')) why.push('完全重复');
    if (hasFlag(p, 'burst_alt') && p._group && p._group.sharpSpread > 10) {
      why.push('连拍备选·组内锐度差 ' + p._group.sharpSpread.toFixed(0) + '%');
    }
    if (p.kind === 'portrait' && p.face && p.face.score != null && Number(p.face.score) < 45) {
      why.push('人脸评分 ' + Math.round(Number(p.face.score)));
    }
    if (why.length) return why.join(' / ');
    // 后端把这张标成「建议删除」但上面几条都没命中：按实际可读信号补个理由，
    // 不编造后端判据（bucket 以服务端为准）。
    var mt = p.metrics || {};
    if (hasFlag(p, 'soft') || num(mt.acut_max, 99) < 1.15) return '低锐度';
    if (hasFlag(p, 'over_global') || num(mt.white_clip, 0) >= 8) return '高光溢出';
    if (hasFlag(p, 'crush') || num(mt.black_clip, 0) >= 25) return '暗部死黑';
    if (hasFlag(p, 'burst_alt')) return '连拍备选';
    if (p._group && p._group.sharpSpread > 0) return '组内锐度差 ' + p._group.sharpSpread.toFixed(0) + '%';
    return '问题帧';
  }

  /* ---------------- 视图流水线 ---------------- */

  function matchChip(p, id) {
    switch (id) {
      case 'suggest': return !!p._delSuggest;
      case 'best': return !!p.best;
      case 'alt': return hasFlag(p, 'burst_alt');
      case 'over': return hasFlag(p, 'over_subject') || hasFlag(p, 'over_global');
      case 'dark': return hasFlag(p, 'dark') || hasFlag(p, 'crush');
      case 'soft': return hasFlag(p, 'soft');
      case 'dup': return hasFlag(p, 'dup');
      case 'kept': return !!(p.user && p.user.keep);
      case 'star3': return ratingOf(p) >= 3;
      case 'star4': return ratingOf(p) >= 4;
      case 'star5': return ratingOf(p) === 5;
      case 'unrated': return ratingOf(p) === 0;
      case 'face_hi': return !!(p.face && p.face.score != null && Number(p.face.score) >= 70);
      case 'face_lo': return !!(p.face && p.face.score != null && Number(p.face.score) < 60);
      default: return true;
    }
  }

  function activeCats() {
    var map = new Map();
    CHIP_DEFS.forEach(function (c) {
      if (!state.filters.has(c.id)) return;
      if (!map.has(c.cat)) map.set(c.cat, []);
      map.get(c.cat).push(c.id);
    });
    return map;
  }

  function computeView() {
    var q = String(state.query || '').trim().toLowerCase();
    var cats = activeCats();
    var list = state.photos.filter(function (p) {
      return state.bucket === 'delete' ? !!p._delSuggest : p._bucket === state.bucket;
    });
    if (q) {
      list = list.filter(function (p) {
        return String(p.id || '').toLowerCase().indexOf(q) >= 0 ||
          String(p.jpg || '').toLowerCase().indexOf(q) >= 0 ||
          String(p.cr3 || '').toLowerCase().indexOf(q) >= 0;
      });
    }
    if (cats.size) {
      var catsArr = [];
      cats.forEach(function (ids) { catsArr.push(ids); });
      list = list.filter(function (p) {
        for (var i = 0; i < catsArr.length; i++) {
          var ok = false;
          for (var k = 0; k < catsArr[i].length; k++) {
            if (matchChip(p, catsArr[i][k])) { ok = true; break; }
          }
          if (!ok) return false;
        }
        return true;
      });
    }
    var sort = state.sort;
    list = list.slice().sort(function (a, b) {
      if (sort === 'time' || sort === 'time_desc') {
        var ta = tsOf(a), tb = tsOf(b);
        if (ta == null && tb == null) return String(a.id || '').localeCompare(String(b.id || ''), 'en', { numeric: true });
        if (ta == null) return 1;          // 没有拍摄时间的排最后
        if (tb == null) return -1;
        return sort === 'time' ? ta - tb : tb - ta;
      } else if (sort === 'score') {
        var sa = (a.score == null ? -1 : num(a.score, -1));
        var sb = (b.score == null ? -1 : num(b.score, -1));
        if (sb !== sa) return sb - sa;
      } else if (sort === 'severity') {
        var va = a._sev || 0, vb = b._sev || 0;
        if (vb !== va) return vb - va;
      } else if (sort === 'rating') {
        // 星级高→低；同星级返回 0，靠 sort 的稳定性保持原有顺序
        var ra = ratingOf(a), rb = ratingOf(b);
        if (rb !== ra) return rb - ra;
        return 0;
      }
      return String(a.id || '').localeCompare(String(b.id || ''), 'en', { numeric: true });
    });
    state.filtered = list;
    partition();
  }

  function partition() {
    var photos = state.filtered;
    var pos = new Map();
    photos.forEach(function (p, i) { pos.set(p.id, i); });

    var byGroup = new Map();
    photos.forEach(function (p) {
      if (p.group == null) return;
      if (!byGroup.has(p.group)) byGroup.set(p.group, []);
      byGroup.get(p.group).push(p);
    });

    var blocks = [];
    var groupedIds = new Set();
    var tdir = (state.sort === 'time_desc') ? -1 : 1;
    byGroup.forEach(function (list, gid) {
      if (list.length < 2) return;  // 组内只剩 1 张就当单张展示
      // 组内帧按拍摄时间排（缺 ts 的排最后，再按文件名兜底）
      list = list.slice().sort(function (a, b) {
        var ta = tsOf(a), tb = tsOf(b);
        if (ta != null && tb != null && ta !== tb) return (ta - tb) * tdir;
        if (ta == null && tb != null) return 1;
        if (tb == null && ta != null) return -1;
        return String(a.id || '').localeCompare(String(b.id || ''), 'en', { numeric: true });
      });
      var g = state.groupOf.get(gid);
      var firstPos = Infinity;
      list.forEach(function (p) {
        var v = pos.get(p.id);
        if (v < firstPos) firstPos = v;
        groupedIds.add(p.id);
      });
      blocks.push({
        id: gid,
        photos: list,
        firstPos: firstPos,
        sharpSpread: g ? g.sharpSpread : sharpSpreadPct(list),
        kind: (g && g.kind) === 'similar' ? 'similar' : 'burst',
        spanS: g && g.span_s != null ? Number(g.span_s) : spanFromPhotos(list),
        uniform: g ? g.uniform : false,
        bestId: g ? g.bestId : bestIdOf({ photos: list }),
        seq: (g && g.seq) || 0
      });
    });

    blocks.sort(function (a, b) { return a.firstPos - b.firstPos; });
    var singles = photos.filter(function (p) { return !groupedIds.has(p.id); });

    // 扁平顺序 = 组块（组内按帧序）→ 单张
    var flat = [];
    blocks.forEach(function (b) { b.photos.forEach(function (p) { flat.push(p); }); });
    singles.forEach(function (p) { flat.push(p); });

    state.groupBlocks = blocks;
    state.singles = singles;
    state.view = flat;
    state.indexById = new Map();
    flat.forEach(function (p, i) { state.indexById.set(p.id, i); });
  }

  function currentPhoto() { return state.view[state.cursor] || null; }

  function thumbURL(p) {
    return p.thumb || ('/thumb/' + state.date + '/' + encodeURIComponent(p.id) + '.jpg');
  }
  function previewURL(p) {
    return p.preview || ('/preview/' + state.date + '/' + encodeURIComponent(p.id) + '.jpg');
  }

  /* ---------------- 顶部：一级桶 tab ---------------- */

  function renderTabs() {
    if (!el.bucketTabs) return;
    var counts = bucketCounts();
    var html = '';
    BUCKETS.forEach(function (b) {
      var n = counts[b.key] || 0;
      html += '<button type="button" class="tab' + (state.bucket === b.key ? ' is-on' : '') +
        (b.danger ? ' tab-danger' : '') + (n ? '' : ' zero') +
        '" data-bucket="' + b.key + '" title="' + esc(b.label + ' · ' + n + ' 张') + '">' +
        esc(b.label) + '<i>' + n + '</i></button>';
    });
    el.bucketTabs.innerHTML = html;
  }

  function chooseDefaultBucket() {
    var counts = bucketCounts();
    if (num(counts[state.bucket], 0) > 0) return;
    for (var i = 0; i < BUCKETS.length; i++) {
      if (num(counts[BUCKETS[i].key], 0) > 0) { state.bucket = BUCKETS[i].key; return; }
    }
    // 全空：保留当前
  }

  /* ---------------- 筛选芯片（桶内二次筛选） ---------------- */

  function chipCounts() {
    var bucketPhotos = state.photos.filter(function (p) { return p._bucket === state.bucket; });
    var out = { all: bucketPhotos.length };
    CHIP_DEFS.forEach(function (c) {
      var n = 0;
      for (var i = 0; i < bucketPhotos.length; i++) {
        if (matchChip(bucketPhotos[i], c.id)) n++;
      }
      out[c.id] = n;
    });
    return out;
  }

  function chipButtonHTML(c, counts) {
    var n = counts[c.id] || 0;
    var why = chipDisabledReason(c.id);         // 空串 = 可用
    var off = !!why;
    return '<button type="button" class="chip' + (state.filters.has(c.id) ? ' is-on' : '') +
      (n ? '' : ' zero') + (off ? ' is-disabled' : '') +
      '" data-chip="' + c.id + '"' +
      (off ? ' data-need="' + (c.needFace ? 'face' : 'rating') + '" aria-disabled="true"' : '') +
      ' title="' + esc(off ? c.label + ' · ' + why : c.label + ' ' + n + ' 张') + '">' +
      esc(c.label) + ' <i>' + n + '</i></button>';
  }

  function renderChips() {
    if (!el.chips) return;
    var counts = chipCounts();
    var html = '<button type="button" class="chip chip-reset' + (state.filters.size ? '' : ' is-on') +
      '" data-chip="all" title="清除桶内筛选">不限 <i>' + (counts.all || 0) + '</i></button>';
    CHIP_COMMON.forEach(function (c) { html += chipButtonHTML(c, counts); });
    el.chips.innerHTML = html;

    if (el.chipMenu) {
      var m = '';
      CHIP_MORE.forEach(function (c) { m += chipButtonHTML(c, counts); });
      el.chipMenu.innerHTML = m;
    }
    var moreSel = CHIP_MORE.filter(function (c) { return state.filters.has(c.id); }).length;
    if (el.chipMoreCount) {
      el.chipMoreCount.textContent = String(moreSel);
      el.chipMoreCount.hidden = !moreSel;
    }
    if (el.chipMoreBtn) {
      el.chipMoreBtn.classList.toggle('is-on', moreSel > 0);
      el.chipMoreBtn.title = moreSel ? ('更多筛选（已选 ' + moreSel + ' 项）') : '更多筛选（点开可多选，折叠时角标显示已选数量）';
    }
  }

  function onChipClick(e) {
    var btn = e.target.closest('.chip');
    if (!btn || btn.id === 'chipMoreBtn') return;
    var id = btn.getAttribute('data-chip');
    if (!id) return;
    // 置灰芯片：不进入选中态、不改变筛选，只弹提示（按当前数据重新判定，双保险）
    var offWhy = chipDisabledReason(id);
    if (offWhy) { toast(offWhy, 'warn', 3000); return; }
    if (id === 'all') state.filters.clear();
    else if (state.filters.has(id)) state.filters.delete(id);
    else state.filters.add(id);
    applyFilterChange();
    if (el.chipMenu && !el.chipMenu.hidden) renderChips();   // 菜单里的 chip 重绘后保持展开
  }

  function setChipMenu(open) {
    if (!el.chipMenu || !el.chipMoreBtn) return;
    el.chipMenu.hidden = !open;
    el.chipMoreBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) {
      var act = el.chipMenu.querySelector('.chip.is-on') || el.chipMenu.querySelector('.chip');
      if (act && act.focus) { try { act.focus({ preventScroll: true }); } catch (e) { } }
    }
  }

  /* ---------------- 左侧：日期 ---------------- */

  function sortDates(list) {
    return (list || []).slice().sort(function (a, b) {
      return String(b.date || '').localeCompare(String(a.date || ''));
    });
  }

  function deleteCountOf(d) {
    if (!d) return null;
    if (d._deleteCount != null) return d._deleteCount;
    if (d.buckets && d.buckets.suggest_delete != null) return num(d.buckets.suggest_delete, 0);
    if (d.buckets && d.buckets.delete != null) return num(d.buckets.delete, 0);
    var c = d.counts || {};
    var keys = ['delete', 'bucket_delete', 'suggest_delete', 'del'];
    for (var i = 0; i < keys.length; i++) {
      if (c[keys[i]] != null) return num(c[keys[i]], 0);
    }
    return null;
  }

  function renderDates() {
    if (!el.dateList) return;
    if (!state.dates.length) {
      el.dateList.innerHTML = '<div class="side-empty">没有日期文件夹<br><span class="dim">检查 Pictures 目录</span></div>';
      return;
    }
    var html = '';
    state.dates.forEach(function (d) {
      var kinds = d.kinds || {};
      var counts = d.counts || {};
      var dec = d.decisions || {};
      var delN = deleteCountOf(d);
      var pills = [];
      if (d.indexed) {
        if (kinds.portrait) pills.push('<span class="pill pl-portrait">人像 ' + kinds.portrait + '</span>');
        if (kinds.landscape) pills.push('<span class="pill">风景 ' + kinds.landscape + '</span>');
        if (counts.over_subject) pills.push('<span class="pill pl-warn">过曝 ' + counts.over_subject + '</span>');
        if (counts.dark) pills.push('<span class="pill pl-warn">欠曝 ' + counts.dark + '</span>');
        if (counts.soft) pills.push('<span class="pill pl-warn">低锐 ' + counts.soft + '</span>');
        if (counts.crush) pills.push('<span class="pill pl-warn">死黑 ' + counts.crush + '</span>');
        if (counts.dup) pills.push('<span class="pill pl-err">重复 ' + counts.dup + '</span>');
        if (counts.burst_alt) pills.push('<span class="pill pl-dim">备选 ' + counts.burst_alt + '</span>');
        var spc = d.special_counts || {};
        var spTotal = num(spc.star, 0) + num(spc.timelapse, 0) + num(spc.bracket, 0) + num(spc.manual, 0);
        if (spTotal) pills.push('<span class="pill pl-special">素材 ' + spTotal + '</span>');
        if (dec.keep) pills.push('<span class="pill pl-ok">留 ' + dec.keep + '</span>');
        if (dec.deleted) pills.push('<span class="pill pl-err">删 ' + dec.deleted + '</span>');
        if (d.faces && d.faces.avg != null) pills.push('<span class="pill pl-face">人脸 ' + Math.round(d.faces.avg) + '</span>');
      }
      var total = (d.total != null ? d.total : (d.jpg || 0));
      html += '<button type="button" class="date-item' + (d.date === state.date ? ' is-active' : '') +
        '" data-date="' + esc(d.date) + '">' +
        '<span class="di-top"><span class="di-date">' + esc(d.date) + '</span>' +
        '<span class="di-tail">' +
        (delN ? '<span class="di-del" title="建议删除 ' + delN + ' 张">' + delN + '</span>' : '') +
        (d.indexed ? '<span class="di-idx ok">已索引</span>' : '<span class="di-idx none">未索引</span>') +
        '</span></span>' +
        '<span class="di-sub">' + total + ' 张 · JPG ' + num(d.jpg, 0) + ' · CR3 ' + num(d.cr3, 0) + '</span>' +
        (pills.length ? '<span class="di-pills">' + pills.join('') + '</span>' : '') +
        (d.indexed_at ? '<span class="di-time">' + esc(d.indexed_at) + '</span>' : '') +
        '</button>';
    });
    el.dateList.innerHTML = html;
  }

  /* ---------------- 网格卡片 ---------------- */

  function isBestPhoto(p) {
    if (p.best) return true;
    return !!(p._group && p._group.bestId === p.id);
  }

  // 卡片上可点的五颗星（右下角浮层；再点同一颗 = 清零）
  function starsHTML(p) {
    var rating = ratingOf(p);
    var html = '<span class="c-stars' + (rating > 0 ? ' has-rating' : '') +
      '" data-rating="' + rating + '" aria-label="星级">';
    for (var n = 1; n <= 5; n++) {
      html += '<button type="button" class="c-star' + (n <= rating ? ' on' : '') +
        '" data-rate="' + n + '" title="' + n + ' 星' +
        (rating === n ? '（再点取消）' : '') + '" tabindex="-1">★</button>';
    }
    return html + '</span>';
  }

  function cardHTML(p, i, variant) {
    var flags = p.flags || [];
    var mt = p.metrics || {};
    var best = isBestPhoto(p);
    var kindLabel = p.kind === 'portrait' ? '人像' : (p.kind === 'landscape' ? '风景' : '');
    var specialLabel = p.special ? (SPECIAL_LABELS[p.special] || '素材') : '';
    var score = (p.score == null || !isFinite(Number(p.score))) ? null : Math.round(Number(p.score));
    var bright = mt.y_mean == null ? null : Math.round(Number(mt.y_mean));
    var sharp = mt.acut_max == null ? null : Number(mt.acut_max).toFixed(1);
    var isDel = !!p._delSuggest;
    var kept = !!(p.user && p.user.keep);

    var problems = '';
    for (var k = 0; k < flags.length; k++) {
      var fm = FLAG_META[flags[k]];
      if (!fm || flags[k] === 'burst_alt') continue;
      problems += '<span class="bw ' + fm.cls + '">' + fm.short + '</span>';
    }

    var topRight = '';
    if (isDel) topRight += '<span class="b b-del" title="建议删除' +
      (deleteReason(p) ? '：' + esc(deleteReason(p)) : '') + '">建议删</span>';
    if (best) topRight += '<span class="b b-best" title="连拍组内最优">★最优</span>';
    else if (hasFlag(p, 'burst_alt')) topRight += '<span class="b b-alt" title="连拍备选">备选</span>';

    var title = p.id + (p.jpg ? '\n' + p.jpg : '') + (deleteReason(p) ? '\n建议删除：' + deleteReason(p) : '');

    var topLeft = '';
    if (kindLabel) topLeft += '<span class="b b-kind">' + kindLabel + '</span>';
    if (specialLabel) topLeft += '<span class="b b-special">' + esc(specialLabel) + '</span>';

    // 星级（user.rating，可能来自 PS 的 XMP）
    var rating = ratingOf(p);
    var ratingHTML = rating
      ? '<span class="c-rating" title="' +
        (p.user.rating_src === 'xmp' ? '星级来自 PS / Camera Raw（XMP）' : '在 photoshelf 里打的星级') +
        '">★×' + rating + '</span>'
      : '';

    return '<figure class="card card-' + (variant || 'single') + (isDel ? ' is-del' : '') +
      (kept ? ' is-kept' : '') + '" data-i="' + i + '" data-id="' + esc(p.id) + '" title="' + esc(title) + '">' +
      '<span class="c-thumb">' +
      '<img src="' + esc(thumbURL(p)) + '" alt="" loading="lazy" decoding="async">' +
      (topLeft ? '<span class="c-tl">' + topLeft + '</span>' : '') +
      (topRight ? '<span class="c-tr">' + topRight + '</span>' : '') +
      (problems ? '<span class="c-problems">' + problems + '</span>' : '') +
      '<span class="c-br">' +
      '<span class="c-check" aria-hidden="true">✓</span>' +
      starsHTML(p) +
      '</span>' +
      '</span>' +
      '<span class="c-info">' +
      '<span class="c-nums">' + ratingHTML +
      '<b class="' + (score == null ? 'dim' : '') + '">' + (score == null ? '—' : score) + '</b>' +
      '<i>亮' + (bright == null ? '—' : bright) + '</i><i>锐' + (sharp == null ? '—' : sharp) + '</i></span>' +
      '<span class="c-namerow"><span class="c-name">' + esc(p.id) + '</span>' +
      (p.jpg_cleaned ? '<span class="c-clean" title="jpg导出 里的临时 JPG 已清理，当前显示精修图">精修</span>' : '') +
      (timeLabel(p) ? '<span class="c-time">' + timeLabel(p) + '</span>' : '') + '</span>' +
      '</span>' +
      '</figure>';
  }

  /* ---------------- 左右两栏 ---------------- */

  function groupsEmptyHTML() {
    return '<div class="ce-ico">▤</div>' +
      '<div class="ce-title">这一栏没有连拍组</div>' +
      '<div class="ce-hint">当前「' + esc(BUCKET_LABEL[state.bucket] || '') + '」桶里没有 2 张以上的连拍组</div>';
  }

  function singlesEmptyHTML() {
    return '<div class="ce-ico">▢</div>' +
      '<div class="ce-title">这一栏没有单张</div>' +
      '<div class="ce-hint">当前桶里的照片都归进了连拍组（或一个都没有）</div>';
  }

  function groupBlockHTML(b) {
    var bestInView = !!(b.bestId && state.indexById.has(b.bestId));
    var kindLabel = b.kind === 'similar' ? '相似场景' : '连拍';
    var spanTxt = fmtSpan(b.spanS);
    var metaTip = (bestInView ? '组内最优 ' + b.bestId + '；' : '') +
      (b.uniform ? '帧间过于相似；' : '') +
      '组内锐度差 ' + b.sharpSpread.toFixed(1) + '%' +
      (spanTxt ? '；首末帧跨度 ' + spanTxt : '');
    var html = '<section class="gblock" data-gid="' + esc(b.id) + '">' +
      '<header class="gb-head">' +
      '<span class="gb-n">第 ' + (b.seq || '?') + ' 组</span>' +
      '<span class="gb-dot">·</span>' +
      '<span class="gb-kind ' + (b.kind === 'similar' ? 'gk-similar' : 'gk-burst') + '">' + kindLabel + '</span>' +
      '<span class="gb-dot">·</span>' +
      '<span class="gb-meta gb-meta-full" title="' + metaTip + '">' +
      b.photos.length + ' 张' + (spanTxt ? ' · 跨 ' + spanTxt : '') +
      ' · 组内锐度差 ' + b.sharpSpread.toFixed(1) + '%</span>' +
      '<span class="gb-meta gb-meta-short" title="' + metaTip + '">' +
      b.photos.length + ' 张' + (spanTxt ? ' · 跨 ' + spanTxt : '') + '</span>' +
      '<button type="button" class="gb-sel" data-selgroup="' + esc(b.id) + '" ' +
      'title="选中本组全部 ' + b.photos.length + ' 张">全选本组</button>' +
      '</header><div class="gb-thumbs">';
    b.photos.forEach(function (p) {
      html += cardHTML(p, state.indexById.get(p.id), 'group');
    });
    return html + '</div></section>';
  }

  function overallEmptyHTML() {
    if (state.loading) return '<div class="spin"></div><div class="empty-title">加载中…</div>';
    var d0 = null;
    for (var di = 0; di < state.dates.length; di++) {
      if (state.dates[di].date === state.date) { d0 = state.dates[di]; break; }
    }
    // 未索引优先给引导，而不是把 404 当「加载失败」
    if (!state.loadErr && !state.photos.length && d0 && !d0.indexed) {
      return '<div class="empty-ico">◎</div><div class="empty-title">' + esc(state.date) + ' 这个日期还没分析</div>' +
        '<div class="empty-hint">点「分析本日期」开始：生成缩略图、打分、分类、人脸评分（首次约 1~2 分钟）。分析过的日期再次打开不用重复。</div>' +
        '<div class="empty-actions"><button type="button" class="btn btn-primary" data-empty="index">分析本日期</button></div>';
    }
    if (state.loadErr) {
      return '<div class="empty-ico">!</div><div class="empty-title">加载失败</div>' +
        '<div class="empty-hint">' + esc(state.loadErr) + '</div>' +
        '<div class="empty-actions"><button type="button" class="btn" data-empty="retry">重试</button></div>';
    }
    if (!state.date) {
      return '<div class="empty-ico">◫</div><div class="empty-title">还没有选择日期</div>' +
        '<div class="empty-hint">左侧选一个日期开始筛选</div>';
    }
    if (d0 && !d0.indexed) {
      return '<div class="empty-ico">◎</div><div class="empty-title">' + esc(state.date) + ' 这个日期还没分析</div>' +
        '<div class="empty-hint">点「分析本日期」开始：生成缩略图、打分、分类、人脸评分（首次约 1~2 分钟）。分析过的日期再次打开不用重复。</div>' +
        '<div class="empty-actions"><button type="button" class="btn btn-primary" data-empty="index">分析本日期</button></div>';
    }
    if (state.photos.length) {
      var hasFilter = state.filters.size || state.query;
      if (hasFilter) {
        return '<div class="empty-ico">⌕</div><div class="empty-title">没有符合筛选条件的照片</div>' +
          '<div class="empty-hint">当前「' + esc(BUCKET_LABEL[state.bucket] || '') + '」桶共 ' + state.photos.length +
          ' 张，叠加桶内筛选/搜索后为 0 张；试试去掉筛选或清空搜索</div>' +
          '<div class="empty-actions"><button type="button" class="btn" data-empty="clearfilter">清除筛选</button></div>';
      }
      return '<div class="empty-ico">▢</div><div class="empty-title">「' + esc(BUCKET_LABEL[state.bucket] || '') + '」里没有照片</div>' +
        '<div class="empty-hint">这个分类当天是空的，换个 tab 看看</div>' +
        '<div class="empty-actions"><button type="button" class="btn" data-empty="firstBucket">去风景桶</button></div>';
    }
    return '<div class="empty-ico">◫</div><div class="empty-title">该日期没有照片</div>' +
      '<div class="empty-hint">JPG 在 jpg导出\\ 与 人像\\ 下，CR3 在日期根目录</div>' +
      '<div class="empty-actions"><button type="button" class="btn" data-empty="index">分析本日期</button></div>';
  }

  function renderSplit() {
    if (!el.split) return;
    var hasAny = state.filtered.length > 0;

    if (!hasAny) {
      // 空集：不能只把 .split 隐藏（DOM 里会残留上一批卡片），两栏内容物清空 + 占位也收起
      el.split.hidden = true;
      el.groupsBody.innerHTML = '';
      el.singlesBody.innerHTML = '';
      el.groupsEmpty.hidden = true;
      el.singlesEmpty.hidden = true;
      el.groupsEmpty.innerHTML = '';
      el.singlesEmpty.innerHTML = '';
      if (el.groupsCount) el.groupsCount.textContent = '0 组';
      if (el.singlesCount) el.singlesCount.textContent = '0 张';
      el.gridEmpty.hidden = false;
      el.gridEmpty.innerHTML = overallEmptyHTML();
      updateActionBar();
      renderGridInfo();
      return;
    }

    el.split.hidden = false;
    el.gridEmpty.hidden = true;
    el.gridEmpty.innerHTML = '';

    // 左：连拍组
    if (!state.groupBlocks.length) {
      el.groupsBody.innerHTML = '';
      el.groupsEmpty.hidden = false;
      el.groupsEmpty.innerHTML = groupsEmptyHTML();
    } else {
      el.groupsEmpty.hidden = true;
      el.groupsEmpty.innerHTML = '';
      var gh = '';
      for (var i = 0; i < state.groupBlocks.length; i++) gh += groupBlockHTML(state.groupBlocks[i]);
      el.groupsBody.innerHTML = gh;
    }

    // 右：单张
    if (!state.singles.length) {
      el.singlesBody.innerHTML = '';
      el.singlesEmpty.hidden = false;
      el.singlesEmpty.innerHTML = singlesEmptyHTML();
    } else {
      el.singlesEmpty.hidden = true;
      el.singlesEmpty.innerHTML = '';
      var sh = '';
      for (var k = 0; k < state.singles.length; k++) {
        sh += cardHTML(state.singles[k], state.indexById.get(state.singles[k].id), 'single');
      }
      el.singlesBody.innerHTML = sh;
    }

    var groupedCount = 0;
    state.groupBlocks.forEach(function (b) { groupedCount += b.photos.length; });
    if (el.groupsCount) el.groupsCount.textContent = state.groupBlocks.length + ' 组 · ' + groupedCount + ' 张';
    if (el.singlesCount) el.singlesCount.textContent = state.singles.length + ' 张';

    paintSelection();
  }

  function allCards() {
    return el.split ? el.split.querySelectorAll('.card') : [];
  }

  function paintSelection() {
    var cards = allCards();
    for (var i = 0; i < cards.length; i++) {
      var idx = num(cards[i].getAttribute('data-i'), -1);
      var p = state.view[idx];
      if (!p) continue;
      var on = state.selected.has(p.id);
      var cur = (idx === state.cursor);
      if (cards[i].classList.contains('is-selected') !== on) cards[i].classList.toggle('is-selected', on);
      if (cards[i].classList.contains('is-cursor') !== cur) cards[i].classList.toggle('is-cursor', cur);
    }
    updateActionBar();
    renderGridInfo();
  }

  function paintCursor(scroll) {
    var cards = allCards();
    for (var i = 0; i < cards.length; i++) {
      cards[i].classList.toggle('is-cursor', num(cards[i].getAttribute('data-i'), -1) === state.cursor);
    }
    if (scroll !== false) {
      var target = null;
      for (var k = 0; k < cards.length; k++) {
        if (num(cards[k].getAttribute('data-i'), -1) === state.cursor) { target = cards[k]; break; }
      }
      if (target) {
        try { target.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (e) { }
      }
    }
    renderDetail();
    renderGridInfo();
    publishPreviewCursor();
  }

  // 保留 / 星级变化后只刷卡片状态类与星级，不重建（图片不闪）
  function refreshCardStates() {
    var cards = allCards();
    for (var i = 0; i < cards.length; i++) {
      var idx = num(cards[i].getAttribute('data-i'), -1);
      var p = state.view[idx];
      if (!p) continue;
      cards[i].classList.toggle('is-kept', !!(p.user && p.user.keep));
      // 卡片右下角可点星星
      var stars = cards[i].querySelector('.c-stars');
      if (stars) {
        var rt = ratingOf(p);
        stars.setAttribute('data-rating', String(rt));
        stars.classList.toggle('has-rating', rt > 0);
        var starBtns = stars.querySelectorAll('.c-star');
        for (var k = 0; k < starBtns.length; k++) {
          starBtns[k].classList.toggle('on', (k + 1) <= rt);
          starBtns[k].title = (k + 1) + ' 星' + (rt === (k + 1) ? '（再点取消）' : '');
        }
      }
      // 卡片上的星级（★×N 文字）
      var nums = cards[i].querySelector('.c-nums');
      if (!nums) continue;
      var rating = ratingOf(p);
      var node = nums.querySelector('.c-rating');
      if (rating) {
        if (!node) {
          node = document.createElement('span');
          node.className = 'c-rating';
          nums.insertBefore(node, nums.firstChild);
        }
        node.textContent = '★×' + rating;
        node.title = (p.user && p.user.rating_src === 'xmp')
          ? '星级来自 PS / Camera Raw（XMP）'
          : '在 photoshelf 里打的星级';
      } else if (node) {
        nums.removeChild(node);
      }
    }
  }

  function renderGridInfo() {
    if (!el.gridInfo) return;
    if (!state.date) { el.gridInfo.textContent = '—'; return; }
    var counts = bucketCounts();
    var bits = [state.date];
    bits.push('「' + (BUCKET_LABEL[state.bucket] || '') + '」' + num(counts[state.bucket], 0) + ' 张');
    if (state.filters.size || state.query) bits.push('筛出 ' + state.filtered.length);
    if (state.selected.size && (state.multi || state.selected.size > 1)) bits.push('已选 ' + state.selected.size);
    var extra = [];
    if (state.groupBlocks.length) extra.push('连拍 ' + state.groupBlocks.length + ' 组');
    if (state.singles.length) extra.push('单张 ' + state.singles.length);
    if (extra.length) bits.push(extra.join(' · '));
    var html = '';
    for (var b = 0; b < bits.length; b++) {
      if (b) html += '<i class="sep">·</i>';
      html += '<span>' + esc(bits[b]) + '</span>';
    }
    el.gridInfo.innerHTML = html;
  }

  function updateActionBar() {
    if (!el.actionbar) return;
    var n = state.selected.size;
    if (n === 0 && el.abMenu && !el.abMenu.hidden) setAbMenu(false);
    el.actionbar.hidden = n === 0;
    if (el.abCount) el.abCount.textContent = String(n);
    // 「同步到 PS」需要选中；没有选中时置灰并给出提示
    if (el.abSync) {
      el.abSync.disabled = n === 0;
      el.abSync.title = n === 0
        ? '先选中照片'
        : '把星级和保留标记写进 XMP，PS/Camera Raw 里可见';
    }
    // 「从 PS 读回」不需要选中（无选中 = 整日期读回），永不置灰
    if (el.abPull) {
      el.abPull.disabled = false;
      el.abPull.title = n > 0
        ? ('从 XMP 里读回你在 Camera Raw / Bridge 里打的星级和绿标（只读选中的 ' + n + ' 张）')
        : '从 XMP 里读回你在 Camera Raw / Bridge 里打的星级和绿标（整日期）';
    }
  }

  /* ---------------- 删除粒度 ---------------- */

  function deleteConfirmText(n, mode) {
    var head = '确定删除选中的 ' + n + ' 张照片？\n\n';
    if (mode === 'jpg') {
      return head + '· 只删 JPG（现在看的这份），CR3 / RAW 原件保留在日期根目录\n' +
        '· JPG 会进 Windows 回收站，可以还原\n' +
        '· 照片仍留在索引里（RAW 还在）';
    }
    if (mode === 'raw') {
      return head + '· 只删 CR3 / RAW 原件，JPG 保留\n' +
        '· CR3 会进 Windows 回收站，可以还原\n' +
        '· 照片仍留在索引里（JPG 还在）';
    }
    return head + '· JPG 和同名 CR3 会一起进 Windows 回收站，可以还原\n' +
      '· 同时从当前索引中移除（照片从列表消失）';
  }

  function deleteModeLabel(mode) {
    return (DELETE_MODES[mode] || DELETE_MODES.both).label;
  }

  function setDeleteMode(mode) {
    if (!DELETE_MODES[mode]) return;
    state.deleteMode = mode;
    if (el.delSeg) {
      var btns = el.delSeg.querySelectorAll('.seg-btn');
      for (var i = 0; i < btns.length; i++) {
        btns[i].classList.toggle('is-on', btns[i].getAttribute('data-mode') === mode);
      }
    }
    if (el.abDelete) {
      el.abDelete.innerHTML = '删除 <span class="dm">' + esc(deleteModeLabel(mode)) + '</span><kbd>X</kbd>';
      el.abDelete.title = DELETE_MODES[mode].tip;
    }
    var sel = document.getElementById('dDelMode');
    if (sel) sel.value = mode;
  }

  /* ---------------- 右侧：详情 ---------------- */

  function pill(text, cls, title) {
    return '<span class="pill ' + (cls || '') + '"' + (title ? ' title="' + esc(title) + '"' : '') + '>' + esc(text) + '</span>';
  }

  function kvRows(rows) {
    var html = '<dl class="kv">';
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      html += '<div class="kv-row"><dt>' + esc(r[0]) + '</dt><dd' +
        (r[2] ? ' class="' + r[2] + '"' : '') +
        (r[3] ? ' title="' + esc(r[3]) + '"' : '') + '>' +
        (r[1] == null || r[1] === '' ? '<span class="dim">—</span>' : esc(r[1])) + '</dd></div>';
    }
    return html + '</dl>';
  }

  function statusHTML(p) {
    var bits = [];
    if (p._delSuggest) bits.push(pill('建议删', 'pl-del-flag', deleteReason(p) || ''));
    if (p.kind) bits.push(pill(KIND_LABELS[p.kind] || p.kind, 'pl-kind'));
    if (p.special) bits.push(pill('素材·' + (SPECIAL_LABELS[p.special] || p.special), 'pl-special'));
    if (isBestPhoto(p)) bits.push(pill('★ 组内最优', 'pl-best'));
    if (p._group) {
      var gi = 0;
      for (var i = 0; i < p._group.photos.length; i++) if (p._group.photos[i].id === p.id) gi = i;
      bits.push(pill('连拍 ' + (gi + 1) + '/' + p._group.photos.length, 'pl-dim'));
    }
    (p.flags || []).forEach(function (f) {
      var m = FLAG_META[f];
      if (m) bits.push(pill(m.label, 'pl-flag ' + m.cls));
    });
    if (p.user && p.user.keep) bits.push(pill('已保留', 'pl-ok'));
    var rating = ratingOf(p);
    var stars = '<div class="stars" id="dStars">';
    for (var s = 1; s <= 5; s++) {
      stars += '<button type="button" class="star' + (s <= rating ? ' on' : '') +
        '" data-rate="' + s + '" title="' + s + ' 星">★</button>';
    }
    stars += '<button type="button" class="star-clear" data-rate="0" title="清除星级">✕</button>';
    // 星级来自 PS（XMP）时给个来源标记
    if (p.user && p.user.rating_src === 'xmp') {
      stars += '<span class="pill pl-xmp" title="这张的星级是从 CR3 的 XMP sidecar 读回来的">来自 PS</span>';
    }
    stars += '</div>';
    return '<div class="d-chips" id="dChips">' + bits.join('') + '</div>' + stars;
  }

  function actionsHTML() {
    var modeOpts = '';
    ['both', 'jpg', 'raw'].forEach(function (m) {
      var label = m === 'both' ? '同时删 JPG+RAW' : (m === 'jpg' ? '只删 JPG' : '只删 RAW');
      modeOpts += '<option value="' + m + '"' + (state.deleteMode === m ? ' selected' : '') + '>' + label + '</option>';
    });
    return '<div class="d-actions">' +
      '<button type="button" class="btn" data-act="detail-keep">保留</button>' +
      '<button type="button" class="btn" data-act="detail-unkeep">取消保留</button>' +
      '<span class="d-delgroup">' +
      '<select id="dDelMode" class="del-select" title="删除粒度">' + modeOpts + '</select>' +
      '<button type="button" class="btn btn-danger" data-act="detail-delete">删除</button>' +
      '</span>' +
      '<button type="button" class="btn" data-act="detail-sync-xmp" title="把星级和保留标记写进 XMP，PS/Camera Raw 里可见">同步到 PS</button>' +
      '<button type="button" class="btn" data-act="detail-pull-xmp" title="整日期从 XMP 读回你在 Camera Raw / Bridge 里打的星级和绿标">从 PS 读回</button>' +
      '<button type="button" class="btn btn-accent" data-act="detail-ps-raw" title="用 Photoshop Camera Raw 打开 CR3（推荐）">PS 修图 RAW</button>' +
      '<button type="button" class="btn" data-act="detail-ps" title="用 Photoshop 打开 JPG">PS 打开 JPG</button>' +
      '<button type="button" class="btn" data-act="detail-dir">文件夹</button>' +
      '</div>';
  }

  function exifSection(p) {
    var ex = p.exif || {};
    // JPG 显示实际路径（清理后会是 新建文件夹/xxx.jpg）；CR3 只显示文件名
    var jpgPath = p.jpg ? String(p.jpg) : null;
    var cr3Name = p.cr3 ? String(p.cr3).split('/').pop() : null;
    return '<section class="d-sec"><h3>EXIF</h3>' + kvRows([
      ['ISO', ex.iso == null ? null : String(ex.iso)],
      ['光圈', fmtFnum(ex.fnum)],
      ['快门', fmtShutter(ex.et)],
      ['焦距', ex.fl == null ? null : (Number(ex.fl) + ' mm')],
      ['拍摄时间', ex.dt ? fmtDT(ex.dt) : null],
      ['JPG', jpgPath, jpgPath ? '' : 'bad', p.jpg || '（已无 JPG）'],
      ['CR3', cr3Name, cr3Name ? '' : 'bad', p.cr3 || '（已无 CR3）']
    ]) + '</section>';
  }

  function metricsSection(p) {
    var mt = p.metrics || {};
    var wc = num(mt.white_clip, 0);
    var wcc = num(mt.white_clip_c, 0);
    var bc = num(mt.black_clip, 0);
    var sharp = num(mt.acut_max, 0);
    var tex = num(mt.acut_tex, 0);
    var y = num(mt.y_mean, 0);
    return '<section class="d-sec"><h3>指标</h3>' + kvRows([
      ['平均亮度', mt.y_mean == null ? null : Number(mt.y_mean).toFixed(1), y && y < 60 ? 'bad' : (y > 200 ? 'bad' : '')],
      ['中位亮度', mt.y_med == null ? null : Number(mt.y_med).toFixed(1)],
      ['死白', mt.white_clip == null ? null : pct(wc, 2), wc >= 8 ? 'bad' : (wc >= 3 ? 'warn' : ''), '阈值：高光溢出 8%'],
      ['主体死白', mt.white_clip_c == null ? null : pct(wcc, 2), wcc >= 3 ? 'bad' : (wcc >= 1.5 ? 'warn' : ''), '阈值：主体过曝 3%'],
      ['死黑', mt.black_clip == null ? null : pct(bc, 2), bc >= 25 ? 'bad' : (bc >= 20 ? 'warn' : ''), '阈值：暗部死黑 25%'],
      ['锐度', mt.acut_max == null ? null : sharp.toFixed(2), sharp && sharp < 1.15 ? 'bad' : (sharp && sharp < 1.5 ? 'warn' : 'ok'), '阈值：低锐度 1.15'],
      ['纹理锐度', mt.acut_tex == null ? null : tex.toFixed(2)]
    ]) + '</section>';
  }

  function faceSection(p) {
    if (!p.face) return '';
    var f = p.face;
    var score = f.score == null ? null : Math.round(Number(f.score));
    var scoreCls = score == null ? '' : (score >= 80 ? 'ok' : (score >= 60 ? 'warn' : 'bad'));
    var eyes = f.eyes_open === true ? ['✓ 睁眼', 'ok'] : (f.eyes_open === false ? ['✗ 闭眼', 'bad'] : [null, '']);
    var rows = [
      ['人脸数', f.n == null ? null : String(f.n)],
      ['眼睛状态', eyes[0], eyes[1]],
      ['表情', f.expression || null],
      ['人脸清晰度', f.face_sharp == null ? null : Number(f.face_sharp).toFixed(2)],
      ['综合评分', score == null ? null : (score + ' / 100'), scoreCls]
    ];
    var sec = '<section class="d-sec"><h3>人脸评分</h3>' + kvRows(rows);
    if (f.note) sec += '<p class="d-note">' + esc(f.note) + '</p>';
    return sec + '</section>';
  }

  function burstSection(p) {
    var g = p._group;
    if (!g || g.photos.length < 2) return '';
    var html = '<section class="d-sec"><h3>连拍组 · ' + g.photos.length + ' 帧' +
      ' <span class="dim">组内锐度差 ' + (g.sharpSpread || 0).toFixed(1) + '%</span>' +
      (g.uniform ? ' <span class="dim">帧间过于相似</span>' : '') + '</h3><div class="d-burst">';
    g.photos.forEach(function (q) {
      html += '<button type="button" class="burst' + (q.id === p.id ? ' is-on' : '') +
        (q.id === g.bestId ? ' is-best' : '') + '" data-goto="' + esc(q.id) + '" title="' + esc(q.id) + '">' +
        '<img src="' + esc(thumbURL(q)) + '" alt="" loading="lazy" decoding="async">' +
        '<span class="burst-lbl">' + (q.id === g.bestId ? '★' : '') + esc(String(q.id).slice(-4)) + '</span></button>';
    });
    return html + '</div></section>';
  }

  function renderDetail(force) {
    if (!el.detailBody) return;
    var p = currentPhoto();
    if (!p) {
      el.detailTitle.textContent = '详情';
      el.detailBody.removeAttribute('data-id');
      el.detailBody.innerHTML = '<div class="d-empty">点一张照片查看详情</div>';
      return;
    }
    var same = el.detailBody.getAttribute('data-id') === p.id;
    if (same && !force) {
      var st = document.getElementById('dStatus');
      if (st) st.innerHTML = statusHTML(p);
      return;
    }
    el.detailTitle.textContent = p.id + (p.kind ? ' · ' + (KIND_LABELS[p.kind] || p.kind) : '');
    el.detailBody.setAttribute('data-id', p.id);
    el.detailBody.innerHTML =
      '<div class="d-prev" id="dPrev" title="点击放大">' +
      '<img src="' + esc(previewURL(p)) + '" alt="' + esc(p.id) + '" decoding="async">' +
      '<span class="d-prev-hint">点击放大</span></div>' +
      '<div id="dStatus">' + statusHTML(p) + '</div>' +
      actionsHTML() +
      exifSection(p) +
      metricsSection(p) +
      faceSection(p) +
      burstSection(p);
    el.detailBody.scrollTop = 0;
  }

  /* ---------------- 图片加载失败占位 ---------------- */

  function onResourceError(e) {
    var t = e.target;
    if (!t || t.tagName !== 'IMG') return;
    t.classList.add('noimg');
    if (t.id === 'lbImg') {
      el.lightbox.classList.add('is-fail');
      return;
    }
    var prev = t.closest('.d-prev');
    if (prev) {
      prev.classList.add('is-fail');
      if (!prev.querySelector('.prev-fail')) {
        var box = document.createElement('div');
        box.className = 'prev-fail';
        box.innerHTML = '<b>预览不可用</b>' +
          '<span>原图可能已被移动 / 删除（后端返回 410）</span>' +
          '<em>点此重试</em>';
        prev.appendChild(box);
      }
      return;
    }
    var th = t.closest('.c-thumb');
    if (th) {
      if (!th.querySelector('.thumb-fail')) {
        var s = document.createElement('span');
        s.className = 'thumb-fail';
        s.textContent = '无缩略图';
        th.appendChild(s);
      }
      return;
    }
    var burst = t.closest('.burst');
    if (burst) burst.classList.add('is-broken');
  }

  function retryPreview() {
    var p = currentPhoto();
    if (!p) return;
    var box = el.detailBody.querySelector('#dPrev');
    if (!box) return;
    var img = box.querySelector('img');
    var fail = box.querySelector('.prev-fail');
    if (fail && fail.parentNode) fail.parentNode.removeChild(fail);
    box.classList.remove('is-fail');
    if (img) {
      img.classList.remove('noimg');
      var src = previewURL(p);
      img.src = src + (src.indexOf('?') >= 0 ? '&' : '?') + '_r=' + Date.now();
    }
  }

  /* ---------------- 加载数据 ---------------- */

  async function loadDates(opts) {
    opts = opts || {};
    try {
      var data = await api('/api/dates');
      if (!data || !Array.isArray(data.dates)) throw new Error('响应缺少 dates 数组');
      state.dates = sortDates(data.dates);
      state.root = data.root || '';
      state.server = data.server || '';
      if (el.rootLabel) el.rootLabel.textContent = state.root || '本地照片筛选台';
      if (el.sideFoot) {
        el.sideFoot.textContent = (state.server ? state.server + ' · ' : '') +
          (state.dates.length ? state.dates.length + ' 个日期' : '');
        el.sideFoot.title = state.root || '';
      }
      renderDates();
      if (!state.dates.length) {
        state.date = null;
        state.photos = [];
        state.data = null;
        computeView();
        renderTabs();
        renderChips();
        renderSplit();
        renderDetail();
        updateIndexBtn();
        return;
      }
      if (!state.date || opts.auto) {
        var pick = null;
        for (var i = 0; i < state.dates.length; i++) {
          if (state.dates[i].indexed) { pick = state.dates[i]; break; }
        }
        if (!pick) pick = state.dates[0];
        if (pick && pick.date !== state.date) {
          await selectDate(pick.date);
        } else {
          updateIndexBtn();
        }
      } else {
        updateIndexBtn();
      }
    } catch (e) {
      if (el.dateList) el.dateList.innerHTML = '<div class="side-empty">日期列表加载失败</div>';
      if (el.sideFoot) el.sideFoot.textContent = '后端未连接';
      toast('加载日期列表失败：' + e.message, 'err');
    }
  }

  async function refreshDates() {
    try {
      var data = await api('/api/dates');
      if (!data || !Array.isArray(data.dates)) throw new Error('响应缺少 dates 数组');
      state.dates = sortDates(data.dates);
      state.root = data.root || state.root;
      state.server = data.server || state.server;
      if (el.rootLabel) el.rootLabel.textContent = state.root || '本地照片筛选台';
      if (el.sideFoot) el.sideFoot.textContent = (state.server ? state.server + ' · ' : '') + state.dates.length + ' 个日期';
      renderDates();
      return true;
    } catch (e) {
      toast('刷新日期列表失败：' + e.message, 'err');
      return false;
    }
  }

  async function selectDate(date) {
    if (!date) return;
    if (state.date === date && state.data && !state.loadErr) return;
    stopPolling();
    el.progress.hidden = true;
    if (el.retouchModal && !el.retouchModal.hidden) closeRetouch();
    state.date = date;
    state.selected.clear();
    state.cursor = -1;
    state.lastClick = -1;
    state.data = null;
    state.photos = [];
    state.byId = new Map();
    state.groupOf = new Map();
    state.groupList = [];
    state.filtered = [];
    state.groupBlocks = [];
    state.singles = [];
    state.view = [];
    state.serverBuckets = null;
    state.bucketsDirty = false;
    renderDates();
    renderSplit();
    renderDetail();
    updateActionBar();
    updateIndexBtn();
    await loadPhotos(date);
    publishPreviewCursor();
  }

  async function loadPhotos(date, opts) {
    opts = opts || {};
    var seq = ++state.seq;
    var keepIds = opts.silent ? new Set(state.selected) : null;
    var curPhoto = opts.silent ? currentPhoto() : null;
    var cursorId = curPhoto ? curPhoto.id : null;

    state.loading = true;
    state.loadErr = null;
    state.photos = [];
    state.filtered = [];
    state.groupBlocks = [];
    state.singles = [];
    state.view = [];
    renderSplit();

    // 未索引日期：不请求 /api/photos，直接给「点索引」引导（避免把 404 当加载失败）
    var entry = null;
    for (var ei = 0; ei < state.dates.length; ei++) {
      if (state.dates[ei].date === date) { entry = state.dates[ei]; break; }
    }
    if (entry && !entry.indexed) {
      state.loading = false;
      state.cursor = -1;
      renderSplit();
      renderTabs();
      renderChips();
      renderDetail();
      updateIndexBtn();
      return;
    }

    try {
      var data = await api('/api/photos?date=' + encodeURIComponent(date));
      if (seq !== state.seq || state.date !== date) return;
      state.data = data || {};
      state.photos = Array.isArray(state.data.photos) ? state.data.photos : [];
      state.serverBuckets = (state.data.buckets && typeof state.data.buckets === 'object') ? state.data.buckets : null;
      state.bucketsDirty = false;
      state.loading = false;
      indexPhotos();

      // 侧栏「建议删 N」
      var dc = localBucketCounts();
      for (var di = 0; di < state.dates.length; di++) {
        if (state.dates[di].date === date) { state.dates[di]._deleteCount = dc['delete']; break; }
      }
      renderDates();

      if (keepIds) {
        var alive = new Set();
        for (var i = 0; i < state.photos.length; i++) alive.add(state.photos[i].id);
        var next = new Set();
        keepIds.forEach(function (id) { if (alive.has(id)) next.add(id); });
        state.selected = next;
      } else {
        state.selected.clear();
      }

      chooseDefaultBucket();
      computeView();
      renderTabs();
      renderChips();
      renderSplit();

      if (cursorId) {
        var idx = state.indexById.has(cursorId) ? state.indexById.get(cursorId) : -1;
        state.cursor = idx >= 0 ? idx : (state.view.length ? 0 : -1);
      } else {
        state.cursor = state.view.length ? 0 : -1;
      }
      paintCursor(false);
      renderDetail(true);
      updateIndexBtn();
    } catch (e) {
      if (seq !== state.seq) return;
      state.loading = false;
      state.loadErr = e.message;
      state.data = null;
      state.photos = [];
      state.filtered = [];
      state.groupBlocks = [];
      state.singles = [];
      state.view = [];
      state.cursor = -1;
      renderSplit();
      renderTabs();
      renderChips();
      renderDetail();
      updateIndexBtn();
      toast('加载照片失败（' + date + '）：' + e.message, 'err');
    }
  }

  function updateIndexBtn() {
    if (!el.indexBtn) return;
    if (state.job) {
      el.indexBtn.disabled = true;
      el.indexBtn.textContent = '分析中…';
      return;
    }
    el.indexBtn.disabled = !state.date;
    el.indexBtn.textContent = '分析本日期';
    el.indexBtn.title = state.date
      ? ('分析本日期：第一次打开这个日期需要分析照片（生成缩略图、打分、分类、人脸评分）。分析过的日期再次打开不用重复。Alt+点击 = 强制重建')
      : '先选一个日期';
  }

  /* ---------------- 索引任务 ---------------- */

  function setProgress(j) {
    var pct = clamp(num(j && j.pct, 0), 0, 100);
    if (el.progressFill) el.progressFill.style.width = pct.toFixed(1) + '%';
    var stageCode = (j && j.stage) || 'queued';
    var stage = STAGE_LABELS[stageCode] || stageCode;
    var msg = (j && j.message) ? String(j.message) : '';
    var eta = (j && j.eta_s) ? ' · 约剩 ' + fmtEta(j.eta_s) : '';
    var pctText = Math.round(pct) + '%';
    var text;
    if (msg && (msg.indexOf(stage) === 0 || msg.indexOf(stageCode) === 0)) {
      text = msg + ' · ' + pctText + eta;
    } else {
      text = stage + ' ' + pctText + (msg ? ' · ' + msg : '') + eta;
    }
    if (el.progressText) el.progressText.textContent = text;
  }

  async function startIndex(force) {
    if (!state.date) { toast('先选一个日期', 'warn'); return; }
    if (state.job) { toast('已有索引任务在跑，等它结束', 'warn'); return; }
    el.indexBtn.disabled = true;
    el.indexBtn.textContent = '启动中…';
    try {
      var res = await api('/api/index', { method: 'POST', body: { date: state.date, force: !!force } });
      var jobId = res && (res.job_id || res.id);
      if (!jobId) throw new Error('后端没有返回 job_id');
      toast('已启动索引：' + state.date, 'ok');
      pollJob(jobId);
    } catch (e) {
      el.indexBtn.disabled = false;
      el.indexBtn.textContent = '索引本日期';
      toast('启动索引失败：' + e.message, 'err');
    }
  }

  function pollJob(id) {
    stopPolling();
    state.job = { id: id, timer: null, fails: 0 };
    updateIndexBtn();
    el.progress.hidden = false;
    el.progress.classList.remove('is-error');
    setProgress({ pct: 0, stage: 'queued' });

    var tick = async function () {
      if (!state.job || state.job.id !== id) return;
      try {
        var j = await api('/api/job?id=' + encodeURIComponent(id));
        if (!state.job || state.job.id !== id) return;
        state.job.fails = 0;
        el.progress.classList.remove('is-error');
        setProgress(j);
        var st = j && j.state;
        if (st === 'done') {
          el.progressFill.style.width = '100%';
          el.progressText.textContent = '索引完成';
          stopPolling();
          el.progress.hidden = false;
          toast('索引完成：' + state.date, 'ok');
          await refreshDates();
          await loadPhotos(state.date, { silent: true });
          setTimeout(function () { if (!state.job) el.progress.hidden = true; }, 2500);
        } else if (st === 'error') {
          el.progress.classList.add('is-error');
          el.progressText.textContent = '索引失败：' + ((j && j.error) || '未知错误');
          stopPolling();
          el.progress.hidden = false;
          toast('索引失败：' + ((j && j.error) || '未知错误'), 'err');
          await refreshDates();
        } else {
          state.job.timer = setTimeout(tick, POLL_MS);
        }
      } catch (e) {
        if (!state.job || state.job.id !== id) return;
        state.job.fails++;
        if (state.job.fails >= POLL_MAX_FAILS) {
          stopPolling();
          toast('索引进度轮询失败（已停止）：' + e.message, 'err');
          return;
        }
        state.job.timer = setTimeout(tick, POLL_RETRY_MS);
      }
    };
    tick();
  }

  function stopPolling() {
    if (state.job && state.job.timer) clearTimeout(state.job.timer);
    state.job = null;
    updateIndexBtn();
  }

  /* ---------------- 操作 ---------------- */

  function applyLocal(action, ids, arg) {
    var set = new Set(ids);
    state.photos.forEach(function (p) {
      if (!set.has(p.id)) return;
      if (action === 'keep') { p.user.keep = true; }
      else if (action === 'unkeep') { p.user.keep = false; }
      else if (action === 'rate') {
        p.user.rating = clamp(num(arg, 0), 0, 5);
        // 在 photoshelf 里手动打星后，来源就不再是 PS 的 XMP 了
        if (p.user.rating_src === 'xmp') p.user.rating_src = 'user';
      }
      else if (action === 'move_special') {
        p.special = arg || 'manual';
        p.user.keep = true;
      }
    });
  }

  // opts: {confirm: bool}；delete 还会带 arg（删除粒度，v1.1 B）
  async function runAction(action, ids, arg, opts) {
    opts = opts || {};
    if (!state.date) { toast('先选一个日期', 'warn'); return null; }
    if (!ids || !ids.length) { toast('没有选中照片', 'warn'); return null; }
    var body = { date: state.date, ids: ids.slice(), action: action };
    if (arg !== undefined) body.arg = arg;
    if (opts.confirm) body.confirm = true;
    var label = ACTION_LABELS[action] || action;
    var res;
    try {
      res = await api('/api/action', { method: 'POST', body: body });
    } catch (e) {
      toast('「' + label + '」失败：' + e.message, 'err');
      return null;
    }
    var failed = (res && Array.isArray(res.failed)) ? res.failed : [];
    var failedIds = new Set(failed.map(function (f) { return f && f.id; }));
    var affected = (res && Array.isArray(res.affected))
      ? res.affected.filter(function (id) { return !failedIds.has(id); })
      : ids.filter(function (id) { return !failedIds.has(id); });
    var msg = (res && res.message) ? res.message : (label + '：' + affected.length + ' 张');
    if (failed.length) {
      var detail = failed.slice(0, 3).map(function (f) {
        return (f && f.id ? f.id : '?') + (f && f.error ? '（' + f.error + '）' : '');
      }).join('；');
      toast(msg + '；失败 ' + failed.length + ' 张：' + detail, 'warn');
    } else {
      toast(msg, action === 'delete' ? 'warn' : 'ok');
    }
    if (affected.length) applyLocal(action, affected, arg);
    return { res: res, affected: affected, failed: failed };
  }

  function askDelete(ids) {
    var list = (ids && ids.length) ? ids : targetIds();
    if (!list.length) { toast('没有选中照片', 'warn'); return; }
    var mode = state.deleteMode;
    if (!window.confirm(deleteConfirmText(list.length, mode))) return;
    deletePhotos(list, mode);
  }

  async function deletePhotos(ids, mode) {
    var r = await runAction('delete', ids, mode, { confirm: true });
    if (!r || !r.affected.length) return;
    state.bucketsDirty = true;

    if (mode === 'both') {
      // 两种文件都没了 → 从列表移除
      var gone = new Set(r.affected);
      var curId = currentPhoto() ? currentPhoto().id : null;
      state.photos = state.photos.filter(function (p) { return !gone.has(p.id); });
      gone.forEach(function (id) { state.selected.delete(id); });
      indexPhotos();
      chooseDefaultBucket();
      computeView();
      renderTabs();
      renderChips();
      renderSplit();
      if (curId) {
        var idx = state.indexById.has(curId) ? state.indexById.get(curId) : -1;
        state.cursor = idx >= 0 ? idx : clamp(state.cursor, -1, state.view.length - 1);
      } else {
        state.cursor = state.view.length ? 0 : -1;
      }
      paintCursor(false);
    } else {
      // 只删一半：照片仍在索引里，仅提示 + 刷新侧栏
      refreshDates();
      paintSelection();
    }
    refreshDates();
  }

  function moveSpecial(kind) {
    var ids = targetIds();
    if (!ids.length) { toast('没有选中照片', 'warn'); return; }
    var label = SPECIAL_LABELS[kind] || kind;
    var msg = '把 ' + ids.length + ' 张移到 _素材\\' + label + '\\ ？\n\n· JPG 和对应 CR3 一起移动\n· 标记为素材，不再逐张评分';
    if (!window.confirm(msg)) return;
    runAction('move_special', ids, kind, { confirm: true }).then(function (r) {
      if (!r) return;
      state.bucketsDirty = true;
      refreshDates();
      loadPhotos(state.date, { silent: true });
    });
  }

  function targetIds() {
    if (state.selected.size) return Array.from(state.selected);
    var p = currentPhoto();
    return p ? [p.id] : [];
  }

  function keepTargets() {
    var ids = targetIds();
    if (!ids.length) { toast('没有选中照片', 'warn'); return; }
    runAction('keep', ids).then(function (r) {
      if (!r) return;
      paintSelection();
      refreshCardStates();
      renderDetail(true);
      renderChips();
    });
  }

  function unkeepTargets() {
    var ids = targetIds();
    if (!ids.length) { toast('没有选中照片', 'warn'); return; }
    runAction('unkeep', ids).then(function (r) {
      if (!r) return;
      paintSelection();
      refreshCardStates();
      renderDetail(true);
      renderChips();
    });
  }

  function openWith(action) {
    var ids = targetIds();
    if (!ids.length) { toast('没有选中照片', 'warn'); return; }
    runAction(action, ids);
  }

  // 同步到 PS：把星级 / 保留标记写进 CR3 的 XMP sidecar（后端已有自动同步，这里用于批量补历史 / 重试）
  function syncToPs(ids) {
    var list = (ids && ids.length) ? ids.slice() : targetIds();
    if (!list.length) { toast('先选中照片', 'warn'); return; }
    var busy = el.abSync && el.abSync.getAttribute('data-busy') === '1';
    if (busy) return;
    var btn = null;
    if (el.abSync) { btn = el.abSync; btn.setAttribute('data-busy', '1'); btn.disabled = true; btn.textContent = '同步中…'; }
    runAction('sync_xmp', list).then(function (r) {
      if (el.abSync) {
        el.abSync.removeAttribute('data-busy');
        el.abSync.textContent = '同步到 PS';
        updateActionBar();
      }
      return r;
    });
  }

  // 5★ 批量送 PS：把整个日期里打满 5 星的 CR3 一次性交给 Photoshop（自动进 Camera Raw）
  // 有选中就只在选中里挑，没选中就看整个日期；一次最多开 12 个（后端限制）
  function fiveStarToPs() {
    if (!state.date) { toast('先选一个日期', 'warn'); return; }
    var btn = el.abFiveStar;
    if (btn && btn.getAttribute('data-busy') === '1') return;
    var ids = state.selected.size ? Array.from(state.selected) : null;
    var body = { date: state.date, action: 'ps_five_star' };
    if (ids) body.ids = ids;
    if (btn) { btn.setAttribute('data-busy', '1'); btn.disabled = true; btn.textContent = '送 PS 中…'; }
    var restore = function () {
      if (btn) { btn.removeAttribute('data-busy'); btn.disabled = false; btn.textContent = '5★ → PS 批量'; }
      updateActionBar();
    };
    api('/api/action', { method: 'POST', body: body }).then(function (r) {
      restore();
      var msg = (r && r.message) ? r.message : '已送出';
      var warn = /没有|没找到/.test(msg);
      toast(msg, warn ? 'warn' : 'ok', warn ? 4200 : 3000);
    }).catch(function (e) {
      restore();
      toast('5★ 送 PS 失败：' + e.message, 'err');
    });
  }

  // 从 PS 读回：把 CR3 XMP sidecar 里的星级 / 绿标读回索引（只写索引，不动照片文件）
  // opts.wholeDate=true → 整日期（不带 ids）；否则有选中就只读选中的，没选中回落到整日期
  function pullFromPs(opts) {
    opts = opts || {};
    if (!state.date) { toast('先选一个日期', 'warn'); return; }
    var ids = null;
    if (!opts.wholeDate && state.selected.size) ids = Array.from(state.selected);
    var busy = (el.abPull && el.abPull.getAttribute('data-busy') === '1') ||
      (el.detailBody && el.detailBody.getAttribute('data-pull-busy') === '1');
    if (busy) return;

    var started = Date.now();
    if (el.abPull) {
      el.abPull.setAttribute('data-busy', '1');
      el.abPull.disabled = true;
      el.abPull.textContent = '读回中…';
    }
    el.detailBody.setAttribute('data-pull-busy', '1');

    var body = { date: state.date, action: 'pull_xmp' };
    if (ids && ids.length) body.ids = ids;

    var restore = function () {
      if (el.abPull) {
        el.abPull.removeAttribute('data-busy');
        el.abPull.textContent = '从 PS 读回';
        updateActionBar();
      }
      el.detailBody.removeAttribute('data-pull-busy');
    };

    api('/api/action', { method: 'POST', body: body }).then(function (res) {
      var failed = (res && Array.isArray(res.failed)) ? res.failed : [];
      var msg = (res && res.message) ? res.message : '已从 XMP 读回';
      if (failed.length) {
        var detail = failed.slice(0, 3).map(function (f) {
          return (f && f.id ? f.id : '?') + (f && f.error ? '（' + f.error + '）' : '');
        }).join('；');
        toast(msg + '；失败 ' + failed.length + ' 张：' + detail, 'warn');
      } else {
        toast(msg, 'ok');
      }
      // 星级 / 保留可能变了 → 重新拉照片（保留选中与光标），侧栏也刷一次
      return loadPhotos(state.date, { silent: true }).then(function () { refreshDates(); });
    }).catch(function (e) {
      toast('「从 PS 读回」失败：' + (e && e.message ? e.message : e), 'err');
    }).then(function () {
      // 极快返回时也别让「读回中…」闪一下就没
      var wait = 300 - (Date.now() - started);
      if (wait > 0) setTimeout(restore, wait); else restore();
    });
  }

  // 当前是否选了星级类芯片
  function hasRatingFilter() {
    return state.filters.has('star3') || state.filters.has('star4') ||
      state.filters.has('star5') || state.filters.has('unrated');
  }

  function ratePhoto(id, n, advance) {
    runAction('rate', [id], n).then(function (r) {
      if (!r) return;
      if (hasRatingFilter()) {
        // 星级筛选生效：被筛掉的卡片要消失、新满足的卡片要出现 → 整表重绘
        applyFilterChange();
      } else {
        paintSelection();
        refreshCardStates();
        renderChips();       // 星级计数会变
        renderDetail(true);
      }
      publishPreviewCursor();       // 星级变了也同步给副屏
      if (advance) moveCursor(1);   // 像 Lightroom：打完星跳到下一张
    });
  }

  // 数字键打星：只作用于光标那张（有选中也如此），打完自动前进
  function rateCursorAndAdvance(n) {
    var p = currentPhoto();
    if (!p) return;
    ratePhoto(p.id, n, true);
  }

  /* ---------------- 选择与光标 ---------------- */

  function setCursor(i, scroll) {
    if (!state.view.length) return;
    state.cursor = clamp(i, 0, state.view.length - 1);
    paintCursor(scroll !== false);
  }

  function moveCursor(delta, extend) {
    if (!state.view.length) return;
    var i;
    if (state.cursor < 0) i = delta > 0 ? 0 : state.view.length - 1;
    else i = clamp(state.cursor + delta, 0, state.view.length - 1);
    state.cursor = i;
    if (extend) {
      var p = state.view[i];
      if (p) state.selected.add(p.id);
    }
    paintSelection();
    paintCursor(true);
  }

  function toggleSelectAtCursor() {
    var p = currentPhoto();
    if (!p) return;
    if (state.selected.has(p.id)) state.selected.delete(p.id);
    else state.selected.add(p.id);
    paintSelection();
  }

  function selectAll() {
    for (var i = 0; i < state.view.length; i++) state.selected.add(state.view[i].id);
    paintSelection();
    toast('已全选 ' + state.view.length + ' 张（' + (BUCKET_LABEL[state.bucket] || '') + '桶）', 'info', 2500);
  }

  function invertSelection() {
    var next = new Set();
    for (var i = 0; i < state.view.length; i++) {
      if (!state.selected.has(state.view[i].id)) next.add(state.view[i].id);
    }
    state.selected = next;
    paintSelection();
    toast('已反选，当前选中 ' + state.selected.size + ' 张', 'info', 2500);
  }

  function clearSelection() {
    state.selected.clear();
    paintSelection();
  }

  function selectGroup(gid) {
    // data-* 属性拿到的是字符串，group id 是数字，两种都试
    var g = state.groupOf.get(gid);
    if (!g) g = state.groupOf.get(Number(gid));
    if (!g) return;
    var n = 0;
    g.photos.forEach(function (p) {
      if (state.indexById.has(p.id)) { state.selected.add(p.id); n++; }
    });
    paintSelection();
    toast('已选中本组 ' + n + ' 张', 'info', 2000);
  }

  /* ---------------- 灯箱 ---------------- */

  function openLightbox() {
    var p = currentPhoto();
    if (!p) return;
    el.lightbox.hidden = false;
    document.body.classList.add('lb-open');
    updateLightbox(p);
  }

  function updateLightbox(p) {
    if (!p) return;
    if (el.lbImg) el.lbImg.src = previewURL(p);
    if (el.lbName) {
      el.lbName.textContent = p.id +
        '  (' + (state.cursor + 1) + '/' + state.view.length + ')' +
        (p.kind ? ' · ' + (KIND_LABELS[p.kind] || p.kind) : '');
    }
  }

  function closeLightbox() {
    el.lightbox.hidden = true;
    document.body.classList.remove('lb-open');
  }

  function setDetailOpen(open) {
    state.detailOpen = !!open;
    el.detail.classList.toggle('is-open', state.detailOpen);
    el.detailToggleBtn.classList.toggle('is-on', state.detailOpen);
  }

  function openHelp() { el.helpModal.hidden = false; }
  function closeHelp() { el.helpModal.hidden = true; }

  /* ---------------- 清理临时 JPG（jpg导出 里已被精修覆盖的） ---------------- */

  var retouch = { data: null, dirs: [], busy: false, saving: false, timer: 0, loading: false, error: null };

  function openRetouch() {
    if (!state.date) { toast('先选一个日期', 'warn'); return; }
    el.retouchModal.hidden = false;
    retouch.data = null;
    retouch.error = null;
    retouch.dirs = [];
    renderRetouch();
    loadRetouch(true);
  }

  function closeRetouch() {
    if (retouch.timer) { clearTimeout(retouch.timer); retouch.timer = 0; }
    retouch.busy = false;
    if (el.retouchModal) el.retouchModal.hidden = true;
  }

  async function loadRetouch(initial) {
    if (!state.date) return;
    retouch.loading = true;
    retouch.error = null;
    renderRetouch();
    try {
      var res = await api('/api/retouch?date=' + encodeURIComponent(state.date));
      retouch.data = res;
      if (initial) retouch.dirs = Array.isArray(res.dirs) ? res.dirs.slice() : [];
    } catch (e) {
      retouch.error = e.message || '读取失败';
    }
    retouch.loading = false;
    renderRetouch();
  }

  function retouchPicked(name) { return retouch.dirs.indexOf(name) >= 0; }

  function renderRetouch() {
    if (!el.retouchList || !el.retouchStats) return;
    var d = retouch.data;
    var busy = retouch.busy;
    var locked = busy || retouch.loading;

    var list;
    if (retouch.error) {
      list = '<div class="rtm-empty bad">读取失败：' + esc(retouch.error) + '</div>';
    } else if (!d) {
      list = '<div class="rtm-empty">读取中…</div>';
    } else if (!d.candidates || !d.candidates.length) {
      list = '<div class="rtm-empty">这个日期里没有找到带 JPG 的子文件夹。</div>';
    } else {
      list = '';
      d.candidates.forEach(function (c) {
        var on = retouchPicked(c.name);
        list += '<label class="rtm-item' + (on ? ' is-on' : '') + '">' +
          '<input type="checkbox" data-dir="' + esc(c.name) + '"' + (on ? ' checked' : '') +
          (locked ? ' disabled' : '') + '>' +
          '<span class="rtm-name">' + esc(c.name) + '</span>' +
          '<span class="rtm-n">' + num(c.jpg, 0) + ' 张 JPG</span></label>';
      });
    }
    el.retouchList.innerHTML = list;

    var covered = d ? num(d.covered_count, 0) : 0;
    var hint = '';
    if (retouch.error) hint = '拿不到统计，确认后端已重启后再试。';
    else if (!d) hint = '';
    else if (!retouch.dirs.length) hint = '先勾选修图文件夹';
    else if (!covered) hint = '勾选的文件夹里没有能和 jpg导出 对上的 JPG（可能是命名/来源不同）';
    else hint = '只删除 jpg导出 里已经有精修版的那 ' + covered + ' 个临时 JPG，其余保留。';

    el.retouchStats.innerHTML = d ? (
      '<div class="rtm-big"><b>' + covered + '</b> 张可清理</div>' +
      '<div class="rtm-rows">' +
      '<div><span>jpg导出</span><i>共 ' + num(d.export_total, 0) + ' 张 → 清理后剩 <b>' + num(d.remaining, 0) + '</b> 张</i></div>' +
      '<div><span>未对上</span><i>' + num(d.unmatched_count, 0) + ' 张<i class="rtm-note">（修图目录有、jpg导出 没有）</i></i></div>' +
      '<div><span>CR3</span><i>' + num(d.cr3, 0) + ' 张<i class="rtm-note">（保留，不会被删）</i></i></div>' +
      '</div>') : '<div class="rtm-empty">读取中…</div>';

    el.retouchHint.textContent = hint;
    el.retouchHint.hidden = !hint;
    var canGo = !!d && !locked && covered > 0;
    el.retouchGo.disabled = !canGo;
    el.retouchGo.textContent = busy ? '清理中…' : ('删掉这 ' + covered + ' 张');
    if (el.retouchCancel) el.retouchCancel.disabled = busy;
  }

  function onRetouchToggle(name, on) {
    if (on) { if (!retouchPicked(name)) retouch.dirs.push(name); }
    else retouch.dirs = retouch.dirs.filter(function (x) { return x !== name; });
    renderRetouch();
    if (retouch.timer) clearTimeout(retouch.timer);
    retouch.timer = setTimeout(async function () {
      retouch.timer = 0;
      if (!state.date) return;
      retouch.saving = true;
      try {
        await api('/api/retouch', { method: 'POST', body: { date: state.date, dirs: retouch.dirs.slice() } });
      } catch (e) {
        toast('保存选择失败：' + e.message, 'warn');
      }
      retouch.saving = false;
      await loadRetouch(false);
    }, 300);
  }

  async function cleanJpgExport() {
    if (!state.date || !retouch.data || retouch.busy) return;
    var covered = num(retouch.data.covered_count, 0);
    if (!covered) return;
    var ok = window.confirm('jpg导出 里的 ' + covered + ' 个临时 JPG 会进回收站（可还原），CR3 和修图文件夹不受影响。继续？');
    if (!ok) return;
    retouch.busy = true;
    renderRetouch();
    try {
      var res = await api('/api/action', { method: 'POST', body: { date: state.date, action: 'clean_jpg_export', confirm: true } });
      toast((res && res.message) ? res.message : ('已清理 ' + covered + ' 张临时 JPG'), 'ok');
      retouch.busy = false;
      closeRetouch();
      await loadPhotos(state.date, { silent: true });
      refreshDates();
    } catch (e) {
      retouch.busy = false;
      renderRetouch();
      toast('清理失败：' + e.message, 'warn');
    }
  }

  /* ---------------- 事件 ---------------- */

  function bindEvents() {
    // 一级桶 tab
    el.bucketTabs.addEventListener('click', function (e) {
      var btn = e.target.closest('.tab');
      if (!btn) return;
      var key = btn.getAttribute('data-bucket');
      if (!key || key === state.bucket) return;
      state.bucket = key;
      state.selected.clear();
      state.cursor = -1;
      state.lastClick = -1;
      computeView();
      renderTabs();
      renderChips();
      renderSplit();
      state.cursor = state.view.length ? 0 : -1;
      paintCursor(false);
      renderDetail(true);
      if (el.splitScroll) el.splitScroll.scrollTop = 0;
    });

    // 日期
    el.dateList.addEventListener('click', function (e) {
      var btn = e.target.closest('.date-item');
      if (!btn) return;
      var date = btn.getAttribute('data-date');
      if (date && date !== state.date) selectDate(date);
    });

    el.refreshDatesBtn.addEventListener('click', function () {
      refreshDates().then(function (ok) { if (ok) toast('日期列表已刷新', 'ok', 2000); });
    });

    // 桶内筛选芯片


    // 搜索
    var searchTimer = null;
    el.searchInput.addEventListener('input', function () {
      clearTimeout(searchTimer);
      var v = el.searchInput.value;
      searchTimer = setTimeout(function () {
        state.query = v;
        applyFilterChange();
      }, 120);
    });
    el.searchInput.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        el.searchInput.value = '';
        state.query = '';
        applyFilterChange();
        el.searchInput.blur();
        e.stopPropagation();
      } else if (e.key === 'Enter') {
        el.searchInput.blur();
        e.stopPropagation();
      }
    });

    // 排序
    el.sortSelect.addEventListener('change', function () {
      state.sort = el.sortSelect.value;
      applyFilterChange();
    });

    // 字号档位
    if (el.fontCtl) {
      el.fontCtl.addEventListener('click', function (e) {
        var btn = e.target.closest('.fc-btn');
        if (!btn) return;
        var level = btn.getAttribute('data-fs');
        if (!level || level === state.fontLevel) return;
        setFontLevel(level);
        toast('界面字号：' + FS_LEVELS[level].label, 'info', 1600);
      });
    }

    // 索引
    el.indexBtn.addEventListener('click', function (e) { startIndex(e.altKey); });

    // 工具栏
    el.selectAllBtn.addEventListener('click', selectAll);
    el.invertBtn.addEventListener('click', invertSelection);
    el.clearSelBtn.addEventListener('click', clearSelection);
    el.detailToggleBtn.addEventListener('click', function () { setDetailOpen(!state.detailOpen); });
    el.detailCloseBtn.addEventListener('click', function () { setDetailOpen(false); });

    // 左栏：全选本组
    el.groupsBody.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-selgroup]');
      if (!btn) return;
      e.stopPropagation();
      selectGroup(btn.getAttribute('data-selgroup'));
    });

    // 卡片：单击选中 / Shift 连选 / 双击放大
    el.splitScroll.addEventListener('click', function (e) {
      // 卡片上的星星：打星，不触发选中/光标切换
      var star = e.target.closest('.c-star');
      if (star) {
        e.preventDefault();
        e.stopPropagation();
        var sc = star.closest('.card');
        if (!sc) return;
        var sp = state.view[num(sc.getAttribute('data-i'), -1)];
        if (!sp) return;
        var n = num(star.getAttribute('data-rate'), 0);
        var cur = ratingOf(sp);
        ratePhoto(sp.id, cur === n ? 0 : n, false);   // 同星再点 = 取消
        return;
      }
      var sel = e.target.closest('[data-selgroup]');
      if (sel) { selectGroup(sel.getAttribute('data-selgroup')); return; }
      var card = e.target.closest('.card');
      if (!card) return;
      onCardClick(num(card.getAttribute('data-i'), -1), e);
    });
    // hover 到第 N 颗时，它和左边几颗一起变亮（Lightroom 手感）
    el.splitScroll.addEventListener('mouseover', function (e) {
      var star = e.target.closest('.c-star');
      if (!star) return;
      var box = star.closest('.c-stars');
      if (box) box.setAttribute('data-hover', star.getAttribute('data-rate'));
    });
    el.splitScroll.addEventListener('mouseout', function (e) {
      var star = e.target.closest('.c-star');
      if (!star) return;
      var box = star.closest('.c-stars');
      var to = e.relatedTarget;
      if (box && to && box.contains(to)) return;
      if (box) box.removeAttribute('data-hover');
    });
    el.splitScroll.addEventListener('dblclick', function (e) {
      if (e.target.closest('.c-star')) { e.preventDefault(); return; }   // 星星双击不算放大
      var card = e.target.closest('.card');
      if (!card) return;
      setCursor(num(card.getAttribute('data-i'), -1), false);
      openLightbox();
    });

    // 空状态按钮
    el.gridEmpty.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-empty]');
      if (!btn) return;
      var what = btn.getAttribute('data-empty');
      if (what === 'index') startIndex(false);
      else if (what === 'retry') loadPhotos(state.date);
      else if (what === 'clearfilter') {
        state.filters.clear();
        state.query = '';
        if (el.searchInput) el.searchInput.value = '';
        applyFilterChange();
      } else if (what === 'firstBucket') {
        state.bucket = 'landscape';
        computeView();
        renderTabs();
        renderChips();
        renderSplit();
        state.cursor = state.view.length ? 0 : -1;
        paintCursor(false);
      }
    });

    // 底部操作条
    el.abBtns.addEventListener('click', function (e) {
      var modeBtn = e.target.closest('.seg-btn');
      if (modeBtn) { setDeleteMode(modeBtn.getAttribute('data-mode')); return; }
      var btn = e.target.closest('button[data-act]');
      if (!btn) return;
      handleAction(btn.getAttribute('data-act'));
    });
    if (el.abMoreBtn) {
      el.abMoreBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        setAbMenu(!!el.abMenu.hidden);
      });
    }
    if (el.abMenu) {
      el.abMenu.addEventListener('click', function (e) {
        var btn = e.target.closest('button[data-act]');
        if (!btn) return;
        setAbMenu(false);
        handleAction(btn.getAttribute('data-act'));
      });
    }
    // 滚轮/缩放导致按钮移动时直接关掉菜单（比重新定位更稳）
    window.addEventListener('scroll', function () {
      if (el.abMenu && !el.abMenu.hidden) setAbMenu(false);
    }, true);
    window.addEventListener('resize', function () {
      if (el.abMenu && !el.abMenu.hidden) setAbMenu(false);
    });

    // 芯片：常用 + 「更多筛选」菜单
    el.chips.addEventListener('click', onChipClick);
    if (el.chipMoreBtn) {
      el.chipMoreBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        setChipMenu(!!el.chipMenu.hidden);
      });
    }
    if (el.chipMenu) el.chipMenu.addEventListener('click', onChipClick);

    // 点空白处关掉下拉（点芯片/菜单项本身不算空白——菜单重绘后节点已脱离，closest 只能命中自身）
    document.addEventListener('click', function (e) {
      var t = e.target;
      if (el.abMenu && !el.abMenu.hidden && !t.closest('#abMore') && !t.closest('.ab-menu')) setAbMenu(false);
      if (el.chipMenu && !el.chipMenu.hidden && !t.closest('#chipMore') && !t.closest('.chip')) setChipMenu(false);
    });

    // 详情面板
    el.detailBody.addEventListener('click', function (e) {
      if (e.target.closest('.prev-fail')) { retryPreview(); return; }
      var star = e.target.closest('[data-rate]');
      if (star) {
        var p = currentPhoto();
        if (p) ratePhoto(p.id, num(star.getAttribute('data-rate'), 0));
        return;
      }
      var goto = e.target.closest('[data-goto]');
      if (goto) {
        var id = goto.getAttribute('data-goto');
        if (state.indexById.has(id)) setCursor(state.indexById.get(id), true);
        return;
      }
      var act = e.target.closest('[data-act]');
      if (act) { handleAction(act.getAttribute('data-act'), true); return; }
      var prevBox = e.target.closest('#dPrev');
      if (prevBox && !prevBox.classList.contains('is-fail')) openLightbox();
    });
    el.detailBody.addEventListener('change', function (e) {
      if (e.target && e.target.id === 'dDelMode') setDeleteMode(e.target.value);
    });

    // 灯箱
    el.lightbox.addEventListener('click', function (e) {
      if (e.target === el.lbImg) return;
      closeLightbox();
    });

    // 帮助
    if (el.multiBtn) {
      el.multiBtn.addEventListener('click', function () { setMulti(!state.multi); });
    }
    if (el.castBtn) {
      el.castBtn.addEventListener('click', openCast);
      updateCastBtn();
    }
    if (el.retouchBtn) el.retouchBtn.addEventListener('click', openRetouch);
    if (el.filmCancel) el.filmCancel.addEventListener('click', closeFilm);
    if (el.filmGo) el.filmGo.addEventListener('click', runFilm);
    if (el.filmModal) el.filmModal.addEventListener('click', function (e) { if (e.target === el.filmModal) closeFilm(); });
    if (el.retouchCancel) el.retouchCancel.addEventListener('click', closeRetouch);
    if (el.retouchGo) el.retouchGo.addEventListener('click', cleanJpgExport);
    if (el.retouchModal) {
      el.retouchModal.addEventListener('click', function (e) { if (e.target === el.retouchModal) closeRetouch(); });
      el.retouchModal.addEventListener('change', function (e) {
        var cb = e.target.closest ? e.target.closest('input[data-dir]') : null;
        if (!cb) return;
        onRetouchToggle(cb.getAttribute('data-dir'), cb.checked);
      });
    }
    el.helpBtn.addEventListener('click', openHelp);
    el.helpCloseBtn.addEventListener('click', closeHelp);
    el.helpModal.addEventListener('click', function (e) { if (e.target === el.helpModal) closeHelp(); });

    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('error', onResourceError, true);
  }

  function applyFilterChange() {
    var curId = currentPhoto() ? currentPhoto().id : null;
    computeView();
    renderChips();
    renderSplit();
    if (curId && state.indexById.has(curId)) {
      state.cursor = state.indexById.get(curId);
    } else {
      state.cursor = state.view.length ? 0 : -1;
    }
    paintCursor(false);
    renderDetail();
  }

  function onCardClick(i, e) {
    var p = state.view[i];
    if (!p) return;
    var mod = e.metaKey || e.ctrlKey;
    if (e.shiftKey && state.lastClick >= 0) {
      // Shift 连选：从锚点到当前
      var a = Math.min(state.lastClick, i);
      var b = Math.max(state.lastClick, i);
      for (var k = a; k <= b; k++) state.selected.add(state.view[k].id);
      state.cursor = i;
    } else if (mod) {
      // Ctrl/Cmd 点击：随时可单个累加/取消
      if (state.selected.has(p.id)) state.selected.delete(p.id);
      else state.selected.add(p.id);
      state.cursor = i;
      state.lastClick = i;
    } else if (state.multi) {
      // 多选模式：普通点击 = 累加/取消
      if (state.selected.has(p.id)) state.selected.delete(p.id);
      else state.selected.add(p.id);
      state.cursor = i;
      state.lastClick = i;
    } else {
      // 默认单选预览：只留这一张为「当前」，详情跟着切
      state.selected.clear();
      state.selected.add(p.id);
      state.cursor = i;
      state.lastClick = i;
    }
    paintSelection();
    paintCursor(false);
  }

  // 多选模式开关：关掉时清空已有选中
  function setMulti(on) {
    state.multi = !!on;
    if (el.multiBtn) {
      el.multiBtn.classList.toggle('is-on', state.multi);
      el.multiBtn.setAttribute('aria-pressed', state.multi ? 'true' : 'false');
    }
    if (!state.multi) state.selected.clear();
    paintSelection();
    renderGridInfo();
    return state.multi;
  }


  // ---------------- 胶片冲印（SpektraLab 无头引擎）----------------
  function openFilm() {
    if (!state.date) { toast('先选一个日期', 'warn'); return; }
    if (!el.filmModal) return;
    el.filmModal.hidden = false;
    el.filmStats.textContent = '正在读取可用胶片…';
    api('/api/film/stocks').then(function (d) {
      if (!d || !d.available) { el.filmStats.textContent = '✗ SpektraLab 无头引擎不可用'; return; }
      state.filmStocks = d;
      fillSelect(el.filmStock, d.films, 'kodak_portra_400');
      fillSelect(el.filmPaper, d.papers, 'kodak_portra_endura');
      el.filmStats.textContent = '可用：%d 支胶片 / %d 种相纸'.replace('%d', d.films.length).replace('%d', d.papers.length);
    }).catch(function (e) { el.filmStats.textContent = '读取失败：' + e.message; });
  }

  function fillSelect(sel, items, prefer) {
    if (!sel) return;
    sel.innerHTML = '';
    (items || []).forEach(function (it) {
      var o = document.createElement('option');
      o.value = it.id;
      o.textContent = it.name + '  (' + it.id + ')';
      if (it.id === prefer) o.selected = true;
      sel.appendChild(o);
    });
  }

  function closeFilm() { if (el.filmModal) el.filmModal.hidden = true; }

  function runFilm() {
    if (!state.date) return;
    var ids = targetIds();
    var arg = {
      film: el.filmStock && el.filmStock.value,
      paper: el.filmPaper && el.filmPaper.value,
      long_edge: num(el.filmLongEdge && el.filmLongEdge.value, 2400),
      quality: num(el.filmQuality && el.filmQuality.value, 92),
      out_name: (el.filmOutName && el.filmOutName.value) || '胶片'
    };
    if (el.filmGo) el.filmGo.disabled = true;
    el.filmStats.textContent = '正在提交…';
    api('/api/action', { method: 'POST',
      body: { date: state.date, ids: ids, action: 'film_render', arg: arg } }
    ).then(function (r) {
      if (!r || !r.job) { el.filmStats.textContent = (r && r.message) || '提交失败'; if (el.filmGo) el.filmGo.disabled = false; return; }
      el.filmStats.textContent = r.message + ' …';
      pollFilmJob(r.job);
    }).catch(function (e) {
      if (el.filmGo) el.filmGo.disabled = false;
      el.filmStats.textContent = '提交失败：' + e.message;
    });
  }

  function pollFilmJob(jid) {
    var timer = setInterval(function () {
      api('/api/job?id=' + encodeURIComponent(jid)).then(function (j) {
        if (!j) return;
        el.filmStats.textContent = (j.pct || 0) + '%  ' + (j.message || '');
        if (j.state === 'done' || j.state === 'error') {
          clearInterval(timer);
          if (el.filmGo) el.filmGo.disabled = false;
          toast(j.message || (j.state === 'done' ? '冲印完成' : '冲印失败'),
                j.state === 'done' ? 'ok' : 'err', 6000);
          if (j.state === 'done') loadDates({ auto: false });
        }
      }).catch(function () {});
    }, 1500);
  }

  // ---------------- 外部工具（tools.json 注册表驱动）----------------
  // 加新工具只改 photoshelf/tools.json，前端自动出按钮
  function loadTools() {
    api('/api/tools').then(function (d) {
      state.tools = (d && d.tools) || [];
      renderToolButtons();
    }).catch(function () { state.tools = []; });
  }

  // 外部工具显示名兜底（后端 tools.json 里偶发编码问题时不至于显示乱码）
  var TOOL_LABEL_FALLBACK = {
    sequator: '星空合成 · Sequator',
    spektralab: '胶片转换 · SpektraLab',
    fotufilm: '胶片转换 · Fotufilm'
  };
  var TOOL_HINT_FALLBACK = {
    sequator: '选中同一机位的多张星空/长曝帧 → 打开 Sequator 合成',
    spektralab: '选中一张照片 → 打开「胶片冲印」面板（SpektraLab 无头引擎）',
    fotufilm: '选中一张照片 → 打开 Fotufilm 做胶片/负片转换'
  };

  function toolLabel(t) { return TOOL_LABEL_FALLBACK[t.id] || t.name || t.id; }

  function renderToolButtons() {
    var box = el.abMenuTools;
    if (!box) return;
    box.innerHTML = '';
    var tools = (state.tools || []).filter(function (t) { return t.available; });
    if (!tools.length) return;
    var sep = document.createElement('span');
    sep.className = 'ab-menu-sep';
    box.appendChild(sep);
    tools.forEach(function (t) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-ab ab-menu-item ab-menu-tool';
      b.setAttribute('data-act', 'tool:' + t.id);
      b.setAttribute('data-tool', '1');
      b.title = TOOL_HINT_FALLBACK[t.id] || t.hint || toolLabel(t);
      b.textContent = toolLabel(t);
      box.appendChild(b);
    });
  }

  // 菜单在 body 下、position:fixed；按「更多」按钮位置算坐标，空间不够就向下翻并夹在视口内
  function positionAbMenu() {
    if (!el.abMenu || !el.abMoreBtn) return;
    var r = el.abMoreBtn.getBoundingClientRect();
    var mw = el.abMenu.offsetWidth || 200;
    var mh = el.abMenu.offsetHeight || 200;
    var vw = window.innerWidth;
    var vh = window.innerHeight;
    var gap = 8;
    var left = Math.max(8, Math.min(r.right - mw, vw - mw - 8));
    var top = r.top - mh - gap;
    if (top < 8) top = Math.min(r.bottom + gap, vh - mh - 8);
    top = Math.max(8, top);
    el.abMenu.style.left = Math.round(left) + 'px';
    el.abMenu.style.top = Math.round(top) + 'px';
  }

  function setAbMenu(open) {
    if (!el.abMenu || !el.abMoreBtn) return;
    if (open) {
      el.abMenu.hidden = false;
      positionAbMenu();
    } else {
      el.abMenu.hidden = true;
    }
    el.abMoreBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    el.abMoreBtn.classList.toggle('is-open', !!open);
  }

  function runTool(id) {
    // 胶片冲印（SpektraLab）的正式入口：打开胶片面板（不再直接启动 exe）
    if (id === 'spektralab' && typeof openFilm === 'function') { openFilm(); return; }
    if (!state.date) { toast('先选一个日期', 'warn'); return; }
    var ids = targetIds();
    if (!ids.length) { toast('先选中照片', 'warn'); return; }
    var t = (state.tools || []).filter(function (x) { return x.id === id; })[0];
    var label = t ? t.name : id;
    toast('正在启动 ' + label + '…', 'ok', 1800);
    api('/api/action', { method: 'POST',
      body: { date: state.date, ids: ids, action: 'run_tool', arg: id } }
    ).then(function (r) {
      var msg = (r && r.message) ? r.message : label;
      var warn = /没找到|未知|先选中|没有对应/.test(msg);
      toast(msg, warn ? 'warn' : 'ok', warn ? 5000 : 4200);
    }).catch(function (e) {
      toast(label + ' 启动失败：' + e.message, 'err', 5000);
    });
  }

  function handleAction(act, fromDetail) {
    if (!act) return;
    if (act.indexOf('tool:') === 0) return runTool(act.slice(5));
    if (act === 'keep' || act === 'detail-keep') return keepTargets();
    if (act === 'unkeep' || act === 'detail-unkeep') return unkeepTargets();
    if (act === 'delete' || act === 'detail-delete') return askDelete();
    if (act === 'sync_xmp') return syncToPs();
    if (act === 'detail-sync-xmp') return syncToPs(currentPhoto() ? [currentPhoto().id] : []);
    if (act === 'pull_xmp') return pullFromPs();
    // 详情面板那个是整日期读回（面板一直在，0 选中也能用）
    if (act === 'detail-pull-xmp') return pullFromPs({ wholeDate: true });
    if (act === 'ps_five_star' || act === 'detail-five-star') return fiveStarToPs();
    if (act === 'open_ps_raw' || act === 'detail-ps-raw') return openWith('open_ps_raw');
    if (act === 'open_ps' || act === 'detail-ps') return openWith('open_ps');
    if (act === 'open_dir' || act === 'detail-dir') return openWith('open_dir');
    if (act.indexOf('move:') === 0) return moveSpecial(act.slice(5));
  }

  function onKeyDown(e) {
    var t = e.target;
    var tag = t && t.tagName ? t.tagName : '';
    var inField = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable);

    // 灯箱优先
    if (!el.lightbox.hidden) {
      if (e.key === 'Escape') { closeLightbox(); e.preventDefault(); return; }
      if (e.key === 'ArrowLeft' || e.key === 'h') { moveCursor(-1); updateLightbox(currentPhoto()); e.preventDefault(); return; }
      if (e.key === 'ArrowRight' || e.key === 'j' || e.key === 'l') { moveCursor(1); updateLightbox(currentPhoto()); e.preventDefault(); return; }
      if (e.key === 'k' || e.key === 'K') { keepTargets(); e.preventDefault(); return; }
      if (e.key === 'x' || e.key === 'X') { askDelete(); e.preventDefault(); return; }
      if (e.key === ' ') { toggleSelectAtCursor(); e.preventDefault(); return; }
      return;
    }

    // 清理面板优先
    if (el.retouchModal && !el.retouchModal.hidden) {
      if (e.key === 'Escape') { closeRetouch(); e.preventDefault(); }
      return;
    }

    // 帮助弹层
    if (!el.helpModal.hidden) {
      if (e.key === 'Escape' || e.key === '?') { closeHelp(); e.preventDefault(); }
      return;
    }

    // Esc 关掉「更多」下拉（操作条 / 筛选）
    if (e.key === 'Escape' && ((el.abMenu && !el.abMenu.hidden) || (el.chipMenu && !el.chipMenu.hidden))) {
      if (el.abMenu) setAbMenu(false);
      if (el.chipMenu) setChipMenu(false);
      e.preventDefault();
      return;
    }

    if (inField) {
      if (e.key === 'Escape') {
        if (el.searchInput && t === el.searchInput) {
          if (state.query) { state.query = ''; el.searchInput.value = ''; applyFilterChange(); }
          el.searchInput.blur();
        } else if (t && t.blur) {
          t.blur();
        }
        e.preventDefault();
      }
      return;
    }

    var meta = e.metaKey || e.ctrlKey;
    if (meta && (e.key === 'a' || e.key === 'A')) { e.preventDefault(); selectAll(); return; }

    // 数字键（用 e.code 兼容 Shift 后 key 变成 !@# 的布局）
    var digit = null;
    if (/^Digit[0-5]$/.test(e.code || '')) digit = Number(e.code.slice(5));
    else if (/^[0-5]$/.test(e.key || '')) digit = Number(e.key);
    if (digit !== null) {
      if (e.shiftKey) {
        // Shift+1/2/3 = 删除粒度（原来占用 1/2/3，让位给打星）
        if (digit >= 1 && digit <= 3) {
          var modes = ['both', 'jpg', 'raw'];
          e.preventDefault();
          setDeleteMode(modes[digit - 1]);
          toast('删除粒度：' + DELETE_MODES[modes[digit - 1]].tip, 'info', 2000);
        }
        return;
      }
      e.preventDefault();
      rateCursorAndAdvance(digit);   // 1~5 打星，0 清除
      return;
    }

    switch (e.key) {
      case 'ArrowRight': case 'j': case 'l':
        e.preventDefault(); moveCursor(1, e.shiftKey); break;
      case 'ArrowLeft': case 'h':
        e.preventDefault(); moveCursor(-1, e.shiftKey); break;
      case 'k': case 'K':
        e.preventDefault(); keepTargets(); break;
      case ' ':
        e.preventDefault(); toggleSelectAtCursor(); break;
      case 'x': case 'X':
        e.preventDefault(); askDelete(); break;
      case 'Enter':
        e.preventDefault(); openWith('open_ps_raw'); break;
      case '/':
        e.preventDefault();
        el.searchInput.focus();
        el.searchInput.select();
        break;
      case 'Escape':
        e.preventDefault();
        if (state.selected.size) clearSelection();
        else if (state.detailOpen) setDetailOpen(false);
        break;
      case '?':
        e.preventDefault(); openHelp(); break;
      default: break;
    }
  }

  /* ---------------- 初始化 ---------------- */

  function init() {
    cacheEls();
    applyFontLevel(loadFontLevel());
    if (PREVIEW) { initPreviewMode(); return; }
    bindEvents();
    initSync();
    setDetailOpen(true);
    setDeleteMode('both');
    renderTabs();
    renderChips();
    renderSplit();
    updateActionBar();
    updateIndexBtn();
    loadTools();
    loadDates({ auto: true });
    window.photoshelf = {
      state: state,
      api: api,
      reload: function () { return loadDates({ auto: false }); },
      loadPhotos: loadPhotos,
      setDeleteMode: setDeleteMode,
      recompute: function () { computeView(); renderTabs(); renderChips(); renderSplit(); },
      // 控制台核对用：当前筛选按语义类别分组 + 结果数
      setFontLevel: setFontLevel,
      fontLevel: function () { return state.fontLevel; },
      setMulti: setMulti,
      isMulti: function () { return state.multi; },
      openRetouch: openRetouch,
      retouch: retouch,
      debugFilters: function () {
        var groups = {};
        state.filters.forEach(function (id) {
          var def = CHIP_BY_ID[id];
          var cat = def ? def.cat : '?';
          (groups[cat] = groups[cat] || []).push(id);
        });
        return {
          filters: Array.from(state.filters),
          categories: groups,            // unrated 应与 rating 分开
          filtered: state.filtered.length,
          chipCats: CHIP_DEFS.map(function (c) { return c.id + ':' + c.cat; })
        };
      }
    };
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

})();
