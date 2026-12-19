(function () {
  const QQR = (window.QQR = window.QQR || {});
  const api = QQR.api;

  const state = {
    started: false,
    checking: false,
    applying: false,
    lastCheck: null,
    serverInfo: null,
  };

  function ui() { return QQR.ui || {}; }
  function esc(s) { return ui().esc ? ui().esc(s) : String(s == null ? '' : s); }
  function icon(name) { return ui().icon ? ui().icon(name) : ''; }
  function toast(msg, type, ms) { if (ui().toast) ui().toast(msg, type, ms); }
  function fmtBytes(n) { return ui().fmtBytes ? ui().fmtBytes(n) : String(n || ''); }
  function fmtDate(iso) { return ui().fmtDate ? ui().fmtDate(iso) : String(iso || ''); }
  function modalOpen() { return !!document.querySelector('#modal-root .modal-overlay'); }

  function waitForModalClosed(callback, attempts) {
    const left = attempts == null ? 240 : attempts;
    if (!modalOpen() || left <= 0) {
      callback();
      return;
    }
    setTimeout(function () { waitForModalClosed(callback, left - 1); }, 400);
  }

  function showAnnouncement(ann) {
    if (!ann || !ui().openModal) return;
    const notes = (ann.notes || []).map(function (n) { return '<li>' + esc(n) + '</li>'; }).join('');
    const root = ui().openModal(
      '<div class="update-dialog update-announcement">' +
        '<div class="update-hero">' +
          '<img class="update-hero-icon" src="/app-icon.png" alt="">' +
          '<div class="update-hero-text">' +
            '<div class="update-eyebrow">思绪锚点 · v' + esc(ann.version || '') + '</div>' +
            '<div class="update-hero-title">' + esc(ann.title || '更新公告') + '</div>' +
          '</div>' +
        '</div>' +
        '<ul class="update-note-list">' + notes + '</ul>' +
        '<div class="modal-actions"><button type="button" class="btn btn-primary" id="announcement-ok">知道了</button></div>' +
      '</div>',
      {
        title: '更新公告',
        subtitle: 'v' + esc(ann.version || '') + (ann.date ? ' · ' + esc(ann.date) : ''),
        className: 'modal-update-announce',
      }
    );
    const ok = root.querySelector('#announcement-ok');
    if (ok) ok.addEventListener('click', function () { ui().closeModal(); });
  }

  function showUpdateDialog(info, opts) {
    opts = opts || {};
    if (!info || !ui().openModal) return;
    const ready = !!info.download_ready;
    const skipChecked = info.skip_version && info.skip_version === info.version ? ' checked' : '';
    const notesHtml = (QQR.markdown && QQR.markdown.renderMarkdown)
      ? QQR.markdown.renderMarkdown(info.notes || '')
      : '<p>' + esc(info.notes || '') + '</p>';
    const notesHaveHeading = /(^|\n)\s*#{1,6}\s/.test(String(info.notes || ''));
    const meta = [];
    meta.push('v' + info.current_version + ' → v' + info.version);
    if (info.published_at) meta.push('发布于 ' + fmtDate(info.published_at));
    if (info.asset_size) meta.push('安装包 ' + fmtBytes(info.asset_size));
    const releaseLink = info.release_url
      ? '<a class="update-release-link" href="' + esc(info.release_url) + '" target="_blank" rel="noopener noreferrer">' + icon('external') + '在 GitHub 查看</a>'
      : '';
    const root = ui().openModal(
      '<div class="update-dialog">' +
        '<div class="update-hero">' +
          '<img class="update-hero-icon" src="/app-icon.png" alt="">' +
          '<div class="update-hero-text">' +
            '<div class="update-version-row"><span class="update-version-new">v' + esc(info.version) + '</span><span class="update-badge">NEW</span></div>' +
            '<div class="update-meta">' + esc(meta.join(' · ')) + '</div>' +
          '</div>' +
        '</div>' +
        (notesHaveHeading ? '' : '<div class="update-notes-title">本次更新</div>') +
        '<div class="update-notes markdown-body">' + notesHtml + '</div>' +
        '<div class="update-progress" id="update-progress" hidden></div>' +
        '<div class="update-error" id="update-error" hidden></div>' +
        '<label class="update-skip"><input type="checkbox" id="update-skip-checkbox"' + skipChecked + '><span>本次更新不再弹出</span></label>' +
        '<div class="update-actions">' +
          releaseLink +
          '<span class="update-actions-spacer"></span>' +
          '<button type="button" class="btn btn-ghost" id="update-later">稍后</button>' +
          '<button type="button" class="btn btn-primary" id="update-now"' + (ready ? '' : ' disabled') + '>' +
            icon('download') + '<span>' + (ready ? '立即更新' : '暂无安装包') + '</span>' +
          '</button>' +
        '</div>' +
      '</div>',
      {
        title: '检测到新版本',
        subtitle: (info.title ? info.title + ' · ' : '') + '当前 v' + info.current_version,
        className: 'modal-update',
      }
    );
    const skip = root.querySelector('#update-skip-checkbox');
    if (skip) {
      skip.addEventListener('change', function () {
        api.post('/api/update/skip', { version: skip.checked ? info.version : '' }).catch(function () {});
      });
    }
    const later = root.querySelector('#update-later');
    if (later) later.addEventListener('click', function () { ui().closeModal(); });
    const now = root.querySelector('#update-now');
    if (now) {
      now.addEventListener('click', function () {
        if (!ready || state.applying) return;
        applyUpdate(info, root);
      });
    }
  }

  async function applyUpdate(info, root) {
    state.applying = true;
    const now = root.querySelector('#update-now');
    const later = root.querySelector('#update-later');
    const skip = root.querySelector('#update-skip-checkbox');
    const progress = root.querySelector('#update-progress');
    const errBox = root.querySelector('#update-error');
    if (now) { now.disabled = true; now.innerHTML = '<span class="spinner sm"></span><span>正在下载…</span>'; }
    if (later) later.disabled = true;
    if (skip) skip.disabled = true;
    if (progress) { progress.hidden = false; progress.textContent = '正在从 GitHub 下载更新包，请保持网络连接…'; }
    if (errBox) errBox.hidden = true;
    try {
      await api.post('/api/update/apply', { version: info.version });
      if (progress) progress.textContent = '下载完成，正在替换程序并自动重启…';
      if (now) now.innerHTML = '<span class="spinner sm"></span><span>正在重启…</span>';
      const dialog = root.querySelector('.update-dialog');
      if (dialog) {
        dialog.innerHTML =
          '<div class="update-restarting">' +
            '<span class="spinner"></span>' +
            '<b>正在完成更新</b>' +
            '<span>程序会自动替换并重启，新窗口马上出现。如果这个旧窗口没有关闭，它会自动刷新到新版本。</span>' +
          '</div>';
      }
      setTimeout(function () { try { window.close(); } catch (e) {} }, 1800);
    } catch (e) {
      state.applying = false;
      if (errBox) { errBox.hidden = false; errBox.textContent = e.message || '更新失败，请稍后重试'; }
      if (progress) progress.hidden = true;
      if (now) { now.disabled = false; now.innerHTML = icon('download') + '<span>立即更新</span>'; }
      if (later) later.disabled = false;
      if (skip) skip.disabled = false;
    }
  }

  async function checkForUpdate(manual) {
    if (state.checking) {
      if (manual) toast('正在检查更新…', 'info');
      return;
    }
    state.checking = true;
    try {
      const info = await api.get('/api/update/check', manual ? { manual: '1' } : {});
      state.lastCheck = info;
      if (info.update_available) {
        if (!manual && info.skip_version && info.skip_version === info.version) return;
        if (modalOpen()) {
          if (manual) {
            toast('检测到新版本 v' + info.version + '，请先关闭当前弹窗', 'info', 3600);
          } else {
            waitForModalClosed(function () { showUpdateDialog(info, { manual: false }); });
          }
          return;
        }
        showUpdateDialog(info, { manual: !!manual });
      } else if (manual) {
        toast('当前已经是最新版本（v' + info.current_version + '）', 'success', 3200);
      }
    } catch (e) {
      if (manual) toast(e.message || '检查更新失败，请稍后重试', 'error', 4800);
    } finally {
      state.checking = false;
    }
  }

  function checkManual(btn) {
    if (btn) {
      if (btn.disabled) return;
      const original = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner sm"></span><span>检查中…</span>';
      checkForUpdate(true).finally(function () {
        if (btn) { btn.disabled = false; btn.innerHTML = original; }
      });
    } else {
      checkForUpdate(true);
    }
  }

  async function startup(opts) {
    if (state.started) return;
    state.started = true;
    opts = opts || {};
    let info = null;
    try {
      info = await api.get('/api/update/info');
      state.serverInfo = info;
    } catch (e) {
      info = null;
    }
    if (info && info.announcement_pending && info.announcement) {
      if (opts.skipAnnouncement) {
        api.post('/api/update/announcement/ack', {}).catch(function () {});
      } else {
        const show = function () {
          showAnnouncement(info.announcement);
          api.post('/api/update/announcement/ack', {}).catch(function () {});
        };
        if (modalOpen()) waitForModalClosed(show);
        else show();
      }
    }
    setTimeout(function () {
      waitForModalClosed(function () { checkForUpdate(false); });
    }, 700);
  }

  QQR.update = {
    state,
    startup,
    checkForUpdate,
    checkManual,
    showUpdateDialog,
    showAnnouncement,
  };
})();
