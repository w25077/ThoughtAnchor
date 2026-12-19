(function () {
  const QQR = (window.QQR = window.QQR || {});

  function buildUrl(path, params) {
    if (!params) return path;
    const usp = new URLSearchParams();
    Object.keys(params).forEach((k) => {
      const v = params[k];
      if (v !== undefined && v !== null && v !== '') usp.set(k, v);
    });
    const qs = usp.toString();
    return qs ? path + '?' + qs : path;
  }

  async function parseError(res) {
    let msg = '请求失败 (' + res.status + ')';
    try {
      const text = await res.text();
      if (text) {
        try {
          const j = JSON.parse(text);
          if (j && j.error) msg = j.error;
          else if (j && j.message) msg = j.message;
          else msg = text.slice(0, 300);
        } catch (e) {
          msg = text.slice(0, 300);
        }
      }
    } catch (e) {}
    return new Error(msg);
  }

  async function get(path, params) {
    const res = await fetch(buildUrl(path, params), { headers: { Accept: 'application/json' } });
    if (!res.ok) throw await parseError(res);
    return res.json();
  }

  async function post(path, body) {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(body || {}),
    });
    if (!res.ok) throw await parseError(res);
    return res.json();
  }

  async function del(path) {
    const res = await fetch(path, { method: 'DELETE', headers: { Accept: 'application/json' } });
    if (!res.ok) throw await parseError(res);
    return res.json();
  }

  async function evaluateStream(payload, handlers, signal) {
    handlers = handlers || {};
    const res = await fetch('/api/ai/evaluate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(payload || {}),
      signal,
    });
    if (!res.ok) throw await parseError(res);
    const ctype = (res.headers.get('content-type') || '').toLowerCase();
    if (!ctype.includes('text/event-stream') || !res.body) {
      const j = await res.json().catch(() => ({}));
      if (j.error) throw new Error(j.error);
      if (handlers.onEvent) handlers.onEvent({ type: 'done', ...j });
      return;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buf = '';
    const emitBlock = (block) => {
      const lines = block.split(/\r?\n/);
      for (const line of lines) {
        if (!line.startsWith('data:')) continue;
        const data = line.slice(5).trim();
        if (!data) continue;
        try {
          const ev = JSON.parse(data);
          if (handlers.onEvent) handlers.onEvent(ev);
        } catch (e) {}
      }
    };
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        emitBlock(block);
      }
    }
    if (buf.trim()) emitBlock(buf);
  }

  QQR.api = { get, post, del, evaluateStream, buildUrl };
})();