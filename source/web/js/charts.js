(function () {
  const QQR = (window.QQR = window.QQR || {});
  const PALETTE = ['#5b7fa3', '#4f8a76', '#b08a4f', '#a8617a', '#7c6fb8', '#5f8f8f', '#8a8578', '#b0704f', '#6b8f5b', '#7d7b9e'];

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function cssVar(name, fallback) {
    try {
      const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return v || fallback;
    } catch (e) {
      return fallback;
    }
  }

  function hexA(hex, a) {
    const h = String(hex || '#4f8a76').replace('#', '');
    const full = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
    const r = parseInt(full.slice(0, 2), 16);
    const g = parseInt(full.slice(2, 4), 16);
    const b = parseInt(full.slice(4, 6), 16);
    return 'rgba(' + r + ',' + g + ',' + b + ',' + a + ')';
  }

  function shortDay(day) {
    return day && day.length >= 10 ? day.slice(5, 10) : day || '';
  }

  function niceMax(v, ticks) {
    if (!v || v <= 0) return 4;
    const rough = v / (ticks || 4);
    const pow = Math.pow(10, Math.floor(Math.log10(rough)));
    const n = rough / pow;
    let step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
    step *= pow;
    return Math.ceil(v / step) * step;
  }

  const charts = {};

  // ---------------- area chart ----------------
  charts.area = function (container, data, opts) {
    if (!container) return;
    opts = opts || {};
    const key = opts.key || 'total';
    const color = opts.color || '#4f8a76';
    let rows = (data || []).slice();
    if (opts.limit && rows.length > opts.limit) rows = rows.slice(rows.length - opts.limit);

    container.innerHTML = '';
    const wrap = document.createElement('div');
    wrap.className = 'chart-area-wrap';
    const canvas = document.createElement('canvas');
    canvas.className = 'chart-canvas';
    const tip = document.createElement('div');
    tip.className = 'chart-tip';
    tip.style.display = 'none';
    wrap.appendChild(canvas);
    wrap.appendChild(tip);
    container.appendChild(wrap);

    let hover = -1;
    let W = 600;
    let H = 240;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const pad = { l: 38, r: 14, t: 12, b: 26 };

    function computeLayout() {
      const rect = wrap.getBoundingClientRect();
      W = Math.max(240, rect.width || 600);
      H = Math.max(120, rect.height || 240);
      canvas.width = Math.floor(W * dpr);
      canvas.height = Math.floor(H * dpr);
      canvas.style.width = W + 'px';
      canvas.style.height = H + 'px';
    }

    function getLayout() {
      const vals = rows.map((r) => Number(r[key] || 0));
      const maxV = niceMax(Math.max.apply(null, vals.concat([1])), 4);
      const n = rows.length;
      const left = pad.l;
      const right = W - pad.r;
      const top = pad.t;
      const bottom = H - pad.b;
      const pts = vals.map((v, i) => {
        const x = n <= 1 ? (left + right) / 2 : left + ((right - left) * i) / (n - 1);
        const y = bottom - ((bottom - top) * v) / maxV;
        return { x, y, v, i, day: rows[i].day };
      });
      return { pts, maxV, vals, left, right, top, bottom };
    }

    function draw() {
      computeLayout();
      const ctx = canvas.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      const gridColor = cssVar('--chart-grid', 'rgba(52,50,43,.10)');
      const textColor = cssVar('--chart-text', 'rgba(52,50,43,.56)');
      const surface = cssVar('--surface', '#ffffff');
      if (!rows.length) {
        ctx.fillStyle = textColor;
        ctx.font = '12px "Segoe UI", "Microsoft YaHei UI", sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('暂无趋势数据', W / 2, H / 2);
        tip.style.display = 'none';
        return;
      }
      const L = getLayout();
      const pts = L.pts;
      const left = L.left;
      const right = L.right;
      const top = L.top;
      const bottom = L.bottom;
      const maxV = L.maxV;

      // grid + y labels
      ctx.font = '10px ui-monospace, Consolas, monospace';
      for (let t = 0; t <= 4; t++) {
        const y = bottom - ((bottom - top) * t) / 4;
        ctx.strokeStyle = gridColor;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(right, y);
        ctx.stroke();
        ctx.fillStyle = textColor;
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        ctx.fillText(String(Math.round((maxV * t) / 4)), left - 8, y);
      }

      // x labels
      const n = rows.length;
      const step = Math.max(1, Math.ceil(n / 6));
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      ctx.fillStyle = textColor;
      for (let i = 0; i < n; i += step) {
        const p = pts[i];
        ctx.fillText(shortDay(rows[i].day), Math.min(right - 14, Math.max(left + 14, p.x)), bottom + 9);
      }

      function linePath() {
        ctx.beginPath();
        ctx.moveTo(pts[0].x, pts[0].y);
        for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
      }

      // subtle fill
      ctx.save();
      linePath();
      ctx.lineTo(pts[pts.length - 1].x, bottom);
      ctx.lineTo(pts[0].x, bottom);
      ctx.closePath();
      const grad = ctx.createLinearGradient(0, top, 0, bottom);
      grad.addColorStop(0, hexA(color, 0.14));
      grad.addColorStop(1, hexA(color, 0));
      ctx.fillStyle = grad;
      ctx.fill();
      ctx.restore();

      // line
      linePath();
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.stroke();

      // last point
      const last = pts[pts.length - 1];
      ctx.beginPath();
      ctx.arc(last.x, last.y, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = hexA(color, 0.16);
      ctx.fill();
      ctx.beginPath();
      ctx.arc(last.x, last.y, 2.6, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();

      if (hover >= 0 && hover < pts.length) {
        const p = pts[hover];
        ctx.strokeStyle = hexA(color, 0.4);
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(p.x, top);
        ctx.lineTo(p.x, bottom);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.arc(p.x, p.y, 4.6, 0, Math.PI * 2);
        ctx.fillStyle = surface;
        ctx.fill();
        ctx.beginPath();
        ctx.arc(p.x, p.y, 3, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
        const row = rows[hover] || {};
        tip.innerHTML =
          '<div class="tip-day">' + esc(row.day || '') + '</div>' +
          '<div class="tip-row"><span class="dot" style="background:' + color + '"></span>' +
          esc(opts.label || key) + '<b>' + esc(row[key] || 0) + '</b></div>' +
          '<div class="tip-sub">我 ' + esc(row.mine || 0) + ' · 锚点 ' + esc(row.anchors || 0) + '</div>';
        tip.style.display = 'block';
        const tw = 140;
        tip.style.left = Math.min(W - tw - 4, Math.max(4, p.x + 12)) + 'px';
        tip.style.top = Math.max(4, Math.min(H - 64, p.y - 18)) + 'px';
      } else {
        tip.style.display = 'none';
      }
    }

    canvas.addEventListener('mousemove', function (ev) {
      if (!rows.length) return;
      const rect = canvas.getBoundingClientRect();
      const x = ev.clientX - rect.left;
      const L = getLayout();
      let best = -1;
      let bd = 1e9;
      L.pts.forEach(function (p, i) {
        const d = Math.abs(p.x - x);
        if (d < bd) {
          bd = d;
          best = i;
        }
      });
      const idx = bd < 60 ? best : -1;
      if (idx !== hover) {
        hover = idx;
        draw();
      }
    });
    canvas.addEventListener('mouseleave', function () {
      if (hover !== -1) {
        hover = -1;
        draw();
      }
    });

    if (window.ResizeObserver) {
      const ro = new ResizeObserver(function () {
        draw();
      });
      ro.observe(wrap);
    }
    requestAnimationFrame(draw);
    return { redraw: draw };
  };

  // ---------------- sparkline ----------------
  charts.sparkline = function (values, color) {
    values = (values || []).map(Number);
    if (values.length < 2) values = [0, 0];
    const w = 120;
    const h = 36;
    const max = Math.max.apply(null, values.concat([1]));
    const min = Math.min.apply(null, values.concat([0]));
    const span = max - min || 1;
    const pts = values.map(function (v, i) {
      return { x: 1 + (i * (w - 2)) / (values.length - 1), y: h - 4 - ((v - min) / span) * (h - 8) };
    });
    let d = 'M' + pts[0].x.toFixed(1) + ' ' + pts[0].y.toFixed(1);
    for (let i = 1; i < pts.length; i++) {
      d += ' L' + pts[i].x.toFixed(1) + ' ' + pts[i].y.toFixed(1);
    }
    return (
      '<svg class="sparkline" viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="none">' +
      '<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"></path>' +
      '</svg>'
    );
  };

  // ---------------- donut ----------------
  charts.donut = function (container, items, opts) {
    if (!container) return;
    opts = opts || {};
    items = (items || []).filter(function (x) { return Number(x.count) > 0; });
    const total = items.reduce(function (s, x) { return s + Number(x.count || 0); }, 0);
    const R = 60;
    const C = 2 * Math.PI * R;
    let offset = 0;
    let circles = '';
    let legend = '';
    items.forEach(function (it, i) {
      const color = it.color || PALETTE[i % PALETTE.length];
      const frac = total > 0 ? Number(it.count) / total : 0;
      const len = frac * C;
      circles +=
        '<circle class="donut-seg" cx="90" cy="90" r="' + R + '" fill="none" stroke="' + color + '" stroke-width="16" ' +
        'stroke-dasharray="' + len.toFixed(2) + ' ' + (C - len).toFixed(2) + '" stroke-dashoffset="' + (-offset).toFixed(2) + '" ' +
        'transform="rotate(-90 90 90)" stroke-linecap="butt"></circle>';
      offset += len;
      legend +=
        '<div class="donut-legend-item"><span class="legend-dot" style="background:' + color + '"></span>' +
        '<span class="legend-label">' + esc(it.label || it.kind || '') + '</span>' +
        '<span class="legend-val">' + esc(it.count) + '</span>' +
        '<span class="legend-pct">' + (frac * 100).toFixed(1) + '%</span></div>';
    });
    container.innerHTML =
      '<div class="donut-wrap"><div class="donut-chart">' +
      '<svg viewBox="0 0 180 180" class="donut-svg">' +
      '<circle cx="90" cy="90" r="' + R + '" fill="none" style="stroke:var(--surface-3)" stroke-width="16"></circle>' +
      circles +
      '</svg><div class="donut-center"><div class="donut-total">' + esc(total) + '</div><div class="donut-cap">' + esc(opts.caption || '条消息') + '</div></div>' +
      '</div><div class="donut-legend">' + (legend || '<div class="mini-empty">暂无类型数据</div>') + '</div></div>';
  };

  // ---------------- radar ----------------
  charts.radar = function (container, scores) {
    if (!container) return;
    scores = scores || {};
    const accent = cssVar('--accent', '#4f8a76');
    const surface = cssVar('--surface', '#ffffff');
    const gridColor = cssVar('--chart-grid', 'rgba(52,50,43,.10)');
    const preferred = ['思考深度', '表达清晰', '情绪稳定', '好奇心', '社交连接', '行动力'];
    let dims = preferred.filter(function (k) { return Object.prototype.hasOwnProperty.call(scores, k); });
    Object.keys(scores).forEach(function (k) { if (dims.indexOf(k) < 0 && typeof scores[k] === 'number') dims.push(k); });
    if (!dims.length) dims = preferred;
    const n = dims.length;
    const W = 340;
    const H = 300;
    const cx = 170;
    const cy = 150;
    const R = 98;
    const vals = dims.map(function (k) {
      const v = Number(scores[k]);
      return isNaN(v) ? 0 : Math.max(0, Math.min(100, v));
    });
    function pt(i, r) {
      const ang = -Math.PI / 2 + (i * 2 * Math.PI) / n;
      return { x: cx + Math.cos(ang) * r, y: cy + Math.sin(ang) * r };
    }
    let rings = '';
    for (let level = 1; level <= 4; level++) {
      const pts = [];
      for (let i = 0; i < n; i++) {
        const p = pt(i, (R * level) / 4);
        pts.push(p.x.toFixed(1) + ',' + p.y.toFixed(1));
      }
      rings += '<polygon points="' + pts.join(' ') + '" fill="none" stroke="' + gridColor + '" stroke-width="1"></polygon>';
    }
    let axes = '';
    for (let i = 0; i < n; i++) {
      const p = pt(i, R);
      axes += '<line x1="' + cx + '" y1="' + cy + '" x2="' + p.x.toFixed(1) + '" y2="' + p.y.toFixed(1) + '" stroke="' + gridColor + '" stroke-width="1"></line>';
    }
    const dataPts = [];
    let dots = '';
    let labels = '';
    for (let i = 0; i < n; i++) {
      const p = pt(i, (R * vals[i]) / 100);
      dataPts.push(p.x.toFixed(1) + ',' + p.y.toFixed(1));
      dots += '<circle cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="3" fill="' + surface + '" stroke="' + accent + '" stroke-width="2"></circle>';
      const lp = pt(i, R + 27);
      const cosv = Math.cos(-Math.PI / 2 + (i * 2 * Math.PI) / n);
      let anchor = 'middle';
      if (cosv > 0.35) anchor = 'start';
      else if (cosv < -0.35) anchor = 'end';
      labels +=
        '<text x="' + lp.x.toFixed(1) + '" y="' + (lp.y - 2).toFixed(1) + '" text-anchor="' + anchor + '" class="radar-label">' + esc(dims[i]) + '</text>' +
        '<text x="' + lp.x.toFixed(1) + '" y="' + (lp.y + 12).toFixed(1) + '" text-anchor="' + anchor + '" class="radar-value">' + esc(vals[i]) + '</text>';
    }
    const poly =
      '<polygon class="radar-poly" points="' + dataPts.join(' ') + '" fill="' + hexA(accent, 0.16) + '" stroke="' + accent + '" stroke-width="1.8" stroke-linejoin="round"></polygon>';
    container.innerHTML =
      '<div class="radar-wrap"><svg viewBox="0 0 ' + W + ' ' + H + '" class="radar-svg">' +
      rings + axes + poly + dots + labels +
      '</svg></div>';
  };

  // ---------------- heatmap ----------------
  charts.heatmap = function (container, daily) {
    if (!container) return;
    const rows = daily || [];
    const map = {};
    rows.forEach(function (r) { map[r.day] = r; });
    let endDate = new Date();
    if (rows.length) {
      const last = rows[rows.length - 1].day;
      if (last) endDate = new Date(last + 'T00:00:00');
    }
    const dow = (endDate.getDay() + 6) % 7; // Monday = 0
    const weekEnd = new Date(endDate);
    weekEnd.setDate(weekEnd.getDate() + (6 - dow));
    const start = new Date(weekEnd);
    start.setDate(start.getDate() - (26 * 7 - 1));

    const weeks = [];
    let prevMonth = -1;
    function keyOf(d) {
      return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    }
    const endKey = keyOf(endDate);
    for (let w = 0; w < 26; w++) {
      const col = [];
      let monthLabel = '';
      for (let d = 0; d < 7; d++) {
        const dt = new Date(start);
        dt.setDate(start.getDate() + w * 7 + d);
        const k = keyOf(dt);
        const future = k > endKey;
        const row = map[k] || null;
        const val = row ? Number(row.anchors || 0) : 0;
        const total = row ? Number(row.total || 0) : 0;
        let lvl = 0;
        if (row && total > 0) {
          if (val <= 0) lvl = 1;
          else if (val <= 2) lvl = 2;
          else if (val <= 5) lvl = 3;
          else if (val <= 10) lvl = 4;
          else lvl = 5;
        }
        col.push(
          '<div class="hm-cell ' + (future ? 'future ' : '') + 'lvl' + lvl + '" ' +
          (future ? '' : 'data-day="' + k + '" title="' + k + ' · 消息 ' + total + ' · 我 ' + (row ? row.mine : 0) + ' · 锚点 ' + val + '"') +
          '></div>'
        );
        if (d === 0) {
          const m = dt.getMonth();
          if (m !== prevMonth) {
            monthLabel = (m + 1) + '月';
            prevMonth = m;
          }
        }
      }
      weeks.push({ cells: col, label: monthLabel });
    }
    container.innerHTML =
      '<div class="heatmap-wrap">' +
      '<div class="hm-months">' + weeks.map(function (w) { return '<span>' + w.label + '</span>'; }).join('') + '</div>' +
      '<div class="hm-grid">' + weeks.map(function (w) { return '<div class="hm-week">' + w.cells.join('') + '</div>'; }).join('') + '</div>' +
      '<div class="hm-footer"><span class="hm-legend">少</span>' +
      '<span class="hm-cell lvl0"></span><span class="hm-cell lvl1"></span><span class="hm-cell lvl2"></span><span class="hm-cell lvl3"></span><span class="hm-cell lvl4"></span><span class="hm-cell lvl5"></span>' +
      '<span class="hm-legend">多</span><span class="hm-note">每格一天，颜色越深表示越活跃</span></div>' +
      '</div>';
  };

  charts.PALETTE = PALETTE;
  QQR.charts = charts;
})();
