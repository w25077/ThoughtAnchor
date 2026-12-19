(function () {
  const QQR = (window.QQR = window.QQR || {});
  const api = QQR.api;

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.from((root || document).querySelectorAll(sel)); }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function icon(name, cls) {
    return '<svg class="icon ' + (cls || '') + '" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  }

  function pad2(n) { return n < 10 ? '0' + n : '' + n; }

  function fmtInt(n) {
    return Number(n || 0).toLocaleString('zh-CN');
  }

  function parseDateVal(v) {
    if (!v) return null;
    const d = new Date(v);
    return isNaN(d.getTime()) ? null : d;
  }

  function fmtDateTime(iso) {
    const d = parseDateVal(iso);
    if (!d) return iso || '—';
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function fmtDate(iso) {
    const d = parseDateVal(iso);
    if (!d) return iso || '—';
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  function fmtShort(iso) {
    const d = parseDateVal(iso);
    if (!d) return iso || '—';
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function fmtTime(iso) {
    const d = parseDateVal(iso);
    if (!d) return '';
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function fmtRel(iso) {
    const d = parseDateVal(iso);
    if (!d) return '—';
    const diff = Date.now() - d.getTime();
    if (diff < 0) return '刚刚';
    const m = Math.floor(diff / 60000);
    if (m < 1) return '刚刚';
    if (m < 60) return m + ' 分钟前';
    const h = Math.floor(m / 60);
    if (h < 24) return h + ' 小时前';
    const days = Math.floor(h / 24);
    if (days < 30) return days + ' 天前';
    return fmtDate(iso);
  }

  function fmtDuration(sec) {
    const s = Number(sec || 0);
    if (!isFinite(s) || s <= 0) return '—';
    if (s < 1) return '不到 1 秒';
    if (s < 60) return s.toFixed(s < 10 ? 1 : 0) + ' 秒';
    const m = Math.floor(s / 60);
    const r = Math.round(s % 60);
    return m + ' 分 ' + r + ' 秒';
  }

  function fmtBytes(n) {
    n = Number(n || 0);
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB';
    return (n / 1073741824).toFixed(2) + ' GB';
  }

  function initialOf(name) {
    const s = String(name || '?').trim();
    if (!s) return '?';
    if (/^[\u4e00-\u9fff]/.test(s)) return s.slice(0, 1);
    if (/^[A-Za-z]/.test(s)) {
      const parts = s.split(/\s+/);
      return (parts.length > 1 ? parts[0][0] + parts[1][0] : s.slice(0, 2)).toUpperCase();
    }
    return s.slice(0, 1).toUpperCase();
  }

  function avatarClass(seed) {
    const s = String(seed || 'x');
    let h = 0;
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
    return 'av-' + (h % 6);
  }

  function highlight(text, q) {
    const safe = esc(text || '');
    const needle = String(q || '').trim();
    if (!needle) return safe;
    const safeNeedle = esc(needle).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    try {
      const re = new RegExp(safeNeedle, 'gi');
      return safe.replace(re, function (m) { return '<mark class="hl">' + m + '</mark>'; });
    } catch (e) {
      return safe;
    }
  }

  const REASON_META = {
    self_sent: { label: '我发的', color: '#4a7f99', icon: 'message' },
    at_me: { label: '@我', color: '#a8617a', icon: 'star' },
    reply_to_me: { label: '回复我', color: '#7c6fb8', icon: 'reply' },
    qq_mentioned: { label: '提到QQ号', color: '#a18945', icon: 'zap' },
    text_mentioned: { label: '正文提及', color: '#4f9170', icon: 'zap' },
    keyword_mentioned: { label: '关键词', color: '#4f9170', icon: 'zap' },
    at_all: { label: '@全体', color: '#7d7b73', icon: 'users' },
    other_sent: { label: '他人发言', color: '#8a6a4f', icon: 'message' },
    other_at: { label: '他人被@', color: '#b06786', icon: 'star' },
    other_reply: { label: '回复他人', color: '#5f7fa8', icon: 'reply' },
    other_qq: { label: '提到他人QQ号', color: '#a18945', icon: 'zap' },
    other_keyword: { label: '他人关键词', color: '#6b8f5a', icon: 'zap' },
  };

  const KIND_META = {
    text: { label: '文本', icon: 'message' },
    image: { label: '图片', icon: 'image' },
    file: { label: '文件', icon: 'file' },
    voice: { label: '语音', icon: 'mic' },
    video: { label: '视频', icon: 'video' },
    sticker: { label: '表情', icon: 'smile' },
    reply: { label: '回复', icon: 'reply' },
    card: { label: '卡片', icon: 'layers' },
    call: { label: '通话', icon: 'phone' },
    poke: { label: '拍一拍', icon: 'hand' },
    mixed: { label: '图文', icon: 'layers' },
    system: { label: '系统', icon: 'info' },
    other: { label: '其他', icon: 'message' },
  };

  function reasonChips(reasons, small) {
    const arr = Array.isArray(reasons) ? reasons : [];
    if (!arr.length) return '';
    return (
      '<span class="reason-chips ' + (small ? 'small' : '') + '">' +
      arr.map(function (r) {
        const m = REASON_META[r] || { label: r, color: '#94a3b8', icon: 'star' };
        return '<span class="reason-chip" style="--rc:' + m.color + '">' + icon(m.icon) + '<span>' + esc(m.label) + '</span></span>';
      }).join('') +
      '</span>'
    );
  }

  function kindPill(kind) {
    const m = KIND_META[kind] || KIND_META.other;
    return '<span class="kind-pill kind-' + esc(kind) + '">' + icon(m.icon) + '<span>' + esc(m.label) + '</span></span>';
  }

  // ---------------- toast ----------------
  function toast(message, type, ms) {
    type = type || 'info';
    ms = ms || 3200;
    const root = $('#toast-container');
    if (!root) return;
    const icons = { success: 'check', error: 'alert', warn: 'alert', info: 'info' };
    const el = document.createElement('div');
    el.className = 'toast toast-' + type;
    el.innerHTML = '<span class="toast-icon">' + icon(icons[type] || 'info') + '</span><span class="toast-msg">' + esc(message) + '</span>';
    root.appendChild(el);
    requestAnimationFrame(function () { el.classList.add('show'); });
    setTimeout(function () {
      el.classList.remove('show');
      setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 260);
    }, ms);
  }

  // ---------------- modal ----------------
  let modalResolve = null;
  function openModal(contentHtml, opts) {
    opts = opts || {};
    const root = $('#modal-root');
    root.innerHTML =
      '<div class="modal-overlay" data-modal-overlay>' +
      '<div class="modal ' + (opts.wide ? 'modal-wide ' : '') + (opts.className || '') + '" role="dialog" aria-modal="true">' +
      '<div class="modal-head"><div class="modal-head-text"><div class="modal-title">' + esc(opts.title || '') + '</div>' +
      (opts.subtitle ? '<div class="modal-subtitle">' + esc(opts.subtitle) + '</div>' : '') +
      '</div><button class="icon-btn modal-close" data-modal-close aria-label="关闭">' + icon('close') + '</button></div>' +
      '<div class="modal-body">' + contentHtml + '</div></div></div>';
    const overlay = root.querySelector('.modal-overlay');
    requestAnimationFrame(function () { overlay.classList.add('show'); });
    document.body.classList.add('modal-open');
    $$('[data-modal-close]', root).forEach(function (b) {
      b.addEventListener('click', function () { closeModal(); });
    });
    overlay.addEventListener('mousedown', function (e) {
      if (e.target === overlay) closeModal();
    });
    return root;
  }

  function closeModal() {
    const root = $('#modal-root');
    const overlay = $('.modal-overlay', root);
    if (!overlay) return;
    overlay.classList.remove('show');
    document.body.classList.remove('modal-open');
    setTimeout(function () {
      if (root.querySelector('.modal-overlay') === overlay) root.innerHTML = '';
    }, 200);
    if (modalResolve) {
      const fn = modalResolve;
      modalResolve = null;
      fn(false);
    }
  }

  function confirmDialog(opts) {
    opts = opts || {};
    return new Promise(function (resolve) {
      modalResolve = resolve;
      const root = openModal(
        '<div class="confirm-body"><div class="confirm-icon ' + (opts.danger ? 'danger' : '') + '">' + icon(opts.danger ? 'alert' : 'info') + '</div>' +
        '<div class="confirm-text">' + esc(opts.message || '确定执行此操作吗？') + '</div></div>' +
        '<div class="modal-actions"><button class="btn btn-ghost" data-confirm-cancel>取消</button>' +
        '<button class="btn ' + (opts.danger ? 'btn-danger' : 'btn-primary') + '" data-confirm-ok>' + esc(opts.confirmText || '确定') + '</button></div>',
        { title: opts.title || '请确认' }
      );
      root.querySelector('[data-confirm-cancel]').addEventListener('click', function () {
        if (modalResolve) { const fn = modalResolve; modalResolve = null; fn(false); }
        const ov = $('.modal-overlay', root); if (ov) ov.classList.remove('show');
        document.body.classList.remove('modal-open');
        setTimeout(function () { root.innerHTML = ''; }, 200);
      });
      root.querySelector('[data-confirm-ok]').addEventListener('click', function () {
        if (modalResolve) { const fn = modalResolve; modalResolve = null; fn(true); }
        const ov = $('.modal-overlay', root); if (ov) ov.classList.remove('show');
        document.body.classList.remove('modal-open');
        setTimeout(function () { root.innerHTML = ''; }, 200);
      });
    });
  }

  // ---------------- counters ----------------
  function animateCounters(root) {
    $$('[data-count]', root || document).forEach(function (el) {
      const target = Number(el.getAttribute('data-count') || 0);
      const dur = 850;
      const start = performance.now();
      function tick(now) {
        const p = Math.min(1, (now - start) / dur);
        const eased = 1 - Math.pow(1 - p, 3);
        el.textContent = fmtInt(Math.round(target * eased));
        if (p < 1) requestAnimationFrame(tick);
        else el.textContent = fmtInt(target);
      }
      requestAnimationFrame(tick);
    });
  }

  // ---------------- theme ----------------
  function applyTheme() {
    const theme = localStorage.getItem('qqr-theme') || 'light';
    document.documentElement.setAttribute('data-theme', theme);
    const btn = $('#btn-theme');
    if (btn) {
      btn.innerHTML = icon(theme === 'dark' ? 'sun' : 'moon');
      btn.title = theme === 'dark' ? '切换到浅色' : '切换到深色';
    }
  }

  function toggleTheme() {
    const cur = document.documentElement.getAttribute('data-theme') || 'light';
    const next = cur === 'dark' ? 'light' : 'dark';
    localStorage.setItem('qqr-theme', next);
    applyTheme();
    // Re-render charts on next frame if current view has them
    const ev = new CustomEvent('qqr:theme-changed');
    window.dispatchEvent(ev);
  }

  // ---------------- global state ----------------
  const state = (QQR.state = {
    route: 'dashboard',
    query: {},
    overview: null,
    chats: null,
    schedule: null,
    capture: null,
    aiConfig: null,
    appSettings: null,
    capturePollTimer: null,
    countdownTimer: null,
    records: {
      filters: { chat: '', target: '', reason: '', kind: '', date_from: '', date_to: '', q: '' },
      chatTab: 'c2c',
      view: 'segments',
      compact: false,
      offset: 0,
      limit: 12,
      total: 0,
      segments: [],
      messages: [],
      loading: false,
      expanded: new Set(),
      expandedContext: new Set(),
    },
    ai: {
      target: 'me',
      scopeType: 'day',
      date: '',
      date_from: '',
      date_to: '',
      mode: 'standard',
      focus: 'comprehensive',
      streaming: false,
      controller: null,
      fullText: '',
      parsed: null,
      stats: null,
      progress: null,
      currentReport: null,
      history: [],
      historyTotal: 0,
      preview: null,
      reportError: null,
    },
    settings: { logs: null },
  });

  const PAGE_META = {
    dashboard: { title: '总览', subtitle: '你的聊天思考轨迹与活跃度概览' },
    records: { title: '记录时间线', subtitle: '按会话、锚点与类型浏览关于你的记录' },
    ai: { title: 'AI 个人画像', subtitle: '用你自己的 API Key 生成阶段性评价，可分析我或已添加的其他人' },
    settings: { title: '设置与抓取', subtitle: '定时任务、手动抓取与本地数据管理' },
  };

  // ---------------- shell ----------------
  function updateShell() {
    const ov = state.overview;
    const acc = ov ? ov.account : null;
    const accName = acc && acc.name ? acc.name : '我';
    const sideName = $('#sidebar-account-name');
    if (sideName) sideName.textContent = accName;
    const sideUin = $('#sidebar-account-uin');
    if (sideUin) sideUin.textContent = acc && acc.uin ? 'QQ ' + acc.uin : '未识别账号';
    const sideAvatar = $('#sidebar-avatar');
    if (sideAvatar) {
      sideAvatar.textContent = initialOf(accName);
      sideAvatar.className = 'avatar avatar-lg ' + avatarClass(accName);
    }
    const qqText = $('#side-qq-text');
    const qqDot = $('#side-qq-dot');
    if (qqText) qqText.textContent = ov && ov.qq_running ? 'QQ 正在运行' : 'QQ 未运行';
    if (qqDot) qqDot.className = 'status-dot ' + (ov && ov.qq_running ? 'ok' : 'off');
    const keyText = $('#side-key-text');
    if (keyText) keyText.textContent = ov && ov.key_cache && ov.key_cache.count ? '密钥已缓存 (' + ov.key_cache.count + ')' : '密钥未缓存';
    const lastText = $('#side-last-capture');
    if (lastText) {
      const lr = state.capture && state.capture.last_run ? state.capture.last_run : (ov ? ov.last_run : null);
      lastText.textContent = lr && lr.finished_at ? fmtShort(lr.finished_at) : '尚未抓取';
    }

    const running = !!(state.capture && state.capture.running);
    $$('.js-quick-capture').forEach(function (btn) {
      btn.disabled = running;
      if (running) {
        btn.innerHTML = '<span class="spinner sm"></span><span>抓取中…</span>';
      } else {
        btn.innerHTML = icon('zap') + '<span>' + (btn.getAttribute('data-label') || '立即抓取') + '</span>';
      }
    });
    const statusText = $('#top-status-text');
    if (statusText) {
      if (running) statusText.textContent = '正在抓取新记录';
      else if (ov && ov.key_cache && ov.key_cache.count) statusText.textContent = '本地 · 已就绪';
      else statusText.textContent = '本地 · 等待配置';
    }
    const statusWrap = $('#top-status');
    if (statusWrap) statusWrap.classList.toggle('busy', running);

    const meta = PAGE_META[state.route] || PAGE_META.dashboard;
    const pt = $('#page-title');
    const ps = $('#page-subtitle');
    if (pt) pt.textContent = meta.title;
    if (ps) ps.textContent = meta.subtitle;

    $$('.nav-item').forEach(function (a) {
      a.classList.toggle('active', a.getAttribute('data-route') === state.route);
    });
  }

  // ---------------- capture ----------------
  async function refreshCore() {
    const results = await Promise.allSettled([
      api.get('/api/overview'),
      api.get('/api/chats'),
      api.get('/api/schedule'),
      api.get('/api/capture/status'),
      api.get('/api/ai/config'),
      api.get('/api/settings'),
    ]);
    if (results[0].status === 'fulfilled') state.overview = results[0].value;
    if (results[1].status === 'fulfilled') state.chats = results[1].value;
    if (results[2].status === 'fulfilled') state.schedule = results[2].value;
    if (results[3].status === 'fulfilled') state.capture = results[3].value;
    if (results[4].status === 'fulfilled') state.aiConfig = results[4].value;
    if (results[5] && results[5].status === 'fulfilled') state.appSettings = results[5].value;
    updateShell();
    const errs = results.filter(function (r) { return r.status === 'rejected'; });
    if (errs.length) console.warn('部分核心接口加载失败', errs);
    return state;
  }

  function startCapturePolling() {
    if (state.capturePollTimer) return;
    state.capturePollTimer = setInterval(async function () {
      try {
        const prevRunning = !!(state.capture && state.capture.running);
        const st = await api.get('/api/capture/status');
        state.capture = st;
        updateShell();
        if (QQR.views && QQR.views.updateCaptureUI) QQR.views.updateCaptureUI();
        if (!st.running) {
          clearInterval(state.capturePollTimer);
          state.capturePollTimer = null;
          const ok = st.exit_code === 0;
          const delta = st.delta != null ? '，新增 ' + st.delta + ' 条记录' : '';
          if (prevRunning) {
            toast(ok ? '抓取完成' + delta : '抓取失败，请查看日志', ok ? 'success' : 'error', 4500);
          }
          await refreshCore();
          if (QQR.views && QQR.views.onCaptureFinished) QQR.views.onCaptureFinished();
        }
      } catch (e) {}
    }, 650);
  }

  async function startCapture() {
    if (state.capture && state.capture.running) {
      toast('抓取正在进行中，请稍候…', 'info');
      return;
    }
    try {
      const st = await api.post('/api/capture/start');
      state.capture = st;
      if (state.route === 'settings' && QQR.views && QQR.views.activateSettingsTab) {
        QQR.views.activateSettingsTab('capture');
      }
      updateShell();
      if (QQR.views && QQR.views.updateCaptureUI) QQR.views.updateCaptureUI();
      startCapturePolling();
      toast(st.already_running ? '已有抓取任务正在运行' : '已开始抓取新记录', 'info');
    } catch (e) {
      toast(e.message || '启动抓取失败', 'error', 4500);
    }
  }

  // ---------------- router ----------------
  function parseHash() {
    const raw = (location.hash || '').replace(/^#\/?/, '');
    const qi = raw.indexOf('?');
    const pathPart = qi >= 0 ? raw.slice(0, qi) : raw;
    const qs = qi >= 0 ? raw.slice(qi + 1) : '';
    const query = {};
    new URLSearchParams(qs).forEach(function (v, k) { query[k] = v; });
    return { route: pathPart || 'dashboard', query: query };
  }

  function navigate(hash) {
    if (location.hash === hash) handleRoute();
    else location.hash = hash;
  }

  function handleRoute() {
    const parsed = parseHash();
    const valid = ['dashboard', 'records', 'ai', 'settings'];
    state.route = valid.indexOf(parsed.route) >= 0 ? parsed.route : 'dashboard';
    state.query = parsed.query || {};
    updateShell();
    document.body.classList.remove('sidebar-open');
    const view = $('#view');
    if (!view) return;
    if (!QQR.views) return;
    if (QQR.views.destroyCharts) QQR.views.destroyCharts();
    view.classList.remove('view-enter');
    if (state.route === 'dashboard') QQR.views.renderDashboard(view);
    else if (state.route === 'records') QQR.views.renderRecords(view);
    else if (state.route === 'ai') QQR.views.renderAI(view);
    else QQR.views.renderSettings(view);
    requestAnimationFrame(function () { view.classList.add('view-enter'); });
    view.scrollTop = 0;
    window.scrollTo(0, 0);
  }

  // ---------------- init ----------------
  function bindShell() {
    $$('.js-quick-capture').forEach(function (btn) {
      btn.addEventListener('click', startCapture);
    });
    const themeBtn = $('#btn-theme');
    if (themeBtn) themeBtn.addEventListener('click', toggleTheme);
    const menuBtn = $('#btn-menu');
    if (menuBtn) menuBtn.addEventListener('click', function () { document.body.classList.toggle('sidebar-open'); });
    const overlay = $('#sidebar-overlay');
    if (overlay) overlay.addEventListener('click', function () { document.body.classList.remove('sidebar-open'); });
    $$('.nav-item').forEach(function (a) {
      a.addEventListener('click', function () { document.body.classList.remove('sidebar-open'); });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeModal();
      if (e.key === '/' && state.route === 'records') {
        const t = e.target;
        const tag = t && t.tagName ? t.tagName.toLowerCase() : '';
        if (tag !== 'input' && tag !== 'textarea' && tag !== 'select') {
          const inp = $('#records-search');
          if (inp) { e.preventDefault(); inp.focus(); }
        }
      }
    });
    window.addEventListener('qqr:theme-changed', function () {
      if (state.route === 'dashboard' && QQR.views && QQR.views.refreshDashboardCharts) QQR.views.refreshDashboardCharts();
    });
  }

  async function boot() {
    applyTheme();
    bindShell();
    updateShell();
    try {
      await refreshCore();
    } catch (e) {
      console.error(e);
    }
    if (QQR.views && QQR.views.initFromState) QQR.views.initFromState();
    handleRoute();
    window.addEventListener('hashchange', handleRoute);
    installServerWatch();
    registerServiceHooks();
    const startUpdates = function () {
      if (QQR.update && typeof QQR.update.startup === 'function') QQR.update.startup();
    };
    if (QQR.onboarding && typeof QQR.onboarding.maybeShow === 'function') {
      setTimeout(function () {
        QQR.onboarding.maybeShow();
        if (QQR.onboarding.isOpen && QQR.onboarding.isOpen()) return;
        startUpdates();
      }, 120);
    } else {
      setTimeout(startUpdates, 500);
    }
    if (state.capture && state.capture.running) startCapturePolling();
    state.countdownTimer = setInterval(function () {
      if (QQR.views && QQR.views.updateScheduleCountdown) QQR.views.updateScheduleCountdown();
    }, 1000);
  }

  function registerServiceHooks() {}

  let serverWatchTimer = null;
  let serverWatchBaseline = null;

  async function installServerWatch() {
    if (serverWatchTimer) return;
    try {
      const health = await api.get('/api/health');
      if (!health || health.app !== 'ThoughtAnchorUI') return;
      serverWatchBaseline = { version: String(health.version || ''), pid: health.pid || 0 };
    } catch (e) {
      return;
    }
    serverWatchTimer = setInterval(async function () {
      try {
        const health = await api.get('/api/health');
        if (!health || health.app !== 'ThoughtAnchorUI' || !serverWatchBaseline) return;
        const versionChanged = String(health.version || '') !== serverWatchBaseline.version;
        const pidChanged = !!(health.pid && serverWatchBaseline.pid && health.pid !== serverWatchBaseline.pid);
        if (versionChanged || pidChanged) {
          clearInterval(serverWatchTimer);
          serverWatchTimer = null;
          window.location.reload();
        }
      } catch (e) {
        // The local server is likely restarting; keep polling until it returns.
      }
    }, 3000);
  }

  // ---------------- shared context-window control ----------------
  function contextControlHTML(value, id) {
    const v = Math.max(0, Math.min(50, Math.round(Number(value) || 0)));
    return (
      '<div class="ctx-control" data-ctx-control data-value="' + v + '"' + (id ? ' id="' + esc(id) + '"' : '') + '>' +
      '<div class="ctx-main">' +
      '<button type="button" class="ctx-btn" data-ctx-minus aria-label="减少">−</button>' +
      '<input type="number" class="ctx-input" data-ctx-input min="0" max="50" step="1" value="' + v + '" aria-label="锚点上下文条数">' +
      '<button type="button" class="ctx-btn" data-ctx-plus aria-label="增加">+</button>' +
      '<span class="ctx-unit">条</span>' +
      '</div>' +
      '<div class="ctx-side">' +
      '<input type="range" class="ctx-range" data-ctx-range min="0" max="50" step="1" value="' + v + '" aria-label="锚点上下文条数滑块">' +
      '<div class="ctx-presets">' +
      '<button type="button" class="chip" data-ctx-preset="5">5 条</button>' +
      '<button type="button" class="chip" data-ctx-preset="10">10 条</button>' +
      '<button type="button" class="chip" data-ctx-preset="20">20 条</button>' +
      '<button type="button" class="chip" data-ctx-preset="30">30 条</button>' +
      '</div></div></div>'
    );
  }

  function bindContextControl(container, onChange) {
    if (!container) return { get: function () { return 10; }, set: function () {} };
    const input = container.querySelector('[data-ctx-input]');
    const range = container.querySelector('[data-ctx-range]');
    const minus = container.querySelector('[data-ctx-minus]');
    const plus = container.querySelector('[data-ctx-plus]');
    const presets = Array.prototype.slice.call(container.querySelectorAll('[data-ctx-preset]'));
    function clamp(v) {
      const n = Math.round(Number(v));
      if (!isFinite(n)) return 10;
      return Math.max(0, Math.min(50, n));
    }
    function paint(n) {
      if (input) input.value = String(n);
      if (range) range.value = String(n);
      container.dataset.value = String(n);
      presets.forEach(function (b) {
        b.classList.toggle('active', Number(b.getAttribute('data-ctx-preset')) === n);
      });
    }
    function get() { return clamp(input ? input.value : container.dataset.value); }
    function set(v, fire) {
      const n = clamp(v);
      paint(n);
      if (fire && typeof onChange === 'function') onChange(n);
    }
    if (input && input.dataset.boundCtx !== '1') {
      input.dataset.boundCtx = '1';
      if (minus) minus.addEventListener('click', function () { set(get() - 1, true); });
      if (plus) plus.addEventListener('click', function () { set(get() + 1, true); });
      input.addEventListener('input', function () {
        const n = clamp(input.value);
        if (range) range.value = String(n);
        presets.forEach(function (b) { b.classList.toggle('active', Number(b.getAttribute('data-ctx-preset')) === n); });
        container.dataset.value = String(n);
        if (typeof onChange === 'function') onChange(n);
      });
      input.addEventListener('change', function () { set(input.value, true); });
      if (range) range.addEventListener('input', function () { set(range.value, true); });
      presets.forEach(function (b) {
        b.addEventListener('click', function () { set(Number(b.getAttribute('data-ctx-preset')), true); });
      });
    }
    set(get(), false);
    return { get: get, set: set };
  }

  QQR.ui = {
    $, $$, esc, icon, pad2, fmtInt, fmtDateTime, fmtDate, fmtShort, fmtTime, fmtRel, fmtDuration, fmtBytes,
    initialOf, avatarClass, highlight, REASON_META, KIND_META, reasonChips, kindPill,
    toast, openModal, closeModal, confirmDialog, animateCounters, applyTheme, toggleTheme,
    contextControlHTML, bindContextControl,
  };
  QQR.app = {
    state, refreshCore, updateShell, startCapture, startCapturePolling, navigate, handleRoute, boot, parseHash,
  };

  window.addEventListener('DOMContentLoaded', boot);
})();