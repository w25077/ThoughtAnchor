(function () {
  const QQR = (window.QQR = window.QQR || {});

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function stripJsonBlock(text) {
    let t = String(text == null ? '' : text);
    // Remove complete ```json ... ``` blocks
    t = t.replace(/```json[\s\S]*?```/gi, '');
    // Remove generic fenced blocks that contain a JSON object
    t = t.replace(/```(?:json)?\s*\{\s*"[\s\S]*?\}\s*```/gi, '');
    // If a ```json fence is still open (streaming), cut from there if it is at the start
    const open = t.search(/```json/i);
    if (open >= 0 && open < 40) t = t.slice(0, open);
    // Raw JSON object at the very beginning (no fence) followed by markdown headings
    const trimmed = t.replace(/^\s+/, '');
    if (trimmed.startsWith('{')) {
      const end = findBalancedObjectEnd(trimmed);
      if (end > 0) {
        const rest = trimmed.slice(end + 1);
        if (/^\s*\n?\s*#{1,6}\s/.test(rest)) t = rest;
      }
    }
    return t.replace(/^\s+/, '').trim();
  }

  function findBalancedObjectEnd(s) {
    let depth = 0;
    let inStr = false;
    let quote = '';
    let escape = false;
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if (inStr) {
        if (escape) { escape = false; continue; }
        if (ch === '\\') { escape = true; continue; }
        if (ch === quote) { inStr = false; }
        continue;
      }
      if (ch === '"' || ch === "'") { inStr = true; quote = ch; continue; }
      if (ch === '{') depth++;
      else if (ch === '}') {
        depth--;
        if (depth === 0) return i;
      }
    }
    return -1;
  }

  function extractJsonBlock(text) {
    if (!text) return null;
    const re = /```(?:json)?\s*(\{[\s\S]*?\})\s*```/gi;
    let m;
    while ((m = re.exec(text)) !== null) {
      try {
        const obj = JSON.parse(m[1]);
        if (obj && typeof obj === 'object') return obj;
      } catch (e) {}
    }
    const m2 = /```json\s*([\s\S]*?)\s*```/i.exec(text);
    if (m2) {
      try {
        const obj = JSON.parse(m2[1]);
        if (obj && typeof obj === 'object') return obj;
      } catch (e) {}
    }
    const trimmed = String(text).trim();
    if (trimmed.startsWith('{')) {
      const end = findBalancedObjectEnd(trimmed);
      if (end > 0) {
        try {
          const obj = JSON.parse(trimmed.slice(0, end + 1));
          if (obj && typeof obj === 'object') return obj;
        } catch (e) {}
      }
    }
    return null;
  }

  function inlineFormat(raw) {
    let s = esc(raw);
    const codeTokens = [];
    s = s.replace(/`([^`\n]+)`/g, function (_, code) {
      const idx = codeTokens.length;
      codeTokens.push('<code class="md-inline-code">' + code + '</code>');
      return '@@CODE' + idx + '@@';
    });
    // links [label](http...)
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, function (_, label, url) {
      return '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + label + '</a>';
    });
    // bold
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    // italic (avoid ** leftovers)
    s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    // strikethrough
    s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');
    s = s.replace(/@@CODE(\d+)@@/g, function (_, i) {
      return codeTokens[Number(i)] || '';
    });
    return s;
  }

  function isTableSep(line) {
    return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(line);
  }

  function splitTableRow(line) {
    let t = line.trim();
    if (t.startsWith('|')) t = t.slice(1);
    if (t.endsWith('|')) t = t.slice(0, -1);
    return t.split('|').map((c) => c.trim());
  }

  function renderMarkdown(md) {
    let text = String(md == null ? '' : md).replace(/\r\n?/g, '\n');
    text = stripJsonBlock(text);
    const codeBlocks = [];
    text = text.replace(/```([A-Za-z0-9_+-]*)\s*\n([\s\S]*?)```/g, function (_, lang, code) {
      const idx = codeBlocks.length;
      codeBlocks.push(
        '<pre class="md-code"><div class="md-code-head"><span>' +
          esc(lang || 'text') +
          '</span></div><code>' +
          esc(code.replace(/\n$/, '')) +
          '</code></pre>'
      );
      return '\n\n@@CODEBLOCK' + idx + '@@\n\n';
    });

    const lines = text.split('\n');
    const html = [];
    let i = 0;

    function isBlockStart(line) {
      return (
        /^\s*#{1,6}\s/.test(line) ||
        /^\s*>\s?/.test(line) ||
        /^\s*[-*+]\s+/.test(line) ||
        /^\s*\d+[.)]\s+/.test(line) ||
        /^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line) ||
        /^@@CODEBLOCK\d+@@$/.test(line.trim()) ||
        (line.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1] || ''))
      );
    }

    while (i < lines.length) {
      const line = lines[i];
      if (/^\s*$/.test(line)) { i++; continue; }

      const cb = /^@@CODEBLOCK(\d+)@@$/.exec(line.trim());
      if (cb) {
        html.push(codeBlocks[Number(cb[1])] || '');
        i++;
        continue;
      }

      const hm = /^\s*(#{1,6})\s+(.*)$/.exec(line);
      if (hm) {
        const lvl = Math.min(hm[1].length, 4);
        html.push('<h' + lvl + ' class="md-h md-h' + lvl + '">' + inlineFormat(hm[2].trim()) + '</h' + lvl + '>');
        i++;
        continue;
      }

      if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
        html.push('<hr class="md-hr">');
        i++;
        continue;
      }

      if (line.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1] || '')) {
        const header = splitTableRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes('|') && !/^\s*$/.test(lines[i])) {
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        let table = '<div class="md-table-wrap"><table class="md-table"><thead><tr>';
        header.forEach((h) => { table += '<th>' + inlineFormat(h) + '</th>'; });
        table += '</tr></thead><tbody>';
        rows.forEach((r) => {
          table += '<tr>';
          header.forEach((_, idx) => { table += '<td>' + inlineFormat(r[idx] || '') + '</td>'; });
          table += '</tr>';
        });
        table += '</tbody></table></div>';
        html.push(table);
        continue;
      }

      if (/^\s*>\s?/.test(line)) {
        const buf = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          buf.push(lines[i].replace(/^\s*>\s?/, ''));
          i++;
        }
        html.push('<blockquote class="md-quote">' + buf.map((b) => '<p>' + inlineFormat(b) + '</p>').join('') + '</blockquote>');
        continue;
      }

      if (/^\s*[-*+]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*[-*+]\s+/, ''));
          i++;
        }
        html.push('<ul class="md-list">' + items.map((it) => '<li>' + inlineFormat(it) + '</li>').join('') + '</ul>');
        continue;
      }

      if (/^\s*\d+[.)]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ''));
          i++;
        }
        html.push('<ol class="md-list md-ol">' + items.map((it) => '<li>' + inlineFormat(it) + '</li>').join('') + '</ol>');
        continue;
      }

      const para = [];
      while (i < lines.length && !/^\s*$/.test(lines[i]) && !isBlockStart(lines[i])) {
        para.push(lines[i]);
        i++;
      }
      if (para.length) {
        html.push('<p class="md-p">' + para.map((p) => inlineFormat(p.trim())).join('<br>') + '</p>');
      } else {
        html.push('<p class="md-p">' + inlineFormat(line.trim()) + '</p>');
        i++;
      }
    }
    return html.join('\n');
  }

  QQR.markdown = { renderMarkdown, stripJsonBlock, extractJsonBlock, escapeHtml: esc };
})();