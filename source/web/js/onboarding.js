(function () {
  'use strict';
  const QQR = window.QQR;
  const ui = QQR.ui;
  const api = QQR.api;
  const state = QQR.app.state;
  const { $, $$, esc, icon, fmtInt, toast } = ui;

  const AI_PRESETS = {
    openai: { label: 'OpenAI', base: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
    deepseek: { label: 'DeepSeek', base: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
    moonshot: { label: 'Moonshot', base: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k' },
    siliconflow: { label: '硅基流动', base: 'https://api.siliconflow.cn/v1', model: 'Qwen/Qwen2.5-72B-Instruct' },
    custom: { label: '自定义', base: '', model: '' },
  };

  const OB_STEPS = [
    { title: '账号与数据', desc: '确认要记录的 QQ 与数据来源' },
    { title: '记录规则', desc: '锚点规则与上下文条数' },
    { title: '自动抓取', desc: '每天定时补充新记录' },
    { title: 'AI 助手', desc: '可选：配置 API Key' },
    { title: '完成', desc: '确认并开始使用' },
  ];

  let ob = null;

  function clone(v) { return JSON.parse(JSON.stringify(v == null ? {} : v)); }
  function splitList(v) {
    return String(v || '').split(/[\n,，;；]+/).map(function (s) { return s.trim(); }).filter(Boolean);
  }
  function ensureRoot() {
    let root = $('#onboarding-root');
    if (!root) {
      root = document.createElement('div');
      root.id = 'onboarding-root';
      document.body.appendChild(root);
    }
    document.body.classList.add('onboarding-open');
    return root;
  }
  function loadingHTML(text) {
    return (
      '<div class="onboarding-overlay"><div class="onboarding-loading">' +
      '<div class="ob-load-logo">思</div>' +
      '<div class="spinner"></div><div class="ob-load-text">' + esc(text || '正在准备引导设置…') + '</div></div></div>'
    );
  }

  function ruleToggleHTML(id, checked, title, desc) {
    return (
      '<label class="rule-toggle">' +
      '<input type="checkbox" id="' + id + '"' + (checked ? ' checked' : '') + '>' +
      '<span class="switch"></span>' +
      '<span class="rule-toggle-text"><b>' + esc(title) + '</b><small>' + esc(desc) + '</small></span>' +
      '</label>'
    );
  }

  function sideHTML(o) {
    return (
      '<div class="ob-brand"><img class="ob-logo" src="/app-icon.png" alt="" aria-hidden="true"><div><b>思绪锚点</b><small>本地思考记录</small></div></div>' +
      '<div class="ob-side-title">快速设置</div>' +
      '<ol class="ob-steps">' +
      OB_STEPS.map(function (s, i) {
        const idx = i + 1;
        const cls = idx === o.step ? 'active' : (idx < o.step ? 'done' : '');
        return (
          '<li class="' + cls + '"><span class="ob-step-num">' + (idx < o.step ? icon('check') : idx) + '</span>' +
          '<div><b>' + esc(s.title) + '</b><small>' + esc(s.desc) + '</small></div></li>'
        );
      }).join('') +
      '</ol>' +
      '<div class="ob-side-foot">' + icon('shield') + '<span>聊天记录、配置与 API Key 只保存在本机；AI Key 只会发给你选择的服务商。</span></div>'
    );
  }

  function topbarHTML(o) {
    const label = o.step === 0 ? '欢迎' : '第 ' + o.step + ' 步 / 共 5 步';
    return (
      '<div class="ob-topbar"><span class="ob-progress-label">' + label + '</span>' +
      '<div class="ob-top-actions">' + (o.wasDone ? '<button type="button" class="icon-btn" data-ob-close title="关闭">' + icon('close') + '</button>' : '') + '</div></div>'
    );
  }

  function footerHTML(o) {
    const left = o.step > 0
      ? '<button type="button" class="btn btn-ghost" data-ob-back>' + icon('arrow-left') + '<span>上一步</span></button>'
      : '<span></span>';
    let right = '';
    if (o.step === 4) {
      right += '<button type="button" class="btn btn-text" data-ob-skip-ai><span>稍后配置 AI</span>' + icon('chevron-right') + '</button>';
    }
    if (o.step < 5) {
      right += '<button type="button" class="btn btn-primary" data-ob-next>' + icon(o.step === 0 ? 'sparkles' : 'arrow-right') +
        '<span>' + (o.step === 0 ? '开始设置' : (o.step === 4 ? '下一步' : '继续')) + '</span></button>';
    } else {
      right += '<button type="button" class="btn btn-ai" data-ob-finish' + (o.saving ? ' disabled' : '') + '>' +
        (o.saving ? '<span class="spinner sm"></span><span>正在保存…</span>' : icon('sparkles') + '<span>完成并开始使用</span>') + '</button>';
    }
    return '<div class="ob-footer">' + left + '<div class="ob-footer-right">' + right + '</div></div>';
  }

  function welcomeHTML() {
    return (
      '<div class="ob-welcome">' +
      '<h1>欢迎使用思绪锚点</h1>' +
      '<p class="ob-lead">把你和 QQ 好友、群聊里与你有关的思考、发言与上下文，整理成一份只属于你的本地文本记录；还可以用 AI 回看你的思考轨迹。</p>' +
      '<div class="ob-feature-grid">' +
      '<div class="ob-feature">' + icon('zap') + '<b>自动归档</b><span>每天定时从 QQ 本地库抓取关于你的新记录，全部转成纯文本保存。</span></div>' +
      '<div class="ob-feature">' + icon('layers') + '<b>上下文回看</b><span>每个锚点前后自动带入 N 条上下文，重叠窗口自动合并成片段。</span></div>' +
      '<div class="ob-feature">' + icon('brain') + '<b>AI 个人画像</b><span>用你自己的 API Key 为我或已添加的其他人生成当天、时间段或整体评价。</span></div>' +
      '</div>' +
      '<div class="ob-privacy">' + icon('shield') + '<span>全部数据保存在本机 · 不上传网络 · API Key 只发送给你选择的 AI 服务商</span></div>' +
      '</div>'
    );
  }

  function accountHTML(o) {
    const det = o.detected || {};
    const cands = det.candidates || [];
    const selected = o.cfg.account_uin || det.selected_uin || (cands[0] ? cands[0].uin : '');
    let accountField = '';
    if (cands.length) {
      accountField =
        '<div class="ob-account-list">' +
        cands.map(function (c) {
          const on = c.uin === selected;
          return (
            '<label class="ob-account-item ' + (on ? 'active' : '') + '">' +
            '<input type="radio" name="ob-account" value="' + esc(c.uin) + '"' + (on ? ' checked' : '') + '>' +
            '<span class="ob-account-uin">' + esc(c.uin) + '</span><small title="' + esc(c.path) + '">' + esc(c.path) + '</small></label>'
          );
        }).join('') +
        '</div>' +
        '<div class="ob-inline-note"><span>没有看到你的账号？</span><button type="button" class="btn-text" data-ob-refresh>重新检测</button></div>';
    } else {
      accountField =
        '<div class="input-wrap">' + icon('user') + '<input id="ob-account-input" value="' + esc(o.cfg.account_uin || '') + '" placeholder="输入你的 QQ 号（例如 123456789）" autocomplete="off"></div>' +
        '<div class="ob-inline-note"><span>未自动检测到 QQ 本地数据，可以先填入 QQ 号，稍后登录 QQ 再抓取。</span><button type="button" class="btn-text" data-ob-refresh>重新检测</button></div>';
    }
    return (
      '<div class="ob-step-head"><span class="ob-kicker">01</span><h2>确认 QQ 账号与数据来源</h2>' +
      '<p>程序只读取这台电脑上已登录 QQ 的本地消息数据库，不会修改 QQ 的任何内容。</p></div>' +
      '<div class="ob-status-grid">' +
      '<div class="ob-status-tile ' + (det.qq_running ? 'ok' : 'warn') + '">' + icon('message') + '<div><span>QQ 客户端</span><b>' + (det.qq_running ? '正在运行' : '未检测到运行') + '</b></div></div>' +
      '<div class="ob-status-tile ' + (det.accounts_found ? 'ok' : 'warn') + '">' + icon('users') + '<div><span>检测到账号</span><b>' + (det.accounts_found ? det.accounts_found + ' 个' : '暂无') + '</b></div></div>' +
      '<div class="ob-status-tile ' + (det.key_cache_count ? 'ok' : '') + '">' + icon('key') + '<div><span>数据库密钥缓存</span><b>' + (det.key_cache_count ? det.key_cache_count + ' 把' : '首次抓取时提取') + '</b></div></div>' +
      '</div>' +
      '<div class="ob-field-block"><label class="field-label">要记录的 QQ 账号</label>' + accountField + '</div>' +
      '<div class="ob-path-card">' +
      '<div><span>QQ 数据根目录</span><code>' + esc(det.qq_data_root || '默认路径') + '</code></div>' +
      '<div><span>本地记录目录</span><code>' + esc(o.dataDir || '') + '</code></div>' +
      '</div>' +
      '<div class="ob-callout ' + (det.accounts_found ? 'info' : 'warn') + '">' + icon(det.accounts_found ? 'info' : 'alert') +
      '<div>' + (det.accounts_found
        ? '已找到 QQ 本地数据。首次抓取需要 QQ 保持登录运行，程序会从 QQ 进程内存提取本地数据库密钥并缓存；之后即使 QQ 关闭也可以读取已缓存密钥。'
        : '尚未找到 QQ 本地数据。请先在电脑上登录最新版 QQ 并保持运行，然后点击「重新检测」。也可以先完成引导，之后再抓取。') +
      '</div></div>'
    );
  }

  function updateCtxPreview(n) {
    const num = $('#ob-ctx-preview');
    if (num) num.textContent = String(n);
    const tip = $('#ob-ctx-tip-text');
    if (tip) tip.textContent = '当前：每个锚点向前 ' + n + ' 条、向后 ' + n + ' 条（0 表示只记录锚点本身）。';
  }

  function rulesHTML(o) {
    const rules = o.cfg.anchor_rules || {};
    const qqOn = Array.isArray(rules.text_terms) && rules.text_terms.length > 0;
    const cw = Math.max(0, Math.min(50, Number(o.cfg.context_window) || 0));
    return (
      '<div class="ob-step-head"><span class="ob-kicker">02</span><h2>记录规则与上下文条数</h2>' +
      '<p>决定哪些消息标记为锚点，以及每个锚点前后带入多少条上下文；之后可在设置页随时调整。</p></div>' +
      '<div class="ob-context-card">' +
      '<div class="ob-context-head"><div><b>锚点上下文条数</b><p>每个锚点前后各取多少条消息；多个锚点的窗口重叠时会自动合并，不会重复记录。</p></div>' +
      '<div class="ob-context-preview"><span id="ob-ctx-preview">' + cw + '</span><small>条 / 每个锚点</small></div></div>' +
      ui.contextControlHTML(cw, 'ob-ctx-control') +
      '<div class="ob-context-tip">' + icon('info') + '<span id="ob-ctx-tip-text">当前：每个锚点向前 ' + cw + ' 条、向后 ' + cw + ' 条（0 表示只记录锚点本身）。</span></div>' +
      '</div>' +
      '<div class="rule-label"><span>锚点规则</span><em>满足任一规则的消息会被标记为锚点</em></div>' +
      '<div class="rule-toggles-ob">' +
      ruleToggleHTML('ob-rule-self', rules.self_sent !== false, '我发出的消息', '完整保留我的原话') +
      ruleToggleHTML('ob-rule-at', rules.at_me !== false, '别人 @ 我', '群聊中 @我 的消息') +
      ruleToggleHTML('ob-rule-reply', rules.reply_to_me !== false, '回复 / 引用我', '别人回复或引用我的消息') +
      ruleToggleHTML('ob-rule-qq', qqOn, '正文包含我的 QQ 号', '用我的 QQ 号做文本匹配，可按需开关') +
      ruleToggleHTML('ob-rule-atall', !!rules.include_at_all, '@全体成员', '可选：把群公告 @全体 也当锚点') +
      '</div>' +
      '<div class="ob-field-block"><label class="field-label">额外关键词锚点 <span class="label-hint">可选，用逗号分隔</span></label>' +
      '<div class="input-wrap">' + icon('search') + '<input id="ob-keywords" value="' + esc((rules.keywords || []).join(', ')) + '" placeholder="例如：项目名, 某个昵称" autocomplete="off"></div>' +
      '<div class="ob-inline-note"><span>正文出现这些词的消息也会作为锚点；留空表示不启用。</span></div></div>'
    );
  }

  function scheduleHTML(o) {
    const sch = o.schedule || {};
    const enabled = !!sch.enabled;
    const time = sch.time || '23:30';
    const presets = ['22:00', '23:00', '23:30', '00:00'];
    return (
      '<div class="ob-step-head"><span class="ob-kicker">03</span><h2>每天自动抓取新记录</h2>' +
      '<p>开启后会在 Windows 计划任务里创建一个每日任务，自动补充新出现的内容。关闭前端窗口不影响定时任务。</p></div>' +
      '<div class="ob-schedule-card">' +
      '<div class="ob-schedule-top"><div class="ob-schedule-icon">' + icon('clock') + '</div>' +
      '<div><b>每日自动抓取</b><p>建议保持开启：每天只需数秒即可把新记录归档到本地。</p></div>' +
      '<label class="switch big"><input type="checkbox" id="ob-schedule-enabled"' + (enabled ? ' checked' : '') + '><span></span></label></div>' +
      '<div class="ob-time-row ' + (enabled ? '' : 'muted-block') + '" id="ob-time-row">' +
      '<label>每天运行时间</label><input type="time" id="ob-schedule-time" value="' + esc(time) + '">' +
      '<div class="quick-times">' + presets.map(function (t) {
        return '<button type="button" class="chip' + (t === time ? ' active' : '') + '" data-ob-time="' + t + '">' + t + '</button>';
      }).join('') + '</div></div>' +
      '<div class="ob-callout info">' + icon('info') + '<div>如果到点时电脑关机或睡眠，任务会在下次可用时尽快补跑；计划任务指向当前程序文件，移动程序位置后请到设置页重新保存一次计划。</div></div>' +
      '</div>' +
      '<div class="ob-note-card">' + icon('shield') + '<div><b>本地运行，不上传数据</b><span>定时抓取只读取 QQ 本地数据库并把文本写入本机数据目录，不会向网络发送任何聊天内容。</span></div></div>'
    );
  }

  function aiHTML(o) {
    const ai = o.ai || {};
    const base = ai.base_url || 'https://api.openai.com/v1';
    const model = ai.model || 'gpt-4o-mini';
    let activePreset = 'custom';
    Object.keys(AI_PRESETS).forEach(function (k) {
      if (k !== 'custom' && AI_PRESETS[k].base === base) activePreset = k;
    });
    const hint = ai.has_key ? '已保存 ' + (ai.key_masked || '密钥') + '，留空继续使用' : '需要手动填写';
    return (
      '<div class="ob-step-head"><span class="ob-kicker">04 · 可选</span><h2>配置 AI 个人画像</h2>' +
      '<p>填写你自己的 AI API Key 后，可在「AI 个人画像」页生成当天、时间段或整体评价，也可以选择已添加的其他锚点作为分析对象。这一步可以跳过，之后也能再配置。</p></div>' +
      '<div class="ob-ai-card">' +
      '<div class="preset-row" id="ob-ai-presets">' + Object.keys(AI_PRESETS).map(function (k) {
        return '<button type="button" class="chip preset-chip' + (k === activePreset ? ' active' : '') + '" data-preset="' + k + '">' + esc(AI_PRESETS[k].label) + '</button>';
      }).join('') + '</div>' +
      '<label class="field-label">Base URL</label><div class="input-wrap">' + icon('globe') + '<input id="ob-ai-base" value="' + esc(base) + '" spellcheck="false" autocomplete="off"></div>' +
      '<label class="field-label">模型名称</label><div class="input-wrap">' + icon('cpu') + '<input id="ob-ai-model" value="' + esc(model) + '" spellcheck="false" autocomplete="off"></div>' +
      '<label class="field-label">API Key <span class="label-hint" id="ob-ai-key-hint">' + esc(hint) + '</span></label>' +
      '<div class="input-wrap">' + icon('lock') + '<input id="ob-ai-key" type="password" value="' + esc(ai.api_key || '') + '" placeholder="' + (ai.has_key ? '已保存：' + esc(ai.key_masked || '') + '（留空沿用）' : 'sk-...') + '" spellcheck="false" autocomplete="new-password">' +
      '<button type="button" class="icon-btn inside" id="ob-ai-eye" title="显示或隐藏 API Key">' + icon('eye') + '</button></div>' +
      '<label class="check-row"><input type="checkbox" id="ob-ai-persist"' + (ai.persist !== false ? ' checked' : '') + '><span class="switch sm"></span><span>保存配置到本机 <small>不勾选则只在本次服务会话有效</small></span></label>' +
      '<div class="ob-ai-actions"><button type="button" class="btn btn-ghost" id="ob-ai-test">' + icon('zap') + '测试连接</button>' +
      '<button type="button" class="btn btn-ghost danger-text" id="ob-ai-clear">清除已保存密钥</button></div>' +
      '<div class="inline-result" id="ob-ai-result"></div>' +
      '<div class="privacy-note">' + icon('shield') + '<span>API Key 只保存在本机；聊天记录只会发送给你填写的 AI 接口，不会经过其它服务器。</span></div>' +
      '</div>' +
      '<div class="ob-note-card">' + icon('info') + '<div><b>可以稍后再配置</b><span>点击右下角「稍后配置 AI」即可跳过；之后在「AI 个人画像」页填写也一样。</span></div></div>'
    );
  }

  function finishHTML(o) {
    const rules = o.cfg.anchor_rules || {};
    const labels = [];
    if (rules.self_sent !== false) labels.push('我发的');
    if (rules.at_me !== false) labels.push('@我');
    if (rules.reply_to_me !== false) labels.push('回复我');
    if (Array.isArray(rules.text_terms) && rules.text_terms.length) labels.push('QQ号');
    if (Array.isArray(rules.keywords) && rules.keywords.length) labels.push('关键词 ' + rules.keywords.length + ' 个');
    if (rules.include_at_all) labels.push('@全体');
    const ruleText = labels.length ? labels.join('、') : '未选择';
    const cw = Number(o.cfg.context_window) || 0;
    const account = o.cfg.account_uin || (o.detected && o.detected.selected_uin) || '未设置';
    const sch = o.schedule || {};
    const schText = sch.enabled ? '每天 ' + (sch.time || '23:30') : '暂不开启';
    const aiText = o.aiSkip ? '稍后配置' : ((o.ai && (o.ai.has_key || o.ai.api_key)) ? (o.ai.api_key ? '本次已填写 API Key' : '已配置 API Key') : '稍后配置');
    return (
      '<div class="ob-step-head"><span class="ob-kicker">05</span><h2>准备就绪</h2>' +
      '<p>确认下面的设置，完成后就可以开始记录属于你的思考轨迹。所有设置之后都可以在设置页修改。</p></div>' +
      '<div class="ob-summary-grid">' +
      '<div class="ob-summary-item">' + icon('users') + '<div><span>QQ 账号</span><b>' + esc(account) + '</b></div></div>' +
      '<div class="ob-summary-item">' + icon('layers') + '<div><span>上下文条数</span><b>前后各 ' + cw + ' 条</b></div></div>' +
      '<div class="ob-summary-item">' + icon('filter') + '<div><span>锚点规则</span><b>' + esc(ruleText) + '</b></div></div>' +
      '<div class="ob-summary-item">' + icon('clock') + '<div><span>自动抓取</span><b>' + esc(schText) + '</b></div></div>' +
      '<div class="ob-summary-item">' + icon('sparkles') + '<div><span>AI 助手</span><b>' + esc(aiText) + '</b></div></div>' +
      '<div class="ob-summary-item">' + icon('folder') + '<div><span>数据目录</span><b class="mono ellipsis" title="' + esc(o.dataDir || '') + '">' + esc(o.dataDir || '') + '</b></div></div>' +
      '</div>' +
      '<label class="ob-finish-check"><input type="checkbox" id="ob-immediate"' + (o.immediateCapture ? ' checked' : '') + '><span class="switch"></span>' +
      '<span><b>完成后立即抓取一次新记录</b><small>读取当前 QQ 本地记录并生成第一批数据（需要 QQ 已登录运行，通常只需几秒到十几秒）</small></span></label>' +
      '<div class="ob-callout info">' + icon('info') + '<div>抓取完成后可在「总览」看统计、在「记录时间线」看上下文、在「AI 个人画像」生成我或其他人的评价；随时可在「设置与抓取」修改锚点上下文条数、规则、时间与 API Key。</div></div>'
    );
  }

  function stepBodyHTML(o) {
    if (o.step === 0) return welcomeHTML();
    if (o.step === 1) return accountHTML(o);
    if (o.step === 2) return rulesHTML(o);
    if (o.step === 3) return scheduleHTML(o);
    if (o.step === 4) return aiHTML(o);
    return finishHTML(o);
  }

  function render() {
    if (!ob) return;
    const root = ensureRoot();
    root.innerHTML =
      '<div class="onboarding-overlay"><div class="onboarding-card">' +
      '<aside class="ob-side">' + sideHTML(ob) + '</aside>' +
      '<section class="ob-main">' + topbarHTML(ob) +
      '<div class="ob-body">' + stepBodyHTML(ob) + '</div>' + footerHTML(ob) +
      '</section></div></div>';
    bind();
    requestAnimationFrame(function () {
      const body = root.querySelector('.ob-body');
      if (body) body.scrollTop = 0;
    });
  }

  function syncCurrentStep() {
    if (!ob) return;
    const root = $('#onboarding-root');
    if (!root) return;
    const o = ob;
    if (o.step === 1) {
      const checked = root.querySelector('input[name="ob-account"]:checked');
      const input = $('#ob-account-input', root);
      if (checked) o.cfg.account_uin = checked.value;
      else if (input) o.cfg.account_uin = input.value.trim();
    } else if (o.step === 2) {
      if (o.ctx) o.cfg.context_window = o.ctx.get();
      const cur = clone(o.cfg.anchor_rules || {});
      const val = function (id) { const el = $('#' + id, root); return el ? !!el.checked : false; };
      cur.self_sent = val('ob-rule-self');
      cur.at_me = val('ob-rule-at');
      cur.reply_to_me = val('ob-rule-reply');
      cur.include_at_all = val('ob-rule-atall');
      cur.text_terms = val('ob-rule-qq') ? ['{my_uin}'] : [];
      cur.keywords = splitList(($('#ob-keywords', root) || {}).value || '');
      if (!Array.isArray(cur.at_me_names) || !cur.at_me_names.length) cur.at_me_names = ['{my_nickname}'];
      o.cfg.anchor_rules = cur;
    } else if (o.step === 3) {
      const en = $('#ob-schedule-enabled', root);
      const tm = $('#ob-schedule-time', root);
      if (en) o.schedule.enabled = !!en.checked;
      if (tm) o.schedule.time = tm.value || '23:30';
    } else if (o.step === 4) {
      const b = $('#ob-ai-base', root);
      const m = $('#ob-ai-model', root);
      const k = $('#ob-ai-key', root);
      const p = $('#ob-ai-persist', root);
      const before = JSON.stringify({ b: o.ai.base_url, m: o.ai.model });
      if (b) o.ai.base_url = b.value.trim();
      if (m) o.ai.model = m.value.trim();
      if (k && k.value.trim()) o.ai.api_key = k.value.trim();
      if (p) o.ai.persist = !!p.checked;
      if (JSON.stringify({ b: o.ai.base_url, m: o.ai.model }) !== before || (k && k.value.trim())) o.ai.changed = true;
    } else if (o.step === 5) {
      const imm = $('#ob-immediate', root);
      if (imm) o.immediateCapture = !!imm.checked;
    }
  }
  function goStep(step) {
    syncCurrentStep();
    ob.step = Math.max(0, Math.min(5, step));
    render();
  }

  function nextStep() {
    if (!ob || ob.saving) return;
    syncCurrentStep();
    const step = ob.step;
    if (step === 2) {
      const r = ob.cfg.anchor_rules || {};
      const any = r.self_sent || r.at_me || r.reply_to_me || r.include_at_all ||
        (r.text_terms && r.text_terms.length) || (r.keywords && r.keywords.length);
      if (!any) { toast('请至少保留一个锚点规则', 'warn'); return; }
    }
    if (step === 3 && ob.schedule.enabled) {
      if (!/^\d{2}:\d{2}$/.test(ob.schedule.time || '')) { toast('请选择每天自动抓取的时间', 'warn'); return; }
    }
    if (step === 4) {
      if (ob.ai.api_key && (!ob.ai.base_url || !ob.ai.model)) {
        toast('填写了 API Key 时，请同时填写 Base URL 和模型名称', 'warn');
        return;
      }
    }
    if (step < 5) goStep(step + 1);
  }

  function prevStep() {
    if (!ob || ob.saving) return;
    syncCurrentStep();
    if (ob.step > 0) goStep(ob.step - 1);
  }

  function close(force) {
    if (!ob) return;
    if (!force && !ob.wasDone) {
      toast('请先完成引导设置', 'info');
      return;
    }
    const root = $('#onboarding-root');
    if (root) root.remove();
    document.body.classList.remove('onboarding-open');
    ob.open = false;
    ob = null;
  }

  async function refreshDetection() {
    if (!ob) return;
    syncCurrentStep();
    const root = $('#onboarding-root');
    const body = root ? root.querySelector('.ob-body') : null;
    try {
      await api.post('/api/settings', { account_uin: ob.cfg.account_uin || '' });
      const res = await api.get('/api/settings');
      state.appSettings = res;
      ob.detected = res.detected || {};
      ob.dataDir = res.data_dir || ob.dataDir;
      if (!ob.cfg.account_uin && res.detected && res.detected.selected_uin) {
        ob.cfg.account_uin = res.detected.selected_uin;
      }
      toast('已重新检测 QQ 数据', 'success', 2000);
      render();
    } catch (e) {
      toast(e.message || '重新检测失败', 'error');
    }
  }

  async function testOnboardingAI() {
    if (!ob) return;
    syncCurrentStep();
    const root = $('#onboarding-root');
    const resEl = $('#ob-ai-result', root);
    const base = (($('#ob-ai-base', root) || {}).value || ob.ai.base_url || '').trim();
    const model = (($('#ob-ai-model', root) || {}).value || ob.ai.model || '').trim();
    const key = (($('#ob-ai-key', root) || {}).value || '').trim();
    if (!resEl) return;
    if (!base || !model) {
      resEl.innerHTML = '<span class="bad">' + icon('alert') + '请填写 Base URL 与模型名称</span>';
      return;
    }
    if (!key && !ob.ai.has_key && !(state.aiConfig && state.aiConfig.has_key)) {
      resEl.innerHTML = '<span class="bad">' + icon('alert') + '请先填写 API Key</span>';
      return;
    }
    resEl.innerHTML = '<span class="testing"><span class="spinner sm"></span>正在测试连接…</span>';
    const body = { base_url: base, model: model };
    if (key) body.api_key = key;
    try {
      const r = await api.post('/api/ai/test', body);
      if (r.ok) {
        resEl.innerHTML = '<span class="ok">' + icon('check') + '连接成功 · ' + fmtInt(r.latency_ms) + ' ms · ' + esc(r.model || model) + '</span>';
      } else {
        resEl.innerHTML = '<span class="bad">' + icon('alert') + esc(r.error || '连接失败') + '</span>';
      }
    } catch (e) {
      resEl.innerHTML = '<span class="bad">' + icon('alert') + esc(e.message || '连接失败') + '</span>';
    }
  }

  async function clearOnboardingAIKey() {
    if (!ob) return;
    const ok = await ui.confirmDialog({
      title: '清除 API Key',
      message: '确定清除本机保存的 API Key 吗？清除后需要重新填写才能生成评价。',
      confirmText: '清除密钥',
      danger: true,
    });
    if (!ok) return;
    try {
      const cfg = await api.post('/api/ai/config', { clear_key: true, persist: true });
      state.aiConfig = cfg;
      ob.ai.has_key = false;
      ob.ai.key_masked = '';
      ob.ai.api_key = '';
      ob.ai.changed = false;
      const k = $('#ob-ai-key');
      if (k) k.value = '';
      const hint = $('#ob-ai-key-hint');
      if (hint) hint.textContent = '需要手动填写';
      toast('已清除本机保存的 API Key', 'info');
    } catch (e) {
      toast(e.message || '清除密钥失败', 'error');
    }
  }

  function updateScheduleStepUI() {
    if (!ob) return;
    const root = $('#onboarding-root');
    const row = $('#ob-time-row', root);
    if (row) row.classList.toggle('muted-block', !ob.schedule.enabled);
    const time = $('#ob-schedule-time', root);
    if (time && ob.schedule.time) time.value = ob.schedule.time;
    $$('[data-ob-time]', root).forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-ob-time') === ob.schedule.time);
    });
  }

  function bind() {
    if (!ob) return;
    const root = $('#onboarding-root');
    if (!root) return;
    const on = function (sel, evt, fn) {
      const el = $(sel, root);
      if (el) el.addEventListener(evt, fn);
    };
    on('[data-ob-close]', 'click', function () { close(false); });
    on('[data-ob-back]', 'click', prevStep);
    on('[data-ob-next]', 'click', nextStep);
    on('[data-ob-finish]', 'click', finish);
    on('[data-ob-skip-ai]', 'click', function () {
      if (!ob) return;
      syncCurrentStep();
      ob.aiSkip = true;
      ob.ai.api_key = '';
      ob.ai.changed = false;
      goStep(5);
    });

    if (ob.step === 1) {
      $$('input[name="ob-account"]', root).forEach(function (r) {
        r.addEventListener('change', function () {
          if (!r.checked) return;
          ob.cfg.account_uin = r.value;
          $$('.ob-account-item', root).forEach(function (item) { item.classList.toggle('active', item.contains(r)); });
        });
      });
      on('#ob-account-input', 'input', function (e) { ob.cfg.account_uin = e.target.value.trim(); });
      on('[data-ob-refresh]', 'click', refreshDetection);
    } else if (ob.step === 2) {
      const ctrl = $('[data-ctx-control]', root);
      ob.ctx = ui.bindContextControl(ctrl, function (n) {
        ob.cfg.context_window = n;
        updateCtxPreview(n);
      });
      updateCtxPreview(ob.ctx ? ob.ctx.get() : Number(ob.cfg.context_window) || 0);
    } else if (ob.step === 3) {
      on('#ob-schedule-enabled', 'change', function (e) {
        ob.schedule.enabled = !!e.target.checked;
        updateScheduleStepUI();
      });
      on('#ob-schedule-time', 'change', function (e) {
        ob.schedule.time = e.target.value || '23:30';
        updateScheduleStepUI();
      });
      $$('[data-ob-time]', root).forEach(function (b) {
        b.addEventListener('click', function () {
          ob.schedule.time = b.getAttribute('data-ob-time');
          const t = $('#ob-schedule-time', root);
          if (t) t.value = ob.schedule.time;
          updateScheduleStepUI();
        });
      });
      updateScheduleStepUI();
    } else if (ob.step === 4) {
      $$('#ob-ai-presets [data-preset]', root).forEach(function (b) {
        b.addEventListener('click', function () {
          const key = b.getAttribute('data-preset');
          const preset = AI_PRESETS[key];
          $$('#ob-ai-presets [data-preset]', root).forEach(function (x) { x.classList.toggle('active', x === b); });
          if (preset && key !== 'custom') {
            const base = $('#ob-ai-base', root);
            const model = $('#ob-ai-model', root);
            if (base) base.value = preset.base;
            if (model) model.value = preset.model;
            ob.ai.base_url = preset.base;
            ob.ai.model = preset.model;
            ob.ai.changed = true;
          }
        });
      });
      on('#ob-ai-eye', 'click', function () {
        const input = $('#ob-ai-key', root);
        const btn = $('#ob-ai-eye', root);
        if (!input || !btn) return;
        const show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        btn.innerHTML = icon(show ? 'eye-off' : 'eye');
      });
      on('#ob-ai-test', 'click', testOnboardingAI);
      on('#ob-ai-clear', 'click', clearOnboardingAIKey);
      ['#ob-ai-base', '#ob-ai-model', '#ob-ai-key'].forEach(function (sel) {
        const el = $(sel, root);
        if (el) el.addEventListener('input', function () { ob.ai.changed = true; });
      });
    } else if (ob.step === 5) {
      on('#ob-immediate', 'change', function (e) { ob.immediateCapture = !!e.target.checked; });
    }
  }

  async function finish() {
    if (!ob || ob.saving) return;
    syncCurrentStep();
    const o = ob;
    if (o.step === 5) {
      const imm = $('#ob-immediate');
      if (imm) o.immediateCapture = !!imm.checked;
    }
    o.saving = true;
    render();

    let warnings = [];
    try {
      const saved = await api.post('/api/settings', {
        account_uin: o.cfg.account_uin || '',
        context_window: Number(o.cfg.context_window) || 0,
        anchor_rules: o.cfg.anchor_rules || {},
        onboarding_done: true,
        schedule_time: o.schedule.time || '23:30',
      });
      state.appSettings = saved;
    } catch (e) {
      ob.saving = false;
      render();
      toast('保存设置失败：' + (e.message || e), 'error', 5200);
      return;
    }

    if (!o.aiSkip && (o.ai.changed || o.ai.api_key)) {
      try {
        const cfg = await api.post('/api/ai/config', {
          base_url: o.ai.base_url || '',
          model: o.ai.model || '',
          api_key: o.ai.api_key || '',
          persist: o.ai.persist !== false,
        });
        state.aiConfig = cfg;
      } catch (e) {
        warnings.push('AI 配置保存失败：' + (e.message || e));
      }
    }

    if (o.schedule.enabled || (state.schedule && state.schedule.exists)) {
      try {
        const sch = await api.post('/api/schedule', {
          enabled: !!o.schedule.enabled,
          time: o.schedule.time || '23:30',
        });
        state.schedule = sch;
      } catch (e) {
        warnings.push('自动抓取计划设置失败：' + (e.message || e));
      }
    }

    const firstRun = !!o.firstRun;
    const immCapture = !!o.immediateCapture;
    await QQR.app.refreshCore();
    close(true);
    if (firstRun) QQR.app.navigate('#/dashboard');
    else QQR.app.handleRoute();
    toast('设置完成，开始使用思绪锚点', 'success', 3200);
    if (QQR.update && typeof QQR.update.startup === 'function') {
      QQR.update.startup({ skipAnnouncement: !!firstRun });
    }
    if (warnings.length) setTimeout(function () { toast(warnings[0], 'warn', 6000); }, 900);
    if (immCapture) {
      setTimeout(function () {
        QQR.app.navigate('#/settings');
        setTimeout(function () {
          QQR.app.startCapture();
          toast('已开始首次抓取，实时日志见下方', 'info', 3200);
        }, 260);
      }, 320);
    }
  }

  async function open(force) {
    if (ob && ob.open) return;
    const root = ensureRoot();
    root.innerHTML = loadingHTML('正在检测 QQ 与读取配置…');
    try {
      const results = await Promise.all([
        api.get('/api/settings'),
        api.get('/api/schedule').catch(function () { return { exists: false, enabled: true, time: '23:30' }; }),
        api.get('/api/ai/config').catch(function () { return { base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini', has_key: false, key_masked: '' }; }),
      ]);
      const settingsRes = results[0] || {};
      const schRes = results[1] || {};
      const aiRes = results[2] || {};
      const cfg = Object.assign({ context_window: 10, anchor_rules: {}, account_uin: '' }, settingsRes.config || {});
      if (!cfg.anchor_rules || typeof cfg.anchor_rules !== 'object') cfg.anchor_rules = {};
      const det = settingsRes.detected || {};
      const wasDone = !!cfg.onboarding_done;
      const defaultScheduleEnabled = (schRes.exists === false) ? true : (schRes.enabled !== false);
      const aiBase = aiRes.base_url || 'https://api.openai.com/v1';
      const aiModel = aiRes.model || 'gpt-4o-mini';
      ob = {
        open: true,
        step: force && wasDone ? 1 : 0,
        wasDone: wasDone,
        firstRun: !wasDone,
        data: settingsRes,
        cfg: clone(cfg),
        detected: det,
        dataDir: settingsRes.data_dir || '',
        dbStats: settingsRes.db_stats || {},
        app: settingsRes.app || {},
        schedule: {
          enabled: defaultScheduleEnabled,
          time: schRes.time || cfg.schedule_time || '23:30',
          exists: !!schRes.exists,
        },
        aiSkip: false,
        ai: {
          base_url: aiBase,
          model: aiModel,
          has_key: !!aiRes.has_key,
          key_masked: aiRes.key_masked || '',
          api_key: '',
          persist: true,
          changed: false,
        },
        immediateCapture: !wasDone && Number(det.accounts_found || 0) > 0,
        ctx: null,
        saving: false,
      };
      if (!ob.cfg.account_uin && det.selected_uin) ob.cfg.account_uin = det.selected_uin;
      if (state.appSettings == null) state.appSettings = settingsRes;
      render();
    } catch (e) {
      root.innerHTML = loadingHTML('读取设置失败：' + (e.message || '未知错误'));
      const overlay = root.querySelector('.onboarding-loading');
      if (overlay) {
        const btn = document.createElement('button');
        btn.className = 'btn btn-primary';
        btn.textContent = '重试';
        btn.addEventListener('click', function () { open(true); });
        overlay.appendChild(btn);
      }
    }
  }

  function maybeShow() {
    if (ob && ob.open) return;
    const s = state.appSettings;
    if (!s || !s.config) return;
    if (!s.config.onboarding_done) open(false);
  }

  function isOpen() { return !!(ob && ob.open); }

  QQR.onboarding = { open, maybeShow, close: function () { close(true); }, isOpen };
})();