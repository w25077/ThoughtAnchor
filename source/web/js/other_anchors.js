(function () {
  const QQR = (window.QQR = window.QQR || {});
  const api = QQR.api;

  function esc(s) { return QQR.ui.esc(s); }
  function icon(name) { return QQR.ui.icon(name); }
  function toast(msg, type, ms) { QQR.ui.toast(msg, type, ms); }
  function initialOf(name) { return QQR.ui.initialOf(name); }
  function avatarClass(name) { return QQR.ui.avatarClass(name); }

  function normalizeRules(r) {
    r = r && typeof r === 'object' ? r : {};
    return {
      user_sent: r.user_sent !== false,
      at_user: r.at_user !== false,
      reply_to_user: r.reply_to_user !== false,
      qq_mentioned: r.qq_mentioned !== false,
      keywords: Array.isArray(r.keywords) ? r.keywords.slice() : [],
      include_at_all: !!r.include_at_all,
    };
  }

  function keyOf(a) {
    if (!a) return '';
    if (a.uin) return 'u:' + a.uin;
    if (a.uid) return 'd:' + a.uid;
    return '';
  }

  function samePerson(a, b) {
    if (!a || !b) return false;
    if (a.uin && b.uin && String(a.uin) === String(b.uin)) return true;
    if (a.uid && b.uid && String(a.uid) === String(b.uid)) return true;
    return false;
  }

  function existsAnchor(person, anchors) {
    return (anchors || []).some(function (a) { return samePerson(a, person); });
  }

  function candidateToAnchor(c) {
    return {
      uin: String(c.uin || ''),
      uid: String(c.uid || ''),
      name: String(c.name || c.remark || c.nick || c.uin || c.uid || ''),
      remark: String(c.remark || ''),
      nick: String(c.nick || ''),
      is_friend: !!c.is_friend,
      group_count: Number(c.group_count || 0),
      rules: {
        user_sent: true,
        at_user: true,
        reply_to_user: true,
        qq_mentioned: !!c.uin,
        keywords: [],
        include_at_all: false,
      },
    };
  }

  function rulesSummary(anchor) {
    const r = normalizeRules(anchor && anchor.rules);
    const parts = [];
    if (r.user_sent) parts.push('TA 的发言');
    if (r.at_user) parts.push('被 @');
    if (r.reply_to_user) parts.push('被回复');
    if (r.qq_mentioned && anchor && anchor.uin) parts.push('QQ 号');
    if (r.include_at_all) parts.push('@全体');
    if (r.keywords && r.keywords.length) parts.push('关键词 ' + r.keywords.length + ' 个');
    return parts.length ? parts.join(' · ') : '未启用规则';
  }

  function openPicker(opts) {
    opts = opts || {};
    let currentAnchors = (opts.anchors || []).slice();
    let candidates = [];
    let counts = { all: 0, friend: 0, group: 0 };
    let activeTab = 'all';
    let loaded = false;
    let displayed = [];
    let searchTimer = null;

    const root = QQR.ui.openModal(
      '<div class="oa-picker">' +
        '<div class="oa-search-box">' +
          icon('search') +
          '<input id="oa-picker-search" type="search" placeholder="搜索昵称、备注或 QQ 号…" autocomplete="off" spellcheck="false">' +
        '</div>' +
        '<div class="oa-picker-tabs" id="oa-picker-tabs">' +
          '<button type="button" class="oa-pick-tab active" data-oa-tab="all">全部 <em id="oa-tab-all">—</em></button>' +
          '<button type="button" class="oa-pick-tab" data-oa-tab="friend">QQ 好友 <em id="oa-tab-friend">—</em></button>' +
          '<button type="button" class="oa-pick-tab" data-oa-tab="group">群聊成员 <em id="oa-tab-group">—</em></button>' +
        '</div>' +
        '<div class="oa-picker-meta" id="oa-picker-meta">正在读取 QQ 好友与群成员…</div>' +
        '<div class="oa-picker-list" id="oa-picker-list">' +
          '<div class="oa-picker-loading"><span class="spinner"></span><span>正在读取好友与群成员，请稍候…</span></div>' +
        '</div>' +
        '<div class="oa-picker-foot">' + icon('info') + '<span>添加后可以分别为每个人编辑锚点规则；保存后下次抓取生效。</span></div>' +
      '</div>',
      {
        title: '添加其他人的锚点',
        subtitle: '从当前 QQ 的好友或群聊成员中选择',
        className: 'modal-other-anchor-picker',
      }
    );

    const searchEl = root.querySelector('#oa-picker-search');
    const tabsEl = root.querySelector('#oa-picker-tabs');
    const metaEl = root.querySelector('#oa-picker-meta');
    const listEl = root.querySelector('#oa-picker-list');

    function updateTabCounts() {
      const map = { all: 'oa-tab-all', friend: 'oa-tab-friend', group: 'oa-tab-group' };
      Object.keys(map).forEach(function (k) {
        const el = root.querySelector('#' + map[k]);
        if (el) el.textContent = counts[k] == null ? '—' : String(counts[k]);
      });
      Array.prototype.forEach.call(tabsEl.querySelectorAll('[data-oa-tab]'), function (b) {
        b.classList.toggle('active', b.getAttribute('data-oa-tab') === activeTab);
      });
    }

    function candidateHaystack(c) {
      const bits = [c.name, c.remark, c.nick, c.uin, c.uid];
      (c.aliases || []).forEach(function (x) { bits.push(x); });
      (c.groups || []).forEach(function (x) { bits.push(x); });
      return bits.filter(Boolean).join(' ').toLowerCase();
    }

    function filteredList(q) {
      let arr = candidates.filter(function (c) {
        if (activeTab === 'friend') return !!c.is_friend;
        if (activeTab === 'group') return Number(c.group_count || 0) > 0;
        return true;
      });
      if (!q) return arr;
      const scored = [];
      arr.forEach(function (c) {
        const hay = candidateHaystack(c);
        if (hay.indexOf(q) < 0) return;
        const nm = String(c.name || '').toLowerCase();
        let score = 4;
        if (String(c.uin || '') === q) score = 0;
        else if (nm === q) score = 1;
        else if (nm.indexOf(q) === 0) score = 2;
        else if (String(c.uin || '').toLowerCase().indexOf(q) === 0) score = 3;
        scored.push({ c: c, score: score });
      });
      scored.sort(function (a, b) {
        if (a.score !== b.score) return a.score - b.score;
        if (!!a.c.is_friend !== !!b.c.is_friend) return a.c.is_friend ? -1 : 1;
        return String(a.c.name || '').localeCompare(String(b.c.name || ''), 'zh-CN');
      });
      return scored.map(function (x) { return x.c; });
    }

    function rowHTML(c, idx) {
      const added = existsAnchor(c, currentAnchors);
      const badges = [];
      if (c.is_friend) badges.push('<span class="oa-pick-badge friend">好友</span>');
      if (Number(c.group_count || 0) > 0) badges.push('<span class="oa-pick-badge group">群聊 ' + esc(c.group_count) + '</span>');
      const subBits = [];
      subBits.push('<span class="mono">QQ ' + esc(c.uin || '—') + '</span>');
      const groups = Array.isArray(c.groups) ? c.groups : [];
      if (groups.length) {
        const shown = groups.slice(0, 2).join('、');
        const gc = Number(c.group_count || 0);
        const suffix = gc > 2 ? ' 等 ' + gc + ' 个群' : '';
        subBits.push('<span class="oa-pick-group" title="' + esc(groups.join('、')) + '">' + esc(shown + suffix) + '</span>');
      }
      return (
        '<div class="oa-pick-row' + (added ? ' added' : '') + '">' +
          '<div class="avatar sm ' + avatarClass(c.name) + '">' + esc(initialOf(c.name)) + '</div>' +
          '<div class="oa-pick-main">' +
            '<div class="oa-pick-name">' + esc(c.name || c.uin || c.uid) + badges.join('') + '</div>' +
            '<div class="oa-pick-sub">' + subBits.join('') + '</div>' +
          '</div>' +
          (added
            ? '<span class="oa-pick-added">' + icon('check') + '已添加</span>'
            : '<button type="button" class="btn btn-primary btn-sm oa-pick-add" data-oa-add="' + idx + '">' + icon('plus') + '<span>添加</span></button>') +
        '</div>'
      );
    }

    function renderList() {
      if (!loaded) return;
      const q = String(searchEl.value || '').trim().toLowerCase();
      const list = filteredList(q);
      displayed = list.slice(0, 80);
      const tabLabels = { all: '全部好友与群成员', friend: 'QQ 好友', group: '群聊成员' };
      if (q) {
        metaEl.textContent = '在' + tabLabels[activeTab] + '中找到 ' + list.length + ' 个匹配' + (list.length > displayed.length ? '，仅显示前 ' + displayed.length + ' 个，继续输入可缩小范围' : '');
      } else {
        metaEl.textContent = '共 ' + counts.all + ' 人（好友 ' + counts.friend + '，群成员 ' + counts.group + '）；输入昵称、备注或 QQ 号搜索，也可以切换分类';
      }
      if (!displayed.length) {
        listEl.innerHTML =
          '<div class="oa-picker-empty">' +
            icon('search') +
            '<b>' + (q ? '没有找到匹配的好友或群成员' : '没有可添加的好友或群成员') + '</b>' +
            '<span>' + (q ? '换一个昵称、备注或 QQ 号再试试。' : '请确认 QQ 已登录并保持运行后重新打开弹窗。') + '</span>' +
          '</div>';
        return;
      }
      listEl.innerHTML = displayed.map(rowHTML).join('');
    }

    listEl.addEventListener('click', async function (e) {
      const btn = e.target.closest('[data-oa-add]');
      if (!btn) return;
      const idx = Number(btn.getAttribute('data-oa-add'));
      const c = displayed[idx];
      if (!c || existsAnchor(c, currentAnchors)) return;
      const orig = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner sm"></span><span>添加中…</span>';
      try {
        let updated = null;
        if (typeof opts.onAdd === 'function') updated = await opts.onAdd(c);
        currentAnchors = Array.isArray(updated) ? updated : currentAnchors.concat([candidateToAnchor(c)]);
        toast('已添加「' + (c.name || c.uin || '该用户') + '」为锚点，可以在下方分别编辑规则', 'success', 3000);
        renderList();
      } catch (err) {
        btn.disabled = false;
        btn.innerHTML = orig;
        toast((err && err.message) || '添加失败，请稍后重试', 'error', 4200);
      }
    });

    tabsEl.addEventListener('click', function (e) {
      const btn = e.target.closest('[data-oa-tab]');
      if (!btn) return;
      activeTab = btn.getAttribute('data-oa-tab') || 'all';
      updateTabCounts();
      renderList();
    });

    searchEl.addEventListener('input', function () {
      if (searchTimer) clearTimeout(searchTimer);
      searchTimer = setTimeout(renderList, 100);
    });

    async function load() {
      metaEl.textContent = '正在读取 QQ 好友与群成员…';
      listEl.innerHTML = '<div class="oa-picker-loading"><span class="spinner"></span><span>正在读取好友与群成员，请稍候…</span></div>';
      try {
        const data = await api.get('/api/anchor-users/candidates');
        candidates = Array.isArray(data.candidates) ? data.candidates : [];
        counts = {
          all: Number(data.total || candidates.length || 0),
          friend: Number(data.friend_count || 0),
          group: Number(data.group_member_count || 0),
        };
        loaded = true;
        updateTabCounts();
        renderList();
      } catch (e) {
        loaded = false;
        metaEl.textContent = '读取失败';
        listEl.innerHTML =
          '<div class="oa-picker-empty bad">' +
            icon('alert') +
            '<b>读取好友与群成员失败</b>' +
            '<span>' + esc(e.message || '请确认 QQ 已登录并保持运行后重试。') + '</span>' +
            '<button type="button" class="btn btn-ghost btn-sm" id="oa-picker-retry">' + icon('refresh') + '<span>重新读取</span></button>' +
          '</div>';
        const retry = listEl.querySelector('#oa-picker-retry');
        if (retry) retry.addEventListener('click', load);
      }
    }

    load();
    setTimeout(function () { if (searchEl) searchEl.focus(); }, 80);
  }

  QQR.otherAnchors = {
    openPicker,
    candidateToAnchor,
    normalizeRules,
    keyOf,
    samePerson,
    existsAnchor,
    rulesSummary,
  };
})();
