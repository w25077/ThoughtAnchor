(function () {
  'use strict';
  const QQR = window.QQR;
  const ui = QQR.ui;
  const api = QQR.api;
  const charts = QQR.charts;
  const md = QQR.markdown;
  const state = QQR.app.state;
  const {
    $, $$, esc, icon, fmtInt, fmtDateTime, fmtDate, fmtShort, fmtTime, fmtRel, fmtDuration, fmtBytes,
    initialOf, avatarClass, highlight, REASON_META, KIND_META, reasonChips, kindPill,
    toast, openModal, closeModal, confirmDialog, animateCounters, pad2,
  } = ui;

  const SEGMENT_MAP = new Map();
  let dashboardChart = null;
  let dashboardTrendKey = 'total';
  let recordLoadToken = 0;
  let aiPreviewTimer = null;
  let aiStreamRaf = null;
  let aiHistoryAutoLoaded = false;

  const TREND_OPTIONS = {
    total: { label: '消息总量', color: '#4f8a76', color2: '#4f8a76' },
    mine: { label: '我的发言', color: '#5b7fa3', color2: '#5b7fa3' },
    anchors: { label: '锚点数量', color: '#b08a4f', color2: '#b08a4f' },
  };

  function registerSegment(seg) {
    if (seg && seg.segment_id) SEGMENT_MAP.set(seg.segment_id, seg);
  }

  function bindQuickCapture(root) {
    $$('.js-quick-capture', root || document).forEach(function (btn) {
      if (btn.dataset.boundQuick) return;
      btn.dataset.boundQuick = '1';
      btn.addEventListener('click', function () { QQR.app.startCapture(); });
    });
    QQR.app.updateShell();
  }

  function todayStr() {
    const d = new Date();
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  function addDaysStr(day, delta) {
    const parts = String(day || todayStr()).split('-').map(Number);
    const d = new Date(parts[0], (parts[1] || 1) - 1, parts[2] || 1);
    d.setDate(d.getDate() + delta);
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
  }

  function weekdayCn(dayStr) {
    const parts = String(dayStr || '').split('-').map(Number);
    if (parts.length < 3) return '';
    const d = new Date(parts[0], parts[1] - 1, parts[2]);
    return ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()] || '';
  }

  async function copyText(text, okMsg) {
    const value = String(text == null ? '' : text);
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(value);
      } else {
        const ta = document.createElement('textarea');
        ta.value = value;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      toast(okMsg || '已复制到剪贴板', 'success', 1800);
    } catch (e) {
      toast('复制失败，请手动选择文本复制', 'error');
    }
  }

  function downloadText(filename, text, mime) {
    try {
      const blob = new Blob([String(text == null ? '' : text)], { type: (mime || 'text/markdown') + ';charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () { URL.revokeObjectURL(url); }, 1200);
      toast('已开始下载 ' + filename, 'success', 2000);
    } catch (e) {
      toast('下载失败: ' + e.message, 'error');
    }
  }

  function stripReplyPrefix(text) {
    return String(text || '').replace(/^\[回复[^\]]*\]\s*/, '');
  }

  function emptyState(title, desc, actionHtml) {
    return '<div class="empty-state"><div class="empty-visual">' + icon('file') + '</div>' +
      '<div class="empty-title">' + esc(title) + '</div><div class="empty-desc">' + esc(desc) + '</div>' +
      (actionHtml || '') + '</div>';
  }

  // -------------------------------------------------------------------------
  // shared segment / message rendering
  // -------------------------------------------------------------------------

  function bubbleHTML(m, idx, q) {
    const sender = m.sender || {};
    const me = !!sender.is_me;
    const name = me ? '我' : (sender.name || '未知');
    const reasons = m.anchor_reasons || [];
    const isAnchor = !!m.is_anchor;
    const avatarTxt = me ? '我' : initialOf(name);
    const reply = m.reply;
    let bodyText = m.text || '';
    if (reply) bodyText = stripReplyPrefix(bodyText);
    const replyHtml = reply
      ? '<div class="reply-quote"><div class="reply-head">' + icon('reply') + '<span>回复 ' + esc(reply.to_name || reply.to_uin || '') + '</span></div>' +
        (reply.preview ? '<div class="reply-text">' + esc(String(reply.preview).slice(0, 180)) + '</div>' : '') + '</div>'
      : '';
    const anchorChips = isAnchor ? reasonChips(reasons, true) : '<span class="ctx-tag">上下文</span>';
    return (
      '<div class="msg-row ' + (me ? 'me ' : '') + (isAnchor ? 'anchor ' : 'context ') + 'k-' + esc(m.kind || 'other') + '" style="--mi:' + (idx || 0) + '">' +
      '<div class="avatar ' + avatarClass(name) + (me ? ' avatar-me' : '') + '">' + esc(avatarTxt) + '</div>' +
      '<div class="msg-col">' +
      '<div class="msg-meta">' +
      '<span class="msg-sender">' + esc(name) + '</span>' +
      '<span class="msg-time" title="' + esc(m.time || '') + '">' + esc(fmtTime(m.time)) + '</span>' +
      anchorChips +
      ((m.kind && m.kind !== 'text' && m.kind !== 'reply') ? kindPill(m.kind) : '') +
      '<button class="icon-btn tiny msg-copy" data-copy-msg="' + esc(m.text || '') + '" title="复制这条消息">' + icon('copy') + '</button>' +
      '</div>' +
      '<div class="bubble">' + replyHtml +
      '<div class="msg-text">' + highlight(bodyText, q) + '</div>' +
      '</div></div></div>'
    );
  }

  function renderBubbles(seg, msgs, q) {
    if (!msgs || !msgs.length) return '<div class="thread-empty">没有可显示的消息</div>';
    return '<div class="thread">' + msgs.map(function (m, idx) { return bubbleHTML(m, idx, q); }).join('') + '</div>';
  }

  function segmentToMarkdown(seg) {
    const typeLabel = seg.chat_type === 'group' ? '群聊' : '私聊';
    let out = '# ' + (seg.chat_name || '未知会话') + '（' + typeLabel + '）\n\n';
    out += '- 时间：' + fmtDateTime(seg.start_time) + ' ~ ' + fmtDateTime(seg.end_time) + '\n';
    out += '- 消息：' + (seg.message_count || 0) + ' 条 · 锚点：' + (seg.anchor_count || 0) + ' 个\n\n---\n\n';
    (seg.messages || []).forEach(function (m) {
      const sender = m.sender || {};
      const who = sender.is_me ? '我' : (sender.name || '未知');
      const tags = (m.anchor_reasons || []).map(function (r) { return (REASON_META[r] || {}).label || r; }).join('、');
      out += '**' + fmtShort(m.time) + ' ' + who + '**' + (m.is_anchor ? ' [锚点' + (tags ? ' · ' + tags : '') + ']' : '') + '\n\n';
      out += (m.text || '').replace(/\s+$/, '') + '\n\n';
    });
    return out;
  }

  function bindCopyButtons(root) {
    $$('[data-copy-msg]', root || document).forEach(function (btn) {
      if (btn.dataset.boundCopy) return;
      btn.dataset.boundCopy = '1';
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        copyText(btn.getAttribute('data-copy-msg') || '', '消息已复制');
      });
    });
    $$('[data-copy-seg]', root || document).forEach(function (btn) {
      if (btn.dataset.boundCopySeg) return;
      btn.dataset.boundCopySeg = '1';
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        const seg = SEGMENT_MAP.get(btn.getAttribute('data-copy-seg'));
        if (seg) copyText(segmentToMarkdown(seg), '片段 Markdown 已复制');
      });
    });
  }

  function segmentHeaderHTML(seg, opts) {
    opts = opts || {};
    const typeLabel = seg.chat_type === 'group' ? '群聊' : '私聊';
    const range = fmtShort(seg.start_time) + ' ~ ' + fmtShort(seg.end_time);
    return (
      '<div class="seg-head">' +
      '<div class="seg-chat">' +
      '<div class="avatar ' + avatarClass(seg.chat_name) + '">' + esc(initialOf(seg.chat_name)) + '</div>' +
      '<div class="seg-chat-info"><div class="seg-chat-line"><a class="seg-chat-name" href="#/records?chat=' + encodeURIComponent(seg.chat_key || '') + '">' + esc(seg.chat_name || '未知会话') + '</a>' +
      '<span class="type-badge ' + (seg.chat_type === 'group' ? 'group' : 'c2c') + '">' + typeLabel + '</span></div>' +
      '<div class="seg-meta"><span>' + icon('clock') + range + '</span><span>' + icon('message') + (seg.message_count || 0) + ' 条</span><span class="meta-anchor">' + icon('star') + (seg.anchor_count || 0) + ' 个锚点</span></div></div>' +
      '</div>' +
      '<div class="seg-actions">' +
      '<button class="icon-btn" data-copy-seg="' + esc(seg.segment_id || '') + '" title="复制为 Markdown">' + icon('copy') + '</button>' +
      (opts.modal ? '' : '<button class="btn btn-ghost btn-sm" data-open-seg="' + esc(seg.segment_id || '') + '">' + icon('external') + '详情</button>') +
      '</div></div>'
    );
  }

  async function openSegmentModal(sid) {
    if (!sid) return;
    openModal('<div class="modal-loading"><span class="spinner"></span><span>正在加载片段…</span></div>', {
      title: '记录片段', subtitle: '锚点与前后上下文', wide: true,
    });
    try {
      const data = await api.get('/api/segments/' + encodeURIComponent(sid));
      const seg = data.segment;
      registerSegment(seg);
      const root = $('#modal-root');
      const body = root.querySelector('.modal-body');
      body.innerHTML =
        '<div class="segment-modal">' + segmentHeaderHTML(seg, { modal: true }) +
        '<div class="seg-detail-stats"><span>' + icon('layers') + '片段消息 ' + (seg.message_count || 0) + ' 条</span><span>' + icon('star') + '锚点 ' + (seg.anchor_count || 0) + ' 个</span><span>' + icon('calendar') + fmtDateTime(seg.start_time) + ' ~ ' + fmtDateTime(seg.end_time) + '</span></div>' +
        renderBubbles(seg, seg.messages || [], state.records.filters.q || '') +
        '<div class="modal-footer-actions"><button class="btn btn-primary" data-copy-seg="' + esc(seg.segment_id) + '">' + icon('copy') + '复制整段 Markdown</button>' +
        '<button class="btn btn-ghost" data-modal-close>' + icon('close') + '关闭</button></div></div>';
      bindCopyButtons(root);
      const closeBtn = body.querySelector('[data-modal-close]');
      if (closeBtn) closeBtn.addEventListener('click', closeModal);
    } catch (e) {
      toast(e.message || '加载片段失败', 'error');
      closeModal();
    }
  }

  // -------------------------------------------------------------------------
  // dashboard
  // -------------------------------------------------------------------------

  function fillLastDays(daily, n) {
    const map = {};
    (daily || []).forEach(function (d) { map[d.day] = d; });
    let end = todayStr();
    if (daily && daily.length) end = daily[daily.length - 1].day || end;
    const out = [];
    for (let i = n - 1; i >= 0; i--) {
      const day = addDaysStr(end, -i);
      const r = map[day] || {};
      out.push({ day: day, total: Number(r.total || 0), mine: Number(r.mine || 0), anchors: Number(r.anchors || 0) });
    }
    return out;
  }

  function buildKindItems(kinds) {
    const arr = (kinds || []).map(function (k) {
      const meta = KIND_META[k.kind] || KIND_META.other;
      return { label: meta.label, kind: k.kind, count: Number(k.count || 0) };
    }).sort(function (a, b) { return b.count - a.count; });
    if (arr.length <= 7) return arr;
    const top = arr.slice(0, 7);
    const rest = arr.slice(7).reduce(function (s, x) { return s + x.count; }, 0);
    if (rest > 0) top.push({ label: '其他', kind: 'other', count: rest });
    return top;
  }

  function kpiCard(label, value, sub, iconName, color, sparkValues, idx) {
    return (
      '<div class="kpi-card">' +
      '<div class="kpi-head"><span class="kpi-label">' + esc(label) + '</span>' +
      '<span class="kpi-icon">' + icon(iconName) + '</span></div>' +
      '<div class="kpi-value" data-count="' + Number(value || 0) + '">0</div>' +
      '<div class="kpi-sub">' + esc(sub) + '</div></div>'
    );
  }

  function greetingText() {
    const h = new Date().getHours();
    if (h < 6) return '夜深了';
    if (h < 12) return '早上好';
    if (h < 18) return '下午好';
    return '晚上好';
  }

  function topChatsHTML(chats) {
    if (!chats || !chats.length) return '<div class="mini-empty">暂无会话数据</div>';
    const max = Math.max.apply(null, chats.map(function (c) { return Number(c.anchor_count || 0); }).concat([1]));
    return '<div class="top-chat-list">' + chats.map(function (c, i) {
      const pct = Math.max(6, Math.round((Number(c.anchor_count || 0) / max) * 100));
      return (
        '<a class="top-chat-row" href="#/records?chat=' + encodeURIComponent(c.chat_key) + '">' +
        '<span class="rank">' + (i + 1) + '</span>' +
        '<span class="avatar sm ' + avatarClass(c.name) + '">' + esc(initialOf(c.name)) + '</span>' +
        '<span class="top-chat-main"><span class="top-chat-name">' + esc(c.name || '未知会话') + '</span>' +
        '<span class="top-chat-bar"><i style="width:' + pct + '%"></i></span></span>' +
        '<span class="top-chat-num"><b>' + fmtInt(c.anchor_count) + '</b><small>锚点</small></span></a>'
      );
    }).join('') + '</div>';
  }

  function recentAnchorsHTML(list) {
    if (!list || !list.length) return '<div class="mini-empty">还没有锚点记录</div>';
    return '<div class="recent-list">' + list.map(function (m) {
      const sender = m.sender || {};
      const me = !!sender.is_me;
      const who = me ? '我' : (sender.name || '未知');
      const openable = m.segment_id ? ' data-open-segment="' + esc(m.segment_id) + '"' : '';
      return (
        '<button class="recent-item" type="button"' + openable + '>' +
        '<span class="avatar ' + avatarClass(who) + (me ? ' avatar-me' : '') + '">' + esc(me ? '我' : initialOf(who)) + '</span>' +
        '<span class="recent-main"><span class="recent-top"><span class="recent-chat">' + esc(m.chat_name || '') + '</span>' +
        '<span class="recent-time">' + esc(fmtShort(m.time)) + '</span></span>' +
        '<span class="recent-text">' + esc(m.text || '') + '</span>' +
        '<span class="recent-meta">' + reasonChips(m.anchor_reasons, true) + '<span class="recent-sender">' + esc(who) + '</span></span></span>' +
        '<span class="recent-arrow">' + icon('chevron-right') + '</span></button>'
      );
    }).join('') + '</div>';
  }

  function refreshDashboardCharts() {
    const ov = state.overview;
    if (!ov || state.route !== 'dashboard') return;
    const areaEl = $('#dash-area');
    if (areaEl) {
      const opt = TREND_OPTIONS[dashboardTrendKey] || TREND_OPTIONS.total;
      dashboardChart = charts.area(areaEl, fillLastDays(ov.daily || [], 30), {
        key: dashboardTrendKey, label: opt.label, color: opt.color, color2: opt.color2,
      });
    }
    const donutEl = $('#dash-donut');
    if (donutEl) charts.donut(donutEl, buildKindItems(ov.kinds || []), { caption: '条消息' });
    const hmEl = $('#dash-heatmap');
    if (hmEl) charts.heatmap(hmEl, ov.daily || []);
  }

  function renderDashboard(view) {
    const ov = state.overview;
    if (!ov) {
      view.innerHTML = emptyState('正在加载总览…', '请稍候，正在读取本地记录统计。', '');
      QQR.app.refreshCore().then(function () { if (state.route === 'dashboard') QQR.views.renderDashboard(view); });
      return;
    }
    const t = ov.totals || {};
    const acc = ov.account || {};
    const name = acc.name || '我';
    const c2cCount = (ov.chats_by_type && ov.chats_by_type.c2c) || 0;
    const groupCount = (ov.chats_by_type && ov.chats_by_type.group) || 0;
    const days30 = fillLastDays(ov.daily || [], 30);
    const sparkTotal = days30.slice(-14).map(function (d) { return d.total; });
    const sparkMine = days30.slice(-14).map(function (d) { return d.mine; });
    const sparkAnchor = days30.slice(-14).map(function (d) { return d.anchors; });
    const sparkChats = days30.slice(-14).map(function (d) { return d.total > 0 ? 1 : 0; });
    const sch = state.schedule || {};
    const lastRun = (ov.last_run && ov.last_run.finished_at) || '';
    const scheduleOn = !!(sch.enabled && sch.exists !== false);
    const recentCount = (ov.recent_anchors || []).length;

    view.innerHTML =
      '<div class="dashboard-page">' +
      '<div class="dash-head">' +
      '<div class="dash-head-left">' +
      '<div class="dash-title">' + esc(greetingText()) + '，' + esc(name) + '</div>' +
      '<div class="dash-sub">' + esc(ov.totals.first_day || '—') + ' 至 ' + esc(ov.totals.last_day || '—') +
      ' · ' + fmtInt(t.chats) + ' 个会话 · ' + fmtInt(t.anchors) + ' 个锚点 · ' + fmtInt(t.messages) + ' 条记录</div>' +
      '</div>' +
      '<div class="dash-actions">' +
      '<span class="dash-next"><i class="status-dot ' + (scheduleOn ? 'ok' : 'off') + '"></i>' +
      '<span class="dash-next-label">' + (scheduleOn ? '下次自动抓取' : '自动抓取已暂停') + '</span>' +
      '<span id="dash-countdown">' + (scheduleOn ? '计算中…' : '—') + '</span></span>' +
      '</div></div>' +

      '<div class="kpi-grid">' +
      kpiCard('记录消息', t.messages, '锚点与上下文纯文本', 'layers', '#4f8a76', sparkTotal, 0) +
      kpiCard('我的发言', t.my_messages, '我发出的原话', 'message', '#5b7fa3', sparkMine, 1) +
      kpiCard('锚点时刻', t.anchors, '关于我的关键消息', 'star', '#b08a4f', sparkAnchor, 2) +
      kpiCard('活跃会话', t.chats, c2cCount + ' 私聊 · ' + groupCount + ' 群聊', 'chat', '#6b9988', sparkChats, 3) +
      '</div>' +

      '<div class="dash-grid">' +
      '<section class="card dash-card dash-chart-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('activity') + '近 30 天活跃趋势</div>' +
      '<div class="card-sub">按天统计消息、我的发言与锚点变化</div></div>' +
      '<div class="trend-tabs" id="dash-trend-tabs">' +
      Object.keys(TREND_OPTIONS).map(function (k) {
        return '<button type="button" data-trend="' + k + '" class="' + (k === dashboardTrendKey ? 'active' : '') + '">' + esc(TREND_OPTIONS[k].label) + '</button>';
      }).join('') +
      '</div></div>' +
      '<div id="dash-area" class="chart-area"></div></section>' +

      '<section class="card dash-card dash-kind-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('pie-chart') + '消息类型分布</div>' +
      '<div class="card-sub">全部记录按元素类型统计</div></div></div>' +
      '<div class="dash-card-body dash-kind-body"><div id="dash-donut"></div></div></section>' +

      '<section class="card dash-card dash-heatmap-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('calendar') + '记录热力图</div>' +
      '<div class="card-sub">最近 26 周 · 活跃 ' + fmtInt(t.active_days) + ' 天 · 悬停查看明细</div></div></div>' +
      '<div class="dash-card-body dash-heatmap-body"><div id="dash-heatmap"></div></div></section>' +

      '<section class="card dash-card dash-chats-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('chat') + '高频会话</div>' +
      '<div class="card-sub">按锚点数量排序</div></div><a class="link-arrow" href="#/records">全部' + icon('arrow-right') + '</a></div>' +
      '<div class="dash-card-body dash-scroll-body">' + topChatsHTML(ov.top_chats || []) + '</div></section>' +

      '<section class="card dash-card dash-recent-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('star') + '最近锚点</div>' +
      '<div class="card-sub">' + (lastRun ? '上次抓取 ' + esc(fmtShort(lastRun)) : '点击查看完整片段') + '</div></div>' +
      '<a class="link-arrow" href="#/records">更多' + icon('arrow-right') + '</a></div>' +
      '<div class="dash-card-body dash-scroll-body">' + recentAnchorsHTML(ov.recent_anchors || []) + '</div></section>' +
      '</div></div>';

    bindQuickCapture(view);
    bindCopyButtons(view);
    $$('#dash-trend-tabs [data-trend]', view).forEach(function (btn) {
      btn.addEventListener('click', function () {
        dashboardTrendKey = btn.getAttribute('data-trend');
        $$('#dash-trend-tabs [data-trend]', view).forEach(function (b) { b.classList.toggle('active', b === btn); });
        refreshDashboardCharts();
      });
    });
    $$('[data-open-segment]', view).forEach(function (el) {
      el.addEventListener('click', function () {
        const sid = el.getAttribute('data-open-segment');
        if (sid) openSegmentModal(sid);
      });
    });
    animateCounters(view);
    requestAnimationFrame(refreshDashboardCharts);
    updateScheduleCountdown();
  }

  // -------------------------------------------------------------------------
  // records page
  // -------------------------------------------------------------------------

  function recordsQueryParams() {
    const rec = state.records;
    const f = rec.filters;
    return {
      chat: f.chat || '',
      target: f.target || '',
      reason: f.reason || '',
      kind: f.kind || '',
      date_from: f.date_from || '',
      date_to: f.date_to || '',
      q: f.q || '',
    };
  }

  function recordsFilterSummary() {
    const rec = state.records;
    const f = rec.filters;
    const parts = [];
    const chats = (state.chats && state.chats.chats) || [];
    if (f.chat) {
      const c = chats.find(function (x) { return x.chat_key === f.chat; });
      parts.push('会话: ' + (c ? c.name : f.chat));
    }
    if (f.target) {
      const t = aiTargetList().find(function (x) { return x.key === f.target; });
      parts.push('锚点对象: ' + (t ? (t.kind === 'me' ? '我' : t.name) : f.target));
    }
    if (f.reason) parts.push('锚点: ' + ((REASON_META[f.reason] || {}).label || f.reason));
    if (f.kind) parts.push('类型: ' + ((KIND_META[f.kind] || {}).label || f.kind));
    if (f.date_from || f.date_to) parts.push('日期: ' + (f.date_from || '…') + ' ~ ' + (f.date_to || '…'));
    if (f.q) parts.push('搜索: ' + f.q);
    if (rec.compact) parts.push('仅看锚点');
    return parts.length ? parts.join(' · ') : '全部锚点与上下文';
  }

  function updateRecordsCount() {
    const rec = state.records;
    const countEl = $('#records-count');
    const subEl = $('#records-sub');
    if (countEl) {
      countEl.textContent = rec.loading ? '加载中…' : fmtInt(rec.total) + (rec.view === 'segments' ? ' 个片段' : ' 条消息');
    }
    if (subEl) subEl.textContent = recordsFilterSummary();
  }

  function renderRecordsSkeleton() {
    const el = $('#records-results');
    if (!el) return;
    el.innerHTML =
      '<div class="skeleton-card glass"><div class="sk-line w40"></div><div class="sk-line w70"></div><div class="sk-bubble left"></div><div class="sk-bubble right"></div><div class="sk-bubble left short"></div></div>' +
      '<div class="skeleton-card glass"><div class="sk-line w30"></div><div class="sk-line w60"></div><div class="sk-bubble right"></div><div class="sk-bubble left"></div></div>';
  }

  function datePresetRange(preset) {
    const today = todayStr();
    if (preset === 'today') return { from: today, to: today };
    if (preset === '7d') return { from: addDaysStr(today, -6), to: today };
    if (preset === '30d') return { from: addDaysStr(today, -29), to: today };
    return { from: '', to: '' };
  }

  function activeDatePreset() {
    const f = state.records.filters;
    if (!f.date_from && !f.date_to) return 'all';
    const presets = ['today', '7d', '30d'];
    for (let i = 0; i < presets.length; i++) {
      const r = datePresetRange(presets[i]);
      if (f.date_from === r.from && f.date_to === r.to) return presets[i];
    }
    return '';
  }

  function datePresetHTML() {
    const active = activeDatePreset();
    const items = [['all', '全部时间'], ['today', '今天'], ['7d', '近 7 天'], ['30d', '近 30 天']];
    return items.map(function (it) {
      return '<button type="button" class="chip' + (active === it[0] ? ' active' : '') + '" data-date-preset="' + it[0] + '">' + esc(it[1]) + '</button>';
    }).join('');
  }

  function targetFilterChipsHTML() {
    const selected = state.records.filters.target || '';
    const targets = aiTargetList();
    let html = '<button type="button" class="filter-chip' + (!selected ? ' active' : '') + '" data-target-filter=""><span>全部对象</span></button>';
    targets.forEach(function (t) {
      const label = t.kind === 'me' ? '我' : t.name;
      html += '<button type="button" class="filter-chip' + (selected === t.key ? ' active' : '') + '" data-target-filter="' + esc(t.key) + '" title="' + esc(t.kind === 'me' ? '我（自己）' : t.label) + '">' +
        icon(t.kind === 'me' ? 'user' : 'users') + '<span>' + esc(label) + '</span></button>';
    });
    return html;
  }

  function chatFilterItemsHTML() {
    const chats = (state.chats && state.chats.chats) || [];
    const selected = state.records.filters.chat || '';
    const tab = state.records.chatTab === 'group' ? 'group' : 'c2c';
    const list = chats.filter(function (c) { return (c.chat_type === 'group' ? 'group' : 'c2c') === tab; });
    function item(c) {
      return (
        '<button type="button" class="chat-filter-item ' + (selected === c.chat_key ? 'active ' : '') + '" data-chat-filter="' + esc(c.chat_key) + '" title="' + esc(c.name + ' · ' + c.captured_count + ' 条记录') + '">' +
        '<span class="avatar xs ' + avatarClass(c.name) + '">' + esc(initialOf(c.name)) + '</span>' +
        '<span class="cf-name">' + esc(c.name || '未知会话') + '</span>' +
        '<span class="cf-count">' + fmtInt(c.captured_count) + '</span></button>'
      );
    }
    let html = '<button type="button" class="chat-filter-item all ' + (!selected ? 'active ' : '') + '" data-chat-filter=""><span class="cf-all-icon">' + icon('layers') + '</span><span class="cf-name">全部会话</span><span class="cf-count">' + chats.length + '</span></button>';
    if (!list.length) html += '<div class="chat-empty-hint">较近记录中暂无' + (tab === 'group' ? '群聊' : '私聊') + '会话</div>';
    html += list.map(item).join('');
    return html;
  }

  function chatTypeTabsHTML() {
    const chats = (state.chats && state.chats.chats) || [];
    const c2c = chats.filter(function (c) { return c.chat_type !== 'group'; }).length;
    const group = chats.filter(function (c) { return c.chat_type === 'group'; }).length;
    const tab = state.records.chatTab === 'group' ? 'group' : 'c2c';
    return (
      '<button type="button" class="' + (tab === 'c2c' ? 'active' : '') + '" data-chat-tab="c2c">' + icon('message') + '<span>私聊</span><em>' + fmtInt(c2c) + '</em></button>' +
      '<button type="button" class="' + (tab === 'group' ? 'active' : '') + '" data-chat-tab="group">' + icon('users') + '<span>群聊</span><em>' + fmtInt(group) + '</em></button>'
    );
  }

  function syncChatTabWithSelection() {
    const chats = (state.chats && state.chats.chats) || [];
    const sel = state.records.filters.chat || '';
    if (sel) {
      const c = chats.find(function (x) { return x.chat_key === sel; });
      if (c) state.records.chatTab = c.chat_type === 'group' ? 'group' : 'c2c';
    }
    if (state.records.chatTab !== 'group') state.records.chatTab = 'c2c';
  }

  function validateRecordTarget() {
    const target = state.records.filters.target || '';
    if (!target) return;
    if (!aiTargetList().some(function (t) { return t.key === target; })) {
      state.records.filters.target = '';
    }
  }

  function reasonFilterChipsHTML() {
    const counts = {};
    ((state.overview && state.overview.anchor_reasons) || []).forEach(function (r) { counts[r.reason] = r.count; });
    const keys = ['self_sent', 'at_me', 'reply_to_me', 'qq_mentioned'];
    ['other_sent', 'other_at', 'other_reply', 'other_qq', 'other_keyword'].forEach(function (k) {
      if (counts[k] && keys.indexOf(k) < 0) keys.push(k);
    });
    const selected = state.records.filters.reason || '';
    return keys.map(function (k) {
      const m = REASON_META[k] || { label: k, color: '#94a3b8', icon: 'star' };
      return (
        '<button type="button" class="filter-chip ' + (selected === k ? 'active ' : '') + '" data-reason-filter="' + esc(k) + '" style="--fc:' + m.color + '">' +
        icon(m.icon) + '<span>' + esc(m.label) + '</span>' + (counts[k] ? '<em>' + fmtInt(counts[k]) + '</em>' : '') + '</button>'
      );
    }).join('');
  }

  function kindFilterChipsHTML() {
    const kinds = (state.overview && state.overview.kinds) || [];
    const selected = state.records.filters.kind || '';
    return kinds.map(function (k) {
      const m = KIND_META[k.kind] || KIND_META.other;
      return (
        '<button type="button" class="filter-chip small ' + (selected === k.kind ? 'active ' : '') + '" data-kind-filter="' + esc(k.kind) + '">' +
        icon(m.icon) + '<span>' + esc(m.label) + '</span><em>' + fmtInt(k.count) + '</em></button>'
      );
    }).join('');
  }

  function syncRecordsFilterUI() {
    const rec = state.records;
    const f = rec.filters;
    $$('#chat-filter-list [data-chat-filter]').forEach(function (b) {
      b.classList.toggle('active', (b.getAttribute('data-chat-filter') || '') === (f.chat || ''));
    });
    $$('#target-filters [data-target-filter]').forEach(function (b) {
      b.classList.toggle('active', (b.getAttribute('data-target-filter') || '') === (f.target || ''));
    });
    $$('#reason-filters [data-reason-filter]').forEach(function (b) {
      b.classList.toggle('active', (b.getAttribute('data-reason-filter') || '') === (f.reason || ''));
    });
    $$('#kind-filters [data-kind-filter]').forEach(function (b) {
      b.classList.toggle('active', (b.getAttribute('data-kind-filter') || '') === (f.kind || ''));
    });
    $$('#date-presets [data-date-preset]').forEach(function (b) {
      b.classList.toggle('active', (b.getAttribute('data-date-preset') || '') === (activeDatePreset() || ''));
    });
    $$('#chat-type-tabs [data-chat-tab]').forEach(function (b) {
      b.classList.toggle('active', (b.getAttribute('data-chat-tab') || '') === (rec.chatTab || 'c2c'));
    });
    const dateFrom = $('#filter-date-from');
    const dateTo = $('#filter-date-to');
    if (dateFrom) dateFrom.value = f.date_from || '';
    if (dateTo) dateTo.value = f.date_to || '';
    const compact = $('#records-compact');
    if (compact) compact.checked = !!rec.compact;
    $$('#records-view-switch [data-view]').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-view') === rec.view);
    });
  }

  function segmentCardHTML(seg) {
    registerSegment(seg);
    const rec = state.records;
    const sid = seg.segment_id;
    const fullMsgs = seg.messages || [];
    const total = fullMsgs.length;
    const anchorCount = fullMsgs.filter(function (m) { return m.is_anchor; }).length;
    const contextExpanded = rec.expandedContext.has(sid);
    let msgs = fullMsgs.slice();
    let hiddenCtx = 0;
    if (rec.compact && !contextExpanded) {
      const onlyAnchors = msgs.filter(function (m) { return m.is_anchor; });
      hiddenCtx = total - onlyAnchors.length;
      msgs = onlyAnchors;
    }
    let hiddenTail = 0;
    if (!rec.expanded.has(sid) && msgs.length > 32) {
      hiddenTail = msgs.length - 26;
      msgs = msgs.slice(0, 26);
    }
    let footer = '';
    if (rec.compact && hiddenCtx > 0) {
      footer += contextExpanded
        ? '<button type="button" class="thread-more" data-collapse-context="' + esc(sid) + '">' + icon('chevron-down') + '收起上下文</button>'
        : '<button type="button" class="thread-more" data-expand-context="' + esc(sid) + '">' + icon('layers') + '展开 ' + hiddenCtx + ' 条上下文</button>';
    }
    if (hiddenTail > 0) {
      footer += '<button type="button" class="thread-more" data-expand-seg="' + esc(sid) + '">' + icon('chevron-down') + '展开其余 ' + hiddenTail + ' 条消息</button>';
    } else if (rec.expanded.has(sid) && msgs.length > 32) {
      footer += '<button type="button" class="thread-more" data-collapse-seg="' + esc(sid) + '">' + icon('chevron-down') + '收起长片段</button>';
    }
    const summaryBadges = [];
    if (rec.compact) summaryBadges.push('仅显示锚点' + (contextExpanded ? '与上下文' : ''));
    else summaryBadges.push('锚点高亮 · 上下文淡显');
    return (
      '<article class="segment-card glass" data-segment="' + esc(sid) + '">' +
      segmentHeaderHTML(seg) +
      '<div class="seg-hint"><span>' + icon('info') + summaryBadges.join(' · ') + '</span>' +
      '<span class="seg-anchor-pill">' + icon('star') + anchorCount + ' 锚点 / ' + total + ' 消息</span></div>' +
      renderBubbles(seg, msgs, rec.filters.q || '') +
      (footer ? '<div class="thread-footer">' + footer + '</div>' : '') +
      '</article>'
    );
  }

  function renderSegmentsResults() {
    const rec = state.records;
    const el = $('#records-results');
    if (!el) return;
    updateRecordsCount();
    if (!rec.segments.length) {
      el.innerHTML = emptyState('没有匹配的片段', '换个筛选条件或清空搜索词试试。', '<button class="btn btn-primary" id="records-empty-reset">' + icon('rotate') + '重置筛选</button>');
      updateLoadMore();
      return;
    }
    el.innerHTML = rec.segments.map(segmentCardHTML).join('');
    updateLoadMore();
  }

  function flatMessageHTML(m) {
    const sender = m.sender || {};
    const me = !!sender.is_me;
    const who = me ? '我' : (sender.name || '未知');
    const q = state.records.filters.q || '';
    return (
      '<div class="flat-msg ' + (m.is_anchor ? 'anchor ' : '') + (me ? 'me ' : '') + 'k-' + esc(m.kind || 'other') + '">' +
      '<div class="flat-time">' + esc(fmtTime(m.time)) + '</div>' +
      '<div class="flat-rail"><span class="rail-dot"></span></div>' +
      '<div class="flat-body">' +
      '<div class="flat-meta">' +
      '<span class="avatar xs ' + avatarClass(who) + (me ? ' avatar-me' : '') + '">' + esc(me ? '我' : initialOf(who)) + '</span>' +
      '<b class="flat-sender">' + esc(who) + '</b>' +
      '<a class="chat-chip" href="#/records?chat=' + encodeURIComponent(m.chat_key || '') + '">' + icon(m.chat_type === 'group' ? 'users' : 'message') + esc(m.chat_name || '') + '</a>' +
      (m.is_anchor ? reasonChips(m.anchor_reasons || [], true) : '<span class="ctx-tag">上下文</span>') +
      kindPill(m.kind || 'other') +
      '<button type="button" class="icon-btn tiny msg-copy" data-copy-msg="' + esc(m.text || '') + '" title="复制">' + icon('copy') + '</button>' +
      '</div>' +
      '<div class="flat-text">' + highlight(m.text || '', q) + '</div>' +
      '</div></div>'
    );
  }

  function renderMessagesResults() {
    const rec = state.records;
    const el = $('#records-results');
    if (!el) return;
    updateRecordsCount();
    if (!rec.messages.length) {
      el.innerHTML = emptyState('没有匹配的消息', '没有找到符合条件的消息，试试调整搜索词或筛选。', '<button class="btn btn-primary" id="records-empty-reset">' + icon('rotate') + '重置筛选</button>');
      updateLoadMore();
      return;
    }
    const parts = [];
    let lastDay = '';
    rec.messages.forEach(function (m) {
      if (m.day !== lastDay) {
        lastDay = m.day;
        parts.push('<div class="day-divider"><span class="day-label">' + esc(m.day || '') + '</span><span class="day-week">' + esc(weekdayCn(m.day)) + '</span><span class="day-line"></span></div>');
      }
      parts.push(flatMessageHTML(m));
    });
    el.innerHTML = '<div class="flat-timeline glass">' + parts.join('') + '</div>';
    updateLoadMore();
  }

  function updateLoadMore() {
    const wrap = $('#records-load-more-wrap');
    if (!wrap) return;
    const rec = state.records;
    const loaded = rec.view === 'segments' ? rec.segments.length : rec.messages.length;
    if (rec.loading) {
      wrap.innerHTML = '<div class="loading-row"><span class="spinner sm"></span><span>正在加载更多…</span></div>';
      return;
    }
    if (loaded < rec.total) {
      wrap.innerHTML = '<button type="button" class="btn btn-ghost btn-loadmore" id="btn-records-loadmore">' + icon('chevron-down') + '<span>加载更多</span><small>' + fmtInt(loaded) + ' / ' + fmtInt(rec.total) + '</small></button>';
    } else if (loaded > 0) {
      wrap.innerHTML = '<div class="loaded-end">— 已加载全部 ' + fmtInt(rec.total) + ' 项 —</div>';
    } else {
      wrap.innerHTML = '';
    }
  }

  async function loadRecords(reset) {
    const rec = state.records;
    if (rec.loading && !reset) return;
    const token = ++recordLoadToken;
    rec.loading = true;
    if (reset) {
      rec.offset = 0;
      rec.segments = [];
      rec.messages = [];
      renderRecordsSkeleton();
    }
    updateRecordsCount();
    updateLoadMore();
    const params = recordsQueryParams();
    params.offset = rec.offset;
    try {
      if (rec.view === 'messages') {
        params.limit = 50;
        if (rec.compact) params.anchor_only = '1';
        const res = await api.get('/api/messages', params);
        if (token !== recordLoadToken) return;
        rec.total = res.total || 0;
        rec.messages = reset ? (res.messages || []) : rec.messages.concat(res.messages || []);
        rec.offset = rec.messages.length;
      } else {
        params.limit = rec.limit || 12;
        const res = await api.get('/api/segments', params);
        if (token !== recordLoadToken) return;
        rec.total = res.total || 0;
        rec.segments = reset ? (res.segments || []) : rec.segments.concat(res.segments || []);
        rec.offset = rec.segments.length;
      }
      rec.loading = false;
      if (rec.view === 'messages') renderMessagesResults();
      else renderSegmentsResults();
    } catch (e) {
      if (token !== recordLoadToken) return;
      rec.loading = false;
      updateRecordsCount();
      const el = $('#records-results');
      if (el) {
        el.innerHTML = '<div class="error-state glass"><div class="error-icon">' + icon('alert') + '</div><div class="error-title">加载记录失败</div><div class="error-desc">' + esc(e.message || '未知错误') + '</div><button class="btn btn-primary" id="records-retry">' + icon('rotate') + '重试</button></div>';
      }
      updateLoadMore();
      toast(e.message || '加载失败', 'error');
    }
  }

  function applyRecordsQueryFilters() {
    const q = state.query || {};
    const qj = JSON.stringify(q);
    const rec = state.records;
    if (rec._lastQuery === qj) return;
    rec._lastQuery = qj;
    if (Object.keys(q).length === 0) {
      rec.filters = { chat: '', target: '', reason: '', kind: '', date_from: '', date_to: '', q: '' };
      return;
    }
    if (q.chat !== undefined) rec.filters.chat = q.chat || '';
    if (q.target !== undefined) rec.filters.target = q.target || '';
    if (q.reason !== undefined) rec.filters.reason = q.reason || '';
    if (q.kind !== undefined) rec.filters.kind = q.kind || '';
    if (q.date_from !== undefined) rec.filters.date_from = q.date_from || '';
    if (q.date_to !== undefined) rec.filters.date_to = q.date_to || '';
    if (q.q !== undefined) rec.filters.q = q.q || '';
  }

  function bindRecordsEvents(view) {
    const rec = state.records;
    const search = $('#records-search', view);
    let searchTimer = null;
    if (search) {
      search.addEventListener('input', function () {
        const clearBtn = $('#btn-search-clear', view);
        if (clearBtn) clearBtn.style.display = search.value ? 'flex' : 'none';
        clearTimeout(searchTimer);
        searchTimer = setTimeout(function () {
          rec.filters.q = search.value.trim();
          rec.offset = 0;
          loadRecords(true);
        }, 320);
      });
    }
    const clearBtn = $('#btn-search-clear', view);
    if (clearBtn) {
      clearBtn.addEventListener('click', function () {
        if (search) { search.value = ''; search.focus(); }
        clearBtn.style.display = 'none';
        rec.filters.q = '';
        rec.offset = 0;
        loadRecords(true);
      });
    }
    const chatList = $('#chat-filter-list', view);
    if (chatList) {
      chatList.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-chat-filter]');
        if (!btn) return;
        rec.filters.chat = btn.getAttribute('data-chat-filter') || '';
        rec.offset = 0;
        syncRecordsFilterUI();
        loadRecords(true);
      });
    }
    const chatTabs = $('#chat-type-tabs', view);
    if (chatTabs) {
      chatTabs.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-chat-tab]');
        if (!btn) return;
        const tab = btn.getAttribute('data-chat-tab') === 'group' ? 'group' : 'c2c';
        if (tab === rec.chatTab) return;
        const prev = rec.filters.chat || '';
        rec.chatTab = tab;
        if (prev) {
          const chats = (state.chats && state.chats.chats) || [];
          const c = chats.find(function (x) { return x.chat_key === prev; });
          if (!c || (c.chat_type === 'group' ? 'group' : 'c2c') !== tab) rec.filters.chat = '';
        }
        const list = $('#chat-filter-list', view);
        if (list) list.innerHTML = chatFilterItemsHTML();
        chatTabs.innerHTML = chatTypeTabsHTML();
        syncRecordsFilterUI();
        if ((rec.filters.chat || '') !== prev) {
          rec.offset = 0;
          loadRecords(true);
        }
      });
    }
    const targetWrap = $('#target-filters', view);
    if (targetWrap) {
      targetWrap.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-target-filter]');
        if (!btn) return;
        const val = btn.getAttribute('data-target-filter') || '';
        rec.filters.target = (val && rec.filters.target === val) ? '' : val;
        rec.offset = 0;
        syncRecordsFilterUI();
        loadRecords(true);
      });
    }
    const datePresets = $('#date-presets', view);
    if (datePresets) {
      datePresets.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-date-preset]');
        if (!btn) return;
        const range = datePresetRange(btn.getAttribute('data-date-preset') || 'all');
        rec.filters.date_from = range.from;
        rec.filters.date_to = range.to;
        rec.offset = 0;
        syncRecordsFilterUI();
        loadRecords(true);
      });
    }
    const reasonWrap = $('#reason-filters', view);
    if (reasonWrap) {
      reasonWrap.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-reason-filter]');
        if (!btn) return;
        const val = btn.getAttribute('data-reason-filter') || '';
        rec.filters.reason = rec.filters.reason === val ? '' : val;
        rec.offset = 0;
        syncRecordsFilterUI();
        loadRecords(true);
      });
    }
    const kindWrap = $('#kind-filters', view);
    if (kindWrap) {
      kindWrap.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-kind-filter]');
        if (!btn) return;
        const val = btn.getAttribute('data-kind-filter') || '';
        rec.filters.kind = rec.filters.kind === val ? '' : val;
        rec.offset = 0;
        syncRecordsFilterUI();
        loadRecords(true);
      });
    }
    const dateFrom = $('#filter-date-from', view);
    const dateTo = $('#filter-date-to', view);
    if (dateFrom) dateFrom.addEventListener('change', function () { rec.filters.date_from = dateFrom.value || ''; rec.offset = 0; syncRecordsFilterUI(); loadRecords(true); });
    if (dateTo) dateTo.addEventListener('change', function () { rec.filters.date_to = dateTo.value || ''; rec.offset = 0; syncRecordsFilterUI(); loadRecords(true); });
    const resetBtn = $('#btn-reset-filters', view);
    if (resetBtn) {
      resetBtn.addEventListener('click', function () {
        rec.filters = { chat: '', target: '', reason: '', kind: '', date_from: '', date_to: '', q: '' };
        if (search) search.value = '';
        if (clearBtn) clearBtn.style.display = 'none';
        rec.offset = 0;
        syncRecordsFilterUI();
        loadRecords(true);
      });
    }
    const compact = $('#records-compact', view);
    if (compact) {
      compact.addEventListener('change', function () {
        rec.compact = !!compact.checked;
        syncRecordsFilterUI();
        if (rec.view === 'messages') {
          rec.offset = 0;
          loadRecords(true);
        } else {
          renderSegmentsResults();
          updateRecordsCount();
        }
      });
    }
    const viewSwitch = $('#records-view-switch', view);
    if (viewSwitch) {
      viewSwitch.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-view]');
        if (!btn) return;
        const v = btn.getAttribute('data-view');
        if (v === rec.view) return;
        rec.view = v;
        rec.offset = 0;
        rec.segments = [];
        rec.messages = [];
        syncRecordsFilterUI();
        loadRecords(true);
      });
    }
    const results = $('#records-results', view);
    if (results) {
      results.addEventListener('click', function (e) {
        const openBtn = e.target.closest('[data-open-seg]');
        if (openBtn) {
          e.preventDefault();
          openSegmentModal(openBtn.getAttribute('data-open-seg'));
          return;
        }
        const expSeg = e.target.closest('[data-expand-seg]');
        if (expSeg) {
          rec.expanded.add(expSeg.getAttribute('data-expand-seg'));
          renderSegmentsResults();
          return;
        }
        const colSeg = e.target.closest('[data-collapse-seg]');
        if (colSeg) {
          rec.expanded.delete(colSeg.getAttribute('data-collapse-seg'));
          renderSegmentsResults();
          return;
        }
        const expCtx = e.target.closest('[data-expand-context]');
        if (expCtx) {
          rec.expandedContext.add(expCtx.getAttribute('data-expand-context'));
          renderSegmentsResults();
          return;
        }
        const colCtx = e.target.closest('[data-collapse-context]');
        if (colCtx) {
          rec.expandedContext.delete(colCtx.getAttribute('data-collapse-context'));
          renderSegmentsResults();
          return;
        }
        const copyMsg = e.target.closest('[data-copy-msg]');
        if (copyMsg) {
          e.preventDefault();
          copyText(copyMsg.getAttribute('data-copy-msg') || '', '消息已复制');
          return;
        }
        const copySeg = e.target.closest('[data-copy-seg]');
        if (copySeg) {
          e.preventDefault();
          const seg = SEGMENT_MAP.get(copySeg.getAttribute('data-copy-seg'));
          if (seg) copyText(segmentToMarkdown(seg), '片段 Markdown 已复制');
          return;
        }
        if (e.target.closest('#records-empty-reset')) {
          rec.filters = { chat: '', target: '', reason: '', kind: '', date_from: '', date_to: '', q: '' };
          if (search) search.value = '';
          rec.offset = 0;
          syncRecordsFilterUI();
          loadRecords(true);
          return;
        }
        if (e.target.closest('#records-retry')) {
          loadRecords(true);
          return;
        }
      });
    }
    const loadMoreWrap = $('#records-load-more-wrap', view);
    if (loadMoreWrap) {
      loadMoreWrap.addEventListener('click', function (e) {
        if (e.target.closest('#btn-records-loadmore')) loadRecords(false);
      });
    }
  }

  function renderRecords(view) {
    if (!state.chats || !state.overview) {
      view.innerHTML = emptyState('正在加载记录…', '请稍候，正在读取本地数据库。', '');
      QQR.app.refreshCore().then(function () { if (state.route === 'records') QQR.views.renderRecords(view); });
      return;
    }
    applyRecordsQueryFilters();
    syncChatTabWithSelection();
    validateRecordTarget();
    const rec = state.records;
    const f = rec.filters;
    view.innerHTML =
      '<div class="records-page" id="records-view-root">' +
      '<aside class="filter-panel glass">' +
      '<div class="filter-head"><div class="filter-title">' + icon('filter') + '筛选</div><button type="button" class="btn-text" id="btn-reset-filters">重置</button></div>' +
      '<div class="search-box">' + icon('search') + '<input id="records-search" type="search" placeholder="搜索消息、发送者、会话… (/)" value="' + esc(f.q || '') + '" autocomplete="off">' +
      '<button type="button" class="search-clear" id="btn-search-clear" style="display:' + (f.q ? 'flex' : 'none') + '">' + icon('close') + '</button></div>' +
      '<div class="filter-group"><div class="filter-label">' + icon('user') + '锚点对象</div><div class="chip-wrap" id="target-filters">' + targetFilterChipsHTML() + '</div></div>' +
      '<div class="filter-group"><div class="filter-label">' + icon('calendar') + '日期筛选</div><div class="preset-row" id="date-presets">' + datePresetHTML() + '</div>' +
      '<div class="date-range"><input type="date" id="filter-date-from" value="' + esc(f.date_from || '') + '"><span>至</span><input type="date" id="filter-date-to" value="' + esc(f.date_to || '') + '"></div></div>' +
      '<div class="filter-group"><div class="filter-label">' + icon('chat') + '会话<span>' + (((state.chats && state.chats.chats) || []).length) + '</span></div>' +
      '<div class="segment-tabs chat-type-tabs" id="chat-type-tabs">' + chatTypeTabsHTML() + '</div>' +
      '<div class="chat-filter-list" id="chat-filter-list">' + chatFilterItemsHTML() + '</div></div>' +
      '<div class="filter-group"><div class="filter-label">' + icon('sparkles') + '锚点类型</div><div class="chip-wrap" id="reason-filters">' + reasonFilterChipsHTML() + '</div></div>' +
      '<div class="filter-group"><div class="filter-label">' + icon('layers') + '消息类型</div><div class="chip-wrap" id="kind-filters">' + kindFilterChipsHTML() + '</div></div>' +
      '</aside>' +
      '<section class="records-main">' +
      '<div class="records-toolbar glass">' +
      '<div class="results-summary"><div class="results-count" id="records-count">加载中…</div><div class="results-sub" id="records-sub"></div></div>' +
      '<div class="toolbar-actions">' +
      '<label class="switch-inline"><input type="checkbox" id="records-compact" ' + (rec.compact ? 'checked' : '') + '><span class="switch"></span><span>仅看锚点</span></label>' +
      '<div class="view-switch" id="records-view-switch"><button type="button" data-view="segments" class="' + (rec.view === 'segments' ? 'active' : '') + '">' + icon('layers') + '片段</button><button type="button" data-view="messages" class="' + (rec.view === 'messages' ? 'active' : '') + '">' + icon('message') + '消息流</button></div>' +
      '</div></div>' +
      '<div id="records-results" class="records-results"></div>' +
      '<div id="records-load-more-wrap" class="load-more-wrap"></div>' +
      '</section></div>';
    bindRecordsEvents(view);
    syncRecordsFilterUI();
    loadRecords(true);
  }

  // -------------------------------------------------------------------------
  // AI page
  // -------------------------------------------------------------------------

  const AI_PRESETS = {
    openai: { label: 'OpenAI', base: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
    deepseek: { label: 'DeepSeek', base: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
    moonshot: { label: 'Moonshot', base: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k' },
    siliconflow: { label: '硅基流动', base: 'https://api.siliconflow.cn/v1', model: 'Qwen/Qwen2.5-72B-Instruct' },
    custom: { label: '自定义', base: '', model: '' },
  };
  const AI_FOCUS_LIST = [
    { key: 'comprehensive', label: '全面', icon: 'sparkles' },
    { key: 'thinking', label: '思考', icon: 'brain' },
    { key: 'social', label: '社交', icon: 'users' },
    { key: 'emotion', label: '情绪', icon: 'activity' },
  ];
  const AI_MODE_LIST = [
    { key: 'fast', title: '快速', desc: '单次分析', note: '约 2.5 万字内' },
    { key: 'standard', title: '标准', desc: '单次分析', note: '约 6 万字内', badge: '推荐' },
    { key: 'deep', title: '深度', desc: '分段阅读 + 汇总', note: '最多 12 段', badge: '更全面' },
  ];
  const FOCUS_LABELS = { comprehensive: '全面', thinking: '思考', social: '社交', emotion: '情绪' };

  function aiFocusLabel(k) { return FOCUS_LABELS[k] || k || '全面'; }
  function aiModeLabel(k) { return k === 'deep' ? '深度' : k === 'fast' ? '快速' : '标准'; }

  function aiEvalScopeLabel(ev) {
    if (ev.scope_type === 'day') return (ev.date_from || '') + ' 当天';
    if (ev.scope_type === 'range') return (ev.date_from || '') + ' ~ ' + (ev.date_to || '');
    return '整体记录';
  }

  function aiTargetList() {
    const out = [];
    const appCfg = (state.appSettings && state.appSettings.config) || {};
    const cfgTargets = (state.aiConfig && Array.isArray(state.aiConfig.targets)) ? state.aiConfig.targets : [];
    const selfCfg = cfgTargets.find(function (t) { return t.kind === 'me'; }) || {};
    const selfUin = appCfg.account_uin || selfCfg.uin || ((state.overview && state.overview.account && state.overview.account.uin) || '');
    out.push({ key: 'me', kind: 'me', name: '我', uin: String(selfUin || ''), uid: '', label: '我（自己）' });
    let others = Array.isArray(appCfg.other_anchors) ? appCfg.other_anchors : [];
    if (!others.length) others = cfgTargets.filter(function (t) { return t.kind === 'other'; });
    others.forEach(function (a) {
      const key = a.key || (a.uin ? ('u:' + a.uin) : (a.uid ? ('d:' + a.uid) : ''));
      if (!key) return;
      const name = a.name || a.remark || a.nick || a.uin || a.uid || '未命名';
      out.push({
        key: key,
        kind: 'other',
        name: name,
        uin: String(a.uin || ''),
        uid: a.uid || '',
        label: name + (a.uin ? ' · QQ ' + a.uin : ''),
      });
    });
    return out;
  }

  function aiCurrentTarget() {
    const list = aiTargetList();
    const wanted = state.ai.target || 'me';
    const found = list.find(function (t) { return t.key === wanted; }) || list[0];
    state.ai.target = found.key;
    return found;
  }

  function renderAI(view) {
    const ai = state.ai;
    const ov = state.overview || {};
    const totals = ov.totals || {};
    const lastDay = totals.last_day || todayStr();
    if (!ai.date) ai.date = lastDay;
    if (!ai.date_to) ai.date_to = lastDay;
    if (!ai.date_from) ai.date_from = addDaysStr(lastDay, -6);
    const cfg = state.aiConfig || {
      base_url: 'https://api.openai.com/v1',
      model: 'gpt-4o-mini',
      has_key: false,
      key_masked: '',
      saved: false,
    };
    const baseUrl = cfg.base_url || 'https://api.openai.com/v1';
    const modelName = cfg.model || 'gpt-4o-mini';
    let activePreset = 'custom';
    Object.keys(AI_PRESETS).forEach(function (k) {
      if (k !== 'custom' && AI_PRESETS[k].base === baseUrl) activePreset = k;
    });
    const targets = aiTargetList();
    const currentTarget = targets.find(function (t) { return t.key === (ai.target || 'me'); }) || targets[0];
    ai.target = currentTarget.key;
    const targetOptionsHTML = targets.map(function (t) {
      return '<option value="' + esc(t.key) + '"' + (t.key === currentTarget.key ? ' selected' : '') + '>' + esc(t.label) + '</option>';
    }).join('');

    view.innerHTML =
      '<div class="ai-page">' +
      '<div class="ai-layout">' +
      '<aside class="card ai-controls">' +
      '<div class="ai-controls-body">' +

      '<div class="panel-section">' +
      '<div class="section-title">' + icon('key') + 'AI 服务配置</div>' +
      '<div class="preset-row" id="ai-presets">' +
      Object.keys(AI_PRESETS).map(function (k) {
        return '<button type="button" class="chip preset-chip ' + (activePreset === k ? 'active' : '') + '" data-preset="' + k + '">' + esc(AI_PRESETS[k].label) + '</button>';
      }).join('') +
      '</div>' +
      '<label class="field-label">Base URL</label>' +
      '<div class="input-wrap">' + icon('globe') + '<input id="ai-base-url" spellcheck="false" autocomplete="off" value="' + esc(baseUrl) + '" placeholder="https://api.openai.com/v1"></div>' +
      '<label class="field-label">模型名称</label>' +
      '<div class="input-wrap">' + icon('cpu') + '<input id="ai-model" spellcheck="false" autocomplete="off" value="' + esc(modelName) + '" placeholder="gpt-4o-mini"></div>' +
      '<label class="field-label">API Key <span class="label-hint" id="ai-key-hint">' + (cfg.has_key ? '已保存 ' + esc(cfg.key_masked || '密钥') + '，留空继续使用' : '需要手动填写') + '</span></label>' +
      '<div class="input-wrap">' + icon('lock') + '<input id="ai-key" type="password" spellcheck="false" autocomplete="new-password" placeholder="' + (cfg.has_key ? '已保存：' + esc(cfg.key_masked || '') + '（留空沿用）' : 'sk-...') + '">' +
      '<button type="button" class="icon-btn inside" id="ai-key-toggle" title="显示或隐藏 API Key">' + icon('eye') + '</button></div>' +
      '<label class="check-row"><input type="checkbox" id="ai-persist" checked><span class="switch sm"></span><span>保存配置到本机 <small>不勾选则只在本次服务会话有效</small></span></label>' +
      '<div class="config-actions">' +
      '<button type="button" class="btn btn-primary btn-block" id="btn-ai-save">' + icon('check') + '保存配置</button>' +
      '<div class="row-2"><button type="button" class="btn btn-ghost" id="btn-ai-test">' + icon('zap') + '测试连接</button>' +
      '<button type="button" class="btn btn-ghost danger-text" id="btn-ai-clear">清除密钥</button></div></div>' +
      '<div id="ai-test-result" class="inline-result"></div>' +
      '<div class="privacy-note">' + icon('shield') + '<span>API Key 会保存在本机 <code>data/state/ai_config.json</code>；聊天记录只会发送给你填写的 AI 接口。</span></div>' +
      '</div>' +

      '<div class="panel-section">' +
      '<div class="section-title">' + icon('users') + '分析对象</div>' +
      '<div class="input-wrap">' + icon('users') + '<select id="ai-target" title="选择要分析的人">' + targetOptionsHTML + '</select></div>' +
      '<p class="ai-target-hint">' + (targets.length > 1
        ? '可分析「我」，也可以分析已添加的其他锚点。分析其他人时会使用 TA 的发言、被 @/回复/提到或关键词命中的消息及上下文。'
        : '目前只有「我」。在「设置与抓取 → 记录规则 → 其他人的锚点」添加好友后，这里就能选择 TA。') + '</p>' +
      '</div>' +

      '<div class="panel-section">' +
      '<div class="section-title">' + icon('calendar') + '评价范围</div>' +
      '<div class="segment-tabs" id="ai-scope-tabs">' +
      '<button type="button" data-scope="day">当天</button><button type="button" data-scope="range">时间段</button><button type="button" data-scope="all">整体</button></div>' +
      '<div class="scope-fields scope-day"><label class="field-label">选择日期</label><input type="date" id="ai-date" value="' + esc(ai.date) + '"></div>' +
      '<div class="scope-fields scope-range"><div class="row-2"><div><label class="field-label">开始日期</label><input type="date" id="ai-date-from" value="' + esc(ai.date_from) + '"></div>' +
      '<div><label class="field-label">结束日期</label><input type="date" id="ai-date-to" value="' + esc(ai.date_to) + '"></div></div></div>' +
      '<div class="scope-fields scope-all"><div class="scope-all-hint">' + icon('info') + '将使用目前本地已保存的全部记录（' + fmtInt(totals.messages || 0) + ' 条消息，' + fmtInt(totals.active_days || 0) + ' 天）</div></div>' +
      '<div class="preview-card" id="ai-scope-preview"><div class="preview-loading"><span class="spinner sm"></span><span>正在统计范围…</span></div></div>' +
      '</div>' +

      '<div class="panel-section">' +
      '<div class="section-title">' + icon('cpu') + '分析模式</div>' +
      '<div class="mode-grid" id="ai-modes">' +
      AI_MODE_LIST.map(function (m) {
        return '<button type="button" class="mode-card ' + (ai.mode === m.key ? 'active' : '') + '" data-mode="' + m.key + '">' +
          (m.badge ? '<span class="mode-badge">' + esc(m.badge) + '</span>' : '') +
          '<b>' + esc(m.title) + '</b><span>' + esc(m.desc) + '</span><small>' + esc(m.note) + '</small></button>';
      }).join('') +
      '</div>' +
      '<div class="field-label">评价侧重</div>' +
      '<div class="chip-wrap" id="ai-focuses">' +
      AI_FOCUS_LIST.map(function (f) {
        return '<button type="button" class="filter-chip ' + (ai.focus === f.key ? 'active' : '') + '" data-focus="' + f.key + '">' + icon(f.icon) + '<span>' + esc(f.label) + '</span></button>';
      }).join('') +
      '</div></div>' +
      '</div>' +

      '<div class="generate-zone">' +
      '<button type="button" class="btn btn-ai btn-block" id="btn-ai-generate">' + icon('sparkles') + '<span>开始生成 AI 评价</span></button>' +
      '<button type="button" class="btn btn-ghost btn-block" id="btn-ai-stop" style="display:none">' + icon('stop') + '<span>停止生成</span></button>' +
      '<p class="generate-note">' + icon('info') + 'AI 评价可能有偏差，请把它当作一面参考的镜子，而不是标准答案。</p>' +
      '</div>' +
      '</aside>' +

      '<section class="ai-report-area">' +
      '<div id="ai-report" class="card ai-report"></div>' +
      '<div class="card ai-history-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('history') + '历史评价 <span class="count-badge" id="ai-history-count">0</span></div><div class="card-sub">保存在本地数据库，点击可回看完整报告</div></div>' +
      '<button type="button" class="icon-btn" id="btn-ai-history-refresh" title="刷新历史">' + icon('refresh') + '</button></div>' +
      '<div id="ai-history-list" class="history-list"><div class="mini-empty">正在加载历史…</div></div>' +
      '</div></section>' +
      '</div></div>';

    bindAIEvents(view);
    bindQuickCapture(view);
    updateAIScopeUI();
    updateAIKeyHint();
    updateAIButtons();
    renderAIReportArea();
    renderAIHistoryList();
    updateAIPreview();
    loadAIHistory();
  }

  function updateAIKeyHint() {
    const cfg = state.aiConfig || {};
    const hint = $('#ai-key-hint');
    const keyInput = $('#ai-key');
    if (hint) hint.textContent = cfg.has_key ? '已保存 ' + (cfg.key_masked || '密钥') + '，留空继续使用' : '需要手动填写';
    if (keyInput) keyInput.placeholder = cfg.has_key ? '已保存：' + (cfg.key_masked || '') + '（留空沿用）' : 'sk-...';
  }

  function updateAIScopeUI() {
    const ai = state.ai;
    $$('#ai-scope-tabs [data-scope]').forEach(function (b) { b.classList.toggle('active', b.getAttribute('data-scope') === ai.scopeType); });
    $$('#ai-modes [data-mode]').forEach(function (b) { b.classList.toggle('active', b.getAttribute('data-mode') === ai.mode); });
    $$('#ai-focuses [data-focus]').forEach(function (b) { b.classList.toggle('active', b.getAttribute('data-focus') === ai.focus); });
    const dayEl = $('.scope-day');
    const rangeEl = $('.scope-range');
    const allEl = $('.scope-all');
    if (dayEl) dayEl.style.display = ai.scopeType === 'day' ? 'block' : 'none';
    if (rangeEl) rangeEl.style.display = ai.scopeType === 'range' ? 'block' : 'none';
    if (allEl) allEl.style.display = ai.scopeType === 'all' ? 'block' : 'none';
    const d = $('#ai-date');
    const df = $('#ai-date-from');
    const dt = $('#ai-date-to');
    if (d && !d.value) d.value = ai.date || '';
    if (df && !df.value) df.value = ai.date_from || '';
    if (dt && !dt.value) dt.value = ai.date_to || '';
  }

  function buildScopePayload(validate) {
    const ai = state.ai;
    const targetKey = aiCurrentTarget().key;
    if (ai.scopeType === 'day') {
      const input = $('#ai-date');
      const d = (input && input.value) || ai.date || '';
      if (!d) { if (validate) toast('请选择评价日期', 'warn'); return null; }
      return { target: targetKey, scope_type: 'day', date: d };
    }
    if (ai.scopeType === 'range') {
      const fi = $('#ai-date-from');
      const ti = $('#ai-date-to');
      const df = (fi && fi.value) || ai.date_from || '';
      const dt = (ti && ti.value) || ai.date_to || '';
      if (!df || !dt) { if (validate) toast('请选择开始和结束日期', 'warn'); return null; }
      return { target: targetKey, scope_type: 'range', date_from: df, date_to: dt };
    }
    return { target: targetKey, scope_type: 'all' };
  }

  function renderAIPreview() {
    const el = $('#ai-scope-preview');
    if (!el) return;
    const p = state.ai.preview;
    if (!p) {
      el.innerHTML = '<div class="preview-loading"><span class="spinner sm"></span><span>正在统计范围…</span></div>';
      return;
    }
    const chars = Number(p.estimated_chars || 0);
    const wan = (chars / 10000).toFixed(chars > 0 && chars < 10000 ? 2 : 1);
    let advice = '';
    if (state.ai.mode === 'deep') {
      advice = '深度模式：约分 ' + (p.deep_chunks_est || 1) + ' 段逐段阅读后汇总（最多 ' + (p.deep_max_chunks || 12) + ' 段）；记录很大时会按时间与重点均匀抽样。';
    } else {
      const budget = state.ai.mode === 'fast' ? (p.fast_budget || 25000) : (p.standard_budget || 60000);
      if (chars > budget) advice = '预计内容超过单次预算，将按时间与重点抽取约 ' + (budget / 10000).toFixed(1) + ' 万字纳入分析。';
      else advice = '内容在单次预算内，将完整纳入本次分析。';
    }
    if (!p.message_count) {
      const who = p.target_kind === 'other' ? ('「' + (p.target_name || 'TA') + '」') : '';
      el.innerHTML = '<div class="preview-empty">' + icon('alert') + '<span>这个范围内没有' + esc(who) + '相关记录，请换一个日期或范围。</span></div>';
      return;
    }
    const isOther = p.target_kind === 'other';
    const targetCount = Number(p.target_messages != null ? p.target_messages : p.my_messages || 0);
    const countText = isOther
      ? (fmtInt(p.message_count) + ' 条相关记录 · 分析对象 ' + fmtInt(targetCount) + ' 条')
      : (fmtInt(p.message_count) + ' 条记录 · 我的 ' + fmtInt(p.my_messages) + ' 条');
    el.innerHTML =
      '<div class="preview-head"><span class="preview-scope">' + esc(p.scope_label || '') + '</span>' +
      '<span class="preview-count">' + countText + '</span></div>' +
      '<div class="preview-grid">' +
      '<div><b>' + fmtInt(p.chats) + '</b><span>会话</span></div>' +
      '<div><b>' + fmtInt(p.days) + '</b><span>天</span></div>' +
      '<div><b>约 ' + wan + ' 万</b><span>字符</span></div>' +
      '</div>' +
      '<div class="preview-advice">' + icon('info') + '<span>' + esc(advice) + '</span></div>';
  }

  function updateAIPreview() {
    clearTimeout(aiPreviewTimer);
    const el = $('#ai-scope-preview');
    if (el) el.innerHTML = '<div class="preview-loading"><span class="spinner sm"></span><span>正在统计范围…</span></div>';
    const seq = (state.ai._previewSeq = (state.ai._previewSeq || 0) + 1);
    aiPreviewTimer = setTimeout(async function () {
      const payload = buildScopePayload(false);
      if (!payload) return;
      try {
        const p = await api.post('/api/ai/preview', payload);
        if (seq !== state.ai._previewSeq) return;
        state.ai.preview = p;
        renderAIPreview();
      } catch (e) {
        if (seq !== state.ai._previewSeq) return;
        const el2 = $('#ai-scope-preview');
        if (el2) el2.innerHTML = '<div class="preview-empty">' + icon('alert') + '<span>' + esc(e.message || '统计失败') + '</span></div>';
      }
    }, 220);
  }

  function updateAIButtons() {
    const ai = state.ai;
    const gen = $('#btn-ai-generate');
    const stop = $('#btn-ai-stop');
    const targetSel = $('#ai-target');
    if (targetSel) targetSel.disabled = !!ai.streaming;
    if (gen) {
      gen.disabled = !!ai.streaming;
      gen.innerHTML = ai.streaming
        ? '<span class="spinner sm"></span><span>AI 正在生成评价…</span>'
        : icon('sparkles') + '<span>开始生成 AI 评价</span>';
    }
    if (stop) stop.style.display = ai.streaming ? 'inline-flex' : 'none';
  }

  async function saveAIConfig(silent) {
    const base = $('#ai-base-url');
    const model = $('#ai-model');
    const key = $('#ai-key');
    const persist = $('#ai-persist');
    if (!base || !model) return null;
    const payload = {
      base_url: base.value.trim(),
      model: model.value.trim(),
      api_key: key ? key.value.trim() : '',
      persist: persist ? !!persist.checked : true,
    };
    try {
      const cfg = await api.post('/api/ai/config', payload);
      state.aiConfig = cfg;
      if (key) key.value = '';
      updateAIKeyHint();
      if (!silent) toast('AI 配置已保存', 'success');
      return cfg;
    } catch (e) {
      toast(e.message || '保存 AI 配置失败', 'error');
      return null;
    }
  }

  async function testAIConnection() {
    const base = $('#ai-base-url');
    const model = $('#ai-model');
    const key = $('#ai-key');
    const result = $('#ai-test-result');
    const btn = $('#btn-ai-test');
    if (!base || !model || !result) return;
    const body = { base_url: base.value.trim(), model: model.value.trim() };
    if (key && key.value.trim()) body.api_key = key.value.trim();
    if (!body.base_url || !body.model) {
      result.innerHTML = '<span class="bad">' + icon('alert') + '请填写 Base URL 与模型名称</span>';
      return;
    }
    if (!body.api_key && !(state.aiConfig && state.aiConfig.has_key)) {
      result.innerHTML = '<span class="bad">' + icon('alert') + '请先填写 API Key</span>';
      return;
    }
    if (btn) btn.disabled = true;
    result.innerHTML = '<span class="testing"><span class="spinner sm"></span>正在测试连接…</span>';
    try {
      const r = await api.post('/api/ai/test', body);
      if (r.ok) {
        result.innerHTML = '<span class="ok">' + icon('check') + '连接成功 · ' + fmtInt(r.latency_ms) + ' ms · ' + esc(r.model || body.model) + '</span>';
      } else {
        result.innerHTML = '<span class="bad">' + icon('alert') + esc(r.error || '连接失败') + '</span>';
      }
    } catch (e) {
      result.innerHTML = '<span class="bad">' + icon('alert') + esc(e.message || '连接失败') + '</span>';
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function clearAIKey() {
    const ok = await confirmDialog({
      title: '清除 API Key',
      message: '确定清除保存在本机的 API Key 吗？清除后需要重新填写才能生成评价。',
      confirmText: '清除密钥',
      danger: true,
    });
    if (!ok) return;
    try {
      const cfg = await api.post('/api/ai/config', { clear_key: true, persist: true });
      state.aiConfig = cfg;
      const key = $('#ai-key');
      if (key) key.value = '';
      updateAIKeyHint();
      const result = $('#ai-test-result');
      if (result) result.innerHTML = '';
      toast('已清除本地保存的 API Key', 'info');
    } catch (e) {
      toast(e.message || '清除密钥失败', 'error');
    }
  }

  function aiScoreKeys(scores) {
    const preferred = ['思考深度', '表达清晰', '情绪稳定', '好奇心', '社交连接', '行动力'];
    const keys = preferred.filter(function (k) { return Object.prototype.hasOwnProperty.call(scores, k); });
    Object.keys(scores).forEach(function (k) { if (keys.indexOf(k) < 0 && !isNaN(Number(scores[k]))) keys.push(k); });
    return keys.slice(0, 8);
  }

  function renderInsightLists(parsed, targetKind) {
    const isOther = targetKind === 'other';
    const cols = [
      { key: 'highlights', title: '具体亮点', icon: 'star', cls: 'good' },
      { key: 'concerns', title: '可以留意', icon: 'alert', cls: 'warn' },
      { key: 'suggestions', title: isOther ? '相处建议' : '给你的建议', icon: 'wand', cls: 'info' },
    ].filter(function (c) { return Array.isArray(parsed[c.key]) && parsed[c.key].length > 0; });
    if (!cols.length) return '';
    return '<div class="insight-grid">' + cols.map(function (c) {
      return '<div class="insight-card ' + c.cls + '"><div class="insight-head">' + icon(c.icon) + '<span>' + c.title + '</span></div><ul>' +
        parsed[c.key].map(function (x) { return '<li>' + esc(String(x)) + '</li>'; }).join('') + '</ul></div>';
    }).join('') + '</div>';
  }

  function completedReportHTML(report) {
    const parsed = report.parsed || md.extractJsonBlock(report.markdown || '') || {};
    const scores = (parsed.scores && typeof parsed.scores === 'object') ? parsed.scores : {};
    const scoreKeys = aiScoreKeys(scores);
    const tags = Array.isArray(parsed.tags) ? parsed.tags : [];
    const targetKind = report.target_kind || 'me';
    const isOther = targetKind === 'other';
    const targetName = report.target_name || '我';
    const headline = parsed.headline || (isOther ? 'AI 画像分析' : 'AI 个人画像');
    const scopeLabel = report.scope_label || (report.stats && report.stats.scope_label) || '';
    const bodyHtml = md.renderMarkdown(report.markdown || '');
    return (
      '<div class="report-shell">' +
      '<div class="report-head">' +
      '<div class="report-head-main">' +
      '<div class="report-eyebrow">' + icon('sparkles') + 'AI 画像 <span class="dot-sep">·</span> 分析对象：' + esc(targetName) + ' <span class="dot-sep">·</span> ' + esc(scopeLabel || '本地记录') + (report.partial ? ' <span class="partial-badge">部分内容</span>' : '') + '</div>' +
      '<h2 class="report-headline">' + esc(headline) + '</h2>' +
      (tags.length ? '<div class="report-tags">' + tags.map(function (t) { return '<span class="tag-chip">' + esc(String(t)) + '</span>'; }).join('') + '</div>' : '') +
      '</div>' +
      '<div class="report-head-side">' +
      (report.model ? '<span class="meta-chip">' + icon('cpu') + esc(report.model) + '</span>' : '') +
      '<span class="meta-chip">' + icon('layers') + esc(aiModeLabel(report.mode)) + ' · ' + esc(aiFocusLabel(report.focus)) + '</span>' +
      (report.duration_seconds ? '<span class="meta-chip">' + icon('clock') + esc(fmtDuration(report.duration_seconds)) + '</span>' : '') +
      (report.created_at ? '<span class="meta-chip">' + icon('calendar') + esc(fmtShort(report.created_at)) + '</span>' : '') +
      '</div></div>' +

      (scoreKeys.length ?
        '<div class="score-section">' +
        '<div class="radar-card"><div class="radar-title">' + icon('activity') + '六维画像</div><div id="ai-radar"></div></div>' +
        '<div class="score-grid">' +
        scoreKeys.map(function (k, i) {
          const v = Math.max(0, Math.min(100, Number(scores[k]) || 0));
          return '<div class="score-card" style="--sc:var(--accent)">' +
            '<div class="score-top"><span>' + esc(k) + '</span><b data-score-num="' + v + '">0</b></div>' +
            '<div class="score-bar"><i data-score-bar="' + v + '"></i></div></div>';
        }).join('') +
        '</div></div>' : '') +

      renderInsightLists(parsed, targetKind) +

      '<div class="report-body markdown-body">' + bodyHtml + '</div>' +

      '<div class="report-actions">' +
      '<button type="button" class="btn btn-primary" data-report-copy>' + icon('copy') + '复制 Markdown</button>' +
      '<button type="button" class="btn btn-ghost" data-report-download>' + icon('download') + '下载 .md</button>' +
      '<button type="button" class="btn btn-ghost" data-report-regen>' + icon('rotate') + '重新生成</button>' +
      (report.id ? '<button type="button" class="btn btn-ghost danger-text" data-report-delete="' + report.id + '">' + icon('trash') + '删除记录</button>' : '') +
      '</div></div>'
    );
  }

  function bindReportActions(root, report) {
    if (!root || !report) return;
    const copyBtn = root.querySelector('[data-report-copy]');
    if (copyBtn) {
      copyBtn.addEventListener('click', function () {
        copyText(md.stripJsonBlock(report.markdown || ''), '评价 Markdown 已复制');
      });
    }
    const dlBtn = root.querySelector('[data-report-download]');
    if (dlBtn) {
      dlBtn.addEventListener('click', function () {
        const parsed = report.parsed || {};
        const isOther = (report.target_kind || 'me') === 'other';
        const targetName = report.target_name || '我';
        const title = parsed.headline || (isOther ? 'AI 画像分析' : 'AI 个人画像');
        const body = md.stripJsonBlock(report.markdown || '');
        const content = '# ' + title + '\n\n- 分析对象：' + targetName + '\n- 范围：' + (report.scope_label || '') + '\n- 模型：' + (report.model || '') + '\n- 生成时间：' + (report.created_at || '') + '\n\n' + body + '\n';
        const stamp = (report.created_at || new Date().toISOString()).replace(/[-:T]/g, '').slice(0, 12);
        const safeTarget = isOther ? String(targetName).replace(/[\\/:*?"<>|]/g, '_').slice(0, 20) : '';
        const baseName = safeTarget ? ('思绪锚点_AI画像_' + safeTarget) : '思绪锚点_AI评价';
        downloadText(baseName + '_' + stamp + '.md', content, 'text/markdown');
      });
    }
    const regenBtn = root.querySelector('[data-report-regen]');
    if (regenBtn) regenBtn.addEventListener('click', function () { startAIEvaluation(report.target_key || state.ai.target); });
    const delBtn = root.querySelector('[data-report-delete]');
    if (delBtn) {
      delBtn.addEventListener('click', function () {
        deleteEvaluation(Number(delBtn.getAttribute('data-report-delete')));
      });
    }
    const retryBtn = root.querySelector('[data-report-retry]');
    if (retryBtn) retryBtn.addEventListener('click', function () { startAIEvaluation(); });
  }

  function renderAIReportArea() {
    const container = $('#ai-report');
    if (!container) return;
    if (state.ai.streaming) {
      if (!$('#ai-stream-body')) renderAIStreamShell();
      else {
        updateAIStreamProgress();
        updateAIStreamBody();
      }
      return;
    }
    if (state.ai.reportError) {
      container.innerHTML =
        '<div class="report-error"><div class="error-orb">' + icon('alert') + '</div><h3>生成评价时遇到问题</h3>' +
        '<p>' + esc(state.ai.reportError) + '</p>' +        '<div class="error-actions"><button type="button" class="btn btn-primary" data-report-retry>' + icon('rotate') + '重试</button></div>' +
        '<div class="error-tip">常见原因：API Key 无效、余额不足、网络无法访问该接口、模型名称不存在或该范围记录过多。</div></div>';
      bindReportActions(container, null);
      return;
    }
    if (state.ai.currentReport) {
      const report = state.ai.currentReport;
      container.innerHTML = completedReportHTML(report);
      bindReportActions(container, report);
      const parsed = report.parsed || {};
      const scores = (parsed.scores && typeof parsed.scores === 'object') ? parsed.scores : {};
      const scoreKeys = aiScoreKeys(scores);
      if (scoreKeys.length) {
        const radarEl = $('#ai-radar', container);
        if (radarEl && charts.radar) charts.radar(radarEl, scores);
        $$('[data-score-num]', container).forEach(function (el) {
          const target = Number(el.getAttribute('data-score-num') || 0);
          const t0 = performance.now();
          function tick(now) {
            const p = Math.min(1, (now - t0) / 800);
            el.textContent = String(Math.round(target * (1 - Math.pow(1 - p, 3))));
            if (p < 1) requestAnimationFrame(tick);
          }
          requestAnimationFrame(tick);
        });
        setTimeout(function () {
          $$('[data-score-bar]', container).forEach(function (el) {
            el.style.width = Math.max(2, Number(el.getAttribute('data-score-bar') || 0)) + '%';
          });
        }, 40);
      }
      return;
    }
    const currentTarget = aiCurrentTarget();
    const isOtherTarget = currentTarget.kind === 'other';
    container.innerHTML =
      '<div class="ai-empty">' +
      '<div class="ai-empty-icon">' + icon('sparkles') + '</div>' +
      '<h3>' + (isOtherTarget ? '准备生成「' + esc(currentTarget.name) + '」的 AI 画像' : '准备生成你的 AI 画像') + '</h3>' +
      '<p>' + (isOtherTarget
        ? '选择范围与模式，然后点击左侧「开始生成 AI 评价」。会用 TA 的发言、被 @/回复/提到或关键词命中的消息及相关上下文来分析。'
        : '填写 API Key、选择范围与模式，然后点击左侧「开始生成 AI 评价」。') + '</p>' +
      '<div class="ai-empty-steps"><div><em>1</em><span>填写 API Key</span></div><div><em>2</em><span>选择分析对象与范围</span></div><div><em>3</em><span>查看结构化评价与建议</span></div></div>' +
      '<div class="ai-empty-note">' + icon('lock') + '评价与评分保存在本地数据库，可随时回看；API Key 只保存在这台电脑上。</div>' +
      '</div>';
  }

  function renderAIStreamShell() {
    const container = $('#ai-report');
    if (!container) return;
    const ai = state.ai;
    const stats = ai.stats || {};
    const target = ai.streamTarget || aiCurrentTarget();
    const isOtherTarget = target.kind === 'other';
    const targetName = target.name || '我';
    const eyebrow = isOtherTarget
      ? ('AI 正在分析「' + esc(targetName) + '」')
      : 'AI 正在为你画像';
    const headline = isOtherTarget
      ? ('正在阅读「' + esc(targetName) + '」的聊天记录')
      : '正在阅读你的思考轨迹';
    container.innerHTML =
      '<div class="report-shell streaming">' +
      '<div class="report-head">' +
      '<div class="report-head-main"><div class="report-eyebrow">' + icon('sparkles') + eyebrow + ' <span class="dot-sep">·</span> <span id="ai-stream-scope">' + esc(ai.scopeLabel || '准备中') + '</span></div>' +
      '<h2 class="report-headline streaming-title">' + headline + '<span class="typing-dots inline"><i></i><i></i><i></i></span></h2></div>' +
      '<div class="report-head-side">' + (ai.stats && ai.stats.total ? '<span class="meta-chip">' + icon('layers') + fmtInt(ai.stats.total) + ' 条记录</span>' : '') +
      '<span class="meta-chip">' + icon('cpu') + esc((state.aiConfig ? state.aiConfig.model : '') || 'AI') + '</span></div></div>' +
      '<div class="progress-card">' +
      '<div class="progress-top"><span class="spinner"></span><span id="ai-progress-text">' + esc((ai.progress && ai.progress.message) || '正在准备记录…') + '</span></div>' +
      '<div class="progress-bar"><div class="progress-fill" id="ai-progress-fill" style="width:8%"></div></div>' +
      '<div class="progress-steps"><span data-pstep="reading">' + icon('layers') + '阅读记录</span><span data-pstep="synthesizing">' + icon('cpu') + '综合生成</span><span data-pstep="done">' + icon('check') + '完成</span></div>' +
      '</div>' +
      '<div class="report-body markdown-body" id="ai-stream-body"></div>' +
      '</div>';
    updateAIStreamProgress();
    updateAIStreamBody();
  }

  function updateAIStreamProgress() {
    const ai = state.ai;
    const p = ai.progress || {};
    const textEl = $('#ai-progress-text');
    const fill = $('#ai-progress-fill');
    if (textEl) textEl.textContent = p.message || '正在生成…';
    let pct = 12;
    if (p.stage === 'reading') {
      const total = Number(p.total || 1);
      const cur = Number(p.current || 0);
      pct = Math.min(82, 10 + (cur / Math.max(1, total)) * 72);
    } else if (p.stage === 'synthesizing') {
      pct = 88;
    } else if (p.stage === 'analyzing') {
      pct = 55;
    }
    if (fill) fill.style.width = pct + '%';
    $$('[data-pstep]').forEach(function (el) {
      const step = el.getAttribute('data-pstep');
      el.classList.toggle('active', step === p.stage || (step === 'reading' && p.stage === 'analyzing'));
      el.classList.toggle('done', step === 'reading' && (p.stage === 'synthesizing' || p.stage === 'done'));
    });
  }

  function updateAIStreamBody() {
    const el = $('#ai-stream-body');
    if (!el) return;
    const visible = md.stripJsonBlock(state.ai.fullText || '');
    if (visible && visible.trim()) {
      el.innerHTML = md.renderMarkdown(visible);
      el.classList.add('has-content');
    } else {
      el.classList.remove('has-content');
      el.innerHTML = '<div class="stream-thinking"><span class="typing-dots"><i></i><i></i><i></i></span><span>AI 正在思考并组织语言…</span></div>';
    }
  }

  function scheduleAIStreamRender() {
    if (aiStreamRaf) return;
    aiStreamRaf = requestAnimationFrame(function () {
      aiStreamRaf = null;
      updateAIStreamBody();
    });
  }

  function handleAIEvent(ev) {
    const ai = state.ai;
    if (!ev || !ev.type) return;
    if (ev.type === 'start') {
      ai.stats = ev.stats || null;
      ai.scopeLabel = ev.scope_label || '';
      ai.streamTarget = {
        key: ev.target_key || ai.target || 'me',
        kind: ev.target_kind || 'me',
        name: ev.target_name || '我',
      };
      ai.progress = { stage: 'starting', message: '正在收集并整理记录…', current: 0, total: 1 };
      ai.fullText = '';
      ai.parsed = null;
      renderAIStreamShell();
      if (ev.mode) ai.currentMode = ev.mode;
      if (ev.model) ai.currentModel = ev.model;
    } else if (ev.type === 'progress') {
      ai.progress = ev;
      updateAIStreamProgress();
    } else if (ev.type === 'delta') {
      ai.fullText = (ai.fullText || '') + (ev.text || '');
      scheduleAIStreamRender();
    } else if (ev.type === 'done') {
      ai.streaming = false;
      ai.controller = null;
      ai.parsed = ev.parsed || md.extractJsonBlock(ai.fullText || '');
      const finishedTarget = ai.streamTarget || aiCurrentTarget();
      ai.currentReport = {
        id: ev.evaluation_id || null,
        parsed: ai.parsed,
        markdown: ai.fullText || '',
        stats: ev.stats || ai.stats || {},
        scope_label: ev.scope_label || ai.scopeLabel || '',
        target_key: ev.target_key || finishedTarget.key || 'me',
        target_kind: ev.target_kind || finishedTarget.kind || 'me',
        target_name: ev.target_name || finishedTarget.name || '我',
        model: ev.model || (state.aiConfig ? state.aiConfig.model : '') || '',
        mode: ev.mode || ai.mode,
        focus: ev.focus || ai.focus,
        created_at: new Date().toISOString(),
        duration_seconds: ev.duration_seconds || null,
        scope_type: ai.scopeType,
        date_from: ai.scopeType === 'range' ? ai.date_from : (ai.scopeType === 'day' ? ai.date : null),
        date_to: ai.scopeType === 'range' ? ai.date_to : (ai.scopeType === 'day' ? ai.date : null),
      };
      ai.reportError = null;
      renderAIReportArea();
      updateAIButtons();
      loadAIHistory();
      toast('AI 评价生成完成', 'success', 3000);
    } else if (ev.type === 'error') {
      ai.streaming = false;
      ai.controller = null;
      ai.reportError = ev.message || '生成失败';
      renderAIReportArea();
      updateAIButtons();
      toast(ai.reportError, 'error', 5500);
    }
  }

  async function startAIEvaluation(targetKeyOverride) {
    const ai = state.ai;
    if (ai.streaming) return;
    const targets = aiTargetList();
    const wantedTarget = (typeof targetKeyOverride === 'string' && targetKeyOverride)
      ? targetKeyOverride : (ai.target || 'me');
    const runTarget = targets.find(function (t) { return t.key === wantedTarget; });
    if (!runTarget) {
      toast('该分析对象已不在「其他人的锚点」中，请先选择其他对象或重新添加', 'warn', 5000);
      return;
    }
    const base = $('#ai-base-url');
    const model = $('#ai-model');
    const keyInput = $('#ai-key');
    const persistEl = $('#ai-persist');
    if (!base || !model) return;
    const keyVal = keyInput ? keyInput.value.trim() : '';
    if (!keyVal && !(state.aiConfig && state.aiConfig.has_key)) {
      toast('请先手动填写 AI API Key', 'warn', 4200);
      if (keyInput) keyInput.focus();
      return;
    }
    const scope = buildScopePayload(true);
    if (!scope) return;
    if (!base.value.trim() || !model.value.trim()) {
      toast('请填写 Base URL 和模型名称', 'warn');
      return;
    }
    try {
      const cfg = await api.post('/api/ai/config', {
        base_url: base.value.trim(),
        model: model.value.trim(),
        api_key: keyVal,
        persist: persistEl ? !!persistEl.checked : true,
      });
      state.aiConfig = cfg;
      if (keyInput) keyInput.value = '';
      updateAIKeyHint();
    } catch (e) {
      toast(e.message || '保存 AI 配置失败', 'error');
      return;
    }
    const targetChanged = (ai.target || 'me') !== runTarget.key;
    ai.target = runTarget.key;
    const targetSel = $('#ai-target');
    if (targetSel) targetSel.value = runTarget.key;
    if (targetChanged) {
      ai.preview = null;
      updateAIPreview();
    }
    ai.streaming = true;
    ai.streamTarget = runTarget;
    ai.reportError = null;
    ai.fullText = '';
    ai.parsed = null;
    ai.stats = null;
    ai.scopeLabel = '';
    ai.currentReport = null;
    ai.progress = { stage: 'starting', message: '正在准备记录…', current: 0, total: 1 };
    ai.controller = new AbortController();
    updateAIButtons();
    renderAIStreamShell();
    const request = Object.assign({}, scope, { mode: ai.mode, focus: ai.focus, target: runTarget.key });
    try {
      await api.evaluateStream(request, { onEvent: handleAIEvent }, ai.controller.signal);
    } catch (e) {
      if (e && e.name === 'AbortError') {
        ai.streaming = false;
        ai.controller = null;
        updateAIButtons();
        if ((ai.fullText || '').trim()) {
          const abortTarget = ai.streamTarget || runTarget;
          ai.currentReport = {
            id: null,
            parsed: md.extractJsonBlock(ai.fullText) || null,
            markdown: ai.fullText,
            stats: ai.stats || {},
            scope_label: ai.scopeLabel || '',
            target_key: abortTarget.key || 'me',
            target_kind: abortTarget.kind || 'me',
            target_name: abortTarget.name || '我',
            model: (state.aiConfig ? state.aiConfig.model : '') || '',
            mode: ai.mode,
            focus: ai.focus,
            created_at: new Date().toISOString(),
            duration_seconds: null,
            partial: true,
          };
        }
        renderAIReportArea();
        toast('已停止生成', 'info');
      } else if (!(ai.reportError)) {
        ai.streaming = false;
        ai.controller = null;
        ai.reportError = (e && e.message) || '生成评价失败';
        updateAIButtons();
        renderAIReportArea();
        toast(ai.reportError, 'error', 5000);
      }
    }
  }

  function stopAIEvaluation() {
    const ai = state.ai;
    if (ai.controller) {
      try { ai.controller.abort(); } catch (e) {}
    }
  }

  function renderAIHistoryList() {
    const el = $('#ai-history-list');
    const countEl = $('#ai-history-count');
    if (!el) return;
    const items = state.ai.history || [];
    if (countEl) countEl.textContent = String(state.ai.historyTotal || items.length || 0);
    if (!items.length) {
      el.innerHTML = '<div class="history-empty">' + icon('history') + '<span>还没有评价记录，生成第一份吧。</span></div>';
      return;
    }
    el.innerHTML = items.map(function (item) {
      const active = state.ai.currentReport && state.ai.currentReport.id && state.ai.currentReport.id === item.id;
      const title = item.headline || 'AI 评价';
      const isOther = (item.target_kind || 'me') === 'other';
      const targetName = item.target_name || '我';
      return (
        '<div class="history-item ' + (active ? 'active ' : '') + '" data-eval-id="' + item.id + '" role="button" tabindex="0">' +
        '<div class="history-main">' +
        '<div class="history-scope">' +
        '<span class="history-target' + (isOther ? ' other' : '') + '" title="分析对象">' + esc(targetName) + '</span>' +
        icon('calendar') + esc(aiEvalScopeLabel(item)) + '<span class="history-mode">' + esc(aiModeLabel(item.mode)) + '</span></div>' +
        '<div class="history-headline">' + esc(title) + '</div>' +
        '<div class="history-meta"><span>' + esc(fmtShort(item.created_at)) + '</span>' +
        (item.model ? '<span>' + esc(item.model) + '</span>' : '') +
        (item.stats && item.stats.total ? '<span>' + fmtInt(item.stats.total) + ' 条</span>' : '') + '</div>' +
        '</div>' +
        '<button type="button" class="icon-btn tiny history-del" data-history-delete="' + item.id + '" title="删除">' + icon('trash') + '</button></div>'
      );
    }).join('');
  }

  async function loadAIHistory() {
    try {
      const res = await api.get('/api/ai/evaluations', { limit: 30 });
      state.ai.history = res.items || [];
      state.ai.historyTotal = res.total || 0;
      renderAIHistoryList();
      if (!state.ai.currentReport && !state.ai.streaming && !aiHistoryAutoLoaded && state.ai.history.length) {
        aiHistoryAutoLoaded = true;
        loadEvaluationDetail(state.ai.history[0].id);
      }
    } catch (e) {
      const el = $('#ai-history-list');
      if (el) el.innerHTML = '<div class="mini-empty">加载历史失败: ' + esc(e.message || '') + '</div>';
    }
  }

  async function loadEvaluationDetail(id) {
    try {
      const res = await api.get('/api/ai/evaluations/' + id);
      const ev = res.evaluation;
      state.ai.currentReport = {
        id: ev.id,
        parsed: ev.parsed || md.extractJsonBlock(ev.response_markdown || ''),
        markdown: ev.response_markdown || '',
        stats: ev.stats || {},
        scope_label: aiEvalScopeLabel(ev),
        target_key: ev.target_key || 'me',
        target_kind: ev.target_kind || 'me',
        target_name: ev.target_name || '我',
        model: ev.model,
        mode: ev.mode,
        focus: ev.focus,
        created_at: ev.created_at,
        duration_seconds: ev.duration_seconds,
        scope_type: ev.scope_type,
        date_from: ev.date_from,
        date_to: ev.date_to,
      };
      state.ai.reportError = null;
      state.ai.streaming = false;
      const keepTarget = aiTargetList().find(function (t) { return t.key === (ev.target_key || 'me'); });
      if (keepTarget) {
        state.ai.target = keepTarget.key;
        const sel = $('#ai-target');
        if (sel) sel.value = keepTarget.key;
        updateAIPreview();
      }
      renderAIReportArea();
      renderAIHistoryList();
      if (window.innerWidth < 980) {
        const reportEl = $('#ai-report');
        if (reportEl) reportEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    } catch (e) {
      toast(e.message || '加载评价失败', 'error');
    }
  }

  async function deleteEvaluation(id) {
    const ok = await confirmDialog({
      title: '删除评价记录',
      message: '确定删除这条 AI 评价吗？删除后无法恢复。',
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    try {
      await api.del('/api/ai/evaluations/' + id);
      if (state.ai.currentReport && state.ai.currentReport.id === id) {
        state.ai.currentReport = null;
        renderAIReportArea();
      }
      toast('评价记录已删除', 'success');
      await loadAIHistory();
    } catch (e) {
      toast(e.message || '删除失败', 'error');
    }
  }

  function bindAIEvents(view) {
    const ai = state.ai;
    const presets = $('#ai-presets', view);
    if (presets) {
      presets.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-preset]');
        if (!btn) return;
        const key = btn.getAttribute('data-preset');
        const preset = AI_PRESETS[key];
        $$('#ai-presets [data-preset]', view).forEach(function (b) { b.classList.toggle('active', b === btn); });
        if (preset && key !== 'custom') {
          const base = $('#ai-base-url', view);
          const model = $('#ai-model', view);
          if (base) base.value = preset.base;
          if (model) model.value = preset.model;
        }
        const tr = $('#ai-test-result', view);
        if (tr) tr.innerHTML = '';
      });
    }
    const keyToggle = $('#ai-key-toggle', view);
    if (keyToggle) {
      keyToggle.addEventListener('click', function () {
        const input = $('#ai-key', view);
        if (!input) return;
        const show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        keyToggle.innerHTML = icon(show ? 'eye-off' : 'eye');
      });
    }
    const saveBtn = $('#btn-ai-save', view);
    if (saveBtn) saveBtn.addEventListener('click', function () { saveAIConfig(false); });
    const testBtn = $('#btn-ai-test', view);
    if (testBtn) testBtn.addEventListener('click', testAIConnection);
    const clearBtn = $('#btn-ai-clear', view);
    if (clearBtn) clearBtn.addEventListener('click', clearAIKey);

    const targetSel = $('#ai-target', view);
    if (targetSel) {
      targetSel.addEventListener('change', function () {
        ai.target = targetSel.value;
        ai.preview = null;
        if (ai.currentReport && (ai.currentReport.target_key || 'me') !== ai.target) {
          ai.currentReport = null;
          ai.reportError = null;
          renderAIReportArea();
        } else if (!ai.currentReport) {
          renderAIReportArea();
        }
        updateAIPreview();
      });
    }

    const scopeTabs = $('#ai-scope-tabs', view);
    if (scopeTabs) {
      scopeTabs.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-scope]');
        if (!btn) return;
        ai.scopeType = btn.getAttribute('data-scope');
        const d = $('#ai-date', view);
        if (d && !ai.date) ai.date = d.value;
        updateAIScopeUI();
        updateAIPreview();
      });
    }
    const dateDay = $('#ai-date', view);
    if (dateDay) dateDay.addEventListener('change', function () { ai.date = dateDay.value; updateAIPreview(); });
    const dateFrom = $('#ai-date-from', view);
    if (dateFrom) dateFrom.addEventListener('change', function () { ai.date_from = dateFrom.value; updateAIPreview(); });
    const dateTo = $('#ai-date-to', view);
    if (dateTo) dateTo.addEventListener('change', function () { ai.date_to = dateTo.value; updateAIPreview(); });

    const modes = $('#ai-modes', view);
    if (modes) {
      modes.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-mode]');
        if (!btn) return;
        ai.mode = btn.getAttribute('data-mode');
        updateAIScopeUI();
        updateAIPreview();
      });
    }
    const focuses = $('#ai-focuses', view);
    if (focuses) {
      focuses.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-focus]');
        if (!btn) return;
        ai.focus = btn.getAttribute('data-focus');
        updateAIScopeUI();
      });
    }
    const gen = $('#btn-ai-generate', view);
    if (gen) gen.addEventListener('click', startAIEvaluation);
    const stop = $('#btn-ai-stop', view);
    if (stop) stop.addEventListener('click', stopAIEvaluation);
    const hist = $('#ai-history-list', view);
    if (hist) {
      hist.addEventListener('click', function (e) {
        const delBtn = e.target.closest('[data-history-delete]');
        if (delBtn) {
          e.stopPropagation();
          deleteEvaluation(Number(delBtn.getAttribute('data-history-delete')));
          return;
        }
        const item = e.target.closest('[data-eval-id]');
        if (item) loadEvaluationDetail(Number(item.getAttribute('data-eval-id')));
      });
      hist.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') {
          const item = e.target.closest('[data-eval-id]');
          if (item) loadEvaluationDetail(Number(item.getAttribute('data-eval-id')));
        }
      });
    }
    const histRefresh = $('#btn-ai-history-refresh', view);
    if (histRefresh) histRefresh.addEventListener('click', loadAIHistory);
  }

  // -------------------------------------------------------------------------
  // settings page
  // -------------------------------------------------------------------------

  function scheduleStateText(sch) {
    if (!sch || sch.exists === false) return '未创建';
    if (sch.state === 'Running') return '运行中';
    return sch.enabled ? '已启用' : '已暂停';
  }

  function updateScheduleUI() {
    const sch = state.schedule || {};
    const toggle = $('#schedule-enabled');
    if (toggle) toggle.checked = !!(sch.exists !== false && sch.enabled);
    const timeInput = $('#schedule-time');
    if (timeInput && document.activeElement !== timeInput) {
      timeInput.value = sch.time || sch.config_time || '23:30';
    }
    const stEl = $('#schedule-state');
    if (stEl) {
      stEl.textContent = scheduleStateText(sch);
      stEl.className = 'tile-value ' + (sch.state === 'Running' ? 'running' : (sch.enabled ? 'ok' : 'off'));
    }
    const nextEl = $('#schedule-next');
    if (nextEl) nextEl.textContent = (sch.enabled && sch.next_run) ? fmtDateTime(sch.next_run) : '—';
    const lastEl = $('#schedule-last');
    if (lastEl) lastEl.textContent = sch.last_run ? fmtDateTime(sch.last_run) : '尚未运行';
    const resEl = $('#schedule-last-result');
    if (resEl) {
      if (sch.last_result === 0) { resEl.textContent = '成功'; resEl.className = 'tile-value ok'; }
      else if (sch.last_result != null) { resEl.textContent = '代码 ' + sch.last_result; resEl.className = 'tile-value warn'; }
      else { resEl.textContent = '—'; resEl.className = 'tile-value'; }
    }
    const dashTime = $('#dash-schedule-time');
    if (dashTime) dashTime.textContent = sch.time || sch.config_time || '--:--';
    const dashState = $('#dash-schedule-state');
    if (dashState) dashState.textContent = sch.exists === false ? '尚未创建计划任务' : (sch.enabled ? '每天自动运行' : '已暂停');
    $$('#schedule-quick-times [data-quick-time]').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-quick-time') === (timeInput ? timeInput.value : sch.time));
    });
    updateScheduleCountdown();
  }

  function updateScheduleCountdown() {
    const sch = state.schedule || {};
    let text = '';
    if (!sch || sch.exists === false) text = '计划任务未创建';
    else if (!sch.enabled) text = '已暂停';
    else if (sch.next_run) {
      const next = new Date(sch.next_run).getTime();
      const diff = next - Date.now();
      if (isFinite(diff)) {
        if (diff > 0) {
          const h = Math.floor(diff / 3600000);
          const m = Math.floor((diff % 3600000) / 60000);
          const s = Math.floor((diff % 60000) / 1000);
          text = '还有 ' + pad2(h) + ':' + pad2(m) + ':' + pad2(s);
        } else {
          text = '时间已到，等待任务触发…';
        }
      }
    }
    if (!text) text = '等待下次运行';
    const a = $('#settings-countdown');
    if (a) a.textContent = text;
    const b = $('#dash-countdown');
    if (b) b.textContent = text;
    const sw = $('#schedule-status-dot');
    if (sw) sw.className = 'status-dot ' + (sch && sch.enabled && sch.exists !== false ? 'ok' : 'off');
  }

  async function saveSchedule(auto) {
    const enabledEl = $('#schedule-enabled');
    const timeEl = $('#schedule-time');
    if (!enabledEl || !timeEl) return;
    const time = (timeEl.value || '').trim();
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(time)) {
      toast('请选择有效的时间（HH:mm）', 'warn');
      return;
    }
    const btn = $('#btn-save-schedule');
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner sm"></span><span>保存中…</span>';
    }
    try {
      const sch = await api.post('/api/schedule', { enabled: !!enabledEl.checked, time: time });
      state.schedule = sch;
      updateScheduleUI();
      QQR.app.updateShell();
      if (auto) toast(sch.enabled ? '已开启每日自动抓取' : '已暂停每日自动抓取', 'success');
      else toast('计划任务已更新：每天 ' + (sch.time || time), 'success');
      if (sch.exists === false) toast('计划任务尚未创建，可能缺少系统权限', 'warn', 4200);
    } catch (e) {
      toast(e.message || '更新计划任务失败', 'error', 5000);
      try {
        const sch = await api.get('/api/schedule');
        state.schedule = sch;
        updateScheduleUI();
      } catch (_) {}
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = icon('check') + '<span>保存计划</span>';
      }
    }
  }

  function updateCaptureUI() {
    const st = state.capture || {};
    const running = !!st.running;
    const pill = $('#capture-status-pill');
    if (pill) {
      if (running) pill.innerHTML = '<span class="spinner sm"></span><span>正在抓取</span>';
      else if (st.exit_code != null && st.exit_code !== 0) pill.innerHTML = '<i class="status-dot off"></i><span>上次失败</span>';
      else pill.innerHTML = '<i class="status-dot ok"></i><span>空闲</span>';
      pill.className = 'capture-pill ' + (running ? 'running' : 'idle');
    }
    const stats = $('#capture-stats');
    if (stats) {
      const lr = st.last_run || {};
      const deltaTxt = running ? '…' : (st.delta != null ? (st.delta >= 0 ? '+' + st.delta : String(st.delta)) : '—');
      const exitTxt = running ? '运行中' : (st.exit_code == null ? '—' : (st.exit_code === 0 ? '0 · 成功' : st.exit_code + ' · 失败'));
      stats.innerHTML =
        '<div class="cap-stat"><span>上次完成</span><b>' + esc(lr.finished_at ? fmtShort(lr.finished_at) : '尚未抓取') + '</b></div>' +
        '<div class="cap-stat highlight"><span>新增记录</span><b>' + esc(deltaTxt) + '</b></div>' +
        '<div class="cap-stat"><span>扫描消息</span><b>' + (lr.stats && lr.stats.scanned_messages ? fmtInt(lr.stats.scanned_messages) : '—') + '</b></div>' +
        '<div class="cap-stat"><span>退出状态</span><b class="' + (!running && st.exit_code === 0 ? 'ok' : (!running && st.exit_code != null ? 'bad' : '')) + '">' + esc(exitTxt) + '</b></div>';
    }
    const pre = $('#capture-log');
    if (pre) {
      const lines = (st.log || []).slice(-150);
      pre.textContent = lines.length ? lines.join('\n') : '点击「立即抓取新记录」开始，实时日志会显示在这里。';
      if (running) pre.scrollTop = pre.scrollHeight;
    }
    const fill = $('#capture-progress-fill');
    if (fill) {
      fill.classList.toggle('indeterminate', running);
      if (!running) fill.style.width = '0%';
    }
    const bigBtn = $('#btn-settings-capture');
    if (bigBtn) {
      // updateShell handles class js-quick-capture buttons; if not bound, ensure disabled state.
      bigBtn.disabled = running;
    }
  }

  function onCaptureFinished() {
    if (state.route === 'dashboard' || state.route === 'settings') {
      QQR.app.handleRoute();
    } else if (state.route === 'records') {
      loadRecords(true);
    } else if (state.route === 'ai') {
      updateAIPreview();
    }
  }

  function runsTableHTML(runs) {
    if (!runs || !runs.length) return '<div class="mini-empty">还没有运行记录</div>';
    return (
      '<div class="table-wrap"><table class="runs-table"><thead><tr><th>运行时间</th><th>状态</th><th>扫描消息</th><th>锚点</th><th>写入片段</th><th>记录数</th></tr></thead><tbody>' +
      runs.map(function (r) {
        const ok = r.status === 'success';
        return '<tr><td><span class="mono">' + esc(fmtDateTime(r.finished_at || '')) + '</span></td>' +
          '<td><span class="run-status ' + (ok ? 'ok' : 'fail') + '">' + icon(ok ? 'check' : 'alert') + (ok ? '成功' : '失败') + '</span></td>' +
          '<td>' + fmtInt(r.scanned || 0) + '</td><td>' + fmtInt(r.anchors || 0) + '</td><td>' + fmtInt(r.segments || 0) + '</td><td>' + fmtInt(r.messages || 0) + '</td></tr>';
      }).join('') + '</tbody></table></div>'
    );
  }

  async function openLogsModal() {
    openModal('<div class="modal-loading"><span class="spinner"></span><span>正在读取日志…</span></div>', {
      title: '系统日志', subtitle: '抓取日志与前端本地服务日志', wide: true,
    });
    try {
      const res = await api.get('/api/logs', { lines: 220 });
      const logs = { qqrec: (res.qqrec || []).join('\n'), ui: (res.ui || []).join('\n') };
      const body = $('#modal-root .modal-body');
      if (!body) return;
      body.innerHTML =
        '<div class="log-tabs"><button type="button" class="active" data-log-tab="qqrec">' + icon('zap') + '抓取日志</button>' +
        '<button type="button" data-log-tab="ui">' + icon('cpu') + '前端服务日志</button></div>' +
        '<pre class="system-log-pre" id="system-log-pre"></pre>';
      const pre = $('#system-log-pre');
      if (pre) {
        pre.textContent = logs.qqrec || '(暂无抓取日志)';
        pre.scrollTop = pre.scrollHeight;
      }
      $$('.log-tabs [data-log-tab]', body).forEach(function (btn) {
        btn.addEventListener('click', function () {
          $$('.log-tabs [data-log-tab]', body).forEach(function (b) { b.classList.toggle('active', b === btn); });
          const which = btn.getAttribute('data-log-tab');
          if (pre) {
            pre.textContent = logs[which] || '(暂无日志)';
            pre.scrollTop = pre.scrollHeight;
          }
        });
      });
    } catch (e) {
      toast(e.message || '读取日志失败', 'error');
      closeModal();
    }
  }

  async function stopLocalService() {
    const ok = await confirmDialog({
      title: '停止本地服务',
      message: '停止后这个页面将无法继续读取数据，也不会影响每天的计划任务。需要时重新双击 思绪锚点.exe 即可再次打开。',
      confirmText: '停止服务',
      danger: true,
    });
    if (!ok) return;
    try {
      await api.post('/api/shutdown');
      document.body.innerHTML =
        '<div class="shutdown-screen"><div class="shutdown-card glass"><div class="shutdown-icon">' + icon('power') + '</div>' +
        '<h2>本地服务已停止</h2><p>可以关闭此窗口了。下次双击 <code>思绪锚点.exe</code> 即可重新打开。</p></div></div>';
    } catch (e) {
      toast(e.message || '停止服务失败', 'error');
    }
  }

  function settingsRuleToggleHTML(id, checked, title, desc) {
    return (
      '<label class="rule-toggle">' +
      '<input type="checkbox" id="' + id + '"' + (checked ? ' checked' : '') + '>' +
      '<span class="switch"></span>' +
      '<span class="rule-toggle-text"><b>' + esc(title) + '</b><small>' + esc(desc) + '</small></span>' +
      '</label>'
    );
  }

  function splitKeywordList(v) {
    return String(v || '').split(/[\n,，;；]+/).map(function (x) { return x.trim(); }).filter(Boolean);
  }

  function oaHelper() { return QQR.otherAnchors || null; }
  function oaKey(a) {
    const h = oaHelper();
    if (h && h.keyOf) return h.keyOf(a);
    return (a && a.uin) ? ('u:' + a.uin) : (a && a.uid ? ('d:' + a.uid) : '');
  }
  function oaRules(a) {
    const h = oaHelper();
    const r = h && h.normalizeRules ? h.normalizeRules(a && a.rules) : (a && a.rules) || {};
    return {
      user_sent: r.user_sent !== false,
      at_user: r.at_user !== false,
      reply_to_user: r.reply_to_user !== false,
      qq_mentioned: r.qq_mentioned !== false,
      keywords: Array.isArray(r.keywords) ? r.keywords : [],
      include_at_all: !!r.include_at_all,
    };
  }
  function oaSummary(a) {
    const h = oaHelper();
    if (h && h.rulesSummary) return h.rulesSummary(a);
    return '';
  }

  function oaRuleToggleHTML(ruleKey, checked, title, desc, disabled) {
    return (
      '<label class="rule-toggle oa-rule-toggle' + (disabled ? ' disabled' : '') + '">' +
      '<input type="checkbox" data-oa-rule="' + esc(ruleKey) + '"' + (checked ? ' checked' : '') + (disabled ? ' disabled' : '') + '>' +
      '<span class="switch"></span>' +
      '<span class="rule-toggle-text"><b>' + esc(title) + '</b><small>' + esc(desc) + '</small></span>' +
      '</label>'
    );
  }

  function otherAnchorsListHTML(anchors) {
    if (!anchors || !anchors.length) {
      return (
        '<div class="oa-empty">' +
          '<div class="oa-empty-icon">' + icon('users') + '</div>' +
          '<div class="oa-empty-text"><b>还没有添加其他人</b><span>添加 QQ 好友或群聊成员作为锚点，并分别为 TA 设置锚点规则。</span></div>' +
        '</div>'
      );
    }
    return anchors.map(function (a) {
      const r = oaRules(a);
      const key = oaKey(a);
      const title = a.name || a.remark || a.nick || a.uin || a.uid || '未命名用户';
      const badges = [];
      if (a.is_friend) badges.push('<span class="oa-tag friend">好友</span>');
      if (Number(a.group_count || 0) > 0) badges.push('<span class="oa-tag group">群聊 ' + esc(a.group_count) + '</span>');
      const keywords = (r.keywords || []).join(', ');
      return (
        '<div class="oa-card" data-oa-key="' + esc(key) + '">' +
          '<div class="oa-head">' +
            '<div class="avatar sm ' + avatarClass(title) + '">' + esc(initialOf(title)) + '</div>' +
            '<div class="oa-main">' +
              '<div class="oa-name">' + esc(title) + badges.join('') + '</div>' +
              '<div class="oa-sub"><span class="mono">QQ ' + esc(a.uin || '—') + '</span></div>' +
              '<div class="oa-rule-summary">' + icon('filter') + '<span>' + esc(oaSummary(a)) + '</span></div>' +
            '</div>' +
            '<div class="oa-card-actions">' +
              '<button type="button" class="btn btn-ghost btn-sm" data-oa-edit>' + icon('filter') + '<span>编辑规则</span></button>' +
              '<button type="button" class="icon-btn tiny oa-remove-btn" data-oa-remove title="移除这个锚点" aria-label="移除这个锚点">' + icon('trash') + '</button>' +
            '</div>' +
          '</div>' +
          '<div class="oa-editor">' +
            '<div class="oa-editor-head">' + icon('filter') + '<span>「' + esc(title) + '」的锚点规则</span><em>满足任一规则即记为锚点</em></div>' +
            '<div class="rules-toggles oa-rules-toggles">' +
              oaRuleToggleHTML('user_sent', r.user_sent, 'TA 发出的消息', '保留 TA 的所有发言') +
              oaRuleToggleHTML('at_user', r.at_user, '别人 @ TA', '群聊中 @TA 的消息') +
              oaRuleToggleHTML('reply_to_user', r.reply_to_user, '回复 / 引用 TA', '别人回复 TA 的消息') +
              oaRuleToggleHTML('qq_mentioned', r.qq_mentioned && !!a.uin, '正文含 TA 的 QQ 号', a.uin ? '文本匹配 TA 的 QQ 号' : '没有 QQ 号，无法使用此规则', !a.uin) +
              oaRuleToggleHTML('include_at_all', r.include_at_all, '@全体成员', '群公告也作为锚点') +
            '</div>' +
            '<div class="rules-keywords-row"><label class="field-label">TA 的关键词锚点 <span class="label-hint">可选，用逗号分隔</span></label>' +
              '<div class="input-wrap">' + icon('search') + '<input type="text" data-oa-keywords value="' + esc(keywords) + '" placeholder="例如：项目名, 某个昵称" autocomplete="off"></div></div>' +
            '<div class="oa-editor-actions">' +
              '<button type="button" class="btn btn-primary btn-sm" data-oa-save>' + icon('check') + '<span>保存规则</span></button>' +
              '<button type="button" class="btn btn-ghost btn-sm" data-oa-cancel>取消</button>' +
              '<span class="muted">保存后下次抓取生效</span>' +
            '</div>' +
          '</div>' +
        '</div>'
      );
    }).join('');
  }

  function activateSettingsTab(tab) {
    if (!tab) return;
    state.settings.tab = tab;
    $$('#settings-tabs [data-settings-tab]').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-settings-tab') === tab);
    });
    $$('.settings-pane').forEach(function (p) {
      const on = p.getAttribute('data-pane') === tab;
      p.classList.toggle('active', on);
      if (on) p.scrollTop = 0;
    });
  }

  function renderSettings(view) {
    const ov = state.overview || {};
    const acc = ov.account || {};
    const sch = state.schedule || {};
    const t = ov.totals || {};
    const runs = ov.runs || [];
    const name = acc.name || '我';
    const timeVal = sch.time || sch.config_time || '23:30';
    const appCfg = (state.appSettings && state.appSettings.config) || {};
    const ar = appCfg.anchor_rules || {};
    const cw = Math.max(0, Math.min(50, Number(appCfg.context_window != null ? appCfg.context_window : 10) || 0));
    const qqRuleOn = Array.isArray(ar.text_terms) && ar.text_terms.length > 0;
    let otherAnchors = Array.isArray(appCfg.other_anchors) ? appCfg.other_anchors.slice() : [];

    const qTab = state.query && state.query.tab;
    let activeTab = (state.settings && state.settings.tab) || 'schedule';
    if (qTab && ['schedule', 'rules', 'others', 'capture', 'system', 'update'].indexOf(qTab) >= 0) activeTab = qTab;
    if (state.capture && state.capture.running) activeTab = 'capture';
    state.settings.tab = activeTab;
    const tabs = [
      { key: 'schedule', label: '自动抓取', icon: 'clock' },
      { key: 'rules', label: '我的规则', icon: 'filter' },
      { key: 'others', label: '其他人的锚点', icon: 'users' },
      { key: 'capture', label: '手动抓取', icon: 'zap' },
      { key: 'system', label: '账号与数据', icon: 'database' },
      { key: 'update', label: '版本更新', icon: 'refresh' },
    ];
    function paneCls(key) { return 'settings-pane' + (key === activeTab ? ' active' : ''); }

    view.innerHTML =
      '<div class="settings-page">' +
      '<div class="settings-top">' +
      '<div class="settings-tabs" id="settings-tabs">' +
      tabs.map(function (tb) {
        return '<button type="button" class="settings-tab' + (tb.key === activeTab ? ' active' : '') + '" data-settings-tab="' + tb.key + '">' + icon(tb.icon) + esc(tb.label) + '</button>';
      }).join('') +
      '</div>' +
      '<span class="settings-top-hint">' + icon('lock') + '全部数据保存在本机</span>' +
      '</div>' +
      '<div class="settings-panes">' +

      '<section class="' + paneCls('schedule') + '" data-pane="schedule">' +
      '<div class="card settings-card schedule-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('clock') + '每日自动抓取</div><div class="card-sub">到点自动读取 QQ 本地数据库，抓取尚未入库的新记录</div></div>' +
      '<label class="switch big" title="开启或暂停自动抓取"><input type="checkbox" id="schedule-enabled" ' + (sch.exists !== false && sch.enabled ? 'checked' : '') + '><span></span></label></div>' +
      '<div class="schedule-body">' +
      '<div class="time-picker-row"><div class="time-label">' + icon('timer') + '<span>每天</span></div>' +
      '<input type="time" id="schedule-time" value="' + esc(timeVal) + '">' +
      '<div class="quick-times" id="schedule-quick-times"><span>快捷</span>' +
      ['22:00', '23:00', '23:30', '00:00'].map(function (t0) { return '<button type="button" class="chip" data-quick-time="' + t0 + '">' + t0 + '</button>'; }).join('') +
      '</div></div>' +
      '<div class="schedule-actions"><button type="button" class="btn btn-primary" id="btn-save-schedule">' + icon('check') + '<span>保存计划</span></button>' +
      '<span class="muted">修改时间后请点击保存；不运行前端也不影响定时任务。</span></div>' +
      '<div class="schedule-status-grid">' +
      '<div class="status-tile"><span class="tile-label">任务状态</span><b id="schedule-state" class="tile-value">' + esc(scheduleStateText(sch)) + '</b></div>' +
      '<div class="status-tile"><span class="tile-label">下次运行</span><b id="schedule-next" class="tile-value">' + (sch.enabled && sch.next_run ? esc(fmtDateTime(sch.next_run)) : '—') + '</b><small id="settings-countdown" class="tile-sub">计算中…</small></div>' +
      '<div class="status-tile"><span class="tile-label">上次运行</span><b id="schedule-last" class="tile-value">' + (sch.last_run ? esc(fmtDateTime(sch.last_run)) : '尚未运行') + '</b></div>' +
      '<div class="status-tile"><span class="tile-label">上次结果</span><b id="schedule-last-result" class="tile-value">' + (sch.last_result === 0 ? '成功' : (sch.last_result != null ? '代码 ' + sch.last_result : '—')) + '</b></div>' +
      '</div>' +
      '<div class="info-banner">' + icon('info') + '<span>任务已开启「错过时间后尽快补跑」：电脑关机或睡眠错过时间时，下次可用会自动补跑。关闭前端页面不影响定时任务。</span></div>' +
      '</div></div>' +
      '<div class="card settings-card runs-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('history') + '最近运行记录</div><div class="card-sub">最近 5 次抓取运行结果</div></div></div>' +
      runsTableHTML(runs) +
      '</div>' +
      '</section>' +

      '<section class="' + paneCls('rules') + '" data-pane="rules">' +
      '<div class="card settings-card rules-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('filter') + '我的锚点规则与上下文</div><div class="card-sub">决定哪些消息作为锚点，以及每个锚点前后带入多少条上下文；修改后下次抓取生效</div></div>' +
      '<button type="button" class="btn btn-ghost btn-sm" id="btn-reopen-onboarding">' + icon('info') + '使用引导</button></div>' +
      '<div class="rules-grid">' +
      '<div class="rules-context-block">' +
      '<div class="rule-label"><span>锚点上下文条数</span><em>范围 0 – 50</em></div>' +
      '<div class="rules-context-desc">每个锚点前后各取 N 条消息；多个锚点窗口重叠时会自动合并，不会重复。</div>' +
      ui.contextControlHTML(cw, 'settings-ctx-control') +
      '<div class="rules-context-tip">' + icon('info') + '<span id="settings-ctx-tip">当前：每个锚点向前 ' + cw + ' 条、向后 ' + cw + ' 条（0 表示只记录锚点本身）</span></div>' +
      '</div>' +
      '<div class="rules-toggles-block">' +
      '<div class="rule-label"><span>锚点规则</span><em>满足任一规则的消息即为锚点</em></div>' +
      '<div class="rules-toggles">' +
      settingsRuleToggleHTML('rule-self', ar.self_sent !== false, '我发出的消息', '保留我的所有原话') +
      settingsRuleToggleHTML('rule-at', ar.at_me !== false, '别人 @ 我', '群聊 @我 的消息') +
      settingsRuleToggleHTML('rule-reply', ar.reply_to_me !== false, '回复 / 引用我', '别人回复我的消息') +
      settingsRuleToggleHTML('rule-qq', qqRuleOn, '正文含我的 QQ 号', '文本匹配 QQ 号') +
      settingsRuleToggleHTML('rule-atall', !!ar.include_at_all, '@全体成员', '把群公告也当锚点') +
      '</div>' +
      '<div class="rules-keywords-row"><label class="field-label">关键词锚点 <span class="label-hint">可选，用逗号分隔</span></label>' +
      '<div class="input-wrap">' + icon('search') + '<input id="settings-keywords" value="' + esc((ar.keywords || []).join(', ')) + '" placeholder="例如：项目名, 某个昵称" autocomplete="off"></div></div>' +
      '</div></div>' +
      '<div class="rules-actions">' +
      '<button type="button" class="btn btn-primary" id="btn-save-rules">' + icon('check') + '<span>保存规则设置</span></button>' +
      '<button type="button" class="btn btn-ghost" id="btn-save-rules-capture">' + icon('zap') + '<span>保存并重新抓取</span></button>' +
      '<span class="muted" id="rules-applied-hint">当前：锚点前后各 ' + cw + ' 条 · 下次抓取后生效</span>' +
      '</div></div>' +
      '</section>' +

      '<section class="' + paneCls('others') + '" data-pane="others">' +
      '<div class="card settings-card other-anchors-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('users') + '其他人的锚点 <span class="count-badge" id="other-anchors-count">' + otherAnchors.length + '</span></div><div class="card-sub">把 QQ 好友或群聊成员也设为锚点；每个人都可以单独编辑规则，保存后下次抓取生效</div></div>' +
      '<button type="button" class="btn btn-primary btn-sm" id="btn-add-other-anchor">' + icon('plus') + '<span>添加其他人</span></button></div>' +
      '<div id="other-anchors-list" class="oa-list">' + otherAnchorsListHTML(otherAnchors) + '</div>' +
      '</div>' +
      '</section>' +
      '<section class="' + paneCls('capture') + '" data-pane="capture">' +
      '<div class="card settings-card capture-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('zap') + '手动抓取 <span class="capture-pill idle" id="capture-status-pill"><i class="status-dot ok"></i><span>空闲</span></span></div><div class="card-sub">立即扫描 QQ 本地数据库，把新出现的锚点与上下文写入本地记录；重复运行不会重复入库</div></div></div>' +
      '<div class="capture-body">' +
      '<div class="capture-left">' +
      '<button type="button" class="btn btn-ai btn-block js-quick-capture capture-main-btn" id="btn-settings-capture" data-label="立即抓取新记录">' + icon('zap') + '<span>立即抓取新记录</span></button>' +
      '<div class="capture-progress"><div class="progress-bar"><div class="progress-fill" id="capture-progress-fill"></div></div></div>' +
      '<div class="capture-stats" id="capture-stats"></div>' +
      '<div class="capture-hint">' + icon('info') + '<span>抓取时会读取 QQ 本地数据库并在内存中临时解密，结束后立即删除临时文件；日志会实时显示在右侧。</span></div>' +
      '</div>' +
      '<div class="terminal capture-terminal"><div class="terminal-head"><span class="term-dots"><i></i><i></i><i></i></span><span>实时抓取日志</span></div><pre id="capture-log"></pre></div>' +
      '</div></div>' +
      '</section>' +

      '<section class="' + paneCls('system') + '" data-pane="system">' +
      '<div class="card settings-card system-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('shield') + '账号与本地数据</div><div class="card-sub">当前账号、密钥缓存与数据库状态</div></div></div>' +
      '<div class="account-banner"><div class="avatar avatar-lg ' + avatarClass(name) + '">' + esc(initialOf(name)) + '</div>' +
      '<div class="account-info"><div class="account-name">' + esc(name) + '</div><div class="account-sub">QQ ' + esc(acc.uin || '—') + ' · ' + esc(acc.uid || '未知 UID') + '</div></div>' +
      '<span class="status-badge ' + (ov.qq_running ? 'ok' : 'off') + '"><i class="status-dot ' + (ov.qq_running ? 'ok' : 'off') + '"></i>' + (ov.qq_running ? 'QQ 运行中' : 'QQ 未运行') + '</span></div>' +
      '<div class="info-list">' +
      '<div class="info-row"><span class="info-key">' + icon('key') + '数据库密钥</span><span class="info-val">' + (ov.key_cache && ov.key_cache.count ? '已缓存 ' + ov.key_cache.count + ' 把' : '未缓存') + '</span></div>' +
      '<div class="info-row"><span class="info-key">' + icon('database') + '数据库大小</span><span class="info-val">' + fmtBytes(ov.db && ov.db.size_bytes) + '</span></div>' +
      '<div class="info-row"><span class="info-key">' + icon('layers') + '已记录消息</span><span class="info-val">' + fmtInt(t.messages || 0) + ' 条 · ' + fmtInt(t.segments || 0) + ' 片段</span></div>' +
      '<div class="info-row"><span class="info-key">' + icon('folder') + '数据目录</span><span class="info-val mono ellipsis" title="' + esc((ov.db && ov.db.path) || '') + '">' + esc((ov.db && ov.db.path) || '—') + '</span></div>' +
      '<div class="info-row"><span class="info-key">' + icon('cpu') + '版本</span><span class="info-val">思绪锚点 v' + esc((ov.app && ov.app.version) || '1.4.0') + ' · Schema v' + esc((ov.app && ov.app.schema_version) || '1') + '</span></div>' +
      '</div>' +
      '<div class="system-actions">' +
      '<button type="button" class="btn btn-ghost" id="btn-open-folder">' + icon('folder') + '打开数据文件夹</button>' +
      '<button type="button" class="btn btn-ghost" id="btn-open-logs">' + icon('file') + '查看系统日志</button>' +
      '<button type="button" class="btn btn-ghost danger-text" id="btn-stop-service">' + icon('power') + '停止本地服务</button>' +
      '</div></div>' +
      '</section>' +

      '<section class="' + paneCls('update') + '" data-pane="update">' +
      '<div class="card settings-card update-card">' +
      '<div class="card-head"><div><div class="card-title">' + icon('refresh') + '版本更新</div><div class="card-sub">从 GitHub Releases 检查新版本；下载后自动替换并重启</div></div>' +
      '<span class="update-current-pill">当前 v' + esc((ov.app && ov.app.version) || '1.4.0') + '</span></div>' +
      '<div class="update-panel">' +
      '<div class="update-panel-text"><b>自动检查更新已开启</b><span>启动时会静默检查一次；发现新版本会弹窗询问，由你决定是否更新。</span></div>' +
      '<button type="button" class="btn btn-primary" id="btn-check-update">' + icon('refresh') + '<span>检查更新</span></button>' +
      '</div>' +
      '<div class="update-links">' +
      '<a class="star-link" href="https://github.com/w25077/ThoughtAnchor" target="_blank" rel="noopener noreferrer" title="打开 GitHub 仓库">' + icon('star') + '<span>为项目点个 Star 吧</span></a>' +
      '<a class="update-repo-link" href="https://github.com/w25077/ThoughtAnchor/releases" target="_blank" rel="noopener noreferrer">' + icon('external') + '<span>所有版本</span></a>' +
      '</div></div>' +
      '</section>' +

      '</div></div>';

    // Bind events
    bindQuickCapture(view);
    const settingsTabs = $('#settings-tabs', view);
    if (settingsTabs) {
      settingsTabs.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-settings-tab]');
        if (!btn) return;
        activateSettingsTab(btn.getAttribute('data-settings-tab'));
      });
    }
    const toggle = $('#schedule-enabled', view);
    if (toggle) {
      toggle.addEventListener('change', function () { saveSchedule(true); });
    }
    const timeInput = $('#schedule-time', view);
    if (timeInput) {
      timeInput.addEventListener('change', function () {
        $$('#schedule-quick-times [data-quick-time]', view).forEach(function (b) {
          b.classList.toggle('active', b.getAttribute('data-quick-time') === timeInput.value);
        });
      });
    }
    const quickTimes = $('#schedule-quick-times', view);
    if (quickTimes) {
      quickTimes.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-quick-time]');
        if (!btn) return;
        const val = btn.getAttribute('data-quick-time');
        if (timeInput) timeInput.value = val;
        $$('#schedule-quick-times [data-quick-time]', view).forEach(function (b) { b.classList.toggle('active', b === btn); });
      });
    }
    const saveBtn = $('#btn-save-schedule', view);
    if (saveBtn) saveBtn.addEventListener('click', function () { saveSchedule(false); });

    const openFolderBtn = $('#btn-open-folder', view);
    if (openFolderBtn) {
      openFolderBtn.addEventListener('click', async function () {
        try { await api.post('/api/open-folder'); toast('已打开数据文件夹', 'success'); }
        catch (e) { toast(e.message || '打开文件夹失败', 'error'); }
      });
    }
    const logsBtn = $('#btn-open-logs', view);
    if (logsBtn) logsBtn.addEventListener('click', openLogsModal);
    const stopBtn = $('#btn-stop-service', view);
    if (stopBtn) stopBtn.addEventListener('click', stopLocalService);
    const checkUpdateBtn = $('#btn-check-update', view);
    if (checkUpdateBtn) {
      checkUpdateBtn.addEventListener('click', function () {
        if (QQR.update && QQR.update.checkManual) QQR.update.checkManual(checkUpdateBtn);
      });
    }

    const ctxControl = ui.bindContextControl($('#settings-ctx-control', view), function (n) {
      const tip = $('#settings-ctx-tip', view);
      if (tip) tip.textContent = '当前：每个锚点向前 ' + n + ' 条、向后 ' + n + ' 条（0 表示只记录锚点本身）';
    });
    const saveRules = async function (triggerCapture) {
      const btnSave = $('#btn-save-rules', view);
      const btnCapture = $('#btn-save-rules-capture', view);
      const baseRules = Object.assign({}, ar);
      const rules = Object.assign({}, baseRules, {
        self_sent: !!($('#rule-self', view) || {}).checked,
        at_me: !!($('#rule-at', view) || {}).checked,
        reply_to_me: !!($('#rule-reply', view) || {}).checked,
        include_at_all: !!($('#rule-atall', view) || {}).checked,
        text_terms: ($('#rule-qq', view) || {}).checked ? ['{my_uin}'] : [],
        keywords: splitKeywordList(($('#settings-keywords', view) || {}).value || ''),
        at_me_names: (baseRules.at_me_names && baseRules.at_me_names.length) ? baseRules.at_me_names : ['{my_nickname}'],
      });
      const any = rules.self_sent || rules.at_me || rules.reply_to_me || rules.include_at_all ||
        (rules.text_terms && rules.text_terms.length) || (rules.keywords && rules.keywords.length);
      if (!any) { toast('请至少保留一个锚点规则', 'warn'); return; }
      const ctxVal = ctxControl ? ctxControl.get() : cw;
      if (btnSave) { btnSave.disabled = true; btnSave.innerHTML = '<span class="spinner sm"></span><span>保存中…</span>'; }
      if (btnCapture) btnCapture.disabled = true;
      try {
        const res = await api.post('/api/settings', {
          account_uin: appCfg.account_uin || '',
          context_window: ctxVal,
          anchor_rules: rules,
        });
        state.appSettings = res;
        const hint = $('#rules-applied-hint', view);
        if (hint) hint.textContent = triggerCapture ? ('已保存：锚点前后各 ' + ctxVal + ' 条 · 正在重新抓取…') : ('当前：锚点前后各 ' + ctxVal + ' 条 · 下次抓取后生效');
        toast(triggerCapture ? '规则已保存，正在按新设置重新抓取…' : '规则设置已保存，下次抓取时生效', 'success', 3200);
        if (triggerCapture) {
          activateSettingsTab('capture');
          setTimeout(function () { QQR.app.startCapture(); }, 180);
        }
      } catch (e) {
        toast(e.message || '保存规则设置失败', 'error', 4600);
      } finally {
        if (btnSave) { btnSave.disabled = false; btnSave.innerHTML = icon('check') + '<span>保存规则设置</span>'; }
        if (btnCapture) btnCapture.disabled = false;
      }
    };
    const saveRulesBtn = $('#btn-save-rules', view);
    if (saveRulesBtn) saveRulesBtn.addEventListener('click', function () { saveRules(false); });
    const saveRulesCaptureBtn = $('#btn-save-rules-capture', view);
    if (saveRulesCaptureBtn) saveRulesCaptureBtn.addEventListener('click', function () { saveRules(true); });
    const reopenOnboardingBtn = $('#btn-reopen-onboarding', view);
    if (reopenOnboardingBtn) {
      reopenOnboardingBtn.addEventListener('click', function () {
        if (QQR.onboarding && QQR.onboarding.open) QQR.onboarding.open(true);
      });
    }

    const otherListEl = $('#other-anchors-list', view);
    const otherCountEl = $('#other-anchors-count', view);
    function paintOtherAnchors() {
      if (otherListEl) otherListEl.innerHTML = otherAnchorsListHTML(otherAnchors);
      if (otherCountEl) otherCountEl.textContent = String(otherAnchors.length);
    }
    async function persistOtherAnchors(next) {
      const res = await api.post('/api/settings', { other_anchors: next });
      state.appSettings = res;
      const saved = res && res.config && Array.isArray(res.config.other_anchors) ? res.config.other_anchors : next;
      otherAnchors = saved.slice();
      paintOtherAnchors();
      return otherAnchors;
    }
    const addOtherBtn = $('#btn-add-other-anchor', view);
    if (addOtherBtn) {
      addOtherBtn.addEventListener('click', function () {
        const helper = QQR.otherAnchors;
        if (!helper || !helper.openPicker) {
          toast('选择器尚未加载，请刷新页面后重试', 'error');
          return;
        }
        helper.openPicker({
          anchors: otherAnchors.slice(),
          onAdd: async function (candidate) {
            const entry = helper.candidateToAnchor(candidate);
            return await persistOtherAnchors(otherAnchors.concat([entry]));
          },
        });
      });
    }
    if (otherListEl) {
      otherListEl.addEventListener('click', async function (e) {
        const card = e.target.closest('.oa-card');
        if (!card) return;
        const key = card.getAttribute('data-oa-key');
        if (e.target.closest('[data-oa-edit]')) {
          card.classList.toggle('editing');
          return;
        }
        if (e.target.closest('[data-oa-cancel]')) {
          card.classList.remove('editing');
          return;
        }
        if (e.target.closest('[data-oa-remove]')) {
          const anchor = otherAnchors.find(function (a) { return oaKey(a) === key; });
          const name = anchor ? (anchor.name || anchor.uin || anchor.uid) : '该用户';
          const ok = await confirmDialog({
            title: '移除锚点',
            message: '移除「' + name + '」后，TA 的锚点规则将不再生效；已经抓取并保存的记录不会删除。',
            confirmText: '移除',
            danger: true,
          });
          if (!ok) return;
          try {
            await persistOtherAnchors(otherAnchors.filter(function (a) { return oaKey(a) !== key; }));
            toast('已移除锚点「' + name + '」', 'success');
          } catch (err) {
            toast((err && err.message) || '移除失败', 'error', 4200);
          }
          return;
        }
        const saveBtn = e.target.closest('[data-oa-save]');
        if (saveBtn) {
          const rules = {
            user_sent: false,
            at_user: false,
            reply_to_user: false,
            qq_mentioned: false,
            keywords: splitKeywordList((card.querySelector('[data-oa-keywords]') || {}).value || ''),
            include_at_all: false,
          };
          card.querySelectorAll('[data-oa-rule]').forEach(function (inp) {
            rules[inp.getAttribute('data-oa-rule')] = !!inp.checked;
          });
          const any = rules.user_sent || rules.at_user || rules.reply_to_user || rules.qq_mentioned || rules.include_at_all || rules.keywords.length;
          if (!any) {
            toast('请至少保留一个锚点规则', 'warn');
            return;
          }
          const orig = saveBtn.innerHTML;
          saveBtn.disabled = true;
          saveBtn.innerHTML = '<span class="spinner sm"></span><span>保存中…</span>';
          const current = otherAnchors.find(function (a) { return oaKey(a) === key; }) || {};
          const title = current.name || current.uin || current.uid || '该用户';
          try {
            const next = otherAnchors.map(function (a) {
              return oaKey(a) === key ? Object.assign({}, a, { rules: rules }) : a;
            });
            await persistOtherAnchors(next);
            toast('「' + title + '」的锚点规则已保存，下次抓取生效', 'success', 3200);
          } catch (err) {
            saveBtn.disabled = false;
            saveBtn.innerHTML = orig;
            toast((err && err.message) || '保存规则失败', 'error', 4500);
          }
        }
      });
    }

    updateScheduleUI();
    updateCaptureUI();
    if (state.capture && state.capture.running) QQR.app.startCapturePolling();
    api.get('/api/schedule').then(function (s) {
      state.schedule = s;
      if (state.route === 'settings') updateScheduleUI();
      QQR.app.updateShell();
    }).catch(function () {});
  }

  // -------------------------------------------------------------------------
  // shared lifecycle
  // -------------------------------------------------------------------------

  function initFromState() {
    const ov = state.overview || {};
    const last = (ov.totals && ov.totals.last_day) || todayStr();
    const ai = state.ai;
    if (!ai.date) ai.date = last;
    if (!ai.date_to) ai.date_to = last;
    if (!ai.date_from) ai.date_from = addDaysStr(last, -6);
  }

  function destroyCharts() {
    dashboardChart = null;
  }

  window.addEventListener('qqr:theme-changed', function () {
    if (state.route === 'ai' && !state.ai.streaming && state.ai.currentReport) {
      renderAIReportArea();
    }
  });

  QQR.views = {
    renderDashboard,
    renderRecords,
    renderAI,
    renderSettings,
    activateSettingsTab,
    openSegmentModal,
    updateCaptureUI,
    onCaptureFinished,
    updateScheduleCountdown,
    updateScheduleUI,
    updateAIPreview,
    refreshDashboardCharts,
    initFromState,
    destroyCharts,
  };
})();