/* BBQ thermometer gateway UI: the app shell (connection, navigation, status, alerts), the Cook view and the
   sheets. Needs app.js (window.BBQ) and chart.js (window.BBQChart). pages.js adds History and Settings. */
(function () {
  'use strict';
  if (typeof document === 'undefined') return;

  var B = window.BBQ, Chart = window.BBQChart;
  var isNum = B.isNum, fmtTemp = B.fmtTemp, fmtLimit = B.fmtLimit, fmtClock = B.fmtClock, fmtDuration = B.fmtDuration,
    sentence = B.sentence;
  var PROBE_COUNT = B.PROBE_COUNT;
  var STALE_AFTER_MS = 8000;     // no state from the Pi for this long = offline
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var VIEWS = ['cook', 'history', 'settings'];

  var $ = function (id) { return document.getElementById(id); };
  var state = null;
  var conn = { online: true, lastUpdate: null, lastAt: 0, sse: false };
  var es = null, esRetryTimer = null, toastTimer = null;
  var cooks = [];
  var live = { cookId: null, samples: [], loading: false };   // the selected thermometer's running cook
  var last = { cookId: null, samples: [], loading: false };   // its most recent cook, shown when not cooking
  var chartSpan = 0, chartSig = '', chartPanel = null, chartSize = [0, 0];
  var hiddenLines = {};          // device id -> {probe number: true} for lines switched off in the legend
  var alertSig = '', announced = {}, lastAlerts = [];
  var dialogProbe = null, dialogDev = null, dropWas = 'default', endDev = null;
  var selDev = null, tabsSig = '', picks = {}, tapped = {};
  var presetSig = null, confirmDeleteId = null, editingPresetId = null, newPresetId = null;
  var route = { view: 'cook', cookId: null, section: null };
  var navClick = false, scrollPos = {}, firstRoute = true;
  var pendingSection = null;
  var listeners = {};
  var probeRows = [], heroTileSig = '';
  var confirmRun = null;

  try { selDev = localStorage.getItem('bbq.device'); } catch (e) { /* private mode */ }
  try { picks = JSON.parse(localStorage.getItem('bbq.probes') || '{}') || {}; } catch (e) { picks = {}; }

  // ---------- DOM helpers ----------

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function icon(name, cls) {
    var s = document.createElementNS(SVG_NS, 'svg');
    s.setAttribute('class', 'icon' + (cls ? ' ' + cls : ''));
    s.setAttribute('aria-hidden', 'true');
    var u = document.createElementNS(SVG_NS, 'use');
    u.setAttribute('href', '#i-' + name);
    s.appendChild(u);
    return s;
  }

  function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
  function setAttr(node, name, value) { if (node.getAttribute(name) !== value) node.setAttribute(name, value); }
  function each(list, fn) { Array.prototype.forEach.call(list, fn); }

  function on(name, fn) { (listeners[name] = listeners[name] || []).push(fn); }
  function emit(name, arg) { (listeners[name] || []).forEach(function (fn) { fn(arg); }); }

  function toast(msg, isError) {
    var t = $('toast');
    t.textContent = msg;
    t.className = 'toast' + (isError ? ' toast-error' : '');
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.hidden = true; }, isError ? 6000 : 2500);
  }

  // ---------- Talking to the Pi ----------

  function request(url, opts) {
    var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, 10000) : null;
    opts = opts || {};
    if (ctrl) opts.signal = ctrl.signal;
    opts.cache = 'no-store';
    // In Home Assistant the host maps the path and adds its login; on the Pi this is a plain fetch.
    var h = B.host();
    var sent = h && typeof h.fetch === 'function' ? h.fetch(B.apiUrl(url), opts) : fetch(B.apiUrl(url), opts);
    return sent.then(function (r) {
      clearTimeout(timer);
      return r.json().catch(function () { return null; }).then(function (data) {
        if (!r.ok) {
          var err = new Error((data && data.error) || (B.theHost(true) + ' answered with error ' + r.status));
          err.status = r.status;
          throw err;
        }
        return data;
      });
    }, function (e) {
      clearTimeout(timer);
      throw new Error(e && e.name === 'AbortError' ? B.theHost(true) + ' took too long to answer.' : 'Can\u2019t reach ' + B.theHost() + '.');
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
  function devProbe(devId, n) { var d = devById(devId); return d && d.probes ? d.probes[n - 1] : null; }
  function devPath(devId, rest) { return '/api/devices/' + encodeURIComponent(devId) + (rest || ''); }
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
    onCookChanged(activeCookId(curDev()));
    render();
  }

  // The probe on the big card: the one the cook tapped. A choice remembered from an earlier visit is
  // dropped when that socket is now empty and unused, so the card doesn't open on "Unplugged".
  function heroNumber(d) {
    if (!d) return 1;
    if (tapped[d.id] && d.probes[tapped[d.id] - 1]) return tapped[d.id];
    var pinned = picks[d.id];
    var p = pinned ? d.probes[pinned - 1] : null;
    if (p && (isNum(p.value) || (p.mode && p.mode !== 'off'))) return pinned;
    return B.pickProbe(d, lastAlerts);
  }

  function selectProbe(n) {
    var d = curDev();
    if (!d) return;
    picks[d.id] = tapped[d.id] = n;
    try { localStorage.setItem('bbq.probes', JSON.stringify(picks)); } catch (e) { /* ignore */ }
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
    // °C or °F, chosen in Settings. Switching it reloads the page, so nothing
    // drawn in the old unit (charts, open forms) is left behind.
    var prevUnit = B.getUnit();
    B.setUnit(s.units);
    if (!first && B.getUnit() !== prevUnit) { location.reload(); return; }
    // After an update the Pi runs new code: load the matching page too.
    if (!first && s.version && state.version && s.version !== state.version) { location.reload(); return; }
    if (first) unitLabels();
    var prevCook = state ? activeCookId(curDev()) : null;
    var prevDev = state && curDev() ? curDev().id : null;
    state = s;
    if (!devById(selDev)) selDev = devices().length ? devices()[0].id : null;
    var curCook = activeCookId(curDev());
    if (first || curCook !== prevCook || selDev !== prevDev) onCookChanged(curCook);
    render();
    if (wasOffline) { pollLive(); loadCooks(); }
  }

  // The fixed "°C" next to inputs and the big reading.
  function unitLabels() {
    each(document.querySelectorAll('.temp-unit, #hero-unit'), function (n) {
      if (/^\u00b0[CF]$/.test(n.textContent.trim())) n.textContent = B.deg();
    });
    each(document.querySelectorAll('.deg-c'), function (n) { n.textContent = B.getUnit(); });
  }

  var startedAt = Date.now();
  function checkStale() {
    if (conn.online && Date.now() - (conn.lastAt || startedAt) > STALE_AFTER_MS) {
      conn.online = false;
      render();
    }
  }

  // Live updates from a host (Home Assistant's websocket), dressed as an EventSource for the code below:
  // readyState 1 once a state arrived, 2 once it failed or was closed.
  function hostStream(h, onState, onError) {
    var stream = { readyState: 0, stop: null };
    stream.close = function () {
      stream.readyState = 2;
      var f = stream.stop;
      stream.stop = null;
      if (typeof f === 'function') { try { f(); } catch (e) { /* ignore */ } }
    };
    var stop = null;
    try {
      stop = h.subscribe(function (s) {
        if (stream.readyState === 2) return;
        stream.readyState = 1;
        onState(s);
      }, function (err) {
        if (stream.readyState === 2) return;
        stream.close();
        onError(err);
      });
    } catch (e) {
      stream.readyState = 2;
      setTimeout(function () { onError(e); }, 0);
      return stream;
    }
    stream.stop = stop;
    if (stream.readyState === 2) stream.close();
    return stream;
  }

  function connectSse() {
    clearTimeout(esRetryTimer);
    if (es) es.close();
    var h = B.host();
    if (h && typeof h.subscribe === 'function') {
      es = hostStream(h, function (s) {
        conn.sse = true;
        try { receive(s); } catch (e) { /* ignore a malformed state */ }
      }, function () {
        conn.sse = false;
        esRetryTimer = setTimeout(connectSse, 5000);
      });
      return;
    }
    if (typeof EventSource === 'undefined') return;
    es = new EventSource(B.apiUrl('/api/events'));
    es.addEventListener('state', function (ev) {
      conn.sse = true;
      try { receive(JSON.parse(ev.data)); } catch (e) { /* ignore a malformed frame */ }
    });
    es.addEventListener('error', function () {
      conn.sse = false;
      if (es.readyState === 2) esRetryTimer = setTimeout(connectSse, 5000);
    });
  }

  // ---------- Navigation ----------

  function routeKey(r) { return r.view + (r.cookId != null ? '/' + r.cookId : ''); }

  function navigate(hash, replace) {
    navClick = true;
    if (replace) {
      history.replaceState(null, '', hash);
      applyRoute();
    } else if (location.hash === hash) {
      applyRoute();
    } else {
      location.hash = hash;
    }
  }

  function applyRoute() {
    var prev = route;
    route = B.parseRoute(location.hash);
    document.body.setAttribute('data-view', route.view);
    document.documentElement.setAttribute('data-view', route.view);
    if (route.view !== 'cook') setChartFull(false);
    renderFsButton();
    VIEWS.forEach(function (v) { $('view-' + v).hidden = v !== route.view; });
    each(document.querySelectorAll('[data-nav]'), function (a) {
      if (a.getAttribute('data-nav') === route.view) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
    emit('route', route);
    if (route.view === 'cook') renderChart();

    if (route.view === 'settings') showSettingsGroup(route.section);
    var target = sectionTarget(route.section);
    if (navClick || firstRoute) {
      if (firstRoute && !state) pendingSection = route.section;
      if (target) target.scrollIntoView({ block: 'start' });
      else window.scrollTo(0, 0);
    } else {
      window.scrollTo(0, scrollPos[routeKey(route)] || 0);
    }
    // Keyboard and screen-reader users land on the new view's heading.
    if (navClick && !firstRoute && routeKey(prev) !== routeKey(route)) {
      var head = route.view === 'history' ? (route.cookId != null ? $('cd-title') : $('hist-h'))
        : route.view === 'settings' ? $('set-h') : $('main');
      if (head) { try { head.focus({ preventScroll: true }); } catch (e) { head.focus(); } }
    }
    navClick = false;
    firstRoute = false;
  }

  // ---------- Settings tabs ----------

  // Each Settings card lives in one tab. A link to a card (#/settings/update) opens its tab;
  // a bare #/settings opens the last tab used.
  var SETTINGS_GROUP = {
    thermometers: 'thermometers', probes: 'thermometers',
    alerts: 'alerts', notify: 'alerts', timings: 'alerts',
    cooking: 'cooking', presets: 'cooking', units: 'cooking',
    about: 'about', update: 'about', connection: 'about'
  };
  var settingsGroup = 'thermometers';

  // The card a Settings link points at. A tab's own link (#/settings/alerts) shows the tab from its top.
  function sectionTarget(section) {
    if (!section || SETTINGS_GROUP[section] === section) return null;
    return $('set-' + section);
  }

  function showSettingsGroup(section) {
    if (section && SETTINGS_GROUP[section]) settingsGroup = SETTINGS_GROUP[section];
    each(document.querySelectorAll('#view-settings .set-group'), function (g) {
      g.hidden = g.getAttribute('data-group') !== settingsGroup;
    });
    each(document.querySelectorAll('#set-tabs .set-tab'), function (a) {
      if (a.getAttribute('data-group') === settingsGroup) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
  }

  // ---------- Rendering ----------

  function render() {
    var alerts = lastAlerts = B.deriveAlerts(state, conn);
    document.body.classList.toggle('is-offline', !conn.online);
    renderBar(alerts);
    renderConn();
    renderUpdateChip();
    renderAlerts(alerts);
    if (!state) return;
    renderTabs(alerts);
    var d = curDev();
    $('cook-grid').hidden = !d;
    if (d) {
      renderHero(d, alerts);
      renderProbes(d, alerts);
      renderCook(d);
      renderChartIfChanged();
    }
    renderPresetsIfChanged();
    if (dialogProbe != null && $('probe-dialog').open) renderDialogNow();
    emit('state', state);
    // A link straight to a Settings section: its content only exists now, so scroll to it again.
    if (pendingSection) {
      var target = sectionTarget(pendingSection);
      pendingSection = null;
      if (target) target.scrollIntoView({ block: 'start' });
    }
  }

  var TONE_ICON = { ok: 'check-circle', idle: 'pause-circle', offline: 'offline', warn: 'alert-circle', bad: 'alert-circle', ember: 'alert-circle' };

  // The soonest "ready at" across everything that is cooking, for the status line.
  function nextReady() {
    var best = null;
    devices().forEach(function (d) {
      if (!(d.cook && d.cook.active) || !(d.link && d.link.up)) return;
      (d.probes || []).forEach(function (p) {
        var r = B.readyInfo(p, state.rules, state.now);
        if (r && r.state === 'eta' && (!best || r.at < best.at)) best = { at: r.at, clock: r.clock, name: probeName(p) };
      });
    });
    return best;
  }

  function renderBar(alerts) {
    var v = B.verdict(state, alerts);
    var bar = $('bar');
    setAttr(bar, 'data-tone', v.tone);
    setText($('verdict-text'), v.text);
    setAttr($('bar-icon'), 'href', '#i-' + (TONE_ICON[v.tone] || 'pause-circle'));
    var meta = [];
    if (state) {
      var d0 = curDev(), list = devices();
      if (!conn.online) meta.push('last update ' + fmtClock(conn.lastUpdate || state.now));
      if (list.length > 1) {
        var cooking = list.filter(function (d) { return d.cook && d.cook.active; }).length;
        meta.push(cooking + ' of ' + list.length + ' thermometers cooking');
      } else if (d0) {
        var c = d0.cook || {}, l = d0.link || {};
        if (c.active && c.started_at) meta.push('cooking for ' + fmtDuration(state.now - c.started_at));
        if (conn.online && !l.up) meta.push(l.lost_contact ? 'no signal' : isNum(l.silence_seconds) ? 'no signal for ' + fmtDuration(l.silence_seconds) : 'waiting for the thermometer');
      }
      var soon = conn.online && v.tone === 'ok' ? nextReady() : null;
      if (soon) meta.push(soon.name + ' ready ' + soon.clock);
      if (state.source && state.source !== 'ble' && state.source !== 'home_assistant') meta.push(state.source === 'simulate' ? 'simulated data' : 'replayed data');
    }
    var line = meta.join(', ');
    setText($('bar-meta'), line.charAt(0).toUpperCase() + line.slice(1));
    document.title = state ? (v.tone === 'ok' || v.tone === 'idle' ? 'BBQ' : '\u26a0 ' + v.text) : 'BBQ';
    setText($('sticky-text'), v.text);
    setAttr($('sticky'), 'data-tone', v.tone);
    updateSticky();
  }

  // A slim copy of the status follows you down the page while something needs you.
  var barVisible = true;
  function updateSticky() {
    var tone = $('bar').getAttribute('data-tone');
    var urgent = tone === 'warn' || tone === 'bad' || tone === 'ember' || tone === 'offline';
    $('sticky').hidden = barVisible || !urgent;
  }

  function cap(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }

  // The top bar's Update button: a newer version, one planned for after the cook, or one running.
  function renderUpdateChip() {
    var chip = $('upd-chip'), up = (state && state.update) || {}, job = up.job || {};
    var running = !!(up.requested || job.state === 'running');
    var ver = up.latest ? up.latest.version : '';
    var st = running ? 'running' : up.after_cook ? 'planned' : up.available && up.latest ? 'available' : '';
    chip.hidden = !B.feature('update') || !st || !conn.online && st !== 'running';
    if (chip.hidden) return;
    setAttr(chip, 'data-state', st);
    setText($('upd-text'), st === 'running' ? 'Updating' : st === 'planned' ? 'Planned' : 'Update');
    var long = st === 'running' ? 'Updating ' + B.theHost() + (job.version ? ' to ' + job.version : '')
      : st === 'planned' ? B.theHost(true) + ' updates to ' + ver + ' when the cook ends'
      : 'Update available: ' + ver + '. Tap to see it.';
    setAttr(chip, 'title', long);
    setAttr(chip, 'aria-label', long);
  }

  function renderConn() {
    var bt = $('conn-bt'), pi = $('conn-pi');
    var d = state ? curDev() : null;
    var btText, btState, level = 0, btLong;
    var radio = (state && state.radio) || {};
    var on = B.host() ? 'in ' + B.theHost() : 'on the Pi';
    if (!state) { btText = ''; btState = 'wait'; btLong = 'Bluetooth: waiting for ' + B.theHost(); }
    else if (!conn.online) { btText = ''; btState = 'idle'; btLong = 'Bluetooth signal unknown while ' + B.theHost() + ' can\u2019t be reached'; }
    else if (radio.ok === false) { btText = 'Bluetooth off'; btState = 'bad'; btLong = 'Bluetooth isn\u2019t working ' + on; }
    else if (!d) { btText = 'No thermometer'; btState = 'idle'; btLong = 'No thermometer yet'; }
    else {
      var l = d.link || {};
      var who = isMulti() ? d.name + ' ' : '';
      if (l.up) {
        level = B.signalLevel(l.rssi);
        var q = B.signalQuality(l.rssi);
        btText = q ? cap(q) : 'Live';
        btState = level >= 3 || !q ? 'ok' : 'warn';
        btLong = who + 'Bluetooth signal ' + (q ? q + ', ' + l.rssi + ' dBm' : 'live');
      } else {
        btText = 'No signal';
        btState = d.cook && d.cook.active ? 'bad' : 'idle';
        btLong = who + 'Bluetooth: no signal' + (isNum(l.silence_seconds) ? ' for ' + fmtDuration(l.silence_seconds) : '');
      }
    }
    setAttr(bt, 'data-level', String(level));
    setAttr(bt, 'data-state', btState);
    setText($('conn-bt-text'), btText);
    var piText = !conn.online ? 'Offline' : state ? 'Live' : 'Connecting';
    setAttr(pi, 'data-state', !conn.online ? 'bad' : state ? 'ok' : 'wait');
    setText($('conn-pi-text'), piText);
    var label = btLong + '. ' + B.hostLabel() + ' ' + (!conn.online ? 'can\u2019t be reached' : state ? 'connected' : 'connecting') + '. Open connection details.';
    setAttr($('conn'), 'aria-label', label);
    setAttr($('conn'), 'title', btLong + '. ' + B.hostLabel() + ': ' + piText.toLowerCase());
  }

  var ALERT_ICON = { offline: 'offline', bad: 'alert-circle', ember: 'flame', warn: 'alert-circle', quiet: 'clock', info: 'pause-circle' };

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
        item.appendChild(icon(a.key.indexOf('soon-') >= 0 ? 'clock' : ALERT_ICON[a.tone] || 'alert-circle', 'alert-icon'));
        var text = el('div', 'alert-text');
        text.appendChild(el('p', 'alert-title', a.title));
        text.appendChild(el('p', 'alert-detail', a.detail));
        // Cards are kept to a line or two; a tap on the text opens it in full.
        text.setAttribute('title', a.detail);
        text.addEventListener('click', function () { item.classList.toggle('is-open'); });
        item.appendChild(text);
        if (a.actions.length) {
          var row = el('div', 'alert-actions');
          a.actions.forEach(function (act, i) {
            var b = el('button', 'btn ' + (i === 0 ? 'btn-on-alert' : 'btn-on-alert-2'), act.label);
            b.type = 'button';
            b.setAttribute('data-alert-key', a.key + ':' + act.id);
            // Actions need the Pi; while it can't be reached they would only fail.
            b.disabled = !conn.online && act.id !== 'thermometers' && act.id !== 'update';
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
        if (d) { setText(d, a.detail); setAttr(d.parentNode, 'title', a.detail); }
      });
    }
  }

  function runAlertAction(id, a, btn) {
    if (id === 'end') { openEndDialog(a.dev, btn); return; }
    if (id === 'thermometers') { navigate('#/settings/thermometers'); return; }
    if (id === 'update') { navigate('#/settings/update'); return; }
    btn.disabled = true;
    var done = function () { btn.disabled = false; };
    if (id === 'ack') action(devPath(a.dev, '/probes/' + a.probe + '/ack'), {}, 'Acknowledged').then(done, done);
    else if (id === 'snooze') {
      action(devPath(a.dev, '/probes/' + a.probe + '/snooze'), {},
        'Snoozed for ' + ((state && state.rules && state.rules.snooze_minutes) || 5) + ' min').then(done, done);
    } else if (id === 'start') startCook(a.dev).then(done, done);
    else if (id === 'resume') resumeCook(a.dev, a.cookId).then(done, done);
    else if (id === 'keepnew') action(devPath(a.dev, '/cook/keep-new'), {}, 'Kept as a new cook').then(done, done);
  }

  // The thermometer switcher; only shown with two or more.
  function renderTabs(alerts) {
    var nav = $('devtabs'), list = devices();
    var multi = list.length > 1;
    nav.hidden = !multi;
    if (!multi) { tabsSig = ''; return; }
    var sig = list.map(function (d) { return d.id; }).join('|');
    if (sig !== tabsSig) {
      tabsSig = sig;
      nav.textContent = '';
      nav.style.setProperty('--tabs', String(list.length));
      list.forEach(function (d) {
        var b = el('button', 'devtab');
        b.type = 'button';
        b.setAttribute('data-dev', d.id);
        var top = el('span', 'devtab-top');
        top.appendChild(el('span', 'devtab-name'));
        var status = el('span', 'devtab-status');
        status.appendChild(el('span'));
        status.appendChild(el('span', 'devtab-dur'));
        top.appendChild(status);
        b.appendChild(top);
        var row = el('span', 'devtab-readings');
        for (var i = 1; i <= PROBE_COUNT; i++) {
          var cell = el('span', 'devtab-reading p' + i);
          cell.appendChild(el('span', 'devtab-num'));
          cell.appendChild(el('span', 'devtab-deg'));
          row.appendChild(cell);
        }
        b.appendChild(row);
        b.addEventListener('click', function () { selectDevice(d.id); });
        nav.appendChild(b);
      });
    }
    var cur = curDev();
    list.forEach(function (d, i) {
      var b = nav.children[i];
      var g = B.deviceGlance(d, alerts, state.now);
      setAttr(b, 'aria-pressed', cur && cur.id === d.id ? 'true' : 'false');
      setAttr(b, 'data-tone', g.tone);
      setText(b.querySelector('.devtab-name'), d.name);
      // Two parts, so a narrow tab breaks the line after "Cooking" and keeps "2 h 14 min" together.
      var parts = /^(Cooking )(.+)$/.exec(g.status);
      var st = b.querySelector('.devtab-status');
      setText(st.firstChild, parts ? parts[1] : g.status);
      setText(st.lastChild, parts ? parts[2] : '');
      var cells = b.querySelectorAll('.devtab-reading');
      var aria = [];
      g.readings.forEach(function (r, j) {
        if (!cells[j]) return;
        setText(cells[j].firstChild, r.value == null ? '\u2013' : B.tempText(r.value, 0));
        setText(cells[j].lastChild, r.value == null ? '' : '\u00b0');
        cells[j].classList.toggle('is-empty', r.value == null);
        if (r.value != null) aria.push(probeName(d.probes[j]) + ' ' + B.tempText(r.value) + ' degrees');
      });
      // Last-known numbers must not look current once the thermometer has gone quiet.
      var old = !!(d.link && d.link.up === false) && aria.length > 0;
      b.classList.toggle('is-stale', old);
      setAttr(b, 'aria-label', d.name + ', ' + g.status +
        (aria.length ? ', ' + (old ? 'old readings: ' : '') + aria.join(', ') : ''));
    });
  }

  // ---------- Cook view: the selected probe ----------

  function liveBase(n) {
    var d = curDev();
    if (!d || activeCookId(d) == null || live.cookId !== activeCookId(d)) return null;
    if (live.minsFor !== live.samples.length) {
      var mins = [null, null, null, null];
      live.samples.forEach(function (r) {
        for (var k = 1; k <= PROBE_COUNT; k++) if (isNum(r[k]) && (mins[k - 1] === null || r[k] < mins[k - 1])) mins[k - 1] = r[k];
      });
      live.mins = mins;
      live.minsFor = live.samples.length;
    }
    return live.mins[n - 1];
  }

  function tile(spec) {
    var t = el('div', 'tile' + (spec.wide ? ' tile-wide' : '') + (spec.cls ? ' ' + spec.cls : ''));
    t.setAttribute('data-key', spec.key);
    t.appendChild(icon(spec.icon, 'tile-icon'));
    t.appendChild(el('span', 'tile-label', spec.label));
    var v = el('span', 'tile-value');
    v.appendChild(el('span', 'tile-num'));
    var flag = el('abbr', 'tile-flag');
    flag.hidden = true;
    v.appendChild(flag);
    t.appendChild(v);
    t.appendChild(el('span', 'tile-sub'));
    return t;
  }

  function heroTiles(p, stale) {
    var deg = B.deg(), out = [];
    if (!isNum(p.value) && p.mode === 'off') return out;
    if (p.mode === 'target' && isNum(p.target)) {
      out.push({ key: 'target', icon: 'target', label: 'Target', value: B.tempLimit(p.target) + deg });
      var reached = p.reached || (isNum(p.value) && p.value >= p.target);
      out.push({ key: 'togo', icon: 'thermometer', label: 'To go',
        value: !isNum(p.value) ? '\u2013' : reached ? 'Reached' : B.deltaText(p.target - p.value) + deg });
      var r = isNum(p.value) ? B.readyInfo(p, state.rules, state.now) : null;
      if (r && r.state !== 'reached') {
        if (stale) out.push({ key: 'ready', icon: 'clock', label: 'Ready at', value: '\u2013', sub: 'No live reading', wide: true });
        else if (r.state === 'eta') {
          out.push({ key: 'ready', icon: 'clock', label: 'Ready at', value: r.clock, sub: r.inText, flag: 'est.', flagTitle: r.basis, wide: true, cls: 'tile-minor' });
        } else if (r.state === 'flat') out.push({ key: 'ready', icon: 'clock', label: 'Ready at', value: 'Not rising', sub: '', wide: true, cls: 'tile-soft' });
        else out.push({ key: 'ready', icon: 'clock', label: 'Ready at', value: '\u2013', sub: r.text, wide: true });
      }
    } else if (p.mode === 'range' && (isNum(p.low) || isNum(p.high))) {
      var both = isNum(p.low) && isNum(p.high);
      if (isNum(p.low)) out.push({ key: 'low', icon: 'fall', label: both ? 'Min' : 'At least', value: B.tempLimit(p.low) + deg });
      if (isNum(p.high)) out.push({ key: 'high', icon: 'rise', label: both ? 'Max' : 'At most', value: B.tempLimit(p.high) + deg });
      if (isNum(p.value) && isNum(p.high) && p.value > p.high) {
        out.push({ key: 'off-by', icon: 'alert-circle', label: 'Over by', value: B.deltaText(p.value - p.high) + deg, wide: true, cls: 'tile-hot' });
      } else if (isNum(p.value) && isNum(p.low) && p.value < p.low) {
        out.push({ key: 'off-by', icon: 'alert-circle', label: 'Under by', value: B.deltaText(p.low - p.value) + deg, wide: true, cls: 'tile-cold' });
      }
    } else {
      out.push({ key: 'none', icon: 'bell', label: 'Alert', value: 'None set', sub: 'Set a target for meat or a range for the grill.', wide: true, cls: 'tile-soft' });
    }
    return out;
  }

  function renderHero(d, alerts) {
    var n = heroNumber(d), p = d.probes[n - 1];
    if (!p) return;
    var hero = $('hero');
    var stale = !conn.online || !(d.link && d.link.up);
    var plugged = isNum(p.value);
    var st = B.probeStatus(p);
    var specs = heroTiles(p, stale);
    var cls = 'card hero p' + n + (stale && plugged ? ' is-stale' : '') + (plugged ? '' : ' is-unplugged') + (specs.length ? ' has-tiles' : '');
    if (hero.className !== cls) hero.className = cls;
    setAttr(hero, 'data-tone', st.tone);
    setText($('hero-socket'), String(n));
    setText($('hero-name'), probeName(p));
    setAttr($('hero-setup'), 'aria-label', 'Set up ' + probeName(p));

    var chip = $('hero-chip');
    var chipText = stale && plugged ? 'Old reading' : st.text, chipTone = stale && plugged ? 'idle' : st.tone;
    chip.hidden = !chipText;
    setText(chip, chipText);
    var chipCls = 'pill pill-' + chipTone;
    if (chip.className !== chipCls) chip.className = chipCls;

    setText($('hero-num'), plugged ? B.tempText(p.value) : 'Unplugged');
    $('hero-unit').hidden = !plugged;

    var rate = p.trend ? p.trend.rate_per_min : null;
    var showRate = plugged && !stale && isNum(rate) && Math.abs(rate) >= 0.05;
    // Under the number: how fast it is moving or, for an old reading, when it was taken.
    var note = '', since = null;
    if (!plugged) note = 'Nothing in socket ' + n + '. Plug a probe in to see its temperature.';
    else if (!conn.online) {
      since = conn.lastUpdate || state.now;
      note = 'From ' + fmtClock(since) + ', before ' + B.theHost() + ' went quiet.';
    } else if (stale) {
      var sil = d.link && d.link.silence_seconds;
      since = isNum(sil) ? state.now - sil : null;
      note = isNum(sil) ? 'From ' + fmtClock(since) + ', the last time the thermometer was heard.' : 'The thermometer hasn\u2019t been heard yet.';
    }
    $('hero-rate').hidden = !(showRate || since != null);
    if (showRate) {
      setText($('hero-rate-text'), B.fmtRate(rate));
      setAttr($('hero-rate-icon'), 'href', rate > 0 ? '#i-rise' : '#i-fall');
      setAttr($('hero-rate'), 'title', 'Average over the last ' + B.fmtMinutes(Math.min(p.trend.basis_minutes || 0,
        (state.rules && state.rules.trend_window_minutes) || Infinity)));
    } else if (since != null) {
      setText($('hero-rate-text'), 'From ' + fmtClock(since));
      setAttr($('hero-rate-icon'), 'href', '#i-clock');
      setAttr($('hero-rate'), 'title', note);
    }
    $('hero-note').hidden = !note;
    setText($('hero-note'), note);

    // Tiles: rebuilt only when their set changes, so the numbers update in place.
    var box = $('hero-tiles');
    var sig = specs.map(function (s) { return s.key + ':' + s.label + ':' + (s.cls || ''); }).join('|');
    if (sig !== heroTileSig) {
      heroTileSig = sig;
      box.textContent = '';
      specs.forEach(function (s) { box.appendChild(tile(s)); });
      box.setAttribute('data-count', String(specs.length));
    }
    specs.forEach(function (s, i) {
      var t = box.children[i];
      setText(t.querySelector('.tile-num'), s.value);
      setText(t.querySelector('.tile-sub'), s.sub || '');
      var flag = t.querySelector('.tile-flag');
      flag.hidden = !s.flag;
      setText(flag, s.flag || '');
      if (s.flagTitle) { setAttr(flag, 'title', s.flagTitle); setAttr(t, 'title', s.flagTitle); }
      else { flag.removeAttribute('title'); t.removeAttribute('title'); }
    });

    var isTarget = plugged && p.mode === 'target' && isNum(p.target);
    $('hero-progress').hidden = !isTarget;
    if (isTarget) {
      var base = liveBase(n);
      var pct = B.progressPct(p.value, p.target, base);
      $('hero-fill').style.width = pct + '%';
      setText($('hero-pct'), pct + '%');
      var track = $('hero-track');
      setAttr(track, 'aria-valuenow', String(pct));
      var from = isNum(base) && base < p.target ? Math.min(base, p.value) : 0;
      var span = pct + '% of the way from ' + B.tempLimit(from) + '\u00a0' + B.deg() + ' to ' + B.tempLimit(p.target) + '\u00a0' + B.deg();
      setAttr(track, 'aria-valuetext', span);
      setAttr($('hero-progress'), 'title', span);
    }
    var gm = plugged && p.mode === 'range' ? B.gaugeModel(p) : null;
    $('hero-range').hidden = !gm;
    if (gm) {
      $('hero-band').style.left = (gm.band[0] * 100).toFixed(1) + '%';
      $('hero-band').style.width = ((gm.band[1] - gm.band[0]) * 100).toFixed(1) + '%';
      $('hero-needle').style.left = (gm.needle * 100).toFixed(1) + '%';
      setText($('hero-range-text'), B.probeSummary(p));
    }

    var foot = [];
    if (p.mode && p.mode !== 'off' && p.drop) foot.push('Drop alert: ' + B.dropText(p.drop));
    var pn = B.presetNote(p, state.presets);
    if (pn) foot.push(pn);
    setText($('hero-foot'), foot.join('. '));
    $('hero-foot').hidden = !foot.length;
  }

  // ---------- Cook view: all four probes ----------

  function buildProbeRows() {
    var root = $('probes');
    root.textContent = '';
    probeRows = [];
    for (var i = 1; i <= PROBE_COUNT; i++) {
      (function (n) {
        var li = el('li');
        var b = el('button', 'probe p' + n);
        b.type = 'button';
        b.setAttribute('data-probe', String(n));
        // Socket number as on the thermometer: renamed probes would otherwise hide which socket they are in.
        var ring = el('span', 'ring', String(n));
        ring.setAttribute('aria-hidden', 'true');
        var main = el('span', 'probe-main');
        var name = el('span', 'probe-name', 'Probe ' + n);
        var sub = el('span', 'probe-sub');
        main.appendChild(name); main.appendChild(sub);
        var stateBox = el('span', 'probe-state');
        var value = el('span', 'probe-value');
        var num = el('span', 'num', '--');
        var deg = el('span', 'deg', '\u00b0');
        deg.appendChild(el('span', 'deg-c', B.getUnit()));
        value.appendChild(num); value.appendChild(deg);
        var un = el('span', 'pill pill-dashed probe-unplugged', 'Unplugged');
        var dash = el('span', 'probe-dash', '\u2013');
        stateBox.appendChild(value); stateBox.appendChild(un); stateBox.appendChild(dash);
        var flag = el('span', 'probe-flag');
        flag.hidden = true;
        b.appendChild(ring); b.appendChild(main); b.appendChild(stateBox); b.appendChild(flag);
        b.appendChild(icon('chevron-right', 'probe-chevron'));
        b.addEventListener('click', function () { selectProbe(n); });
        li.appendChild(b);
        root.appendChild(li);
        probeRows.push({ b: b, name: name, sub: sub, num: num, flag: flag });
      })(i);
    }
  }

  function renderProbes(d, alerts) {
    var stale = !conn.online || !(d.link && d.link.up);
    var sel = heroNumber(d);
    (d.probes || []).slice(0, PROBE_COUNT).forEach(function (p, i) {
      var r = probeRows[i];
      if (!r) return;
      var plugged = isNum(p.value);
      var st = B.probeStatus(p);
      var name = probeName(p);
      setText(r.name, name);
      setText(r.sub, p.mode && p.mode !== 'off' ? B.alertText(p) : '');
      setText(r.num, plugged ? B.tempText(p.value) : '');
      r.b.classList.toggle('is-unplugged', !plugged);
      r.b.classList.toggle('is-stale', stale);
      setAttr(r.b, 'aria-pressed', sel === p.number ? 'true' : 'false');
      setAttr(r.b, 'data-tone', st.tone);
      var mine = alerts.filter(function (a) { return a.dev === d.id && a.probe === p.number && a.tone !== 'info' && a.tone !== 'quiet'; });
      r.flag.hidden = !mine.length;
      setAttr(r.flag, 'data-tone', mine.length ? mine[0].tone : '');
      setAttr(r.b, 'aria-label', 'Probe ' + p.number + (name !== 'Probe ' + p.number ? ', ' + name : '') + ', ' +
        (plugged ? (stale ? 'old reading ' : '') + B.tempText(p.value) + ' degrees' + (st.text && !stale ? ', ' + st.text : '') : 'unplugged') +
        (p.mode && p.mode !== 'off' ? ', ' + B.alertText(p) : '') + (mine.length ? ', needs you' : ''));
    });
  }

  function renderCook(d) {
    setText($('cook-title'), isMulti() ? 'Cook on ' + d.name : 'Cook');
    var c = d.cook || {}, rules = state.rules || {};
    var resume = !c.active && c.resumable;
    $('btn-start').hidden = !!c.active;
    $('btn-resume').hidden = !resume;
    $('btn-end').hidden = !c.active;
    $('btn-start').disabled = !conn.online;
    $('btn-resume').disabled = !conn.online;
    $('btn-end').disabled = !conn.online;
    // With a cook to resume, Resume is the main button and Start the other choice.
    $('btn-start').classList.toggle('btn-primary', !resume);
    setText($('btn-start'), resume ? 'Start new cook' : 'Start cook');
    if (c.active) {
      setText($('cook-text'), c.started_at
        ? 'Cooking since ' + fmtClock(c.started_at) + ' (' + fmtDuration(state.now - c.started_at) + ').'
        : 'Cooking.');
      setText($('cook-hint'), 'End the cook when the food is off, so the thermometer going quiet doesn\u2019t alert you.');
    } else {
      setText($('cook-text'), 'Not cooking. Alerts are off.');
      setText($('cook-hint'), resume
        ? 'Your last cook ' + B.endedText(resume, state.now) + '. Resume it to carry on with the same chart and ' +
          'history, or start a new one.'
        : c.auto_start_blocked
        ? 'The next cook starts by itself once the thermometer has been off for ' + (rules.new_cook_gap_minutes || 30) +
          ' min, or press Start cook now.'
        : 'A cook starts by itself when a probe is plugged in. You can also start one now.');
    }
  }

  function lowerFirst(s) { return s ? s.charAt(0).toLowerCase() + s.slice(1) : s; }

  // ---------- Sheets (shared) ----------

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
    if (d.id === 'presets-dialog') { confirmDeleteId = null; renderPresetLists(); }
    if (d.id === 'confirm-dialog') confirmRun = null;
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
    pd: { name: 'pd-name', target: 'pd-target-input', low: 'pd-low', high: 'pd-high', dropc: 'pd-drop-c', dropmin: 'pd-drop-min' },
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
    each(document.querySelectorAll('input[name="' + name + '"]'), function (r) { r.checked = r.value === value; });
  }

  // A yes/no sheet for things that can't be undone. o: {title, text, confirm, cancel, run() -> Promise}.
  // The safe choice is focused first.
  function confirmSheet(o, opener) {
    setText($('cf-title'), o.title);
    setText($('cf-text'), o.text);
    setText($('cf-confirm'), o.confirm);
    setText($('cf-cancel'), o.cancel || 'Cancel');
    setText($('cf-error'), '');
    $('cf-confirm').disabled = false;
    confirmRun = o.run;
    openModal($('confirm-dialog'), opener);
    $('cf-cancel').focus();
  }

  // ---------- Probe set-up sheet ----------

  function selectedMode() { return checkedValue('mode', 'off'); }

  function showModeFields() {
    var m = selectedMode();
    $('pd-target').hidden = m !== 'target';
    $('pd-range').hidden = m !== 'range';
    $('pd-save-preset').hidden = m === 'off';
    $('pd-drop').hidden = m === 'off';
    $('pd-drop-custom').hidden = checkedValue('drop', 'default') !== 'custom';
  }

  function renderDialogNow() {
    var p = devProbe(dialogDev, dialogProbe);
    if (!p) return;
    setText($('pd-now'), (isNum(p.value) ? 'Now ' + B.tempText(p.value) + '\u00a0' + B.deg() : 'Unplugged') +
      (B.presetNote(p, state.presets) ? '. ' + B.presetNote(p, state.presets) : ''));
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
      b.appendChild(el('span', 'preset-values', B.presetSummary(pr)));
      if (p && p.preset_id === pr.id && B.sameAlert(p, pr)) {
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
      toast((rename ? pr.name : before) + ': ' + B.presetSummary(pr).toLowerCase());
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
    $('pd-target-input').value = B.tempLimit(p.target);
    $('pd-low').value = B.tempLimit(p.low);
    $('pd-high').value = B.tempLimit(p.high);
    $('pd-rename').checked = true;
    var r = state.rules || {};
    setText($('pd-target-help'), 'Your phone gets an alert when it reaches this, repeated every ' +
      (r.repeat_minutes || 2) + ' min until you acknowledge or snooze it.');
    setText($('pd-range-help'), 'Your phone gets an alert if it stays outside this range for ' +
      B.fmtGrace(r.range_grace_seconds) + '. Leave one box empty to watch only one side.');
    // Drop alert: the default from Settings, this probe's own rule, or off.
    dropWas = B.dropChoice(p, r);
    setChecked('drop', dropWas);
    setText($('pd-drop-default'), B.dropText({ enabled: true, c: r.drop_c, minutes: r.drop_minutes }));
    var dr = p.drop || {};
    $('pd-drop-c').value = B.deltaLimit(isNum(dr.c) ? dr.c : r.drop_c);
    $('pd-drop-min').value = fmtLimit(isNum(dr.minutes) ? dr.minutes : r.drop_minutes);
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
    var res = B.buildProbeBody({
      name: $('pd-name').value, mode: selectedMode(), target: $('pd-target-input').value,
      low: $('pd-low').value, high: $('pd-high').value,
      drop: { choice: checkedValue('drop', 'default'), c: $('pd-drop-c').value, minutes: $('pd-drop-min').value, was: dropWas }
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
      showFormError('pd', err.message, B.errorFields(err.message));
    });
  }

  // ---------- Presets: lists (sheet and Settings) and editor ----------

  function presetLists() { return [$('pm-list'), $('sp-list')]; }

  function renderPresetLists() {
    presetLists().forEach(function (ul) {
      if (ul.id === 'pm-list' && !$('presets-dialog').open) return;
      renderPresetList(ul);
    });
  }

  function renderPresetsIfChanged() {
    var sig = JSON.stringify(state.presets || []) + '|' + JSON.stringify(allProbes().map(function (p) {
      return [p.preset_id, p.mode, p.target, p.low, p.high];
    }));
    if (sig === presetSig) return;
    presetSig = sig;
    if ($('probe-dialog').open) renderPresetPicker();
    renderPresetLists();
  }

  function probesUsing(id) {
    return allProbes().filter(function (p) { return p.preset_id === id; });
  }

  function renderPresetList(ul) {
    var focusedKey = document.activeElement && ul.contains(document.activeElement) ? document.activeElement.getAttribute('data-pm-key') : null;
    var scope = ul.id;
    ul.textContent = '';
    var presets = (state && state.presets) || [];
    if (!presets.length) ul.appendChild(el('li', 'empty', 'No presets yet. Make one with New preset.'));
    presets.forEach(function (pr) {
      var li = el('li', 'preset-row' + (pr.id === newPresetId ? ' is-new' : ''));
      var main = el('div', 'preset-row-main');
      main.appendChild(el('p', 'preset-name', pr.name));
      main.appendChild(el('p', 'preset-values', B.presetSummary(pr)));
      li.appendChild(main);
      var row = el('div', 'preset-row-actions');
      var mk = function (label, key, cls, fn, aria) {
        var b = el('button', 'btn btn-sm ' + (cls || 'btn-quiet'), label);
        b.type = 'button';
        b.setAttribute('data-pm-key', pr.id + ':' + key);
        if (aria) b.setAttribute('aria-label', aria);
        b.addEventListener('click', function () { fn(b); });
        row.appendChild(b);
        return b;
      };
      if (confirmDeleteId === scope + ':' + pr.id) {
        var using = probesUsing(pr.id).length;
        li.appendChild(el('p', 'preset-confirm', 'Delete ' + pr.name + '?' +
          (using ? ' Probes using it keep their current settings.' : '')));
        mk('Keep', 'keep', 'btn', function () { confirmDeleteId = null; renderPresetList(ul); focusKey(ul, pr.id + ':delete'); });
        mk('Delete', 'confirm', 'btn-danger', function (b) { deletePreset(pr, b, ul); });
      } else {
        mk('Edit', 'edit', null, function (b) { openPresetEditor(pr, null, b); }, 'Edit ' + pr.name);
        mk('Duplicate', 'dup', null, function (b) { duplicatePreset(pr, b, ul); }, 'Duplicate ' + pr.name);
        mk('Delete', 'delete', 'btn-quiet btn-quiet-danger', function () {
          confirmDeleteId = scope + ':' + pr.id; renderPresetList(ul); focusKey(ul, pr.id + ':keep');
        }, 'Delete ' + pr.name);
      }
      li.appendChild(row);
      ul.appendChild(li);
    });
    if (focusedKey) focusKey(ul, focusedKey);
  }

  function focusKey(ul, key) {
    var b = ul.querySelector('[data-pm-key="' + key + '"]');
    if (b) b.focus();
  }

  function presetsChanged() {
    presetSig = null;
    return refreshState();
  }

  function deletePreset(pr, btn, ul) {
    btn.disabled = true;
    send('DELETE', '/api/presets/' + encodeURIComponent(pr.id), {}).then(function () {
      confirmDeleteId = null;
      toast('Deleted ' + pr.name);
      return presetsChanged().then(function () { (ul.id === 'pm-list' ? $('pm-new') : $('sp-new')).focus(); });
    }, function (err) {
      btn.disabled = false;
      toast(sentence(err.message), true);
    });
  }

  function duplicatePreset(pr, btn, ul) {
    btn.disabled = true;
    post('/api/presets/' + encodeURIComponent(pr.id) + '/duplicate', {}).then(function (res) {
      newPresetId = res && res.preset ? res.preset.id : null;
      toast('Made ' + (res && res.preset ? res.preset.name : 'a copy'));
      return presetsChanged().then(function () { if (newPresetId) focusKey(ul, newPresetId + ':edit'); });
    }, function (err) {
      btn.disabled = false;
      toast(sentence(err.message), true);
    });
  }

  function openPresetsDialog(opener) {
    confirmDeleteId = null;
    newPresetId = null;
    openModal($('presets-dialog'), opener);
    renderPresetList($('pm-list'));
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
    $('pe-target-input').value = B.tempLimit(v.target);
    $('pe-low').value = B.tempLimit(v.low);
    $('pe-high').value = B.tempLimit(v.high);
    $('pe-save').disabled = false;
    showPresetModeFields();
    openModal($('preset-dialog'), opener);
    $('pe-name').focus();
  }

  function submitPresetForm(ev) {
    ev.preventDefault();
    clearFieldErrors('pe');
    var res = B.buildPresetBody({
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
      showFormError('pe', err.message, B.errorFields(err.message));
    });
  }

  // "Save these values as a new preset" from the probe sheet.
  function saveProbeFormAsPreset() {
    clearFieldErrors('pd');
    var draft = B.buildPresetBody({
      name: 'x', mode: selectedMode(), target: $('pd-target-input').value, low: $('pd-low').value, high: $('pd-high').value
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
      loadCooks();
    }, function () {});
  }

  function resumeCook(devId, cookId) {
    if (cookId == null) return Promise.resolve();
    return action(devPath(devId, '/cook/resume'), { cook_id: cookId }, 'Cook resumed').then(function () {
      if (devId !== selDev) selectDevice(devId);
      loadCooks();
    }, function () {});
  }

  function openEndDialog(devId, opener) {
    var d = devById(devId);
    if (!d) return;
    endDev = devId;
    setText($('end-title'), isMulti() ? 'End the cook on ' + d.name + '?' : 'End this cook?');
    var r = (state && state.rules) || {};
    setText($('end-text'), 'Alerts stop and this cook moves to History. A new cook won\u2019t start by itself until ' +
      'the thermometer has been off for ' + (r.new_cook_gap_minutes || 30) + ' min, unless you press Start cook. ' +
      'Ended by mistake? Resume it from this page for the next 12 hours.');
    $('end-confirm').disabled = false;
    openModal($('end-dialog'), opener);
    $('end-cancel').focus();
  }

  // ---------- Samples for the Cook view's chart ----------

  function onCookChanged(cookId) {
    live.cookId = cookId;
    live.samples = [];
    live.minsFor = -1;
    if (cookId != null) loadLive();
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
      live.minsFor = -1;
      renderChart();
      if (state) render();
    }, function () {
      live.loading = false;
      // Don't leave "Loading the chart" up until the next poll: try again shortly.
      setTimeout(function () { if (live.cookId === id && !live.samples.length && !live.loading) loadLive(); }, 1500);
    });
  }

  function pollLive() {
    if (live.cookId == null || live.loading) return;
    if (!live.samples.length) { loadLive(); return; }
    var id = live.cookId, lastTs = live.samples[live.samples.length - 1][0];
    getJSON('/api/cooks/' + id + '/samples?since=' + encodeURIComponent(lastTs)).then(function (d) {
      if (live.cookId !== id || !d || !d.samples || !d.samples.length) return;
      B.mergeSamples(live.samples, d.samples);
      renderChart();
    }, function () {});
  }

  function loadCooks() {
    return getJSON('/api/cooks').then(function (d) {
      cooks = (d && d.cooks) || [];
      emit('cooks', cooks);
      if (state) renderChart();
    }, function () { /* the offline alert covers this */ });
  }

  // What the Cook view's chart shows: the selected thermometer's running cook, else its most recent one.
  // peek: only report it, don't start loading anything.
  function chartSource(peek) {
    var d = curDev();
    if (!d) return null;
    var id = activeCookId(d);
    if (id != null) return { id: id, live: true, samples: live.samples, loading: live.loading && !live.samples.length };
    var mine = cooks.filter(function (c) { return c.ended_at && (c.device_id == null || c.device_id === d.id); });
    if (!mine.length) return null;
    var c = mine[0];
    if (last.cookId !== c.id && !peek) {
      last = { cookId: c.id, samples: [], loading: true };
      getJSON('/api/cooks/' + c.id + '/samples').then(function (res) {
        if (last.cookId !== c.id) return;
        last.samples = (res && res.samples) || [];
        last.loading = false;
        renderChart();
      }, function () { if (last.cookId === c.id) { last.loading = false; renderChart(); } });
    }
    return { id: c.id, live: false, cook: c, samples: last.cookId === c.id ? last.samples : [], loading: last.cookId !== c.id || last.loading };
  }

  // Re-draw the chart when what it shows changes: the probe, names, alert settings, the estimate.
  function renderChartIfChanged() {
    var d = curDev();
    var n = heroNumber(d), p = d.probes[n - 1];
    var ready = p ? B.readyInfo(p, state.rules, state.now) : null;
    var sig = [d.id, n, activeCookId(d), conn.online && d.link && d.link.up, ready && ready.state === 'eta' ? Math.round(ready.at / 20) : ready && ready.state,
      d.probes.map(function (q) { return [q.name, q.mode, q.target, q.low, q.high, isNum(q.value)].join('/'); }).join('|')].join('#');
    if (sig !== chartSig) { chartSig = sig; renderChart(); }
  }

  function renderChart() {
    if (!chartPanel || !state) return;
    var d = curDev();
    var src = d ? chartSource() : null;
    var now = state.now;
    var onName = isMulti() && d ? ' on ' + d.name : '';
    setText($('chart-title'), (src ? (src.live ? 'This cook' : 'Last cook') : 'Chart') + onName);
    setText($('chart-sub'), src && !src.live && src.cook
      ? B.fmtDay(src.cook.started_at, now) + ', ' + lowerFirst(B.cookStatusText(src.cook, now)) + '. Alert lines only show for a running cook.' : '');
    $('chart-sub').hidden = !(src && !src.live);
    var csv = $('chart-csv');
    csv.hidden = !src;
    if (src) {
      setDownload(csv, '/api/cooks/' + encodeURIComponent(src.id) + '/csv', 'cook-' + src.id + '.csv');
      csv.setAttribute('aria-label', 'Download this cook as a CSV file');
    }
    if (route.view !== 'cook') return;

    var rows0 = src ? src.samples : [];
    if (!src || src.loading || !rows0.length) {
      chartPanel.render({ empty: src && src.loading ? 'Loading the chart\u2026'
        : !src ? 'No cooks yet. The chart appears once a cook starts.' : 'Waiting for the first readings.' });
      return;
    }
    var endTs = rows0[rows0.length - 1][0];
    if (src.live && now > endTs) endTs = now;
    var n = heroNumber(d), p = d.probes[n - 1];
    var linkUp = conn.online && d.link && d.link.up;
    var ready = src.live && linkUp && p ? B.readyInfo(p, state.rules, now) : null;
    var etaTs = ready && ready.state === 'eta' ? ready.at : null;
    var win = B.chartWindow(rows0[0][0], endTs, chartSpan, etaTs);
    var rows = B.filterSpan(rows0, chartSpan, endTs);
    if (!rows.length) rows = rows0.slice(-1);

    var present = [], names = {};
    for (var k = 1; k <= PROBE_COUNT; k++) {
      names[k] = src.live || !src.cook ? probeName(d.probes[k - 1]) : B.cookProbeName(src.cook, k);
      for (var i = 0; i < rows.length; i++) if (isNum(rows[i][k])) { present.push(k); break; }
    }
    var focus = present.indexOf(n) >= 0 ? n : present.length ? present[0] : null;
    var hidden = hiddenLines[d.id] || {};
    var visible = present.filter(function (q) { return q === focus || !hidden[q]; });
    var guide = null, projection = null;
    if (src.live && focus === n && p) {
      if (p.mode === 'target' && isNum(p.target)) guide = { kind: 'target', v: p.target, label: 'Target ' + B.tempLimit(p.target) + B.deg() };
      else if (p.mode === 'range' && (isNum(p.low) || isNum(p.high))) guide = { kind: 'range', low: p.low, high: p.high };
      if (etaTs != null) projection = { t: etaTs, v: p.target, label: 'Ready ' + ready.clock };
    }
    chartPanel.render({
      rows: rows, t0: win.t0, t1: win.t1, visible: visible, present: present, hidden: hidden, names: names,
      focus: focus, guide: guide, projection: projection, now: projection ? endTs : null,
      valueLabel: true,
      label: 'Temperature chart, ' + fmtClock(win.t0) + ' to ' + fmtClock(win.t1) +
        (focus ? ', ' + names[focus] + ' highlighted' : '')
    });
    chartSize = [$('chart').clientWidth, $('chart').clientHeight];
  }

  // On phones the chart card is a compact strip; this opens it over the whole screen, with its time span,
  // key and CSV button, and closes it again.
  function setChartFull(on) {
    var card = $('chart-card'), btn = $('chart-expand');
    if (card.classList.contains('is-full') === on) return;
    card.classList.toggle('is-full', on);
    document.documentElement.classList.toggle('chart-open', on);
    btn.setAttribute('aria-expanded', on ? 'true' : 'false');
    btn.setAttribute('aria-label', on ? 'Close the chart' : 'Open the chart with its time span, key and CSV');
    $('chart-expand-icon').setAttribute('href', on ? '#i-close' : '#i-expand');
    renderChart();
  }

  // ---------- Full screen and keeping the screen awake ----------

  var wakeLock = null;

  function fsElement() { return document.fullscreenElement || document.webkitFullscreenElement || null; }
  function fsAvailable() {
    var root = document.documentElement;
    var enabled = 'fullscreenEnabled' in document ? document.fullscreenEnabled : document.webkitFullscreenEnabled;
    return !!enabled && typeof (root.requestFullscreen || root.webkitRequestFullscreen) === 'function';
  }
  function isStandalone() {
    return navigator.standalone === true ||
      (typeof matchMedia === 'function' && (matchMedia('(display-mode: standalone)').matches || matchMedia('(display-mode: fullscreen)').matches));
  }
  // iPhone and iPad (iPadOS says it is a Mac, but a Mac has no touch screen).
  function isIOS() {
    return /iPhone|iPad|iPod/.test(navigator.userAgent || '') || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  }
  // 'api': a real full-screen button. 'hint': no API (iPhone Safari), so explain Add to Home Screen. 'none': nothing to offer.
  function fsMode() {
    if (fsAvailable()) return 'api';
    return isIOS() && !isStandalone() ? 'hint' : 'none';
  }

  function renderFsButton() {
    var btn = $('fs-btn'), mode = fsMode(), on = !!fsElement();
    document.documentElement.classList.toggle('is-fullscreen', on);
    // Offered on the Cook view; while in full screen it stays everywhere, as the way out.
    btn.hidden = mode === 'none' || !(route.view === 'cook' || on);
    var label = on ? 'Exit full screen' : 'Full screen';
    setAttr(btn, 'aria-label', label);
    setAttr(btn, 'title', label);
    setText($('fs-text'), label);
    setAttr($('fs-icon'), 'href', on ? '#i-compress' : '#i-expand');
    syncWakeLock();
  }

  function toggleFullscreen() {
    var root = document.documentElement, mode = fsMode();
    if (mode === 'hint') { openModal($('fs-dialog'), $('fs-btn')); $('fs-ok').focus(); return; }
    if (mode !== 'api') return;
    var done;
    try {
      if (fsElement()) done = (document.exitFullscreen || document.webkitExitFullscreen).call(document);
      else done = (root.requestFullscreen || root.webkitRequestFullscreen).call(root);
    } catch (e) { done = Promise.reject(e); }
    if (done && done.catch) done.catch(function () { toast('This browser wouldn\u2019t switch to full screen.', true); });
  }

  // Keep the screen on while the page is the whole display (full screen, or started from the Home Screen).
  // Needs a browser with the Screen Wake Lock API and a secure address (https or localhost); otherwise skipped.
  function syncWakeLock() {
    var want = (!!fsElement() || isStandalone()) && document.visibilityState === 'visible';
    if (!want) {
      if (wakeLock) { var held = wakeLock; wakeLock = null; try { held.release().catch(function () {}); } catch (e) { /* already gone */ } }
      return;
    }
    if (wakeLock || !navigator.wakeLock || typeof navigator.wakeLock.request !== 'function') return;
    var pending = wakeLock = {};          // placeholder, so two calls in a row don't both ask
    try {
      navigator.wakeLock.request('screen').then(function (lock) {
        if (wakeLock !== pending) { lock.release().catch(function () {}); return; }
        wakeLock = lock;
        // The browser drops the lock when the page is hidden; ask again when it is back.
        lock.addEventListener('release', function () { if (wakeLock === lock) wakeLock = null; });
      }, function () { if (wakeLock === pending) wakeLock = null; });
    } catch (e) { wakeLock = null; }
  }

  // ---------- Host (Home Assistant) ----------

  // A CSV link. On the Pi a plain download link; a host with download() (Home Assistant, which needs its
  // login on the request) fetches the file itself when the link is clicked.
  function setDownload(a, path, filename) {
    a.href = B.apiUrl(path);
    a.setAttribute('download', filename);
    a.setAttribute('data-api-path', path);
  }

  function onDownloadClick(ev) {
    var h = B.host();
    if (!h || typeof h.download !== 'function') return;
    var a = ev.target.closest ? ev.target.closest('a[data-api-path]') : null;
    if (!a) return;
    ev.preventDefault();
    var done = h.download(a.getAttribute('data-api-path'), a.getAttribute('download') || 'cook.csv');
    if (done && done.then) done.then(null, function (e) { toast('Download failed. ' + sentence((e && e.message) || ''), true); });
  }

  // Static parts of the page that differ in a host: data-feature="x" is hidden while that feature is off,
  // data-pi-only is hidden in any host, and data-host-text replaces the text ({host} = "Home Assistant") unless
  // the feature named by data-host-text-unless is on.
  function applyHost() {
    if (!B.host()) return;
    document.documentElement.setAttribute('data-host', B.host().name || 'host');
    each(document.querySelectorAll('[data-feature]'), function (n) {
      if (!B.feature(n.getAttribute('data-feature'))) n.hidden = true;
    });
    each(document.querySelectorAll('[data-pi-only]'), function (n) { n.hidden = true; });
    each(document.querySelectorAll('[data-host-text]'), function (n) {
      var unless = n.getAttribute('data-host-text-unless');
      if (unless && B.feature(unless)) return;
      n.textContent = n.getAttribute('data-host-text').replace(/\{host\}/g, B.hostLabel());
    });
  }

  // ---------- Wiring ----------

  function start() {
    applyHost();
    document.addEventListener('click', onDownloadClick);
    buildProbeRows();
    document.addEventListener('pointerdown', function () { lastPointer = true; }, true);
    document.addEventListener('keydown', function (ev) {
      lastPointer = false;
      if (ev.target && ev.target.removeAttribute) ev.target.removeAttribute('data-quiet-focus');
    }, true);

    // Navigation
    document.addEventListener('click', function (ev) {
      var a = ev.target.closest ? ev.target.closest('a[href^="#/"]') : null;
      if (a) {
        navClick = true;
        // Same route again (e.g. the connection chips while already there): hashchange won't fire.
        if (a.getAttribute('href') === location.hash) applyRoute();
      }
    }, true);
    window.addEventListener('hashchange', applyRoute);
    // Switching Settings tabs is not a new page: it must not pile up in the back button.
    each(document.querySelectorAll('#set-tabs a'), function (a) {
      a.addEventListener('click', function (ev) { ev.preventDefault(); navigate(a.getAttribute('href'), true); });
    });
    window.addEventListener('scroll', function () { scrollPos[routeKey(route)] = window.scrollY; }, { passive: true });
    $('sticky').addEventListener('click', function () { window.scrollTo({ top: 0, behavior: 'smooth' }); });
    if (typeof IntersectionObserver !== 'undefined') {
      new IntersectionObserver(function (entries) {
        barVisible = entries[entries.length - 1].isIntersecting;
        updateSticky();
      }, { threshold: 0.2 }).observe($('bar'));
    }

    // Cook view
    $('hero-setup').addEventListener('click', function () {
      var d = curDev();
      if (d) openProbeDialog(d.id, heroNumber(d), $('hero-setup'));
    });
    $('btn-resume').addEventListener('click', function () {
      var b = $('btn-resume'), d = curDev();
      var r = d && d.cook && d.cook.resumable;
      if (!r) return;
      b.disabled = true;
      resumeCook(d.id, r.cook_id).then(function () { b.disabled = false; });
    });
    $('btn-start').addEventListener('click', function () {
      var b = $('btn-start'), d = curDev();
      if (!d) return;
      b.disabled = true;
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
    $('cf-cancel').addEventListener('click', function () { closeModal($('confirm-dialog')); });
    $('cf-confirm').addEventListener('click', function () {
      var b = $('cf-confirm');
      if (!confirmRun) return;
      b.disabled = true;
      setText($('cf-error'), '');
      confirmRun().then(function () {
        b.disabled = false;
        closeModal($('confirm-dialog'));
      }, function (err) {
        b.disabled = false;
        setText($('cf-error'), sentence(err.message));
      });
    });

    chartPanel = new Chart.Panel({
      box: $('chart'), legend: $('legend'), readout: $('readout'),
      onToggle: function (n) {
        var d = curDev();
        if (!d) return;
        var h = hiddenLines[d.id] = hiddenLines[d.id] || {};
        h[n] = !h[n];
        renderChart();
      }
    });
    each(document.querySelectorAll('#chart-seg .seg-btn'), function (b) {
      b.addEventListener('click', function () {
        chartSpan = +b.getAttribute('data-span');
        each(document.querySelectorAll('#chart-seg .seg-btn'), function (x) {
          x.setAttribute('aria-pressed', x === b ? 'true' : 'false');
        });
        renderChart();
      });
    });
    $('chart-expand').addEventListener('click', function () { setChartFull(!$('chart-card').classList.contains('is-full')); });
    // On a short phone the compact chart has no room for a readout, so a tap on it opens it instead.
    $('chart').addEventListener('click', function () {
      if (!$('chart-card').classList.contains('is-full') && typeof matchMedia === 'function' &&
          matchMedia('(max-width: 559px) and (max-height: 739px)').matches) setChartFull(true);
    });
    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && $('chart-card').classList.contains('is-full') && !document.querySelector('dialog[open]')) setChartFull(false);
    });

    // Probe sheet
    $('probe-form').addEventListener('submit', submitProbeForm);
    $('pd-cancel').addEventListener('click', function () { closeModal($('probe-dialog')); });
    each(document.querySelectorAll('#probe-form input[name="mode"], #probe-form input[name="drop"]'), function (r) {
      r.addEventListener('change', function () { clearFieldErrors('pd'); showModeFields(); });
    });
    $('pd-manage').addEventListener('click', function () { openPresetsDialog($('pd-manage')); });
    $('pd-save-preset').addEventListener('click', saveProbeFormAsPreset);

    // Presets
    $('pm-new').addEventListener('click', function () { openPresetEditor(null, null, $('pm-new')); });
    $('sp-new').addEventListener('click', function () { openPresetEditor(null, null, $('sp-new')); });
    $('pm-done').addEventListener('click', function () { closeModal($('presets-dialog')); });
    $('preset-form').addEventListener('submit', submitPresetForm);
    $('pe-cancel').addEventListener('click', function () { closeModal($('preset-dialog')); });
    each(document.querySelectorAll('input[name="pe-mode"]'), function (r) {
      r.addEventListener('change', function () { clearFieldErrors('pe'); showPresetModeFields(); });
    });

    ['pd-name', 'pd-target-input', 'pd-low', 'pd-high', 'pd-drop-c', 'pd-drop-min', 'pe-name', 'pe-target-input', 'pe-low', 'pe-high'].forEach(function (id) {
      $(id).addEventListener('input', function () { $(id).removeAttribute('aria-invalid'); });
    });
    each(document.querySelectorAll('dialog.sheet'), function (d) {
      d.addEventListener('close', function () { onModalClosed(d); });
      // A tap on the dimmed backdrop closes the sheet.
      d.addEventListener('click', function (ev) { if (ev.target === d) closeModal(d); });
    });

    var rt = null;
    var redraw = function () {
      clearTimeout(rt);
      rt = setTimeout(function () {
        if (window.innerWidth >= 560) setChartFull(false);
        renderChart();
        emit('resize');
      }, 120);
    };
    window.addEventListener('resize', redraw);
    if (typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(function (entries) {
        var r = entries[0].contentRect;
        if (Math.abs(r.width - chartSize[0]) > 2 || Math.abs(r.height - chartSize[1]) > 2) redraw();
      }).observe($('chart'));
    }
    $('fs-btn').addEventListener('click', toggleFullscreen);
    $('fs-ok').addEventListener('click', function () { closeModal($('fs-dialog')); });
    ['fullscreenchange', 'webkitfullscreenchange'].forEach(function (name) { document.addEventListener(name, renderFsButton); });
    document.addEventListener('visibilitychange', syncWakeLock);
    if (typeof matchMedia === 'function') {
      var standalone = matchMedia('(display-mode: standalone)');
      if (standalone.addEventListener) standalone.addEventListener('change', renderFsButton);
    }
    // A page that is being left (or parked in the browser's back/forward cache) must let go of its event
    // stream: browsers allow only a handful of connections to one address, and a parked stream would starve
    // the next page of them.
    window.addEventListener('pagehide', function () {
      clearTimeout(esRetryTimer);
      if (es) { es.close(); es = null; }
      conn.sse = false;
    });
    window.addEventListener('pageshow', function (ev) {
      if (ev.persisted) { refreshState(); connectSse(); pollLive(); loadCooks(); }
    });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { refreshState(); pollLive(); loadCooks(); if (!es || es.readyState === 2) connectSse(); }
    });

    emit('init');
    applyRoute();
    refreshState();
    connectSse();
    // Poll as a fallback when the event stream is down, and to notice a dead connection.
    setInterval(function () {
      checkStale();
      if (!conn.sse || !conn.online) refreshState();
    }, 3000);
    setInterval(pollLive, 5000);
    setInterval(function () { if (!document.hidden && conn.online && state && B.anyCooking(state)) loadCooks(); }, 60000);
  }

  window.BBQUI = {
    $: $, el: el, icon: icon, setText: setText, setAttr: setAttr, each: each, on: on, toast: toast,
    getJSON: getJSON, post: post, send: send, refreshState: refreshState, loadCooks: loadCooks, setDownload: setDownload,
    state: function () { return state; }, conn: conn, cooks: function () { return cooks; },
    route: function () { return route; }, navigate: navigate,
    devices: devices, devById: devById, isMulti: isMulti, curDev: curDev, devPath: devPath, probeName: probeName,
    alerts: function () { return lastAlerts; },
    openModal: openModal, closeModal: closeModal, confirmSheet: confirmSheet, quietFocus: quietFocus,
    openProbeDialog: openProbeDialog, start: start
  };
})();
