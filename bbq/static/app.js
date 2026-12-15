/* BBQ thermometer gateway UI. Vanilla JS, no dependencies, no build step. */
(function () {
  'use strict';

  var PROBE_COUNT = 4;
  var GAP_SECONDS = 60;          // a longer gap between samples breaks the chart line
  var TREND_WINDOW = 300;        // seconds of samples used for the rising/falling trend
  var TREND_STEADY = 0.2;        // °C per minute below which a probe counts as steady
  var STALE_AFTER_MS = 8000;     // no state from the Pi for this long = offline
  var SVG_NS = 'http://www.w3.org/2000/svg';

  // ---------- Pure helpers (no DOM; tested in node) ----------

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  function fmtTemp(v, digits) {
    if (!isNum(v)) return '--';
    return v.toFixed(digits == null ? 1 : digits);
  }

  // Short form for limits the user typed: 70 -> "70", 70.5 -> "70.5".
  function fmtLimit(v) {
    if (!isNum(v)) return '';
    return String(Math.round(v * 10) / 10);
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function fmtClock(ts) {
    var d = new Date(ts * 1000);
    return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function fmtMMSS(sec) {
    sec = Math.max(0, Math.round(sec || 0));
    return Math.floor(sec / 60) + ':' + pad2(sec % 60);
  }

  function fmtDuration(sec) {
    sec = Math.max(0, Math.floor(sec || 0));
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
    if (h > 0) return h + ' h ' + m + ' min';
    if (m > 0) return m + ' min';
    return sec + ' s';
  }

  function fmtAgo(sec) {
    if (!isNum(sec)) return '';
    if (sec < 5) return 'just now';
    return fmtDuration(sec) + ' ago';
  }

  var DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  function fmtDay(ts, nowTs) {
    var d = new Date(ts * 1000);
    var label = DAYS[d.getDay()] + ' ' + d.getDate() + ' ' + MONTHS[d.getMonth()];
    if (nowTs != null) {
      var n = new Date(nowTs * 1000);
      var startToday = new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime() / 1000;
      if (ts >= startToday) label = 'Today';
      else if (ts >= startToday - 86400) label = 'Yesterday';
      else if (d.getFullYear() !== n.getFullYear()) label += ' ' + d.getFullYear();
    }
    return label + ', ' + fmtClock(ts);
  }

  // User-typed temperature: '' -> null, accepts comma or dot decimals and a trailing °/°C.
  // Returns NaN when it is not a number.
  function parseTemp(str) {
    var s = String(str == null ? '' : str).trim().replace(/\s*°?\s*c?$/i, '').replace(',', '.');
    if (s === '') return null;
    if (!/^[-+]?(\d+(\.\d*)?|\.\d+)$/.test(s)) return NaN;
    return parseFloat(s);
  }

  function rangeText(low, high) {
    if (isNum(low) && isNum(high)) return fmtLimit(low) + '–' + fmtLimit(high) + '\u00a0°C';
    if (isNum(low)) return 'at least ' + fmtLimit(low) + '\u00a0°C';
    if (isNum(high)) return 'at most ' + fmtLimit(high) + '\u00a0°C';
    return '';
  }

  function sentence(msg) {
    msg = String(msg || '').trim();
    if (!msg) return '';
    msg = msg.charAt(0).toUpperCase() + msg.slice(1);
    return /[.!?]$/.test(msg) ? msg : msg + '.';
  }

  // Which form fields a server validation message is about.
  function errorFields(msg) {
    var m = String(msg || '').toLowerCase();
    var out = [];
    if (/name|already exists|called/.test(m)) out.push('name');
    if (/target/.test(m)) out.push('target');
    if (/minimum|\blow\b/.test(m)) out.push('low');
    if (/maximum|\bhigh\b/.test(m)) out.push('high');
    return out;
  }

  // Build the POST body for the probe settings form.
  // values: {name, mode, target, low, high} as typed (strings). current: the probe from /api/state.
  // Returns {body} (body may be null when nothing changed) or {error, fields}.
  function buildProbeBody(values, current) {
    current = current || {};
    var body = {};
    var name = String(values.name == null ? '' : values.name).replace(/\s+/g, ' ').trim();
    if (!name) return { error: 'Give the probe a name.', fields: ['name'] };
    if (name.length > 24) return { error: 'Keep the name to 24 characters or fewer.', fields: ['name'] };
    if (name !== current.name) body.name = name;

    var mode = values.mode;
    var alert = null;
    if (mode === 'off') {
      alert = { mode: 'off' };
    } else if (mode === 'target') {
      var t = parseTemp(values.target);
      if (Number.isNaN(t)) return { error: 'Enter the target as a number, like 70 or 70.5.', fields: ['target'] };
      if (t === null) return { error: 'Enter the temperature to alert at.', fields: ['target'] };
      alert = { mode: 'target', target: t };
    } else if (mode === 'range') {
      var lo = parseTemp(values.low), hi = parseTemp(values.high);
      if (Number.isNaN(lo)) return { error: 'Enter the lowest temperature as a number, like 110.', fields: ['low'] };
      if (Number.isNaN(hi)) return { error: 'Enter the highest temperature as a number, like 150.', fields: ['high'] };
      if (lo === null && hi === null) {
        return { error: 'Enter a lowest temperature, a highest, or both.', fields: ['low', 'high'] };
      }
      alert = { mode: 'range', low: lo, high: hi };
    } else {
      return { error: 'Choose an alert type.', fields: [] };
    }
    // Saving an alert re-arms it on the Pi, so only send it when it actually changed.
    var same = alert.mode === current.mode &&
      (alert.mode !== 'target' || alert.target === current.target) &&
      (alert.mode !== 'range' || (alert.low === current.low && alert.high === current.high));
    if (!same) for (var k in alert) body[k] = alert[k];
    return { body: Object.keys(body).length ? body : null };
  }

  // ----- Presets -----

  function presetSummary(pr) {
    if (!pr) return '';
    if (pr.mode === 'target') return 'Target ' + fmtLimit(pr.target) + '\u00a0°C';
    if (pr.mode === 'range') return 'Range ' + rangeText(pr.low, pr.high);
    return '';
  }

  function sameAlert(a, b) {
    if (!a || !b || a.mode !== b.mode) return false;
    if (a.mode === 'target') return a.target === b.target;
    if (a.mode === 'range') return a.low === b.low && a.high === b.high;
    return true;
  }

  function findPreset(presets, id) {
    for (var i = 0; presets && i < presets.length; i++) if (presets[i].id === id) return presets[i];
    return null;
  }

  // Which preset a probe's settings came from, for display. Deleted presets are not mentioned.
  function presetNote(p, presets) {
    if (!p || !p.preset_id) return '';
    var pr = findPreset(presets, p.preset_id);
    if (!pr) return '';
    return sameAlert(p, pr) ? 'Preset: ' + pr.name : 'From preset ' + pr.name + ' (preset changed since)';
  }

  // Body for creating or updating a preset from typed values. Returns {body} or {error, fields}.
  function buildPresetBody(values) {
    var name = String(values.name == null ? '' : values.name).replace(/\s+/g, ' ').trim();
    if (!name) return { error: 'Give the preset a name.', fields: ['name'] };
    if (name.length > 24) return { error: 'Keep the name to 24 characters or fewer.', fields: ['name'] };
    if (values.mode === 'target') {
      var t = parseTemp(values.target);
      if (Number.isNaN(t)) return { error: 'Enter the target as a number, like 75 or 74.5.', fields: ['target'] };
      if (t === null) return { error: 'Enter the temperature to alert at.', fields: ['target'] };
      return { body: { name: name, mode: 'target', target: t, low: null, high: null } };
    }
    if (values.mode === 'range') {
      var lo = parseTemp(values.low), hi = parseTemp(values.high);
      if (Number.isNaN(lo)) return { error: 'Enter the lowest temperature as a number, like 110.', fields: ['low'] };
      if (Number.isNaN(hi)) return { error: 'Enter the highest temperature as a number, like 150.', fields: ['high'] };
      if (lo === null && hi === null) {
        return { error: 'Enter a lowest temperature, a highest, or both.', fields: ['low', 'high'] };
      }
      return { body: { name: name, mode: 'range', target: null, low: lo, high: hi } };
    }
    return { error: 'Choose Target or Range.', fields: [] };
  }

  // Split one probe's series (column idx in [ts,p1..p4]) into continuous segments of [ts, v].
  function splitSegments(samples, idx, gapSec) {
    if (gapSec == null) gapSec = GAP_SECONDS;
    var segs = [], cur = [], prevTs = null;
    for (var i = 0; i < samples.length; i++) {
      var row = samples[i], ts = row[0], v = row[idx];
      if (prevTs !== null && ts - prevTs > gapSec && cur.length) { segs.push(cur); cur = []; }
      prevTs = ts;
      if (!isNum(v)) {
        if (cur.length) { segs.push(cur); cur = []; }
        continue;
      }
      cur.push([ts, v]);
    }
    if (cur.length) segs.push(cur);
    return segs;
  }

  function buildPath(segs, sx, sy) {
    var parts = [];
    for (var i = 0; i < segs.length; i++) {
      var s = segs[i];
      for (var j = 0; j < s.length; j++) {
        parts.push((j === 0 ? 'M' : 'L') + sx(s[j][0]).toFixed(1) + ' ' + sy(s[j][1]).toFixed(1));
      }
      if (s.length === 1) parts.push('l0 0');
    }
    return parts.join('');
  }

  function niceStep(range, maxTicks) {
    var rough = range / Math.max(1, maxTicks);
    var mag = Math.pow(10, Math.floor(Math.log10(rough)));
    var norm = rough / mag;
    var step = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
    return step * mag;
  }

  function yScaleDomain(values, maxTicks) {
    var lo = Infinity, hi = -Infinity;
    values.forEach(function (v) {
      if (isNum(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
    });
    if (lo === Infinity) { lo = 0; hi = 100; }
    if (hi - lo < 10) { var mid = (hi + lo) / 2; lo = mid - 5; hi = mid + 5; }
    var step = niceStep(hi - lo, maxTicks || 5);
    var min = Math.floor(lo / step) * step, max = Math.ceil(hi / step) * step;
    var ticks = [];
    for (var t = min; t <= max + step / 2; t += step) ticks.push(Math.round(t * 1000) / 1000);
    return { min: min, max: max, ticks: ticks };
  }

  function quantile(sorted, q) {
    var pos = (sorted.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
  }

  function median(list) {
    var a = list.slice().sort(function (x, y) { return x - y; }), n = a.length;
    return n % 2 ? a[(n - 1) / 2] : (a[n / 2 - 1] + a[n / 2]) / 2;
  }

  // One probe's readings (in time order) without isolated glitches of up to three samples: a point more
  // than 25 °C from the median of the seven readings around it (itself included), when those readings
  // otherwise agree. A real jump (lid opened, probe moved) spreads the window, so it is kept.
  function spikeFree(values) {
    var v = (values || []).filter(isNum), out = [];
    for (var i = 0; i < v.length; i++) {
      var win = v.slice(Math.max(0, i - 3), i + 4);
      if (win.length >= 3) {
        var med = median(win);
        var mad = median(win.map(function (x) { return Math.abs(x - med); }));
        if (Math.abs(v[i] - med) > Math.max(25, 5 * mad)) continue;
      }
      out.push(v[i]);
    }
    return out;
  }

  // Y axis for the chart, fitted to what is on screen.
  // data: every visible reading. keep: values that must stay visible (latest readings, targets, range limits).
  // Pass each probe's readings through spikeFree first. With many readings the extreme 0.5% at each end
  // are ignored too, so a glitch can't flatten the curve; such points run off the edge of the plot.
  // No fixed 0 or -50: only a minimum span.
  function chartDomain(data, keep, opts) {
    opts = opts || {};
    var minSpan = opts.minSpan == null ? 20 : opts.minSpan;
    var d = (data || []).filter(isNum).sort(function (a, b) { return a - b; });
    var lo = Infinity, hi = -Infinity;
    if (d.length) {
      var robust = d.length >= 200;
      lo = robust ? quantile(d, 0.005) : d[0];
      hi = robust ? quantile(d, 0.995) : d[d.length - 1];
    }
    (keep || []).forEach(function (v) { if (isNum(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } });
    if (lo === Infinity) { lo = 0; hi = 100; }
    var pad = Math.max(1, (hi - lo) * 0.06);
    lo -= pad; hi += pad;
    if (hi - lo < minSpan) { var mid = (hi + lo) / 2; lo = mid - minSpan / 2; hi = mid + minSpan / 2; }
    // The axis ends at the padded data range; gridlines sit on round numbers inside it. (Rounding the
    // ends out to whole steps can waste a quarter of the height, e.g. 5-150 °C drawn as -50-200.)
    var step = niceStep(hi - lo, opts.maxTicks || 5);
    var ticks = [];
    for (var t = Math.ceil(lo / step) * step; t <= hi + 1e-9; t += step) ticks.push(Math.round(t * 1000) / 1000);
    return {
      min: lo, max: hi, ticks: ticks,
      clipped: d.length ? (d[0] < lo || d[d.length - 1] > hi) : false
    };
  }

  function timeTicks(t0, t1, maxTicks) {
    var steps = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400];
    var span = Math.max(1, t1 - t0), step = steps[steps.length - 1];
    for (var i = 0; i < steps.length; i++) {
      if (span / steps[i] <= maxTicks) { step = steps[i]; break; }
    }
    var tzOff = new Date(t0 * 1000).getTimezoneOffset() * 60;
    var first = Math.ceil((t0 - tzOff) / step) * step + tzOff;
    var ticks = [];
    for (var t = first; t <= t1; t += step) ticks.push(t);
    return ticks;
  }

  function mergeSamples(existing, incoming) {
    var lastTs = existing.length ? existing[existing.length - 1][0] : -Infinity;
    for (var i = 0; i < incoming.length; i++) {
      if (incoming[i][0] > lastTs) { existing.push(incoming[i]); lastTs = incoming[i][0]; }
    }
    return existing;
  }

  function filterSpan(samples, spanSec, endTs) {
    if (!spanSec || !samples.length) return samples;
    var from = endTs - spanSec;
    return samples.filter(function (r) { return r[0] >= from; });
  }

  // Index of the sample nearest to ts (samples ascending). -1 when empty.
  function nearestIndex(samples, ts) {
    var lo = 0, hi = samples.length - 1;
    if (hi < 0) return -1;
    while (hi - lo > 1) {
      var mid = (lo + hi) >> 1;
      if (samples[mid][0] < ts) lo = mid; else hi = mid;
    }
    return Math.abs(samples[lo][0] - ts) <= Math.abs(samples[hi][0] - ts) ? lo : hi;
  }

  // Least-squares slope in °C per minute over the last windowSec of samples for column idx.
  // null when there is not enough recent data.
  function trendRate(samples, idx, windowSec) {
    if (!samples || !samples.length) return null;
    windowSec = windowSec || TREND_WINDOW;
    var end = samples[samples.length - 1][0], pts = [];
    for (var i = samples.length - 1; i >= 0 && samples[i][0] >= end - windowSec; i--) {
      if (isNum(samples[i][idx])) pts.push([samples[i][0], samples[i][idx]]);
    }
    if (pts.length < 3 || pts[0][0] - pts[pts.length - 1][0] < 30) return null;
    var n = pts.length, mx = 0, my = 0;
    pts.forEach(function (p) { mx += p[0]; my += p[1]; });
    mx /= n; my /= n;
    var num = 0, den = 0;
    pts.forEach(function (p) { num += (p[0] - mx) * (p[1] - my); den += (p[0] - mx) * (p[0] - mx); });
    return den ? (num / den) * 60 : null;
  }

  function trendWord(rate) {
    if (!isNum(rate)) return null;
    if (rate >= TREND_STEADY) return 'Rising';
    if (rate <= -TREND_STEADY) return 'Falling';
    return 'Steady';
  }

  function fmtRate(rate) {
    if (!isNum(rate)) return '';
    var r = Math.round(rate * 10) / 10;
    if (r === 0) return '0.0\u00a0°C/min';
    return (r > 0 ? '+' : '−') + Math.abs(r).toFixed(1) + '\u00a0°C/min';
  }

  // Status chip for a probe. tone: idle | neutral | ok | hot | cold | ember.
  function probeStatus(p, rate) {
    if (!p || !isNum(p.value)) return { key: 'unplugged', text: 'Unplugged', tone: 'idle' };
    if (p.mode === 'target' && isNum(p.target)) {
      if (p.reached && !p.acked) {
        return p.snoozed_for > 0 ? { key: 'snoozed', text: 'Snoozed', tone: 'ember' }
          : { key: 'reached', text: 'Ready', tone: 'ember' };
      }
      if (p.reached || p.value >= p.target) return { key: 'at-target', text: 'At target', tone: 'ok' };
      var w = trendWord(rate);
      if (w === 'Falling') return { key: 'falling', text: 'Falling', tone: 'neutral' };
      if (w === 'Steady') return { key: 'steady', text: 'Holding', tone: 'neutral' };
      return { key: 'rising', text: w ? 'Rising' : 'Cooking', tone: 'neutral' };
    }
    if (p.mode === 'range') {
      var rs = p.range_status;
      if (rs == null) {
        rs = isNum(p.low) && p.value < p.low ? 'low' : isNum(p.high) && p.value > p.high ? 'high' : 'ok';
      }
      if (rs === 'high') return { key: 'too-hot', text: 'Too hot', tone: 'hot' };
      if (rs === 'low') return { key: 'too-cold', text: 'Too cold', tone: 'cold' };
      return { key: 'in-range', text: 'In range', tone: 'ok' };
    }
    var word = trendWord(rate);
    return word ? { key: word.toLowerCase(), text: word, tone: 'neutral' } : { key: 'none', text: '', tone: 'neutral' };
  }

  function clamp01(x) { return Math.max(0, Math.min(1, x)); }

  // Geometry for a probe's stem gauge, all as 0..1 fractions of the track.
  // target: {kind:'target', fill, mark}; range: {kind:'range', band:[a,b], needle}; otherwise null.
  function gaugeModel(p) {
    if (!p || !isNum(p.value)) return null;
    var v = p.value;
    if (p.mode === 'target' && isNum(p.target)) {
      var lo = Math.min(0, v), hi = Math.max(p.target * 1.12, p.target + 5);
      if (v > hi) hi = v;
      var f = function (x) { return clamp01((x - lo) / (hi - lo)); };
      return { kind: 'target', fill: f(v), mark: f(p.target), progress: clamp01((v - lo) / (p.target - lo || 1)) };
    }
    if (p.mode === 'range' && (isNum(p.low) || isNum(p.high))) {
      var a = isNum(p.low) ? p.low : p.high - 60;
      var b = isNum(p.high) ? p.high : p.low + 60;
      var pad = Math.max(20, (b - a) * 0.6);
      var min = Math.min(a - pad, v - 5), max = Math.max(b + pad, v + 5);
      var g = function (x) { return clamp01((x - min) / (max - min)); };
      return {
        kind: 'range',
        band: [isNum(p.low) ? g(p.low) : 0, isNum(p.high) ? g(p.high) : 1],
        needle: g(v)
      };
    }
    return null;
  }

  // One line under the reading describing the probe's alert and how far off it is.
  function probeSummary(p) {
    if (!p) return '';
    if (p.mode === 'target' && isNum(p.target)) {
      var t = 'Target ' + fmtLimit(p.target) + '\u00a0°C';
      if (!isNum(p.value)) return t;
      var togo = p.target - p.value;
      if (togo > 0.05 && !p.reached) return t + ', ' + fmtTemp(togo) + '\u00a0°C to go';
      return t + ', reached';
    }
    if (p.mode === 'range' && (isNum(p.low) || isNum(p.high))) {
      var r = 'Range ' + rangeText(p.low, p.high);
      if (!isNum(p.value)) return r;
      if (isNum(p.high) && p.value > p.high) return r + ', ' + fmtTemp(p.value - p.high) + '\u00a0°C over';
      if (isNum(p.low) && p.value < p.low) return r + ', ' + fmtTemp(p.low - p.value) + '\u00a0°C under';
      return r;
    }
    return 'No alert set';
  }

  var TONE_RANK = { offline: 0, bad: 1, ember: 2, warn: 3, quiet: 4, info: 5 };

  // What needs the cook's attention, most urgent first, across all thermometers.
  // conn: {online: bool, lastUpdate: unix seconds|null}. Each alert carries dev (device id) when it has one.
  function deriveAlerts(s, conn) {
    var out = [];
    conn = conn || { online: true };
    if (!conn.online) {
      out.push({
        key: 'offline', tone: 'offline', title: 'Can\u2019t reach the Pi',
        detail: s ? 'Readings below are from ' + fmtClock(conn.lastUpdate || s.now) + '. Still trying to reconnect.'
          : 'Check the Pi is on and your phone is on the same network or Tailscale.',
        actions: []
      });
    }
    if (!s) return out;
    var rules = s.rules || {};
    var devices = s.devices || [];
    var multi = devices.length > 1;
    devices.forEach(function (d) {
      var cook = d.cook || {}, link = d.link || {};
      var active = !!cook.active;
      var thermo = multi ? d.name : 'the thermometer';
      var k = d.id + ':';
      if (active && link.lost_contact) {
        out.push({
          key: k + 'lost', tone: 'bad', dev: d.id, title: 'Lost contact with ' + thermo,
          detail: (isNum(link.silence_seconds) ? 'No readings for ' + fmtDuration(link.silence_seconds) + '. ' : '') +
            'Check it is on and close BBQ Go. If you\u2019re done, end the cook.',
          actions: [{ id: 'end', label: 'End cook\u2026' }]
        });
      } else if (active && conn.online && link.up === false) {
        out.push({
          key: k + 'signal', tone: 'warn', dev: d.id, title: 'No signal from ' + thermo,
          detail: (isNum(link.silence_seconds) ? 'Last reading ' + fmtAgo(link.silence_seconds) + '. ' : '') +
            'You\u2019ll get an alert if it lasts ' + (rules.lost_contact_minutes || 5) + ' min.',
          actions: []
        });
      }
      (d.probes || []).forEach(function (p) {
        if (!active) return;
        var name = (p.name || 'Probe ' + p.number) + (multi ? ' (' + d.name + ')' : '');
        if (p.mode === 'target' && p.reached && !p.acked) {
          if (p.snoozed_for > 0) {
            out.push({
              key: k + 'snoozed-' + p.number, tone: 'quiet', dev: d.id, probe: p.number,
              title: name + ' snoozed',
              detail: 'Reminds you again in ' + fmtMMSS(p.snoozed_for) + ' if it is still at ' + fmtLimit(p.target) + '\u00a0°C.',
              actions: [{ id: 'ack', label: 'Acknowledge' }]
            });
          } else {
            out.push({
              key: k + 'reached-' + p.number, tone: 'ember', dev: d.id, probe: p.number,
              title: name + ' reached ' + fmtLimit(p.target) + '\u00a0°C',
              detail: (isNum(p.value) ? 'Now ' + fmtTemp(p.value) + '\u00a0°C. ' : '') +
                'Reminding you every ' + (rules.repeat_minutes || 2) + ' min until you acknowledge.',
              actions: [{ id: 'ack', label: 'Acknowledge' },
                { id: 'snooze', label: 'Snooze ' + (rules.snooze_minutes || 5) + ' min' }]
            });
          }
        }
        if (p.mode === 'range' && isNum(p.value) && (p.range_status === 'low' || p.range_status === 'high')) {
          var hot = p.range_status === 'high';
          var limit = hot ? p.high : p.low;
          out.push({
            key: k + 'range-' + p.number + '-' + p.range_status, tone: p.range_alerted ? 'bad' : 'warn',
            dev: d.id, probe: p.number,
            title: name + (hot ? ' is too hot' : ' is too cold'),
            detail: fmtTemp(p.value) + '\u00a0°C, ' + (hot ? 'above ' : 'below ') + fmtLimit(limit) + '\u00a0°C. ' +
              (p.range_alerted ? 'You\u2019ll get a message when it\u2019s back in range.'
                : 'Alerting if it stays out for ' + fmtGrace(rules.range_grace_seconds) + '.'),
            actions: []
          });
        }
      });
      if (!multi && !active && conn.online) {
        out.push({
          key: k + 'idle', tone: 'info', dev: d.id, title: 'Not cooking, so alerts are off',
          detail: cook.auto_start_blocked
            ? 'A new cook starts by itself once the thermometer has been off for ' +
              (rules.new_cook_gap_minutes || 30) + ' min.'
            : 'A cook starts by itself when you switch on the thermometer with a probe plugged in.',
          actions: [{ id: 'start', label: 'Start cook' }]
        });
      }
    });
    if (multi && conn.online && !devices.some(function (d) { return d.cook && d.cook.active; })) {
      out.push({
        key: 'idle-all', tone: 'info', title: 'Not cooking, so alerts are off',
        detail: 'A cook starts by itself when you switch on a thermometer with a probe plugged in. ' +
          'You can also start one below.',
        actions: []
      });
    }
    var radio = s.radio || {};
    if (radio.ok === false && conn.online) {
      out.push({
        key: 'radio', tone: 'bad', title: 'Bluetooth isn\u2019t working on the Pi',
        detail: 'No thermometer can be heard until this is fixed. On the Pi, try: sudo rfkill unblock bluetooth, ' +
          'then sudo systemctl restart bluetooth. ' + (radio.error ? 'Details: ' + sentence(radio.error) : ''),
        actions: []
      });
    }
    if (!devices.length && conn.online) {
      var heard = (s.unknown_devices || []).length;
      // With no thermometers named in config.toml the Pi adopts the first one it hears.
      out.push(s.auto_lock !== false ? {
        key: 'no-devices', tone: 'info', title: 'Waiting for your thermometer',
        detail: 'Switch it on and close the BBQ Go app. The Pi picks up the first one it hears, usually within a minute.',
        actions: []
      } : {
        key: 'no-devices', tone: 'info', title: 'No thermometer set up',
        detail: 'Add your thermometer under [[thermometers]] in config.toml, then restart the bbq service.' +
          (heard ? ' The Pi can hear ' + heard + ' nearby; their addresses are under Connection and notifications.' : ''),
        actions: []
      });
    }
    var n = s.notify || {};
    if (n.enabled && n.failing) {
      out.push({
        key: 'notify', tone: 'warn', title: 'Phone notifications are failing',
        detail: 'Keep this page open. ' + (n.last_error ? sentence(n.last_error) : ''),
        actions: []
      });
    }
    var hc = s.healthchecks || {};
    if (hc.enabled && hc.active && hc.last_ping_ok === false) {
      out.push({
        key: 'hc', tone: 'warn', title: 'Pi watchdog pings are failing',
        detail: 'Healthchecks.io may report the Pi as down. ' + (hc.last_error ? sentence(hc.last_error) : ''),
        actions: []
      });
    }
    out.sort(function (a, b) { return TONE_RANK[a.tone] - TONE_RANK[b.tone]; });
    return out;
  }

  function fmtGrace(sec) {
    if (!isNum(sec)) return '2 min';
    return sec >= 60 && sec % 60 === 0 ? (sec / 60) + ' min' : fmtDuration(sec);
  }

  function anyCooking(s) {
    return !!(s && (s.devices || []).some(function (d) { return d.cook && d.cook.active; }));
  }

  // The one-sentence answer to "is everything OK?". tone: ok | idle | warn | bad | ember | offline.
  function verdict(s, alerts) {
    if (!s && (!alerts || !alerts.length)) return { tone: 'idle', text: 'Connecting to the Pi\u2026' };
    var urgent = (alerts || []).filter(function (a) { return a.tone !== 'info' && a.tone !== 'quiet'; });
    if (urgent.length > 1) {
      if (urgent[0].tone === 'offline') return { tone: 'offline', text: urgent[0].title };
      return { tone: urgent[0].tone, text: urgent.length + ' things need you' };
    }
    if (urgent.length === 1) return { tone: urgent[0].tone, text: urgent[0].title };
    if (s && !anyCooking(s)) {
      if (s.devices && s.devices.length) return { tone: 'idle', text: 'Not cooking' };
      return { tone: 'idle', text: s.auto_lock !== false ? 'Waiting for your thermometer' : 'No thermometer set up' };
    }
    return { tone: 'ok', text: 'All on track' };
  }

  // Summary of one thermometer for the "all thermometers" strip.
  // tone: the worst urgent alert for it, else ok when cooking, idle otherwise.
  function deviceGlance(d, alerts, now) {
    var mine = (alerts || []).filter(function (a) { return a.dev === d.id && a.tone !== 'info'; });
    var cook = d.cook || {}, link = d.link || {};
    var urgent = mine.filter(function (a) { return a.tone !== 'quiet'; });
    var status;
    if (urgent.length) status = urgent.length === 1 ? 'Needs you' : urgent.length + ' alerts';
    else if (cook.active && link.up === false) status = 'No signal';
    else if (cook.active) status = 'Cooking ' + (cook.started_at && now ? fmtDuration(now - cook.started_at) : '');
    else status = link.up ? 'On, not cooking' : 'Off';
    var tone = urgent.length ? urgent[0].tone : cook.active ? (link.up === false ? 'warn' : 'ok') : 'idle';
    var readings = (d.probes || []).map(function (p) {
      return { number: p.number, value: isNum(p.value) ? p.value : null };
    });
    return { tone: tone, status: status.trim(), readings: readings };
  }

  function signalQuality(rssi) {
    if (!isNum(rssi)) return null;
    if (rssi >= -80) return 'excellent';
    if (rssi >= -88) return 'good';
    if (rssi >= -93) return 'weak';
    return 'poor';
  }

  function endReasonText(reason) {
    if (!reason) return '';
    if (reason === 'manual') return 'ended by you';
    if (reason === 'auto') return 'ended by itself after a long silence';
    return 'ended (' + String(reason).replace(/_/g, ' ') + ')';
  }

  function sourceText(src) {
    if (src === 'ble') return 'Bluetooth';
    if (src === 'simulate') return 'Simulated cook (test mode)';
    if (src === 'replay') return 'Replay of a recorded capture';
    return String(src || 'unknown');
  }

  var BBQ = {
    fmtTemp: fmtTemp, fmtLimit: fmtLimit, fmtClock: fmtClock, fmtMMSS: fmtMMSS, fmtDuration: fmtDuration,
    fmtAgo: fmtAgo, fmtDay: fmtDay, parseTemp: parseTemp, rangeText: rangeText, sentence: sentence,
    errorFields: errorFields, buildProbeBody: buildProbeBody, splitSegments: splitSegments, buildPath: buildPath,
    niceStep: niceStep, yScaleDomain: yScaleDomain, chartDomain: chartDomain, spikeFree: spikeFree, timeTicks: timeTicks, mergeSamples: mergeSamples,
    filterSpan: filterSpan, nearestIndex: nearestIndex, trendRate: trendRate, trendWord: trendWord,
    fmtRate: fmtRate, probeStatus: probeStatus, gaugeModel: gaugeModel, probeSummary: probeSummary,
    deriveAlerts: deriveAlerts, verdict: verdict, signalQuality: signalQuality, endReasonText: endReasonText,
    sourceText: sourceText, fmtGrace: fmtGrace, anyCooking: anyCooking, deviceGlance: deviceGlance, presetSummary: presetSummary, sameAlert: sameAlert,
    findPreset: findPreset, presetNote: presetNote, buildPresetBody: buildPresetBody
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = BBQ;
  if (typeof document === 'undefined') return;

  // ---------- DOM / app ----------

  var $ = function (id) { return document.getElementById(id); };
  var state = null;
  var conn = { online: true, lastUpdate: null, lastAt: 0, sse: false };
  var es = null, esRetryTimer = null, pollTimer = null, toastTimer = null;
  var cards = [];
  var cooks = [];
  var live = { cookId: null, samples: [], loading: false };
  var view = { cookId: null, samples: [], loading: false, span: 0, follow: true, sig: '' };
  var alertSig = '', announced = {};
  var dialogProbe = null, dialogDev = null, endDev = null;
  var selDev = null, tabsSig = '';
  try { selDev = localStorage.getItem('bbq.device'); } catch (e) { /* private mode */ }
  var presetSig = null, confirmDeleteId = null, editingPresetId = null, newPresetId = null;

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function svg(tag, attrs, text) {
    var e = document.createElementNS(SVG_NS, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (text != null) e.textContent = text;
    return e;
  }

  function setText(node, text) { if (node.textContent !== text) node.textContent = text; }

  function toast(msg, isError) {
    var t = $('toast');
    t.textContent = msg;
    t.className = 'toast' + (isError ? ' toast-error' : '');
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.hidden = true; }, isError ? 6000 : 2500);
  }

  function request(url, opts) {
    var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, 10000) : null;
    opts = opts || {};
    if (ctrl) opts.signal = ctrl.signal;
    opts.cache = 'no-store';
    return fetch(url, opts).then(function (r) {
      clearTimeout(timer);
      return r.json().catch(function () { return null; }).then(function (data) {
        if (!r.ok) {
          var err = new Error((data && data.error) || ('The Pi answered with error ' + r.status));
          err.status = r.status;
          throw err;
        }
        return data;
      });
    }, function (e) {
      clearTimeout(timer);
      throw new Error(e && e.name === 'AbortError' ? 'The Pi took too long to answer.' : 'Can\u2019t reach the Pi.');
    });
  }

  function getJSON(url) { return request(url); }

  function send(method, url, body) {
    return request(url, {
      method: method,
      headers: { 'X-BBQ': '1', 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    });
  }

  function post(url, body) { return send('POST', url, body); }

  function action(url, body, okMsg) {
    return post(url, body).then(function (res) {
      if (okMsg) toast(okMsg);
      return refreshState().then(function () { return res; });
    }, function (err) {
      toast(sentence(err.message), true);
      throw err;
    });
  }

  function refreshState() {
    return getJSON('/api/state').then(receive, function () { checkStale(); });
  }

  function probeName(p) { return (p && p.name) || ('Probe ' + (p ? p.number : '')); }

  // ---------- Thermometers (devices) ----------

  function devices() { return (state && state.devices) || []; }
  function isMulti() { return devices().length > 1; }
  function devById(id) {
    var list = devices();
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }
  function curDev() { return devById(selDev) || devices()[0] || null; }
  function curProbes() { var d = curDev(); return (d && d.probes) || []; }
  function devProbe(devId, n) { var d = devById(devId); return d && d.probes ? d.probes[n - 1] : null; }
  function devPath(devId, rest) { return '/api/devices/' + encodeURIComponent(devId) + rest; }
  function activeCookId(d) { return d && d.cook && d.cook.active ? d.cook.id : null; }
  function allProbes() {
    var out = [];
    devices().forEach(function (d) { (d.probes || []).forEach(function (p) { out.push(p); }); });
    return out;
  }

  function selectDevice(id) {
    if (id === selDev && live.cookId === activeCookId(devById(id))) return;
    selDev = id;
    try { localStorage.setItem('bbq.device', id); } catch (e) { /* ignore */ }
    view.follow = true;
    view.cookId = null;
    view.samples = [];
    view.sig = '';
    onCookChanged(activeCookId(curDev()));
    render();
  }

  // ---------- Connection ----------

  function receive(s) {
    if (!s) return;
    conn.lastAt = Date.now();
    conn.lastUpdate = s.now;
    var wasOffline = !conn.online;
    conn.online = true;
    var first = !state;
    var prevCook = state ? activeCookId(curDev()) : null;
    var prevDev = state && curDev() ? curDev().id : null;
    state = s;
    if (!devById(selDev)) selDev = devices().length ? devices()[0].id : null;
    var curCook = activeCookId(curDev());
    if (curCook !== prevCook || selDev !== prevDev) onCookChanged(curCook);
    else if (first) loadCooks();
    render();
    if (wasOffline) { pollLive(); loadCooks(); }
  }

  var startedAt = Date.now();
  function checkStale() {
    if (conn.online && Date.now() - (conn.lastAt || startedAt) > STALE_AFTER_MS) {
      conn.online = false;
      render();
    }
  }

  function connectSse() {
    clearTimeout(esRetryTimer);
    if (es) es.close();
    if (typeof EventSource === 'undefined') return;
    es = new EventSource('/api/events');
    es.addEventListener('state', function (ev) {
      conn.sse = true;
      try { receive(JSON.parse(ev.data)); } catch (e) { /* ignore a malformed frame */ }
    });
    es.addEventListener('error', function () {
      conn.sse = false;
      if (es.readyState === 2) esRetryTimer = setTimeout(connectSse, 5000);
    });
  }

  // ---------- Rendering ----------

  function render() {
    var alerts = deriveAlerts(state, conn);
    document.body.classList.toggle('is-offline', !conn.online);
    renderBar(alerts);
    renderAlerts(alerts);
    if (!state) return;
    renderTabs(alerts);
    renderProbes();
    renderCook();
    renderDiag();
    renderPresetsIfChanged();
    renderChartIfChanged();
  }

  function renderBar(alerts) {
    var v = verdict(state, alerts);
    var bar = $('bar');
    bar.setAttribute('data-tone', v.tone);
    setText($('verdict-text'), v.text);
    var meta = [];
    if (state) {
      var d0 = curDev(), list = devices();
      if (!conn.online) meta.push('Last update ' + fmtClock(conn.lastUpdate || state.now));
      if (list.length > 1) {
        var cooking = list.filter(function (d) { return d.cook && d.cook.active; }).length;
        if (conn.online) meta.push('Live');
        meta.push(cooking + ' of ' + list.length + ' thermometers cooking');
      } else if (d0) {
        var c = d0.cook || {}, l = d0.link || {};
        if (conn.online) meta.push(l.up ? 'Live' : l.lost_contact ? 'No signal' : 'Waiting for signal');
        if (c.active && c.started_at) meta.push('cooking for ' + fmtDuration(state.now - c.started_at));
      }
      if (state.source && state.source !== 'ble') meta.push(state.source === 'simulate' ? 'simulated data' : 'replayed data');
    }
    setText($('bar-meta'), meta.join(', '));
    document.title = state ? (v.tone === 'ok' || v.tone === 'idle' ? 'BBQ' : '\u26a0 ' + v.text) : 'BBQ';
  }

  function renderAlerts(alerts) {
    var box = $('alerts');
    var sig = (conn.online ? 'on' : 'off') + '\n' + alerts.map(function (a) { return a.key + '|' + a.tone + '|' + a.title; }).join('\n');
    if (sig !== alertSig) {
      alertSig = sig;
      var focusedKey = document.activeElement && document.activeElement.getAttribute('data-alert-key');
      box.textContent = '';
      alerts.forEach(function (a) {
        var item = el('div', 'alert alert-' + a.tone);
        item.setAttribute('data-key', a.key);
        var text = el('div', 'alert-text');
        text.appendChild(el('p', 'alert-title', a.title));
        var d = el('p', 'alert-detail', a.detail);
        text.appendChild(d);
        item.appendChild(text);
        if (a.actions.length) {
          var row = el('div', 'alert-actions');
          a.actions.forEach(function (act, i) {
            var b = el('button', 'btn ' + (i === 0 ? 'btn-on-alert' : 'btn-on-alert-2'), act.label);
            b.type = 'button';
            b.setAttribute('data-alert-key', a.key + ':' + act.id);
            // Actions need the Pi; while it can't be reached they would only fail.
            b.disabled = !conn.online;
            b.addEventListener('click', function () { runAlertAction(act.id, a, b); });
            row.appendChild(b);
          });
          item.appendChild(row);
        }
        box.appendChild(item);
      });
      if (focusedKey) {
        var again = box.querySelector('[data-alert-key="' + focusedKey + '"]');
        if (again) again.focus();
      }
      // Announce new urgent alerts once to screen readers.
      var fresh = alerts.filter(function (a) { return a.tone !== 'info' && !announced[a.key]; });
      var now = {};
      alerts.forEach(function (a) { now[a.key] = true; });
      announced = now;
      if (fresh.length) $('announce').textContent = fresh.map(function (a) { return a.title + '.'; }).join(' ');
    } else {
      // Same alerts: only refresh their detail lines (countdowns, temperatures).
      alerts.forEach(function (a, i) {
        var d = box.children[i] && box.children[i].querySelector('.alert-detail');
        if (d) setText(d, a.detail);
      });
    }
  }

  function runAlertAction(id, a, btn) {
    if (id === 'end') { openEndDialog(a.dev, btn); return; }
    btn.disabled = true;
    var done = function () { btn.disabled = false; };
    if (id === 'ack') action(devPath(a.dev, '/probes/' + a.probe + '/ack'), {}, 'Acknowledged').then(done, done);
    else if (id === 'snooze') {
      action(devPath(a.dev, '/probes/' + a.probe + '/snooze'), {},
        'Snoozed for ' + ((state && state.rules && state.rules.snooze_minutes) || 5) + ' min').then(done, done);
    } else if (id === 'start') startCook(a.dev).then(done, done);
  }

  // The "all thermometers at a glance" strip; only shown with two or more.
  function renderTabs(alerts) {
    var nav = $('devtabs'), list = devices();
    var multi = list.length > 1;
    nav.hidden = !multi;
    $('dev-head').hidden = !multi;
    if (!multi) { tabsSig = ''; return; }
    var sig = list.map(function (d) { return d.id; }).join('|');
    if (sig !== tabsSig) {
      tabsSig = sig;
      nav.textContent = '';
      list.forEach(function (d) {
        var b = el('button', 'devtab');
        b.type = 'button';
        b.setAttribute('data-dev', d.id);
        var top = el('span', 'devtab-top');
        top.appendChild(el('span', 'devtab-name'));
        top.appendChild(el('span', 'devtab-status'));
        b.appendChild(top);
        var row = el('span', 'devtab-readings');
        for (var i = 1; i <= PROBE_COUNT; i++) row.appendChild(el('span', 'devtab-reading p' + i));
        b.appendChild(row);
        b.addEventListener('click', function () { selectDevice(d.id); });
        nav.appendChild(b);
      });
    }
    var cur = curDev();
    list.forEach(function (d, i) {
      var b = nav.children[i];
      var g = deviceGlance(d, alerts, state.now);
      b.setAttribute('aria-pressed', cur && cur.id === d.id ? 'true' : 'false');
      b.setAttribute('data-tone', g.tone);
      setText(b.querySelector('.devtab-name'), d.name);
      setText(b.querySelector('.devtab-status'), g.status);
      var cells = b.querySelectorAll('.devtab-reading');
      var aria = [];
      g.readings.forEach(function (r, j) {
        if (!cells[j]) return;
        setText(cells[j], r.value == null ? '\u2013' : fmtTemp(r.value, 0) + '\u00b0');
        cells[j].classList.toggle('is-empty', r.value == null);
        var p = d.probes[j];
        if (r.value != null) aria.push(probeName(p) + ' ' + fmtTemp(r.value) + ' degrees');
      });
      // Last-known numbers must not look current once the thermometer has gone quiet.
      var old = !!(d.link && d.link.up === false) && aria.length > 0;
      b.classList.toggle('is-stale', old);
      b.setAttribute('aria-label', d.name + ', ' + g.status +
        (aria.length ? ', ' + (old ? 'old readings: ' : '') + aria.join(', ') : ''));
    });
    if (cur) {
      setText($('dev-name'), cur.name);
      var l = cur.link || {};
      setText($('dev-link'), !conn.online ? 'Last update ' + fmtClock(conn.lastUpdate || state.now)
        : l.up ? 'Live' + (isNum(l.rssi) ? ', signal ' + signalQuality(l.rssi) : '')
          : l.lost_contact ? 'Lost contact' : isNum(l.silence_seconds) ? 'No signal for ' + fmtDuration(l.silence_seconds) : 'Not heard yet');
    }
  }

  function buildCards() {
    var root = $('probes');
    root.textContent = '';
    cards = [];
    for (var i = 1; i <= PROBE_COUNT; i++) {
      (function (n) {
        var card = el('article', 'probe p' + n);
        card.setAttribute('aria-labelledby', 'probe-name-' + n);
        // Socket number as on the thermometer: renamed probes would otherwise hide which socket they are in.
        var socket = el('span', 'probe-socket', String(n));
        socket.setAttribute('aria-hidden', 'true');
        var name = el('h3', 'probe-name', 'Probe ' + n);
        name.id = 'probe-name-' + n;
        var setup = el('button', 'btn btn-quiet probe-setup', 'Set up');
        setup.type = 'button';

        var reading = el('div', 'probe-reading');
        var value = el('p', 'probe-value');
        var num = el('span', 'num', '--');
        var unit = el('span', 'unit', '°C');
        value.appendChild(num);
        value.appendChild(unit);
        var chipWrap = el('div', 'chip-wrap');
        var chip = el('span', 'chip');
        var rate = el('span', 'rate');
        chipWrap.appendChild(chip);
        chipWrap.appendChild(rate);
        reading.appendChild(value);
        reading.appendChild(chipWrap);

        var gauge = el('div', 'gauge');
        gauge.setAttribute('aria-hidden', 'true');
        var band = el('span', 'gauge-band');
        var fill = el('span', 'gauge-fill');
        var mark = el('span', 'gauge-mark');
        var needle = el('span', 'gauge-needle');
        gauge.appendChild(band); gauge.appendChild(fill); gauge.appendChild(mark); gauge.appendChild(needle);

        var summary = el('p', 'probe-summary');
        var source = el('p', 'probe-source');

        card.appendChild(socket);
        card.appendChild(name);
        card.appendChild(setup);
        card.appendChild(reading);
        card.appendChild(gauge);
        card.appendChild(summary);
        card.appendChild(source);
        root.appendChild(card);

        setup.addEventListener('click', function () { var d = curDev(); if (d) openProbeDialog(d.id, n, setup); });
        cards.push({ card: card, name: name, setup: setup, num: num, unit: unit, chip: chip, rate: rate,
          gauge: gauge, band: band, fill: fill, mark: mark, needle: needle, summary: summary, source: source });
      })(i);
    }
  }

  function liveRate(n) {
    var d = curDev();
    if (!d || activeCookId(d) == null || live.cookId !== activeCookId(d)) return null;
    var last = live.samples.length ? live.samples[live.samples.length - 1][0] : null;
    if (last == null || state.now - last > 120) return null;
    return trendRate(live.samples, n, TREND_WINDOW);
  }

  function renderProbes() {
    var d = curDev();
    var stale = !conn.online || !(d && d.link && d.link.up);
    $('probes').hidden = !d;
    // Live probes get full cards; empty sockets shrink to slim slots (wide screens) or short rows (phones),
    // keeping the physical socket order 1-4.
    var plist = curProbes().slice(0, PROBE_COUNT);
    var liveCount = plist.filter(function (p) { return isNum(p.value); }).length;
    var root = $('probes');
    root.setAttribute('data-live', String(liveCount));
    root.style.setProperty('--probe-cols', liveCount ? plist.map(function (p) {
      return isNum(p.value) ? 'minmax(0, 1fr)' : 'minmax(9rem, 11rem)';
    }).join(' ') : '');
    plist.forEach(function (p, i) {
      var c = cards[i];
      if (!c) return;
      var rate = liveRate(p.number);
      var st = probeStatus(p, rate);
      var name = probeName(p);
      var plugged = isNum(p.value);
      setText(c.name, name);
      c.setup.setAttribute('aria-label', 'Set up ' + name);
      setText(c.num, plugged ? fmtTemp(p.value) : '');
      c.unit.hidden = !plugged;
      c.card.setAttribute('data-tone', st.tone);
      c.card.classList.toggle('is-unplugged', !plugged);
      c.card.classList.toggle('is-stale', stale);
      setText(c.chip, st.text);
      c.chip.hidden = !st.text;
      c.chip.className = 'chip chip-' + st.tone;
      setText(c.rate, plugged && !stale && isNum(rate) && Math.abs(rate) >= 0.05 ? fmtRate(rate) : '');
      setText(c.summary, plugged || p.mode !== 'off' ? probeSummary(p) : '');
      c.card.classList.toggle('no-summary', !plugged && p.mode === 'off');
      var note = presetNote(p, state.presets);
      setText(c.source, note);
      c.source.hidden = !note;

      var g = plugged ? gaugeModel(p) : null;
      c.gauge.hidden = !g;
      if (g) {
        c.gauge.setAttribute('data-kind', g.kind);
        if (g.kind === 'target') {
          c.fill.style.width = (g.fill * 100).toFixed(1) + '%';
          c.mark.style.left = (g.mark * 100).toFixed(1) + '%';
          c.band.style.left = c.band.style.width = '';
          c.needle.style.left = '';
        } else {
          c.band.style.left = (g.band[0] * 100).toFixed(1) + '%';
          c.band.style.width = ((g.band[1] - g.band[0]) * 100).toFixed(1) + '%';
          c.needle.style.left = (g.needle * 100).toFixed(1) + '%';
          c.fill.style.width = '';
          c.mark.style.left = '';
        }
      }
    });
    if (dialogProbe != null && $('probe-dialog').open) renderDialogNow();
  }

  function renderCook() {
    var d = curDev();
    $('cook-block').hidden = !d;
    if (!d) return;
    setText($('cook-title'), isMulti() ? 'Cook on ' + d.name : 'Cook');
    var c = d.cook || {}, rules = state.rules || {};
    $('btn-start').hidden = !!c.active;
    $('btn-end').hidden = !c.active;
    if (c.active) {
      setText($('cook-text'), c.started_at
        ? 'Cooking since ' + fmtClock(c.started_at) + ' (' + fmtDuration(state.now - c.started_at) + ').'
        : 'Cooking.');
      setText($('cook-hint'), 'End the cook when the food is off, so the thermometer going quiet doesn\u2019t alert you.');
    } else {
      setText($('cook-text'), 'Not cooking. Alerts are off.');
      setText($('cook-hint'), c.auto_start_blocked
        ? 'The next cook starts by itself once the thermometer has been off for ' + (rules.new_cook_gap_minutes || 30) +
          ' min, or press Start cook now.'
        : 'A cook starts by itself when a probe is plugged in. You can also start one now.');
    }
  }

  var diagSig = '';

  function renderDiag() {
    var rowsOut = [];
    var diagRow = function (_, term, desc, tone) { rowsOut.push([term, desc, tone || '']); };
    var frag = null;
    var s = state, n = s.notify || {}, hc = s.healthchecks || {}, r = s.rules || {};
    var multi = isMulti();
    devices().forEach(function (d) {
      var l = d.link || {};
      var q = signalQuality(l.rssi);
      var pre = multi ? d.name + ': ' : '';
      diagRow(frag, pre + 'Signal', isNum(l.rssi) ? l.rssi + ' dBm, ' + q : 'No reading yet',
        q === 'poor' || q === 'weak' ? 'warn' : null);
      diagRow(frag, pre + 'Last reading', isNum(l.silence_seconds) ? fmtAgo(l.silence_seconds) : 'None yet',
        l.up ? null : 'warn');
      diagRow(frag, multi ? d.name + ': Address' : 'Thermometer', (multi ? '' : d.name + ', ') + (d.address || 'unknown address'));
    });
    if (!devices().length) {
      diagRow(frag, 'Thermometers', s.auto_lock !== false ? 'None heard yet. The first one heard is used.'
        : 'None set up in config.toml', 'warn');
    }
    (s.unknown_devices || []).forEach(function (u) {
      diagRow(frag, 'Other thermometer nearby', u.address +
        (isNum(u.rssi) ? ', ' + u.rssi + ' dBm' : '') + (isNum(u.seen_ago) ? ', heard ' + fmtAgo(u.seen_ago) : '') +
        (s.auto_lock !== false ? '. To use it as well, list both thermometers under [[thermometers]] in config.toml.'
          : '. To use it, add it to [[thermometers]] in config.toml.'));
    });
    var radio = s.radio || {};
    if (s.source === 'ble') {
      diagRow(frag, 'Bluetooth on the Pi', radio.ok === false ? 'Not working' + (radio.error ? ': ' + radio.error : '')
        : radio.ok ? 'Listening' : 'Starting', radio.ok === false ? 'warn' : null);
    }
    diagRow(frag, 'Data source', sourceText(s.source));
    var notifyText;
    if (!n.enabled) notifyText = 'Not set up. Add an ntfy topic to config.toml.';
    else if (n.failing) notifyText = 'Failing' + (n.last_error ? ': ' + n.last_error : '');
    else notifyText = n.last_success ? 'Working, last sent ' + fmtDay(n.last_success, s.now) : 'Set up, nothing sent yet';
    if (n.enabled && n.pending) notifyText += ' (' + n.pending + ' waiting to send)';
    diagRow(frag, 'Phone notifications', notifyText, !n.enabled || n.failing ? 'warn' : null);
    var hcText;
    if (!hc.enabled) hcText = 'Not set up';
    else if (!hc.active) hcText = 'Paused (only runs during a cook)';
    else if (hc.last_ping_ok === false) hcText = 'Failing' + (hc.last_error ? ': ' + hc.last_error : '');
    else if (hc.last_ping_ok) hcText = 'Pinging, last ping OK';
    else hcText = 'Starting';
    diagRow(frag, 'Pi watchdog', hcText, hc.enabled && hc.last_ping_ok === false ? 'warn' : null);
    diagRow(frag, 'Address for your phone', s.public_url || 'Not set');
    diagRow(frag, 'Alert timing',
      'Target alerts repeat every ' + (r.repeat_minutes || 2) + ' min; snooze lasts ' + (r.snooze_minutes || 5) +
      ' min; range alerts after ' + fmtGrace(r.range_grace_seconds) + ' outside; lost contact after ' +
      (r.lost_contact_minutes || 5) + ' min.');
    // Only rebuild if something changed, so text selection is not lost every second.
    var sig = JSON.stringify(rowsOut);
    if (sig === diagSig) return;
    diagSig = sig;
    var dl = $('diag-list');
    dl.textContent = '';
    rowsOut.forEach(function (row) {
      var item = el('div', 'diag-row');
      item.appendChild(el('dt', null, row[0]));
      item.appendChild(el('dd', row[2] ? 'tone-' + row[2] : null, row[1]));
      dl.appendChild(item);
    });
  }

  // ---------- Dialogs (shared) ----------

  function openModal(d, opener) {
    d._opener = opener || document.activeElement || null;
    if (typeof d.showModal === 'function') { if (!d.open) d.showModal(); } else d.setAttribute('open', '');
    document.documentElement.classList.add('modal-open');
  }

  function closeModal(d) {
    if (typeof d.close === 'function' && d.open) d.close();
    else if (d.hasAttribute('open')) { d.removeAttribute('open'); onModalClosed(d); }
  }

  function onModalClosed(d) {
    if (!document.querySelector('dialog[open]')) document.documentElement.classList.remove('modal-open');
    if (d.id === 'probe-dialog') dialogProbe = null;
    if (d.id === 'presets-dialog') confirmDeleteId = null;
    var opener = d._opener;
    d._opener = null;
    if (opener && document.contains(opener) && !opener.disabled) quietFocus(opener);
  }

  // Return focus to a control without leaving a focus ring when the person was using a mouse or finger.
  var lastPointer = false;
  function quietFocus(node) {
    if (lastPointer) {
      node.setAttribute('data-quiet-focus', '');
      var clear = function () { node.removeAttribute('data-quiet-focus'); node.removeEventListener('blur', clear); };
      node.addEventListener('blur', clear);
    }
    try { node.focus({ preventScroll: true, focusVisible: !lastPointer }); } catch (e) { node.focus(); }
  }

  var FIELD_IDS = {
    pd: { name: 'pd-name', target: 'pd-target-input', low: 'pd-low', high: 'pd-high' },
    pe: { name: 'pe-name', target: 'pe-target-input', low: 'pe-low', high: 'pe-high' }
  };

  function clearFieldErrors(prefix) {
    var map = FIELD_IDS[prefix];
    for (var k in map) $(map[k]).removeAttribute('aria-invalid');
    setText($(prefix + '-error'), '');
  }

  function showFormError(prefix, msg, fields) {
    var map = FIELD_IDS[prefix];
    setText($(prefix + '-error'), sentence(msg));
    var first = null;
    (fields || []).forEach(function (f) {
      var input = map[f] && $(map[f]);
      if (!input) return;
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-errormessage', prefix + '-error');
      if (!first && !input.closest('[hidden]')) first = input;
    });
    if (first) first.focus();
  }

  function checkedValue(name, fallback) {
    var r = document.querySelector('input[name="' + name + '"]:checked');
    return r ? r.value : fallback;
  }

  function setChecked(name, value) {
    Array.prototype.forEach.call(document.querySelectorAll('input[name="' + name + '"]'), function (r) {
      r.checked = r.value === value;
    });
  }

  // ---------- Probe settings dialog ----------

  function selectedMode() { return checkedValue('mode', 'off'); }

  function showModeFields() {
    var m = selectedMode();
    $('pd-target').hidden = m !== 'target';
    $('pd-range').hidden = m !== 'range';
    $('pd-save-preset').hidden = m === 'off';
  }

  function renderDialogNow() {
    var p = devProbe(dialogDev, dialogProbe);
    if (!p) return;
    setText($('pd-now'), (isNum(p.value) ? 'Now ' + fmtTemp(p.value) + '\u00a0°C' : 'Unplugged') +
      (presetNote(p, state.presets) ? '. ' + presetNote(p, state.presets) : ''));
  }

  function renderPresetPicker() {
    var ul = $('pd-presets');
    ul.textContent = '';
    var presets = (state && state.presets) || [];
    var p = dialogProbe != null ? devProbe(dialogDev, dialogProbe) : null;
    if (!presets.length) {
      ul.appendChild(el('li', 'empty', 'No presets yet. Use Manage presets to make one.'));
      return;
    }
    presets.forEach(function (pr) {
      var li = el('li');
      var b = el('button', 'preset-btn');
      b.type = 'button';
      b.setAttribute('data-preset-id', pr.id);
      b.appendChild(el('span', 'preset-name', pr.name));
      b.appendChild(el('span', 'preset-values', presetSummary(pr)));
      if (p && p.preset_id === pr.id && sameAlert(p, pr)) {
        b.setAttribute('aria-current', 'true');
        b.appendChild(el('span', 'preset-inuse', 'In use'));
      }
      b.addEventListener('click', function () { applyPreset(pr, b); });
      li.appendChild(b);
      ul.appendChild(li);
    });
  }

  function applyPreset(pr, btn) {
    var n = dialogProbe, dev = dialogDev;
    if (n == null) return;
    var rename = $('pd-rename').checked;
    var before = probeName(devProbe(dev, n));
    clearFieldErrors('pd');
    btn.disabled = true;
    post(devPath(dev, '/probes/' + n + '/preset'), { preset_id: pr.id, rename: rename }).then(function () {
      btn.disabled = false;
      closeModal($('probe-dialog'));
      toast((rename ? pr.name : before) + ': ' + presetSummary(pr).toLowerCase());
      return refreshState();
    }, function (err) {
      btn.disabled = false;
      showFormError('pd', err.message, []);
    });
  }

  function openProbeDialog(devId, n, opener) {
    var p = devProbe(devId, n);
    if (!p) return;
    dialogDev = devId;
    dialogProbe = n;
    clearFieldErrors('pd');
    setText($('pd-title'), 'Probe ' + n + (isMulti() ? ' on ' + devById(devId).name : ''));
    $('pd-name').value = p.name || ('Probe ' + n);
    setChecked('mode', p.mode || 'off');
    $('pd-target-input').value = fmtLimit(p.target);
    $('pd-low').value = fmtLimit(p.low);
    $('pd-high').value = fmtLimit(p.high);
    $('pd-rename').checked = true;
    var r = state.rules || {};
    setText($('pd-target-help'), 'Your phone gets an alert when it reaches this, repeated every ' +
      (r.repeat_minutes || 2) + ' min until you acknowledge or snooze it.');
    setText($('pd-range-help'), 'Your phone gets an alert if it stays outside this range for ' +
      fmtGrace(r.range_grace_seconds) + '. Leave one box empty to watch only one side.');
    showModeFields();
    renderDialogNow();
    renderPresetPicker();
    $('pd-save').disabled = false;
    openModal($('probe-dialog'), opener);
    var first = $('pd-presets').querySelector('button') || document.querySelector('#probe-form input[name="mode"]:checked');
    if (first) first.focus();
    $('probe-dialog').scrollTop = 0;
  }

  function submitProbeForm(ev) {
    ev.preventDefault();
    if (dialogProbe == null || !state) return;
    clearFieldErrors('pd');
    var p = devProbe(dialogDev, dialogProbe);
    if (!p) { closeModal($('probe-dialog')); return; }
    var res = buildProbeBody({
      name: $('pd-name').value, mode: selectedMode(), target: $('pd-target-input').value,
      low: $('pd-low').value, high: $('pd-high').value
    }, p);
    if (res.error) { showFormError('pd', res.error, res.fields); return; }
    if (!res.body) { closeModal($('probe-dialog')); return; }
    var n = dialogProbe, dev = dialogDev;
    var save = $('pd-save');
    save.disabled = true;
    setText(save, 'Saving\u2026');
    post(devPath(dev, '/probes/' + n), res.body).then(function () {
      save.disabled = false;
      setText(save, 'Save');
      closeModal($('probe-dialog'));
      toast('Saved ' + (res.body.name || probeName(p)));
      return refreshState();
    }, function (err) {
      save.disabled = false;
      setText(save, 'Save');
      showFormError('pd', err.message, errorFields(err.message));
    });
  }

  // ---------- Presets: manage list and editor ----------

  function renderPresetsIfChanged() {
    var sig = JSON.stringify(state.presets || []) + '|' + JSON.stringify(allProbes().map(function (p) {
      return [p.preset_id, p.mode, p.target, p.low, p.high];
    }));
    if (sig === presetSig) return;
    presetSig = sig;
    if ($('probe-dialog').open) renderPresetPicker();
    if ($('presets-dialog').open) renderPresetList();
  }

  function probesUsing(id) {
    return allProbes().filter(function (p) { return p.preset_id === id; });
  }

  function renderPresetList() {
    var ul = $('pm-list');
    var focusedKey = document.activeElement && document.activeElement.getAttribute('data-pm-key');
    ul.textContent = '';
    var presets = (state && state.presets) || [];
    if (!presets.length) ul.appendChild(el('li', 'empty', 'No presets yet. Make one with New preset.'));
    presets.forEach(function (pr) {
      var li = el('li', 'preset-row' + (pr.id === newPresetId ? ' is-new' : ''));
      var main = el('div', 'preset-row-main');
      main.appendChild(el('p', 'preset-name', pr.name));
      main.appendChild(el('p', 'preset-values', presetSummary(pr)));
      li.appendChild(main);
      var row = el('div', 'preset-row-actions');
      var mk = function (label, key, cls, fn, aria) {
        var b = el('button', 'btn ' + (cls || 'btn-quiet'), label);
        b.type = 'button';
        b.setAttribute('data-pm-key', pr.id + ':' + key);
        if (aria) b.setAttribute('aria-label', aria);
        b.addEventListener('click', function () { fn(b); });
        row.appendChild(b);
        return b;
      };
      if (confirmDeleteId === pr.id) {
        var using = probesUsing(pr.id).length;
        var q = el('p', 'preset-confirm', 'Delete ' + pr.name + '?' +
          (using ? ' Probes using it keep their current settings.' : ''));
        li.appendChild(q);
        mk('Keep', 'keep', 'btn', function () { confirmDeleteId = null; renderPresetList(); focusKey(pr.id + ':delete'); });
        mk('Delete', 'confirm', 'btn-danger', function (b) { deletePreset(pr, b); });
      } else {
        mk('Edit', 'edit', null, function (b) { openPresetEditor(pr, null, b); }, 'Edit ' + pr.name);
        mk('Duplicate', 'dup', null, function (b) { duplicatePreset(pr, b); }, 'Duplicate ' + pr.name);
        mk('Delete', 'delete', 'btn-quiet btn-quiet-danger', function () {
          confirmDeleteId = pr.id; renderPresetList(); focusKey(pr.id + ':keep');
        }, 'Delete ' + pr.name);
      }
      li.appendChild(row);
      ul.appendChild(li);
    });
    if (focusedKey) focusKey(focusedKey);
  }

  function focusKey(key) {
    var b = $('pm-list').querySelector('[data-pm-key="' + key + '"]');
    if (b) b.focus();
  }

  function presetsChanged() {
    presetSig = null;
    return refreshState();
  }

  function deletePreset(pr, btn) {
    btn.disabled = true;
    send('DELETE', '/api/presets/' + encodeURIComponent(pr.id), {}).then(function () {
      confirmDeleteId = null;
      toast('Deleted ' + pr.name);
      return presetsChanged().then(function () { $('pm-new').focus(); });
    }, function (err) {
      btn.disabled = false;
      toast(sentence(err.message), true);
    });
  }

  function duplicatePreset(pr, btn) {
    btn.disabled = true;
    post('/api/presets/' + encodeURIComponent(pr.id) + '/duplicate', {}).then(function (res) {
      newPresetId = res && res.preset ? res.preset.id : null;
      toast('Made ' + (res && res.preset ? res.preset.name : 'a copy'));
      return presetsChanged().then(function () { if (newPresetId) focusKey(newPresetId + ':edit'); });
    }, function (err) {
      btn.disabled = false;
      toast(sentence(err.message), true);
    });
  }

  function openPresetsDialog(opener) {
    confirmDeleteId = null;
    newPresetId = null;
    renderPresetList();
    openModal($('presets-dialog'), opener);
    $('pm-new').focus();
  }

  function showPresetModeFields() {
    var m = checkedValue('pe-mode', 'target');
    $('pe-target').hidden = m !== 'target';
    $('pe-range').hidden = m !== 'range';
  }

  // preset: existing preset to edit, or null for a new one. prefill: values for a new one.
  function openPresetEditor(preset, prefill, opener) {
    editingPresetId = preset ? preset.id : null;
    var v = preset || prefill || { name: '', mode: 'target', target: null, low: null, high: null };
    clearFieldErrors('pe');
    setText($('pe-title'), preset ? 'Edit ' + preset.name : 'New preset');
    $('pe-name').value = v.name || '';
    setChecked('pe-mode', v.mode === 'range' ? 'range' : 'target');
    $('pe-target-input').value = fmtLimit(v.target);
    $('pe-low').value = fmtLimit(v.low);
    $('pe-high').value = fmtLimit(v.high);
    $('pe-save').disabled = false;
    showPresetModeFields();
    openModal($('preset-dialog'), opener);
    $('pe-name').focus();
  }

  function submitPresetForm(ev) {
    ev.preventDefault();
    clearFieldErrors('pe');
    var res = buildPresetBody({
      name: $('pe-name').value, mode: checkedValue('pe-mode', 'target'),
      target: $('pe-target-input').value, low: $('pe-low').value, high: $('pe-high').value
    });
    if (res.error) { showFormError('pe', res.error, res.fields); return; }
    var id = editingPresetId;
    var url = id ? '/api/presets/' + encodeURIComponent(id) : '/api/presets';
    var save = $('pe-save');
    save.disabled = true;
    post(url, res.body).then(function (out) {
      save.disabled = false;
      newPresetId = out && out.preset ? out.preset.id : null;
      closeModal($('preset-dialog'));
      toast((id ? 'Saved ' : 'Created ') + res.body.name);
      return presetsChanged();
    }, function (err) {
      save.disabled = false;
      showFormError('pe', err.message, errorFields(err.message));
    });
  }

  // "Save these values as a new preset" from the probe dialog.
  function saveProbeFormAsPreset() {
    clearFieldErrors('pd');
    var mode = selectedMode();
    var draft = buildPresetBody({
      name: 'x', mode: mode, target: $('pd-target-input').value, low: $('pd-low').value, high: $('pd-high').value
    });
    if (draft.error) { showFormError('pd', draft.error, draft.fields); return; }
    var name = $('pd-name').value.trim();
    if (/^probe \d$/i.test(name)) name = '';
    draft.body.name = name;
    openPresetEditor(null, draft.body, $('pd-save-preset'));
  }

  // ---------- Cook start / end ----------

  function startCook(devId) {
    var d = devById(devId);
    return action(devPath(devId, '/cook/start'), {}, 'Cook started' + (isMulti() && d ? ' on ' + d.name : '')).then(function () {
      if (devId !== selDev) selectDevice(devId);
      view.follow = true;
      loadCooks();
    }, function () {});
  }

  function openEndDialog(devId, opener) {
    var d = devById(devId);
    if (!d) return;
    endDev = devId;
    setText($('end-title'), isMulti() ? 'End the cook on ' + d.name + '?' : 'End this cook?');
    var r = (state && state.rules) || {};
    setText($('end-text'), 'Alerts stop and this cook moves to Past cooks. A new cook won\u2019t start by itself until ' +
      'the thermometer has been off for ' + (r.new_cook_gap_minutes || 30) + ' min, unless you press Start cook.');
    openModal($('end-dialog'), opener);
    $('end-cancel').focus();
  }

  // ---------- Live samples, chart data ----------

  function onCookChanged(cookId) {
    live.cookId = cookId;
    live.samples = [];
    if (cookId != null) loadLive();
    if (view.follow) {
      if (cookId != null) { view.cookId = cookId; view.samples = live.samples; view.loading = true; }
      // When the cook ends, keep showing it.
    }
    loadCooks();
    renderChart();
  }

  function loadLive() {
    var id = live.cookId;
    live.loading = true;
    return getJSON('/api/cooks/' + id + '/samples').then(function (d) {
      if (live.cookId !== id) return;
      live.loading = false;
      live.samples = (d && d.samples) || [];
      if (view.follow && view.cookId === id) { view.samples = live.samples; view.loading = false; }
      renderChart();
      if (state) renderProbes();
    }, function () { live.loading = false; });
  }

  function pollLive() {
    if (live.cookId == null) return;
    if (live.loading) return;
    if (!live.samples.length) { loadLive(); return; }
    var id = live.cookId, last = live.samples[live.samples.length - 1][0];
    getJSON('/api/cooks/' + id + '/samples?since=' + encodeURIComponent(last)).then(function (d) {
      if (live.cookId !== id || !d || !d.samples || !d.samples.length) return;
      mergeSamples(live.samples, d.samples);
      if (view.cookId === id) renderChart();
      if (state) renderProbes();
    }, function () {});
  }

  function viewCook(id) {
    var isLive = live.cookId === id;
    view.follow = isLive;
    view.cookId = id;
    if (isLive) {
      view.samples = live.samples;
      view.loading = live.loading;
      renderChart();
      renderHistory();
      return;
    }
    view.samples = [];
    view.loading = true;
    renderChart();
    renderHistory();
    getJSON('/api/cooks/' + id + '/samples').then(function (d) {
      if (view.cookId !== id) return;
      view.samples = (d && d.samples) || [];
      view.loading = false;
      renderChart();
    }, function (err) {
      view.loading = false;
      renderChart();
      toast('Couldn\u2019t load that cook. ' + sentence(err.message), true);
    });
  }

  // Re-draw the chart when probe names or alert settings change (bands and target lines).
  function renderChartIfChanged() {
    var sig = selDev + '#' + curProbes().map(function (p) {
      return [p.name, p.mode, p.target, p.low, p.high, isNum(p.value)].join('/');
    }).join('|');
    if (sig !== view.sig) { view.sig = sig; renderChart(); }
  }

  function viewedCook() {
    for (var i = 0; i < cooks.length; i++) if (cooks[i].id === view.cookId) return cooks[i];
    return null;
  }

  // ---------- Chart ----------

  var chartGeom = null, chartSize = [0, 0];

  // Probes (names, alert settings) for the cook on the chart: from the thermometer that recorded it.
  function chartProbes() {
    var c = viewedCook();
    var d = c && c.device_id ? devById(c.device_id) : curDev();
    return (d && d.probes) || [];
  }

  function renderChart() {
    var box = $('chart'), legend = $('legend');
    var isLive = view.cookId != null && view.cookId === live.cookId;
    var probes = chartProbes();
    var c = viewedCook();
    var now = state ? state.now : Date.now() / 1000;
    var cd = curDev();
    var onName = isMulti() ? (c && c.device_name ? c.device_name : cd ? cd.name : '') : '';

    setText($('chart-title'), (isLive ? 'This cook' : view.cookId != null ? 'Past cook' : 'Chart') +
      (onName && view.cookId != null ? ' on ' + onName : ''));
    var sub = '';
    if (view.cookId != null) {
      var started = c ? c.started_at : (isLive && cd && cd.cook.started_at);
      if (started) sub = fmtDay(started, now) + (c && c.ended_at ? ', ' + fmtDuration(c.ended_at - started) : '');
      if (!isLive) sub += sub ? '. Alert lines only show for the current cook.' : '';
    }
    setText($('chart-sub'), sub);
    $('btn-live').hidden = isLive || live.cookId == null;
    var csv = $('chart-csv');
    csv.hidden = view.cookId == null;
    if (view.cookId != null) {
      csv.href = '/api/cooks/' + encodeURIComponent(view.cookId) + '/csv';
      csv.setAttribute('download', 'cook-' + view.cookId + '.csv');
    }

    box.textContent = '';
    legend.textContent = '';
    chartGeom = null;
    var rows0 = view.samples;
    if (view.cookId == null || view.loading || !rows0.length) {
      var msg = view.loading ? 'Loading the chart\u2026'
        : view.cookId == null ? 'No cooks yet. The chart appears once a cook starts.'
          : 'Waiting for the first readings.';
      box.appendChild(el('p', 'chart-empty', msg));
      setText($('readout'), '');
      return;
    }

    var endTs = rows0[rows0.length - 1][0];
    if (isLive && state && state.now > endTs) endTs = state.now;
    var rows = filterSpan(rows0, view.span, endTs);
    if (!rows.length) rows = rows0.slice(-1);
    var t0 = view.span ? Math.max(endTs - view.span, rows0[0][0]) : rows0[0][0];
    var t1 = Math.max(endTs, t0 + 120);

    // The SVG fills the chart box, whose size the stylesheet sets (a share of the screen, or the
    // height beside the side column on wide screens).
    var W = Math.max(260, Math.floor(box.clientWidth || 320));
    var H = Math.max(200, Math.floor(box.clientHeight || 300));
    chartSize = [W, H];
    var m = { l: 40, r: 40, t: 12, b: 26 };
    var pw = W - m.l - m.r, ph = H - m.t - m.b;

    var vals = [], keep = [];
    var present = [false, false, false, false];
    var latest = [null, null, null, null];
    var series = [[], [], [], []];
    rows.forEach(function (r) {
      for (var k = 1; k <= PROBE_COUNT; k++) {
        if (isNum(r[k])) { series[k - 1].push(r[k]); present[k - 1] = true; latest[k - 1] = r[k]; }
      }
    });
    series.forEach(function (sv) { vals = vals.concat(spikeFree(sv)); });
    latest.forEach(function (v) { if (v != null) keep.push(v); });
    // Alert lines only for probes that are on the chart, so an empty socket's settings can't stretch the axis.
    var guides = [];
    if (isLive) probes.forEach(function (p, i) {
      if (!present[i]) return;
      if (p.mode === 'target' && isNum(p.target)) { guides.push({ i: i, kind: 'target', v: p.target }); keep.push(p.target); }
      if (p.mode === 'range') {
        if (isNum(p.low)) keep.push(p.low);
        if (isNum(p.high)) keep.push(p.high);
        if (isNum(p.low) || isNum(p.high)) guides.push({ i: i, kind: 'range', low: p.low, high: p.high });
      }
    });
    var dom = chartDomain(vals, keep, { maxTicks: Math.max(3, Math.floor(ph / 44)) });
    var sx = function (t) { return m.l + (t - t0) / (t1 - t0) * pw; };
    var sy = function (v) { return m.t + (1 - (v - dom.min) / (dom.max - dom.min)) * ph; };

    var root = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'img',
      'aria-label': 'Temperature chart, ' + fmtClock(t0) + ' to ' + fmtClock(t1) });

    // Range bands first, so lines draw over them.
    guides.forEach(function (g) {
      if (g.kind !== 'range') return;
      var yTop = sy(isNum(g.high) ? g.high : dom.max), yBot = sy(isNum(g.low) ? g.low : dom.min);
      root.appendChild(svg('rect', { 'class': 'band p' + (g.i + 1), x: m.l, width: pw,
        y: yTop.toFixed(1), height: Math.max(0, yBot - yTop).toFixed(1) }));
      if (isNum(g.high)) root.appendChild(svg('line', { 'class': 'band-edge p' + (g.i + 1), x1: m.l, x2: m.l + pw, y1: yTop.toFixed(1), y2: yTop.toFixed(1) }));
      if (isNum(g.low)) root.appendChild(svg('line', { 'class': 'band-edge p' + (g.i + 1), x1: m.l, x2: m.l + pw, y1: yBot.toFixed(1), y2: yBot.toFixed(1) }));
    });

    dom.ticks.forEach(function (v) {
      var y = sy(v).toFixed(1);
      root.appendChild(svg('line', { 'class': 'grid', x1: m.l, x2: m.l + pw, y1: y, y2: y }));
      root.appendChild(svg('text', { 'class': 'axis', x: m.l - 6, y: +y + 4, 'text-anchor': 'end' },
        String(Math.round(v * 10) / 10)));
    });
    timeTicks(t0, t1, Math.max(2, Math.floor(pw / 72))).forEach(function (t) {
      var x = sx(t).toFixed(1);
      root.appendChild(svg('line', { 'class': 'grid grid-v', x1: x, x2: x, y1: m.t, y2: m.t + ph }));
      root.appendChild(svg('text', { 'class': 'axis', x: x, y: H - 7, 'text-anchor': 'middle' }, fmtClock(t)));
    });

    var labels = [];
    guides.forEach(function (g) {
      if (g.kind !== 'target') return;
      var y = sy(g.v);
      root.appendChild(svg('line', { 'class': 'target-line p' + (g.i + 1), x1: m.l, x2: m.l + pw, y1: y.toFixed(1), y2: y.toFixed(1) }));
      labels.push({ y: y, g: g });
    });
    // Keep the target labels in the right margin from overlapping each other.
    labels.sort(function (a, b) { return a.y - b.y; });
    labels.forEach(function (l, i) {
      if (i > 0 && l.y - labels[i - 1].y < 14) l.y = labels[i - 1].y + 14;
      root.appendChild(svg('text', { 'class': 'guide-label p' + (l.g.i + 1), x: m.l + pw + 4, y: (l.y + 4).toFixed(1) },
        fmtLimit(l.g.v) + '°'));
    });

    var clipId = 'plot-clip';
    var defs = svg('defs', {});
    var cp = svg('clipPath', { id: clipId });
    cp.appendChild(svg('rect', { x: m.l, y: m.t - 3, width: pw, height: ph + 6 }));
    defs.appendChild(cp);
    root.appendChild(defs);
    for (var k = 1; k <= PROBE_COUNT; k++) {
      var d = buildPath(splitSegments(rows, k, GAP_SECONDS), sx, sy);
      if (d) root.appendChild(svg('path', { 'class': 'series p' + k, d: d, 'clip-path': 'url(#' + clipId + ')' }));
    }
    var cursor = svg('line', { 'class': 'cursor', x1: 0, x2: 0, y1: m.t, y2: m.t + ph, visibility: 'hidden' });
    root.appendChild(cursor);
    var dots = [];
    for (var q = 1; q <= PROBE_COUNT; q++) {
      var dot = svg('circle', { 'class': 'cursor-dot p' + q, r: 4.5, cx: 0, cy: 0, visibility: 'hidden' });
      root.appendChild(dot);
      dots.push(dot);
    }
    box.appendChild(root);
    chartGeom = { rows: rows, sx: sx, sy: sy, t0: t0, t1: t1, m: m, pw: pw, W: W, cursor: cursor, dots: dots, svg: root };

    // Legend: one entry per probe with data on screen. Its value follows the cursor, else shows the latest reading.
    var legendVals = [];
    for (var i = 0; i < PROBE_COUNT; i++) {
      legendVals.push(null);
      if (!present[i]) continue;
      var li = el('li', 'legend-item p' + (i + 1));
      li.appendChild(el('span', 'legend-line'));
      li.appendChild(el('span', 'legend-name', probeName(probes[i] || { number: i + 1 })));
      var lv = el('span', 'legend-val');
      li.appendChild(lv);
      legendVals[i] = lv;
      var g2 = isLive && probes[i];
      var extra = '';
      if (g2 && g2.mode === 'target' && isNum(g2.target)) extra = 'target ' + fmtLimit(g2.target) + '°';
      if (g2 && g2.mode === 'range') extra = 'range ' + rangeText(g2.low, g2.high).replace(/\s?°C$/, '°');
      if (extra) {
        var ex = el('span', 'legend-extra', extra);
        ex.setAttribute('aria-label', g2.mode === 'target' ? 'target, dashed line' : 'range, shaded band');
        li.appendChild(ex);
      }
      legend.appendChild(li);
    }
    chartGeom.legendVals = legendVals;
    showReadout(null);
  }

  function showReadout(idx) {
    var out = $('readout');
    var g = chartGeom;
    if (!g) return;
    var rows = g.rows;
    var hint = idx == null;
    if (hint) idx = rows.length - 1;
    var row = rows[idx];
    setText(out, hint ? 'Latest ' + fmtClock(row[0]) : 'At ' + fmtClock(row[0]));
    (g.legendVals || []).forEach(function (node, i) {
      if (!node) return;
      var v = row[i + 1];
      // With the cursor away, show each probe's latest reading even if this exact sample lacks it.
      if (hint && !isNum(v)) for (var j = rows.length - 1; j >= 0; j--) if (isNum(rows[j][i + 1])) { v = rows[j][i + 1]; break; }
      setText(node, isNum(v) ? fmtTemp(v) + '\u00a0°C' : '--');
    });
    var x = g.sx(row[0]).toFixed(1);
    g.cursor.setAttribute('x1', x); g.cursor.setAttribute('x2', x);
    g.cursor.setAttribute('visibility', hint ? 'hidden' : 'visible');
    g.dots.forEach(function (dot, i) {
      var v = row[i + 1];
      if (hint || !isNum(v)) { dot.setAttribute('visibility', 'hidden'); return; }
      dot.setAttribute('cx', x);
      dot.setAttribute('cy', g.sy(v).toFixed(1));
      dot.setAttribute('visibility', 'visible');
    });
  }

  function chartPointer(ev) {
    var g = chartGeom;
    if (!g) return;
    var rect = g.svg.getBoundingClientRect();
    var x = (ev.clientX - rect.left) * (g.W / rect.width);
    var t = g.t0 + (x - g.m.l) / g.pw * (g.t1 - g.t0);
    showReadout(nearestIndex(g.rows, t));
  }

  // ---------- History ----------

  function loadCooks() {
    return getJSON('/api/cooks').then(function (d) {
      cooks = (d && d.cooks) || [];
      // With no cook running, show the most recent one, but still follow the next cook that starts.
      var d = curDev();
      if (view.cookId == null && d && activeCookId(d) == null) {
        var mine = cooks.filter(function (c) { return c.device_id == null || c.device_id === d.id; });
        if (mine.length) {
          viewCook(mine[0].id);
          view.follow = true;
        }
      }
      renderHistory();
      renderChart();
    }, function () { /* the offline alert covers this */ });
  }

  var HIST_SHORT = 6, histAll = false;

  function renderHistory() {
    var ul = $('history');
    ul.textContent = '';
    ul.classList.toggle('is-all', histAll);
    if (!cooks.length) { ul.appendChild(el('li', 'empty', 'Nothing yet. Cooks show up here once they start.')); return; }
    var now = state ? state.now : Date.now() / 1000;
    var shown = histAll ? cooks : cooks.slice(0, HIST_SHORT);
    // Keep the cook on the chart listed even when it is older than the short list.
    if (!histAll && view.cookId != null && !shown.some(function (c) { return c.id === view.cookId; })) {
      shown = shown.concat(cooks.filter(function (c) { return c.id === view.cookId; }));
    }
    var more = $('hist-more');
    more.hidden = cooks.length <= HIST_SHORT;
    setText(more, histAll ? 'Show fewer' : 'Show all ' + cooks.length + ' cooks');
    more.setAttribute('aria-expanded', histAll ? 'true' : 'false');
    shown.forEach(function (c) {
      var li = el('li', 'hist-item');
      if (c.id === view.cookId) li.setAttribute('aria-current', 'true');
      var main = el('div', 'hist-main');
      main.appendChild(el('p', 'hist-date', c.started_at ? fmtDay(c.started_at, now) : 'Cook ' + c.id));
      var end = c.ended_at || now;
      var isRunning = !c.ended_at;
      var meta = (isMulti() && c.device_name ? c.device_name + ', ' : '') + (isRunning
        ? 'cooking now, ' + fmtDuration(end - c.started_at)
        : fmtDuration(end - c.started_at) + (c.end_reason ? ', ' + endReasonText(c.end_reason) : ''));
      meta = meta.charAt(0).toUpperCase() + meta.slice(1);
      main.appendChild(el('p', 'hist-meta', meta));
      var btns = el('div', 'hist-actions');
      var viewBtn;
      if (c.id === view.cookId) {
        viewBtn = el('span', 'viewing', 'Viewing');
      } else {
        viewBtn = el('button', 'btn btn-quiet', 'Show chart');
        viewBtn.type = 'button';
      }
      if (c.id !== view.cookId) viewBtn.addEventListener('click', function () {
        // A running cook on another thermometer: switch to that thermometer to see it live.
        if (!c.ended_at && c.device_id && c.device_id !== selDev && devById(c.device_id)) selectDevice(c.device_id);
        else viewCook(c.id);
        $('chart').scrollIntoView({ behavior: 'smooth', block: 'center' });
      });
      var csv = el('a', 'btn btn-quiet', 'CSV');
      csv.href = '/api/cooks/' + encodeURIComponent(c.id) + '/csv';
      csv.setAttribute('download', 'cook-' + c.id + '.csv');
      csv.setAttribute('aria-label', 'Download CSV for ' + (c.started_at ? fmtDay(c.started_at, now) : 'cook ' + c.id));
      btns.appendChild(viewBtn);
      btns.appendChild(csv);
      li.appendChild(main);
      li.appendChild(btns);
      ul.appendChild(li);
    });
  }

  // ---------- Wiring ----------

  function init() {
    buildCards();
    document.addEventListener('pointerdown', function () { lastPointer = true; }, true);
    document.addEventListener('keydown', function (ev) {
      lastPointer = false;
      if (ev.target && ev.target.removeAttribute) ev.target.removeAttribute('data-quiet-focus');
    }, true);

    $('verdict').addEventListener('click', function () {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
    $('btn-start').addEventListener('click', function () {
      var b = $('btn-start');
      b.disabled = true;
      var d = curDev();
      if (!d) return;
      startCook(d.id).then(function () { b.disabled = false; });
    });
    $('btn-end').addEventListener('click', function () { var d = curDev(); if (d) openEndDialog(d.id, $('btn-end')); });
    $('end-cancel').addEventListener('click', function () { closeModal($('end-dialog')); });
    $('end-confirm').addEventListener('click', function () {
      var b = $('end-confirm');
      b.disabled = true;
      var d = devById(endDev);
      if (!d) { b.disabled = false; closeModal($('end-dialog')); return; }
      action(devPath(d.id, '/cook/end'), {}, 'Cook ended' + (isMulti() ? ' on ' + d.name : '')).then(function () {
        b.disabled = false;
        closeModal($('end-dialog'));
        loadCooks();
      }, function () { b.disabled = false; });
    });
    $('btn-test').addEventListener('click', function () {
      action('/api/test-notification', {}, 'Test notification sent. Check your phone.').catch(function () {});
    });
    $('hist-more').addEventListener('click', function () { histAll = !histAll; renderHistory(); });
    $('btn-live').addEventListener('click', function () { if (live.cookId != null) viewCook(live.cookId); });

    Array.prototype.forEach.call(document.querySelectorAll('.seg-btn'), function (b) {
      b.addEventListener('click', function () {
        view.span = +b.getAttribute('data-span');
        Array.prototype.forEach.call(document.querySelectorAll('.seg-btn'), function (x) {
          x.setAttribute('aria-pressed', x === b ? 'true' : 'false');
        });
        renderChart();
      });
    });

    var chartBox = $('chart');
    chartBox.addEventListener('pointerdown', chartPointer);
    chartBox.addEventListener('pointermove', chartPointer);
    chartBox.addEventListener('pointerleave', function (ev) { if (ev.pointerType === 'mouse') showReadout(null); });

    // Probe dialog
    $('probe-form').addEventListener('submit', submitProbeForm);
    $('pd-cancel').addEventListener('click', function () { closeModal($('probe-dialog')); });
    Array.prototype.forEach.call(document.querySelectorAll('#probe-form input[name="mode"]'), function (r) {
      r.addEventListener('change', function () { clearFieldErrors('pd'); showModeFields(); });
    });
    $('pd-manage').addEventListener('click', function () { openPresetsDialog($('pd-manage')); });
    $('pd-save-preset').addEventListener('click', saveProbeFormAsPreset);

    // Presets
    $('pm-new').addEventListener('click', function () { openPresetEditor(null, null, $('pm-new')); });
    $('pm-done').addEventListener('click', function () { closeModal($('presets-dialog')); });
    $('preset-form').addEventListener('submit', submitPresetForm);
    $('pe-cancel').addEventListener('click', function () { closeModal($('preset-dialog')); });
    Array.prototype.forEach.call(document.querySelectorAll('input[name="pe-mode"]'), function (r) {
      r.addEventListener('change', function () { clearFieldErrors('pe'); showPresetModeFields(); });
    });

    ['pd-name', 'pd-target-input', 'pd-low', 'pd-high', 'pe-name', 'pe-target-input', 'pe-low', 'pe-high'].forEach(function (id) {
      $(id).addEventListener('input', function () { $(id).removeAttribute('aria-invalid'); });
    });
    ['probe-dialog', 'presets-dialog', 'preset-dialog', 'end-dialog'].forEach(function (id) {
      var d = $(id);
      d.addEventListener('close', function () { onModalClosed(d); });
      // A tap on the dimmed backdrop closes the sheet.
      d.addEventListener('click', function (ev) { if (ev.target === d) closeModal(d); });
    });

    var rt = null;
    var redraw = function () { clearTimeout(rt); rt = setTimeout(renderChart, 120); };
    window.addEventListener('resize', redraw);
    if (typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(function (entries) {
        var r = entries[0].contentRect;
        if (Math.abs(r.width - chartSize[0]) > 2 || Math.abs(r.height - chartSize[1]) > 2) redraw();
      }).observe($('chart'));
    }
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { refreshState(); pollLive(); loadCooks(); if (!es || es.readyState === 2) connectSse(); }
    });

    refreshState();
    loadCooks();
    connectSse();
    // Poll as a fallback when the event stream is down, and to notice a dead connection.
    pollTimer = setInterval(function () {
      checkStale();
      if (!conn.sse || !conn.online) refreshState();
    }, 3000);
    setInterval(pollLive, 5000);
    setInterval(function () { if (state) renderHistory(); }, 60000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
