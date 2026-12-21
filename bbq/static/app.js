/* BBQ thermometer gateway UI: pure helpers (no DOM), shared by the page scripts and tested in node.
   Vanilla JS, no dependencies, no build step. */
(function () {
  'use strict';

  var PROBE_COUNT = 4;
  var GAP_SECONDS = 60;          // a longer gap between samples breaks the chart line
  var TREND_WINDOW = 300;        // seconds of samples used by trendRate when no window is given
  var TREND_STEADY = 0.05;       // °C per minute below which a probe counts as steady (the Pi's own threshold)

  // ---------- Pure helpers (no DOM; tested in node) ----------

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // ----- Host: what serves this page. On the Pi nothing is set. Home Assistant shows the same page in
  // its sidebar and defines window.BBQ_HOST before this script: {name, label, url(path), fetch(url, opts),
  // subscribe(onState, onError), download(path, filename), features: {update, units, ntfy, add_device,
  // remove_device, public_url, healthchecks}}. -----

  function host() { return (typeof window !== 'undefined' && window.BBQ_HOST) || null; }
  // What people call the thing serving the page: "Pi" or "Home Assistant".
  function hostLabel() { var h = host(); return h ? h.label || 'Home Assistant' : 'Pi'; }
  // The same in a sentence: "the Pi" / "Home Assistant", and "The Pi" / "Home Assistant" to start one.
  function theHost(capital) { return host() ? hostLabel() : (capital ? 'The Pi' : 'the Pi'); }
  // Pi-only parts of the page (updates, units, ntfy...) are on with no host, and off unless a host turns them on.
  function feature(name) { var h = host(); return !h || !!(h.features && h.features[name]); }
  // A page API path ('/api/state') as the URL to request.
  function apiUrl(path) { var h = host(); return h && typeof h.url === 'function' ? h.url(path) : path; }

  function fmtTemp(v, digits) {
    if (!isNum(v)) return '--';
    return v.toFixed(digits == null ? 1 : digits);
  }

  // Short form for limits the user typed: 70 -> "70", 70.5 -> "70.5".
  function fmtLimit(v) {
    if (!isNum(v)) return '';
    return String(Math.round(v * 10) / 10);
  }

  // ----- Units: everything from the Pi is in °C; only what people see or type is converted. -----

  var UNIT = 'C';
  function setUnit(u) { UNIT = u === 'F' ? 'F' : 'C'; return UNIT; }
  function getUnit() { return UNIT; }
  function deg() { return UNIT === 'F' ? '\u00b0F' : '\u00b0C'; }
  // A temperature, and a difference or rate, from °C into the chosen unit...
  function toUnit(c) { return isNum(c) && UNIT === 'F' ? c * 9 / 5 + 32 : c; }
  function toUnitDelta(c) { return isNum(c) && UNIT === 'F' ? c * 9 / 5 : c; }
  // ...and typed values back to °C (to 0.01, so 165 °F is saved as 73.89 °C).
  function round2(v) { return Math.round(v * 100) / 100; }
  function fromUnit(v) { return isNum(v) && UNIT === 'F' ? round2((v - 32) * 5 / 9) : v; }
  function fromUnitDelta(v) { return isNum(v) && UNIT === 'F' ? round2(v * 5 / 9) : v; }
  // Formatters taking °C: a reading "123.4", a limit "70", and their difference forms.
  function tempText(c, digits) { return fmtTemp(toUnit(c), digits); }
  function tempLimit(c) { return fmtLimit(toUnit(c)); }
  function deltaText(c, digits) { return fmtTemp(toUnitDelta(c), digits); }
  function deltaLimit(c) { return fmtLimit(toUnitDelta(c)); }
  // Two °C values the same to the precision people type, e.g. 70 and 70.004 after a °F round trip.
  function sameTemp(a, b) { return a === b || (isNum(a) && isNum(b) && Math.abs(a - b) < 0.01); }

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

  // User-typed number: '' -> null, accepts comma or dot decimals and a trailing °, °C or °F.
  // Returns NaN when it is not a number. No unit conversion: see typedTemp.
  function parseTemp(str) {
    var s = String(str == null ? '' : str).trim().replace(/\s*°?\s*[cf]?$/i, '').replace(',', '.');
    if (s === '') return null;
    if (!/^[-+]?(\d+(\.\d*)?|\.\d+)$/.test(s)) return NaN;
    return parseFloat(s);
  }

  // A temperature typed in the chosen unit, in °C (null when empty, NaN when not a number).
  function typedTemp(str) { return fromUnit(parseTemp(str)); }

  // A round example in the chosen unit for error messages: 70 -> "70" or "160".
  function exampleTemp(c) { var v = toUnit(c); return String(UNIT === 'F' ? Math.round(v / 5) * 5 : v); }

  function rangeText(low, high) {
    if (isNum(low) && isNum(high)) return tempLimit(low) + '–' + tempLimit(high) + '\u00a0' + deg();
    if (isNum(low)) return 'at least ' + tempLimit(low) + '\u00a0' + deg();
    if (isNum(high)) return 'at most ' + tempLimit(high) + '\u00a0' + deg();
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
    if (/drop °c/.test(m)) out.push('dropc');
    if (/drop minutes/.test(m)) out.push('dropmin');
    return out;
  }

  // Build the POST body for the probe settings form.
  // values: {name, mode, target, low, high} as typed (strings), plus optionally
  // drop: {choice: 'default'|'custom'|'off', c, minutes, was} where was is the choice the form opened with.
  // current: the probe from /api/state.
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
      var t = typedTemp(values.target);
      if (Number.isNaN(t)) return { error: 'Enter the target as a number, like ' + exampleTemp(70) + '.', fields: ['target'] };
      if (t === null) return { error: 'Enter the temperature to alert at.', fields: ['target'] };
      alert = { mode: 'target', target: t };
    } else if (mode === 'range') {
      var lo = typedTemp(values.low), hi = typedTemp(values.high);
      if (Number.isNaN(lo)) return { error: 'Enter the lowest temperature as a number, like ' + exampleTemp(110) + '.', fields: ['low'] };
      if (Number.isNaN(hi)) return { error: 'Enter the highest temperature as a number, like ' + exampleTemp(150) + '.', fields: ['high'] };
      if (lo === null && hi === null) {
        return { error: 'Enter a lowest temperature, a highest, or both.', fields: ['low', 'high'] };
      }
      alert = { mode: 'range', low: lo, high: hi };
    } else {
      return { error: 'Choose an alert type.', fields: [] };
    }
    // Saving an alert re-arms it on the Pi, so only send it when it actually changed.
    var same = alert.mode === current.mode &&
      (alert.mode !== 'target' || sameTemp(alert.target, current.target)) &&
      (alert.mode !== 'range' || (sameTemp(alert.low, current.low) && sameTemp(alert.high, current.high)));
    if (!same) for (var k in alert) body[k] = alert[k];

    // Drop alert: only applies with a target or range, and is only sent when it changed.
    var dv = values.drop;
    if (dv && mode !== 'off') {
      var cur = current.drop || {};
      if (dv.choice === 'custom') {
        var dc = fromUnitDelta(parseTemp(dv.c)), dm = parseTemp(dv.minutes);
        if (dc === null || Number.isNaN(dc) || dc < 0.995 || dc > 100.005) {
          return { error: 'Enter the fall as a number from ' + deltaLimit(1) + ' to ' + deltaLimit(100) + '\u00a0' + deg() + '.', fields: ['dropc'] };
        }
        dc = Math.min(100, Math.max(1, dc));
        if (dm === null || Number.isNaN(dm) || dm < 1 || dm > 120) {
          return { error: 'Enter the time as a number from 1 to 120 minutes.', fields: ['dropmin'] };
        }
        if (dv.was !== 'custom' || !sameTemp(dc, cur.c) || dm !== cur.minutes) body.drop = { enabled: true, c: dc, minutes: dm };
      } else if (dv.choice === 'off') {
        if (dv.was !== 'off') body.drop = { enabled: false, c: null, minutes: null };
      } else if (dv.was !== 'default') {
        body.drop = { enabled: null, c: null, minutes: null };
      }
    }
    return { body: Object.keys(body).length ? body : null };
  }

  // ----- Presets -----

  function presetSummary(pr) {
    if (!pr) return '';
    if (pr.mode === 'target') return 'Target ' + tempLimit(pr.target) + '\u00a0' + deg();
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
      var t = typedTemp(values.target);
      if (Number.isNaN(t)) return { error: 'Enter the target as a number, like ' + exampleTemp(75) + '.', fields: ['target'] };
      if (t === null) return { error: 'Enter the temperature to alert at.', fields: ['target'] };
      return { body: { name: name, mode: 'target', target: t, low: null, high: null } };
    }
    if (values.mode === 'range') {
      var lo = typedTemp(values.low), hi = typedTemp(values.high);
      if (Number.isNaN(lo)) return { error: 'Enter the lowest temperature as a number, like ' + exampleTemp(110) + '.', fields: ['low'] };
      if (Number.isNaN(hi)) return { error: 'Enter the highest temperature as a number, like ' + exampleTemp(150) + '.', fields: ['high'] };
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
    var r = Math.round(toUnitDelta(rate) * 10) / 10;
    if (r === 0) return '0.0\u00a0' + deg() + '/min';
    return (r > 0 ? '+' : '−') + Math.abs(r).toFixed(1) + '\u00a0' + deg() + '/min';
  }

  // Status chip for a probe. tone: idle | neutral | ok | warn | hot | cold | ember.
  // rate: °C per minute; left out, the Pi's own figure (p.trend.rate_per_min) is used.
  function probeStatus(p, rate) {
    if (!p || !isNum(p.value)) return { key: 'unplugged', text: 'Unplugged', tone: 'idle' };
    if (rate === undefined) rate = p.trend ? p.trend.rate_per_min : null;
    var dropping = !!(p.drop && p.drop.alerted);
    if (p.mode === 'target' && isNum(p.target)) {
      if (p.reached && !p.acked) {
        return p.snoozed_for > 0 ? { key: 'snoozed', text: 'Snoozed', tone: 'ember' }
          : { key: 'reached', text: 'Ready', tone: 'ember' };
      }
      if (p.reached || p.value >= p.target) return { key: 'at-target', text: 'At target', tone: 'ok' };
      if (dropping) return { key: 'dropping', text: 'Dropping', tone: 'warn' };
      var w = trendWord(rate);
      if (w === 'Falling') return { key: 'falling', text: 'Falling', tone: 'neutral' };
      if (w === 'Steady') return { key: 'steady', text: 'Holding', tone: 'neutral' };
      return { key: 'rising', text: w ? 'Rising' : 'Cooking', tone: 'ok' };
    }
    if (p.mode === 'range') {
      var rs = p.range_status;
      if (rs == null) {
        rs = isNum(p.low) && p.value < p.low ? 'low' : isNum(p.high) && p.value > p.high ? 'high' : 'ok';
      }
      if (rs === 'high') return { key: 'too-hot', text: 'Too hot', tone: 'hot' };
      if (rs === 'low') return { key: 'too-cold', text: 'Too cold', tone: 'cold' };
      if (rs === 'heating') return { key: 'heating', text: 'Heating up', tone: 'neutral' };
      if (dropping) return { key: 'dropping', text: 'Dropping', tone: 'warn' };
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
      var t = 'Target ' + tempLimit(p.target) + '\u00a0' + deg();
      if (!isNum(p.value)) return t;
      var togo = p.target - p.value;
      if (togo > 0.05 && !p.reached) return t + ', ' + deltaText(togo) + '\u00a0' + deg() + ' to go';
      return t + ', reached';
    }
    if (p.mode === 'range' && (isNum(p.low) || isNum(p.high))) {
      var r = 'Range ' + rangeText(p.low, p.high);
      if (!isNum(p.value)) return r;
      if (isNum(p.high) && p.value > p.high) return r + ', ' + deltaText(p.value - p.high) + '\u00a0' + deg() + ' over';
      if (isNum(p.low) && p.value < p.low) return r + ', ' + deltaText(p.low - p.value) + '\u00a0' + deg() + ' under';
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
        key: 'offline', tone: 'offline', title: 'Can\u2019t reach ' + theHost(),
        detail: s ? 'Readings below are from ' + fmtClock(conn.lastUpdate || s.now) + '. Still trying to reconnect.'
          : host() ? 'Check ' + theHost() + ' is running and this device can reach it.'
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
              detail: 'Reminds you again in ' + fmtMMSS(p.snoozed_for) + ' if it is still at ' + tempLimit(p.target) + '\u00a0' + deg() + '.',
              actions: [{ id: 'ack', label: 'Acknowledge' }]
            });
          } else {
            out.push({
              key: k + 'reached-' + p.number, tone: 'ember', dev: d.id, probe: p.number,
              title: name + ' reached ' + tempLimit(p.target) + '\u00a0' + deg(),
              detail: (isNum(p.value) ? 'Now ' + tempText(p.value) + '\u00a0' + deg() + '. ' : '') +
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
            detail: tempText(p.value) + '\u00a0' + deg() + ', ' + (hot ? 'above ' : 'below ') + tempLimit(limit) + '\u00a0' + deg() + '. ' +
              (p.range_alerted ? 'You\u2019ll get a message when it\u2019s back in range.'
                : 'Alerting if it stays out for ' + fmtGrace(rules.range_grace_seconds) + '.'),
            actions: []
          });
        }
        var dr = p.drop;
        if (dr && dr.alerted && isNum(p.value)) {
          out.push({
            key: k + 'drop-' + p.number, tone: 'warn', dev: d.id, probe: p.number,
            title: name + ' is dropping',
            detail: 'Now ' + tempText(p.value) + '\u00a0' + deg() + ', down ' + deltaLimit(dr.c) + '\u00a0' + deg() + ' or more within ' +
              fmtMinutes(dr.minutes) + '. Check the fire, the lid and that the probe is still in place.',
            actions: []
          });
        }
        var eta = p.trend ? p.trend.eta_seconds : null;
        if (p.mode === 'target' && !p.reached && p.heads_up_sent && isNum(eta) && isNum(s.now)) {
          out.push({
            key: k + 'soon-' + p.number, tone: 'info', dev: d.id, probe: p.number,
            title: name + ' is nearly ready',
            detail: 'About ' + fmtDuration(Math.max(60, eta)) + ' to ' + tempLimit(p.target) + '\u00a0' + deg() + ' (' +
              fmtEtaClock(s.now + eta, s.now) + '). An estimate: big cuts can stall on the way.',
            actions: []
          });
        }
      });
      var resume = cook.resumable;
      if (active && resume && conn.online) {
        out.push({
          key: k + 'resume-' + resume.cook_id, tone: 'info', dev: d.id, cookId: resume.cook_id,
          title: (multi ? d.name + ': a' : 'A') + ' new cook started by itself at ' + fmtClock(cook.started_at),
          detail: 'Your last cook ' + endedText(resume, s.now) + '. Resume it to keep one chart and one entry in ' +
            'History, or keep this as a new cook.',
          actions: [{ id: 'resume', label: 'Resume last cook' }, { id: 'keepnew', label: 'Keep new cook' }]
        });
      }
      if (!multi && !active && conn.online) {
        out.push({
          key: k + 'idle', tone: 'info', dev: d.id, cookId: resume ? resume.cook_id : null,
          title: 'Not cooking, so alerts are off',
          detail: resume
            ? 'Your last cook ' + endedText(resume, s.now) + '. Resume it, or start a new one.'
            : cook.auto_start_blocked
              ? 'A new cook starts by itself once the thermometer has been off for ' +
                (rules.new_cook_gap_minutes || 30) + ' min.'
              : 'A cook starts by itself when you switch on the thermometer with a probe plugged in.',
          actions: resume ? [{ id: 'resume', label: 'Resume last cook' }, { id: 'start', label: 'Start new cook' }]
            : [{ id: 'start', label: 'Start cook' }]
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
      var piRadio = !host() && s.source !== 'home_assistant';
      out.push({
        key: 'radio', tone: 'bad', title: 'Bluetooth isn\u2019t working ' + (piRadio ? 'on the Pi' : 'in ' + theHost()),
        detail: 'No thermometer can be heard until this is fixed. ' + (piRadio
          ? 'On the Pi, try: sudo rfkill unblock bluetooth, then sudo systemctl restart bluetooth. '
          : 'Check the Bluetooth adapter or proxy in ' + theHost() + '. ') +
          (radio.error ? 'Details: ' + sentence(radio.error) : ''),
        actions: []
      });
    }
    if (!devices.length && conn.online) {
      var heard = (s.unknown_devices || []).length;
      // Only registered thermometers are used. On a fresh install (nothing registered yet) the Pi
      // adopts the first one it hears.
      out.push(!feature('add_device') ? {
        key: 'no-devices', tone: 'info', title: 'No thermometer set up',
        detail: s.devices_help ? sentence(s.devices_help) : 'Switch your thermometer on and close the BBQ Go app.',
        actions: [{ id: 'thermometers', label: 'Open Thermometers' }]
      } : s.auto_lock !== false ? {
        key: 'no-devices', tone: 'info', title: 'Waiting for your thermometer',
        detail: 'Switch it on and close the BBQ Go app. The first one the Pi hears is used automatically, ' +
          'usually within a minute. You can rename or change it later in Settings, under Thermometers.',
        actions: [{ id: 'thermometers', label: 'Open Thermometers' }]
      } : {
        key: 'no-devices', tone: 'info', title: 'No thermometer set up',
        detail: (heard ? 'The Pi can hear ' + heard + (heard === 1 ? ' thermometer' : ' thermometers') + ' nearby. '
          : 'Switch your thermometer on and close the BBQ Go app. ') + 'Add yours in Settings, under Thermometers.',
        actions: [{ id: 'thermometers', label: 'Open Thermometers' }]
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
    if (feature('healthchecks') && hc.enabled && hc.active && hc.last_ping_ok === false) {
      out.push({
        key: 'hc', tone: 'warn', title: 'Pi watchdog pings are failing',
        detail: 'Healthchecks.io may report the Pi as down. ' + (hc.last_error ? sentence(hc.last_error) : ''),
        actions: []
      });
    }
    var up = s.update || {};
    var job = up.job || {};
    if (feature('update') && (up.requested || job.state === 'running')) {
      out.push({
        key: 'update', tone: 'info', title: 'Updating the Pi' + (job.version ? ' to ' + job.version : ''),
        detail: 'This page reconnects by itself when it\u2019s done, usually within a few minutes.',
        actions: []
      });
    }
    // An update that is available or planned shows as a button in the top bar instead (ui.js).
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
    if (!s && (!alerts || !alerts.length)) return { tone: 'idle', text: 'Connecting to ' + theHost() + '\u2026' };
    var urgent = (alerts || []).filter(function (a) { return a.tone !== 'info' && a.tone !== 'quiet'; });
    if (urgent.length > 1) {
      if (urgent[0].tone === 'offline') return { tone: 'offline', text: urgent[0].title };
      return { tone: urgent[0].tone, text: urgent.length + ' things need you' };
    }
    if (urgent.length === 1) return { tone: urgent[0].tone, text: urgent[0].title };
    if (s && !anyCooking(s)) {
      if (s.devices && s.devices.length) return { tone: 'idle', text: 'Not cooking' };
      return { tone: 'idle', text: s.auto_lock !== false && feature('add_device') ? 'Waiting for your thermometer' : 'No thermometer set up' };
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
    if (reason === 'auto' || reason === 'stale') return 'ended by itself after a long silence';
    return 'ended (' + String(reason).replace(/_/g, ' ') + ')';
  }

  function sourceText(src) {
    if (src === 'ble') return 'Bluetooth';
    if (src === 'simulate') return 'Simulated cook (test mode)';
    if (src === 'replay') return 'Replay of a recorded capture';
    if (src === 'home_assistant') return 'Home Assistant Bluetooth';
    return String(src || 'unknown');
  }

  // ----- Ready-at estimate, progress, hero probe -----

  // Minutes as people say them: 0.3 -> "18 s", 5 -> "5 min", 90 -> "1 h 30 min".
  function fmtMinutes(min) {
    if (!isNum(min)) return '';
    if (min < 1) return Math.round(min * 60) + ' s';
    if (min < 60) return String(Math.round(min * 10) / 10) + ' min';
    return fmtDuration(min * 60);
  }

  // Clock time of an estimate: "≈ 20:45", or "≈ 02:15 tomorrow" when it is past midnight.
  function fmtEtaClock(at, now) {
    var d = new Date(at * 1000), n = new Date(now * 1000);
    var midnight = new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime() / 1000 + 86400;
    if (at >= midnight + 86400) return 'More than a day';
    return '\u2248 ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + (at >= midnight ? ' tomorrow' : '');
  }

  // The "Ready at" answer for a target probe, from the Pi's own trend figures.
  // null when it does not apply (no target, unplugged). state: reached | eta | wait | flat | none.
  function readyInfo(p, rules, now) {
    if (!p || p.mode !== 'target' || !isNum(p.target) || !isNum(p.value)) return null;
    if (p.reached || p.value >= p.target) return { state: 'reached', text: 'Reached' };
    rules = rules || {};
    var tr = p.trend;
    if (!tr) return { state: 'none', text: 'No estimate yet' };
    if (isNum(tr.eta_seconds)) {
      var eta = Math.max(0, tr.eta_seconds), at = now + eta;
      var basis = isNum(tr.basis_minutes) ? tr.basis_minutes : rules.trend_window_minutes;
      if (isNum(rules.trend_window_minutes)) basis = Math.min(basis, rules.trend_window_minutes);
      return {
        state: 'eta', at: at, eta: eta, clock: fmtEtaClock(at, now),
        inText: eta < 60 ? 'in under 1 min' : 'in ' + fmtDuration(eta),
        basis: 'Estimate based on the last ' + fmtMinutes(basis) + ' of readings. Big cuts can stall on the way.'
      };
    }
    var need = rules.trend_min_minutes;
    if (!isNum(tr.rate_per_min) || (isNum(need) && isNum(tr.basis_minutes) && tr.basis_minutes < need)) {
      return { state: 'wait', text: 'Estimate after ' + (isNum(need) ? fmtMinutes(need) : 'a few minutes') + ' of data' };
    }
    return { state: 'flat', text: 'Not rising' };
  }

  // Whole percent of the way from base (the probe's lowest reading this cook) to the target.
  // Without a usable base it counts from 0 °C. Stays below 100 until the target is actually reached.
  function progressPct(value, target, base) {
    if (!isNum(value) || !isNum(target)) return null;
    if (value >= target) return 100;
    if (!isNum(base) || base >= target) base = 0;
    if (base > value) base = value;
    if (target - base <= 0) return 0;
    return Math.min(99, Math.max(0, Math.floor((value - base) / (target - base) * 100)));
  }

  // Which probe the big card shows until the cook picks one: one with an alert showing, else the first live
  // probe with a target, then a range, then any live probe.
  function pickProbe(d, alerts) {
    var probes = (d && d.probes) || [];
    var hit = (alerts || []).filter(function (a) { return d && a.dev === d.id && a.probe && a.tone !== 'info'; })[0];
    if (hit) return hit.probe;
    var liveP = probes.filter(function (p) { return isNum(p.value); });
    var pick = liveP.filter(function (p) { return p.mode === 'target'; })[0] ||
      liveP.filter(function (p) { return p.mode === 'range'; })[0] || liveP[0] ||
      probes.filter(function (p) { return p.mode && p.mode !== 'off'; })[0] || probes[0];
    return pick ? pick.number : 1;
  }

  // "Target 70 °C" / "Range 100–150 °C" / "No alert".
  function alertText(p) {
    if (p && p.mode === 'target' && isNum(p.target)) return 'Target ' + tempLimit(p.target) + '\u00a0' + deg();
    if (p && p.mode === 'range' && (isNum(p.low) || isNum(p.high))) return 'Range ' + rangeText(p.low, p.high);
    return 'No alert';
  }

  function dropText(drop) {
    if (!drop || !drop.enabled) return 'off';
    return deltaLimit(drop.c) + '\u00a0' + deg() + ' in ' + fmtMinutes(drop.minutes);
  }

  // Which of the three drop-alert choices a probe is on. The Pi reports the rule in force plus whether
  // anything was overridden, so "custom" with the alert enabled is a custom rule; disabled is "off".
  function dropChoice(p, rules) {
    var dr = p && p.drop;
    if (!dr || !dr.custom) return 'default';
    if (p.mode && p.mode !== 'off') return dr.enabled ? 'custom' : 'off';
    rules = rules || {};
    return dr.c !== rules.drop_c || dr.minutes !== rules.drop_minutes ? 'custom' : 'off';
  }

  // Time window of the chart. With an estimate, room is left on the right for the projection line,
  // but never more than 60% of the time already shown, so a far-off estimate can't squash the curve.
  function chartWindow(first, end, span, etaTs) {
    var t0 = span ? Math.max(end - span, first) : first;
    var past = Math.max(end - t0, 120);
    var t1 = t0 + past;
    if (isNum(etaTs) && etaTs > end) t1 = Math.max(t1, Math.min(etaTs + past * 0.08, end + past * 0.6));
    return { t0: t0, t1: t1 };
  }

  function signalLevel(rssi) {
    var q = signalQuality(rssi);
    return q === 'excellent' ? 4 : q === 'good' ? 3 : q === 'weak' ? 2 : q === 'poor' ? 1 : 0;
  }

  function signalText(rssi) {
    return isNum(rssi) ? rssi + '\u00a0dBm, ' + signalQuality(rssi) : 'No reading yet';
  }

  // ----- Routes -----

  // '#/history/12' -> {view:'history', cookId:12}. Unknown routes fall back to the Cook view.
  function parseRoute(hash) {
    var parts = String(hash || '').replace(/^#\/?/, '').split('/').filter(Boolean);
    var view = parts[0];
    if (view === 'history') {
      var id = parts[1] != null && /^\d+$/.test(parts[1]) ? parseInt(parts[1], 10) : null;
      return { view: 'history', cookId: id, section: null };
    }
    if (view === 'settings') return { view: 'settings', cookId: null, section: parts[1] || null };
    return { view: 'cook', cookId: null, section: null };
  }

  // ----- History -----

  // "ended at 18:15 when you pressed End cook": for the offer to resume a cook.
  function endedText(r, now) {
    var why = { manual: 'when you pressed End cook', auto: 'after the thermometer went quiet',
      stale: 'while ' + theHost() + ' was off', removed: 'when its thermometer was removed' }[r.end_reason] || '';
    var at = isNum(r.ended_at) ? fmtDay(r.ended_at, now) : '';
    return (r.name ? '(' + r.name + ') ' : '') + 'ended' + (at ? ' ' + dayPhrase(at) : '') + (why ? ' ' + why : '');
  }

  // "Today, 18:15" -> "today at 18:15"; "Mon 14 Dec, 18:15" -> "on Mon 14 Dec at 18:15".
  function dayPhrase(t) {
    t = t.replace(/, /, ' at ');
    return /^(Today|Yesterday)/.test(t) ? t.charAt(0).toLowerCase() + t.slice(1) : 'on ' + t;
  }

  function cookTitle(c, now) {
    if (c && c.name) return c.name;
    return c && isNum(c.started_at) ? fmtDay(c.started_at, now) : 'Cook ' + (c ? c.id : '');
  }

  function cookProbeName(c, n) {
    var names = (c && c.probe_names) || [];
    return names[n - 1] || 'Probe ' + n;
  }

  function cookDuration(c, now) {
    if (!c) return 0;
    if (c.stats && isNum(c.stats.duration_seconds) && c.ended_at) return c.stats.duration_seconds;
    return Math.max(0, (c.ended_at || now || c.started_at) - c.started_at);
  }

  // "Cooking now, 19 s" or "25 min, ended by you".
  function cookStatusText(c, now) {
    var dur = fmtDuration(cookDuration(c, now));
    if (c && !c.ended_at) return 'Cooking now, ' + dur;
    return dur + (c && c.end_reason ? ', ' + endReasonText(c.end_reason) : '');
  }

  // ["Brisket hit 70 °C after 5 h 12 min", ...]
  function targetLines(c) {
    var list = (c && c.stats && c.stats.targets_reached) || [];
    return list.map(function (t) {
      return cookProbeName(c, t.probe) + ' hit ' + (isNum(t.target) ? tempLimit(t.target) + '\u00a0' + deg() : 'its target') +
        (isNum(t.after_seconds) ? ' after ' + fmtDuration(t.after_seconds) : '');
    });
  }

  // [{number, name, min, max}] for the probes that recorded anything.
  function cookPeaks(c) {
    var list = (c && c.stats && c.stats.probes) || [];
    return list.filter(function (p) { return isNum(p.max); }).map(function (p) {
      return { number: p.number, name: cookProbeName(c, p.number), min: p.min, max: p.max };
    });
  }

  // One line of a cook's timeline.
  function eventInfo(ev, c) {
    var name = ev.probe ? cookProbeName(c, ev.probe) : '';
    var v = isNum(ev.value) ? tempText(ev.value) + '\u00a0' + deg() : '';
    var title, detail = '', tone = 'info';
    if (ev.kind === 'target') {
      var t = parseTemp(ev.detail);
      title = name + ' reached ' + (isNum(t) ? tempLimit(t) + '\u00a0' + deg() : 'its target');
      detail = v ? 'Reading ' + v : '';
      tone = 'ember';
    } else if (ev.kind === 'heads_up') {
      title = name + ' nearly ready';
      detail = 'Heads-up sent' + (v ? ' at ' + v : '');
    } else if (ev.kind === 'drop') {
      title = name + ' was dropping';
      detail = v ? 'Down to ' + v : '';
      tone = 'warn';
    } else if (ev.kind === 'range') {
      title = name + ' went out of range';
      detail = v ? 'At ' + v : '';
      tone = 'warn';
    } else if (ev.kind === 'lost_contact') {
      title = 'Lost contact with the thermometer';
      tone = 'bad';
    } else {
      title = sentence(String(ev.kind || 'event').replace(/_/g, ' ')).replace(/\.$/, '') + (name ? ': ' + name : '');
      detail = v;
    }
    var after = isNum(ev.ts) && c && isNum(c.started_at) ? Math.max(0, ev.ts - c.started_at) : null;
    return {
      title: title, detail: detail, tone: tone, kind: ev.kind,
      clock: isNum(ev.ts) ? fmtClock(ev.ts) : '',
      after: after == null ? '' : after < 60 ? 'at the start' : fmtDuration(after) + ' in'
    };
  }

  // ----- Settings -----

  var SETTING_GROUPS = [
    { title: 'When a probe reaches its target', fields: [
      { name: 'repeat_minutes', label: 'Repeat the alert every', unit: 'min', step: 0.5,
        help: 'The alert repeats this often until you acknowledge or snooze it.' },
      { name: 'max_repeats', label: 'Stop after', unit: 'reminders', step: 1, whole: true,
        help: 'After this many reminders the alert goes quiet. 0 = alert once, no reminders.' },
      { name: 'snooze_minutes', label: 'Snooze lasts', unit: 'min', step: 1,
        help: 'How long Snooze keeps an alert quiet before it reminds you again.' }
    ] },
    { title: 'Ready-time estimate', fields: [
      { name: 'heads_up_minutes', label: 'Heads-up before ready', unit: 'min', step: 5,
        help: 'A notification this many minutes before the estimated ready time. 0 = off.' },
      { name: 'trend_window_minutes', label: 'Estimate from the last', unit: 'min', step: 5,
        help: 'The rise rate and ready time come from this much recent data. Longer is steadier, shorter reacts faster.' }
    ] },
    { title: 'Range alerts', fields: [
      { name: 'range_grace_seconds', label: 'Alert after', unit: 's', step: 30, whole: true,
        help: 'How long a probe must stay outside its range before you get an alert. 0 = straight away.' }
    ] },
    { title: 'Drop alerts', fields: [
      { name: 'drop_c', label: 'A fall of', unit: '°C', temp: 'delta', step: 1,
        help: 'Alert when a probe falls this far below its recent peak: the fire dying, the lid left open or a probe pulled out. A probe can have its own rule in its set-up.' },
      { name: 'drop_minutes', label: 'Within', unit: 'min', step: 1,
        help: 'The peak is the highest reading of this many minutes.' },
      { name: 'drop_grace_seconds', label: 'Alert after', unit: 's', step: 30, whole: true,
        help: 'The drop must last this long, so lifting the lid briefly doesn\u2019t set it off.' }
    ] },
    { title: 'Thermometer', fields: [
      { name: 'lost_contact_minutes', label: 'Lost-contact alert after', unit: 'min', step: 1,
        help: 'During a cook, alert when the thermometer has been silent this long.' }
    ] }
  ];

  // The groups above, plus any setting the Pi reports that this page does not know yet.
  function settingGroups(values) {
    var known = {};
    var groups = SETTING_GROUPS.map(function (g) {
      g.fields.forEach(function (f) { known[f.name] = true; });
      return { title: g.title, fields: g.fields.filter(function (f) { return !values || f.name in values; }) };
    }).filter(function (g) { return g.fields.length; });
    var extra = Object.keys(values || {}).filter(function (k) { return !known[k]; }).map(function (k) {
      return { name: k, label: sentence(k.replace(/_/g, ' ')).replace(/\.$/, ''), unit: '', step: 1, help: '' };
    });
    if (extra.length) groups.push({ title: 'Other', fields: extra });
    return groups;
  }

  function fmtSetting(v) {
    return isNum(v) ? String(Math.round(v * 100) / 100) : '';
  }

  // A typed settings value. limits: [min, max]. whole: only whole numbers. Returns {value} or {error}.
  function parseSetting(str, limits, whole) {
    var v = parseTemp(str);
    if (v === null) return { error: 'Enter a number.' };
    if (Number.isNaN(v)) return { error: 'Enter a number, like 5 or 2.5.' };
    if (whole && v !== Math.round(v)) return { error: 'Enter a whole number.' };
    if (limits && (v < limits[0] || v > limits[1])) {
      return { error: 'Enter a value from ' + fmtSetting(limits[0]) + ' to ' + fmtSetting(limits[1]) + '.' };
    }
    return { value: v };
  }

  // Next value for the - / + buttons: snaps to the step grid and stays inside the limits.
  function stepSetting(v, step, dir, limits) {
    if (!isNum(v)) v = limits ? limits[0] : 0;
    var n = dir > 0 ? Math.floor(v / step + 1e-9) * step + step : Math.ceil(v / step - 1e-9) * step - step;
    if (limits) n = Math.max(limits[0], Math.min(limits[1], n));
    return Math.round(n * 1000) / 1000;
  }

  // ----- Thermometers -----

  // A name to offer when adding a thermometer: Smoker, Kettle, then "Thermometer 3"...
  function suggestDeviceName(existing) {
    var used = {};
    (existing || []).forEach(function (n) { used[String(n).trim().toLowerCase()] = true; });
    var first = ['Smoker', 'Kettle'];
    for (var i = 0; i < first.length; i++) if (!used[first[i].toLowerCase()]) return first[i];
    var n = (existing || []).length + 1;
    while (used['thermometer ' + n]) n++;
    return 'Thermometer ' + n;
  }

  // Typed thermometer name: 1-24 characters, not already used by another one (case-insensitive).
  // Returns {name} or {error}.
  function checkDeviceName(str, others) {
    var name = String(str == null ? '' : str).replace(/\s+/g, ' ').trim();
    if (!name) return { error: 'Give the thermometer a name.' };
    if (name.length > 24) return { error: 'Keep the name to 24 characters or fewer.' };
    var clash = (others || []).some(function (o) { return String(o).trim().toLowerCase() === name.toLowerCase(); });
    if (clash) return { error: 'Another thermometer is already called ' + name + '.' };
    return { name: name };
  }

  // Why a thermometer can't be removed right now, or '' when it can.
  function removeBlocker(d) {
    if (!d) return '';
    if (d.removable === false || d.source === 'config') {
      if (host()) return 'It can\u2019t be removed from here.';
      return 'Listed in config.toml on the Pi. Remove it there, then restart the bbq service.';
    }
    if (d.cook && d.cook.active) return 'It is cooking. End the cook on ' + d.name + ' first.';
    return '';
  }

  var BBQ = {
    isNum: isNum, fmtTemp: fmtTemp, fmtLimit: fmtLimit, fmtClock: fmtClock, fmtMMSS: fmtMMSS, fmtDuration: fmtDuration,
    fmtAgo: fmtAgo, fmtDay: fmtDay, parseTemp: parseTemp, rangeText: rangeText, sentence: sentence,
    errorFields: errorFields, buildProbeBody: buildProbeBody, splitSegments: splitSegments, buildPath: buildPath,
    niceStep: niceStep, yScaleDomain: yScaleDomain, chartDomain: chartDomain, spikeFree: spikeFree,
    timeTicks: timeTicks, mergeSamples: mergeSamples, filterSpan: filterSpan, filterRange: filterSpan,
    nearestIndex: nearestIndex, trendRate: trendRate, trendWord: trendWord,
    fmtRate: fmtRate, probeStatus: probeStatus, gaugeModel: gaugeModel, probeSummary: probeSummary,
    deriveAlerts: deriveAlerts, verdict: verdict, signalQuality: signalQuality, endReasonText: endReasonText,
    sourceText: sourceText, fmtGrace: fmtGrace, anyCooking: anyCooking, deviceGlance: deviceGlance,
    presetSummary: presetSummary, sameAlert: sameAlert, findPreset: findPreset, presetNote: presetNote,
    buildPresetBody: buildPresetBody,
    fmtMinutes: fmtMinutes, fmtEtaClock: fmtEtaClock, readyInfo: readyInfo, progressPct: progressPct,
    pickProbe: pickProbe, alertText: alertText, dropText: dropText, dropChoice: dropChoice,
    chartWindow: chartWindow, signalLevel: signalLevel, signalText: signalText, parseRoute: parseRoute,
    cookTitle: cookTitle, endedText: endedText, cookProbeName: cookProbeName, cookDuration: cookDuration, cookStatusText: cookStatusText,
    targetLines: targetLines, cookPeaks: cookPeaks, eventInfo: eventInfo,
    settingGroups: settingGroups, fmtSetting: fmtSetting, parseSetting: parseSetting, stepSetting: stepSetting,
    suggestDeviceName: suggestDeviceName, checkDeviceName: checkDeviceName, removeBlocker: removeBlocker,
    setUnit: setUnit, getUnit: getUnit, deg: deg, toUnit: toUnit, toUnitDelta: toUnitDelta, fromUnit: fromUnit,
    fromUnitDelta: fromUnitDelta, tempText: tempText, tempLimit: tempLimit, deltaText: deltaText, deltaLimit: deltaLimit,
    sameTemp: sameTemp, typedTemp: typedTemp, exampleTemp: exampleTemp,
    host: host, hostLabel: hostLabel, theHost: theHost, feature: feature, apiUrl: apiUrl,
    PROBE_COUNT: PROBE_COUNT, GAP_SECONDS: GAP_SECONDS
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = BBQ;
  if (typeof window !== 'undefined') window.BBQ = BBQ;
})();
