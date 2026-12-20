/* BBQ thermometer gateway UI: the temperature chart, drawn as inline SVG. Needs app.js (window.BBQ). */
(function () {
  'use strict';
  if (typeof document === 'undefined') return;

  var B = window.BBQ;
  var NS = 'http://www.w3.org/2000/svg';
  var uid = 0;
  var MAX_POINTS = 1400;   // per line segment; longer ones are thinned before drawing

  function svg(tag, attrs, text) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (text != null) e.textContent = text;
    return e;
  }

  function thin(seg) {
    if (seg.length <= MAX_POINTS) return seg;
    var step = Math.ceil(seg.length / MAX_POINTS), out = [];
    for (var i = 0; i < seg.length; i += step) out.push(seg[i]);
    if (out[out.length - 1] !== seg[seg.length - 1]) out.push(seg[seg.length - 1]);
    return out;
  }

  function overlaps(a, b) {
    return !!a && !!b && a.left < b.right + 4 && b.left < a.right + 4 && a.top < b.bottom + 2 && b.top < a.bottom + 2;
  }

  /* Draw the chart into box and return its geometry (for the cursor), or null when there is nothing to draw
     or the box is not on screen.
     m: {
       rows:       samples [ts, p1..p4] inside the time window,
       t0, t1:     time window (t1 may lie in the future to make room for the projection),
       visible:    probe numbers to draw,
       focus:      probe number drawn as the filled main line, or null,
       guide:      null | {kind:'target', v, label} | {kind:'range', low, high} for the focus probe,
       projection: null | {t, v, label} where the focus probe is expected to reach its target,
       now:        unix time of "now" when the window runs into the future, else null,
       events:     [{ts, tone, title}] marked along the time axis,
       label:      accessible name
     } */
  function draw(box, m) {
    box.textContent = '';
    var W = Math.floor(box.clientWidth), H = Math.floor(box.clientHeight);
    if (W < 80 || H < 60 || !m || !m.rows || !m.rows.length) return null;

    // Everything scales with the page's text size, so the chart stays readable on a TV-sized screen.
    var k = (parseFloat(getComputedStyle(document.documentElement).fontSize) || 16) / 16;
    var mg = { l: 38 * k, r: 10 * k, t: 16 * k, b: 26 * k };
    var pw = W - mg.l - mg.r, ph = H - mg.t - mg.b;
    var rows = m.rows, t0 = m.t0, t1 = m.t1;
    var visible = m.visible || [], focus = m.focus;
    var id = 'bbq-chart-' + (++uid);

    // Y axis: fitted to the visible lines, the focus probe's guide and its latest reading.
    var vals = [], keep = [], latest = {};
    visible.forEach(function (k) {
      var series = [];
      for (var i = 0; i < rows.length; i++) if (B.isNum(rows[i][k])) { series.push(B.toUnit(rows[i][k])); latest[k] = [rows[i][0], rows[i][k]]; }
      vals = vals.concat(B.spikeFree(series));
      if (latest[k]) keep.push(B.toUnit(latest[k][1]));
    });
    var g = m.guide;
    if (g && g.kind === 'target') keep.push(B.toUnit(g.v));
    if (g && g.kind === 'range') { if (B.isNum(g.low)) keep.push(B.toUnit(g.low)); if (B.isNum(g.high)) keep.push(B.toUnit(g.high)); }
    var dom = B.chartDomain(vals, keep, { maxTicks: Math.max(2, Math.floor(ph / (46 * k))) });
    var sx = function (t) { return mg.l + (t - t0) / (t1 - t0) * pw; };
    // The axis is in the chosen unit (dom, ticks); data stays in °C, so sy converts and syU does not.
    var syU = function (u) { return mg.t + (1 - (u - dom.min) / (dom.max - dom.min)) * ph; };
    var sy = function (v) { return syU(B.toUnit(v)); };
    var bottom = mg.t + ph, right = mg.l + pw;

    var root = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'img', 'aria-label': m.label || 'Temperature chart' });
    if (focus) root.setAttribute('class', 'p' + focus);
    var defs = svg('defs', {});
    var clip = svg('clipPath', { id: id + '-clip' });
    clip.appendChild(svg('rect', { x: mg.l, y: mg.t - 4 * k, width: pw, height: ph + 8 * k }));
    defs.appendChild(clip);
    var grad = svg('linearGradient', { id: id + '-fill', x1: 0, y1: 0, x2: 0, y2: 1 });
    grad.appendChild(svg('stop', { offset: '0', 'class': 'area-top' }));
    grad.appendChild(svg('stop', { offset: '1', 'class': 'area-bottom' }));
    defs.appendChild(grad);
    root.appendChild(defs);
    box.appendChild(root);

    // Range band behind everything.
    if (g && g.kind === 'range') {
      var yTop = B.isNum(g.high) ? sy(g.high) : syU(dom.max), yBot = B.isNum(g.low) ? sy(g.low) : syU(dom.min);
      root.appendChild(svg('rect', { 'class': 'band', x: mg.l, width: pw, y: yTop.toFixed(1), height: Math.max(0, yBot - yTop).toFixed(1) }));
      if (B.isNum(g.high)) root.appendChild(svg('line', { 'class': 'band-edge', x1: mg.l, x2: right, y1: yTop.toFixed(1), y2: yTop.toFixed(1) }));
      if (B.isNum(g.low)) root.appendChild(svg('line', { 'class': 'band-edge', x1: mg.l, x2: right, y1: yBot.toFixed(1), y2: yBot.toFixed(1) }));
    }

    dom.ticks.forEach(function (v) {
      var y = syU(v).toFixed(1);
      root.appendChild(svg('line', { 'class': 'grid', x1: mg.l, x2: right, y1: y, y2: y }));
      root.appendChild(svg('text', { 'class': 'axis', x: mg.l - 7 * k, y: +y + 4 * k, 'text-anchor': 'end' }, String(Math.round(v * 10) / 10)));
    });
    B.timeTicks(t0, t1, Math.max(2, Math.floor(pw / (78 * k)))).forEach(function (t) {
      var x = sx(t);
      if (x < mg.l + 14 * k || x > right - 14 * k) return;
      root.appendChild(svg('line', { 'class': 'tick', x1: x.toFixed(1), x2: x.toFixed(1), y1: bottom, y2: bottom + 4 * k }));
      root.appendChild(svg('text', { 'class': 'axis', x: x.toFixed(1), y: H - 6 * k, 'text-anchor': 'middle' }, B.fmtClock(t)));
    });
    root.appendChild(svg('line', { 'class': 'baseline', x1: mg.l, x2: right, y1: bottom, y2: bottom }));

    // Everything after "now" is an estimate: mark where the readings stop.
    if (B.isNum(m.now) && t1 - m.now > (t1 - t0) * 0.03) {
      var xn = sx(m.now).toFixed(1);
      root.appendChild(svg('rect', { 'class': 'future', x: xn, y: mg.t, width: (right - xn).toFixed(1), height: ph }));
      root.appendChild(svg('line', { 'class': 'now-line', x1: xn, x2: xn, y1: mg.t, y2: bottom }));
    }

    var plot = svg('g', { 'clip-path': 'url(#' + id + '-clip)' });
    root.appendChild(plot);

    if (g && g.kind === 'target') {
      var yt = sy(g.v).toFixed(1);
      plot.appendChild(svg('line', { 'class': 'target-line', x1: mg.l, x2: right, y1: yt, y2: yt }));
    }

    // Lines: the other probes thin, the focus probe last with a soft fill under it.
    visible.filter(function (k) { return k !== focus; }).concat(visible.indexOf(focus) >= 0 ? [focus] : []).forEach(function (k) {
      var segs = B.splitSegments(rows, k, B.GAP_SECONDS).map(thin);
      if (!segs.length) return;
      if (k === focus) {
        var area = segs.filter(function (s) { return s.length > 1; }).map(function (s) {
          return B.buildPath([s], sx, sy) + 'L' + sx(s[s.length - 1][0]).toFixed(1) + ' ' + bottom + 'L' + sx(s[0][0]).toFixed(1) + ' ' + bottom + 'Z';
        }).join('');
        if (area) plot.appendChild(svg('path', { 'class': 'area', d: area, fill: 'url(#' + id + '-fill)' }));
      }
      plot.appendChild(svg('path', { 'class': 'series p' + k + (k === focus ? ' series-main' : ' series-minor'), d: B.buildPath(segs, sx, sy) }));
    });

    // Projection: dashed from the latest reading towards the target at the estimated time.
    var last = focus ? latest[focus] : null;
    var proj = m.projection && last && m.projection.t > last[0] ? m.projection : null;
    if (proj) {
      plot.appendChild(svg('line', { 'class': 'projection', x1: sx(last[0]).toFixed(1), y1: sy(last[1]).toFixed(1),
        x2: sx(proj.t).toFixed(1), y2: sy(proj.v).toFixed(1) }));
      if (proj.t <= t1) plot.appendChild(svg('circle', { 'class': 'projection-end', cx: sx(proj.t).toFixed(1), cy: sy(proj.v).toFixed(1), r: 5 * k }));
    }

    (m.events || []).forEach(function (ev) {
      if (!B.isNum(ev.ts) || ev.ts < t0 || ev.ts > t1) return;
      var x = sx(ev.ts);
      var mark = svg('path', { 'class': 'event event-' + (ev.tone || 'info'),
        d: 'M' + x.toFixed(1) + ' ' + (bottom - 9 * k) + 'l' + [5 * k, 5 * k, -5 * k, 5 * k, -5 * k, -5 * k].join(' ') + 'z' });
      mark.appendChild(svg('title', {}, ev.title || ''));
      root.appendChild(mark);
    });

    // Labels, kept clear of each other and inside the plot.
    function pill(x, y, text, cls, anchor) {
      var grp = svg('g', { 'class': 'chart-pill ' + cls });
      var t = svg('text', {}, text);
      grp.appendChild(t);
      root.appendChild(grp);
      var w = 0;
      try { w = t.getComputedTextLength(); } catch (e) { /* not rendered */ }
      if (!w) w = text.length * 7 * k;
      var bw = w + 18 * k, bh = 22 * k;
      var left = anchor === 'end' ? x - bw : anchor === 'middle' ? x - bw / 2 : x;
      left = Math.max(mg.l + 2, Math.min(right - bw - 1, left));
      y = Math.max(mg.t + bh / 2 - 6 * k, Math.min(bottom - bh / 2 - 2, y));
      grp.insertBefore(svg('rect', { x: left.toFixed(1), y: (y - bh / 2).toFixed(1), width: bw.toFixed(1), height: bh, rx: bh / 2 }), t);
      t.setAttribute('x', (left + 9 * k).toFixed(1));
      t.setAttribute('y', (y + 4.2 * k).toFixed(1));
      return { node: grp, left: left, right: left + bw, top: y - bh / 2, bottom: y + bh / 2 };
    }
    function place(tries, others) {
      for (var i = 0; i < tries.length; i++) {
        var p = pill.apply(null, tries[i]);
        if (!others.some(function (o) { return overlaps(p, o); })) return p;
        root.removeChild(p.node);
      }
      return null;
    }

    var placed = [];
    if (g && g.kind === 'target' && g.label) placed.push(pill(right, sy(g.v), g.label, 'pill-target', 'end'));
    if (last && m.valueLabel !== false) {
      var dx = sx(last[0]), dy = sy(last[1]);
      root.appendChild(svg('circle', { 'class': 'now-dot', cx: dx.toFixed(1), cy: dy.toFixed(1), r: 5.5 * k }));
      var text = B.tempText(last[1]) + B.deg();
      var vp = place([[dx, dy - 22 * k, text, 'pill-value', 'middle'], [dx, dy + 22 * k, text, 'pill-value', 'middle'],
        [dx - 12 * k, dy, text, 'pill-value', 'end'], [dx - 12 * k, dy + 26 * k, text, 'pill-value', 'end']], placed);
      if (vp) placed.push(vp);
    }
    if (proj && proj.label) {
      var ex, ey, tries;
      if (proj.t <= t1) {
        ex = sx(proj.t); ey = sy(proj.v);
        tries = [[ex, ey + 26 * k, proj.label, 'pill-ready', 'middle'], [ex - 12 * k, ey + 26 * k, proj.label, 'pill-ready', 'end']];
      } else {
        // The estimate is beyond the right edge: label the line where it leaves the plot.
        var f = (t1 - last[0]) / (proj.t - last[0]);
        ex = right; ey = sy(last[1] + (proj.v - last[1]) * f);
        tries = [[ex, ey + 20 * k, proj.label, 'pill-ready', 'end'], [ex, ey - 20 * k, proj.label, 'pill-ready', 'end']];
      }
      var rp = place(tries, placed);
      if (rp) placed.push(rp);
    }

    var cursor = svg('line', { 'class': 'cursor', x1: 0, x2: 0, y1: mg.t, y2: bottom, visibility: 'hidden' });
    root.appendChild(cursor);
    var dots = {};
    visible.forEach(function (n) {
      dots[n] = svg('circle', { 'class': 'cursor-dot p' + n, r: 4.5 * k, cx: 0, cy: 0, visibility: 'hidden' });
      root.appendChild(dots[n]);
    });

    return { rows: rows, sx: sx, sy: sy, t0: t0, t1: t1, mg: mg, pw: pw, W: W, H: H, svg: root, cursor: cursor, dots: dots,
      visible: visible, latest: latest };
  }

  // Index of the sample under a pointer position, or -1.
  function locate(geom, clientX) {
    if (!geom) return -1;
    var rect = geom.svg.getBoundingClientRect();
    if (!rect.width) return -1;
    var x = (clientX - rect.left) * (geom.W / rect.width);
    var t = geom.t0 + (x - geom.mg.l) / geom.pw * (geom.t1 - geom.t0);
    return B.nearestIndex(geom.rows, t);
  }

  // Show the cursor at sample idx, or hide it (idx null).
  function setCursor(geom, idx) {
    if (!geom) return;
    var hide = idx == null || idx < 0 || !geom.rows[idx];
    geom.cursor.setAttribute('visibility', hide ? 'hidden' : 'visible');
    var row = hide ? null : geom.rows[idx];
    var x = row ? geom.sx(row[0]).toFixed(1) : 0;
    if (row) { geom.cursor.setAttribute('x1', x); geom.cursor.setAttribute('x2', x); }
    geom.visible.forEach(function (k) {
      var dot = geom.dots[k];
      if (!row || !B.isNum(row[k])) { dot.setAttribute('visibility', 'hidden'); return; }
      dot.setAttribute('cx', x);
      dot.setAttribute('cy', geom.sy(row[k]).toFixed(1));
      dot.setAttribute('visibility', 'visible');
    });
  }

  /* A chart with its legend and readout. The legend doubles as the key and as the on/off switches for the
     other probes; its values follow the cursor, else show the latest reading.
     opts: {box, legend, readout, onToggle(n), onRedraw()} */
  function Panel(opts) {
    this.o = opts;
    this.geom = null;
    this.sig = '';
    this.vals = {};
    this.hoverTs = null;
    var self = this;
    var move = function (ev) {
      var idx = locate(self.geom, ev.clientX);
      if (idx < 0) return;
      self.hoverTs = self.geom.rows[idx][0];
      self.readout(idx);
    };
    opts.box.addEventListener('pointerdown', move);
    opts.box.addEventListener('pointermove', move);
    opts.box.addEventListener('pointerleave', function (ev) {
      if (ev.pointerType === 'mouse') { self.hoverTs = null; self.readout(null); }
    });
  }

  // model: as for draw(), plus names: {n: name}, present: [n] (probes with data), hidden: {n: true},
  // extras: {n: 'target 70°'}, empty: text to show instead of a chart.
  Panel.prototype.render = function (model) {
    var o = this.o, self = this;
    this.model = model;
    if (!model || model.empty) {
      o.box.textContent = '';
      this.geom = null;
      this.sig = '';
      o.legend.textContent = '';
      o.readout.textContent = '';
      if (model && model.empty) {
        var p = document.createElement('p');
        p.className = 'chart-empty';
        p.textContent = model.empty;
        o.box.appendChild(p);
      }
      return;
    }
    this.geom = draw(o.box, model);

    var present = model.present || [];
    var sig = JSON.stringify([present, present.map(function (n) { return model.names[n]; }), model.focus, model.hidden,
      model.extras, model.canToggle !== false]);
    if (sig !== this.sig) {
      this.sig = sig;
      var focusedN = document.activeElement && o.legend.contains(document.activeElement)
        ? document.activeElement.getAttribute('data-probe') : null;
      o.legend.textContent = '';
      this.vals = {};
      present.forEach(function (n) {
        var li = document.createElement('li');
        var isFocus = n === model.focus;
        var item = document.createElement(isFocus || model.canToggle === false ? 'span' : 'button');
        item.className = 'legend-item p' + n + (isFocus ? ' is-focus' : '');
        if (item.tagName === 'BUTTON') {
          item.type = 'button';
          item.setAttribute('data-probe', n);
          item.setAttribute('aria-pressed', model.hidden && model.hidden[n] ? 'false' : 'true');
          item.setAttribute('title', (model.hidden && model.hidden[n] ? 'Show ' : 'Hide ') + model.names[n] + ' on the chart');
          item.addEventListener('click', function () { if (o.onToggle) o.onToggle(n); });
        }
        var sw = document.createElement('span');
        sw.className = 'legend-line';
        var nm = document.createElement('span');
        nm.className = 'legend-name';
        nm.textContent = model.names[n];
        var val = document.createElement('span');
        val.className = 'legend-val';
        item.appendChild(sw); item.appendChild(nm); item.appendChild(val);
        if (model.extras && model.extras[n]) {
          var ex = document.createElement('span');
          ex.className = 'legend-extra';
          ex.textContent = model.extras[n];
          item.appendChild(ex);
        }
        self.vals[n] = val;
        li.appendChild(item);
        o.legend.appendChild(li);
      });
      if (focusedN != null) {
        var again = o.legend.querySelector('[data-probe="' + focusedN + '"]');
        if (again) again.focus();
      }
    }
    var idx = this.hoverTs != null && this.geom ? B.nearestIndex(this.geom.rows, this.hoverTs) : null;
    this.readout(idx);
  };

  Panel.prototype.readout = function (idx) {
    var model = this.model, o = this.o;
    if (!model || model.empty) return;
    var rows = model.rows, hint = idx == null || idx < 0;
    var row = rows[hint ? rows.length - 1 : idx];
    if (!row) return;
    var text = (hint ? 'Latest ' : 'At ') + B.fmtClock(row[0]);
    // Where the key is not on screen (the compact chart on a phone), the readout still names the main probe.
    var f = model.focus;
    if (!hint && f && B.isNum(row[f])) text += ', ' + model.names[f] + ' ' + B.tempText(row[f]) + '\u00b0';
    if (o.readout.textContent !== text) o.readout.textContent = text;
    for (var n in this.vals) {
      var v = row[n];
      // With the cursor away, show each probe's latest reading even if this exact sample lacks it.
      if (hint && !B.isNum(v)) for (var j = rows.length - 1; j >= 0; j--) if (B.isNum(rows[j][n])) { v = rows[j][n]; break; }
      var t = B.isNum(v) ? B.tempText(v) + '°' : '--';
      if (this.vals[n].textContent !== t) this.vals[n].textContent = t;
    }
    setCursor(this.geom, hint ? null : idx);
  };

  window.BBQChart = { draw: draw, locate: locate, setCursor: setCursor, Panel: Panel };
})();
