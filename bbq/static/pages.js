/* BBQ thermometer gateway UI: the History and Settings views. Needs app.js, chart.js and ui.js.
   This is the last script on the page, so it starts the app when it has registered itself. */
(function () {
  'use strict';
  if (typeof document === 'undefined') return;

  var B = window.BBQ, UI = window.BBQUI, Chart = window.BBQChart;
  var $ = UI.$, el = UI.el, icon = UI.icon, setText = UI.setText, setAttr = UI.setAttr, each = UI.each;
  var isNum = B.isNum, fmtTemp = B.fmtTemp, fmtLimit = B.fmtLimit, fmtDuration = B.fmtDuration, sentence = B.sentence;
  var PROBE_COUNT = B.PROBE_COUNT;

  function nowTs() { var s = UI.state(); return s ? s.now : Date.now() / 1000; }
  function cap(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }
  function lowerFirst(s) { return s ? s.charAt(0).toLowerCase() + s.slice(1) : s; }

  function ring(n, solid) {
    var r = el('span', 'ring ring-sm p' + n + (solid ? ' ring-solid' : ''), String(n));
    r.setAttribute('aria-hidden', 'true');
    return r;
  }

  function bars(level) {
    var NS = 'http://www.w3.org/2000/svg';
    var s = document.createElementNS(NS, 'svg');
    s.setAttribute('class', 'bars');
    s.setAttribute('viewBox', '0 0 19 14');
    s.setAttribute('aria-hidden', 'true');
    [[0, 9, 5], [5, 6, 8], [10, 3, 11], [15, 0, 14]].forEach(function (b, i) {
      var r = document.createElementNS(NS, 'rect');
      r.setAttribute('class', 'b' + (i + 1));
      r.setAttribute('x', b[0]); r.setAttribute('y', b[1]); r.setAttribute('width', 4); r.setAttribute('height', b[2]); r.setAttribute('rx', 1);
      s.appendChild(r);
    });
    var wrap = el('span', 'signal');
    wrap.setAttribute('data-level', String(level));
    wrap.appendChild(s);
    return wrap;
  }

  // ======================================================================
  // History
  // ======================================================================

  var H = { filter: 'all', listSig: '', filterSig: '', id: null, cook: null, samples: [], loading: false, missing: false,
    span: 0, hidden: {}, formFor: null, panel: null, ticks: 0, size: [0, 0] };

  function listDuration(c) {
    var dur = c.stats && isNum(c.stats.duration_seconds) ? c.stats.duration_seconds : 0;
    return c.ended_at ? dur : null;
  }

  function renderHistList() {
    var cooks = UI.cooks(), now = nowTs(), route = UI.route();
    var devs = [], seen = {};
    cooks.forEach(function (c) {
      var id = c.device_id || '?';
      if (!seen[id]) { seen[id] = true; devs.push({ id: id, name: c.device_name || 'Thermometer' }); }
    });
    // Same order as the thermometer switcher; thermometers that have since been removed come last.
    var order = UI.devices().map(function (d) { return d.id; });
    devs.sort(function (x, y) {
      var i = order.indexOf(x.id), j = order.indexOf(y.id);
      return (i < 0 ? 99 : i) - (j < 0 ? 99 : j);
    });
    if (H.filter !== 'all' && !seen[H.filter]) H.filter = 'all';

    var fbox = $('hist-filter');
    fbox.hidden = devs.length < 2;
    var fsig = devs.map(function (d) { return d.id + '=' + d.name; }).join('|') + '#' + H.filter;
    if (fsig !== H.filterSig) {
      H.filterSig = fsig;
      fbox.textContent = '';
      [{ id: 'all', name: 'All' }].concat(devs).forEach(function (d) {
        var b = el('button', 'seg-btn', d.name);
        b.type = 'button';
        b.setAttribute('data-filter', d.id);
        b.setAttribute('aria-pressed', H.filter === d.id ? 'true' : 'false');
        b.addEventListener('click', function () {
          H.filter = d.id;
          renderHistList();
          var again = fbox.querySelector('[data-filter="' + d.id + '"]');
          if (again) again.focus();
        });
        fbox.appendChild(b);
      });
    }

    var list = cooks.filter(function (c) { return H.filter === 'all' || (c.device_id || '?') === H.filter; });
    var on = H.filter === 'all' ? '' : ' on ' + (devs.filter(function (d) { return d.id === H.filter; })[0] || {}).name;
    setText($('hist-count'), !cooks.length ? '' : list.length + (list.length === 1 ? ' cook' : ' cooks') + on +
      ', newest first');

    var rows = list.map(function (c) {
      var dur = listDuration(c);
      var status = dur == null ? 'cooking for ' + fmtDuration((c.stats && c.stats.duration_seconds) || 0)
        : fmtDuration(dur) + (c.end_reason ? ', ' + B.endReasonText(c.end_reason) : '');
      return {
        id: c.id, title: B.cookTitle(c, now), running: !c.ended_at, device: c.device_name || 'Thermometer',
        meta: (c.name && c.started_at ? B.fmtDay(c.started_at, now) + ', ' : '') + status,
        peaks: B.cookPeaks(c).map(function (p) { return [p.number, p.name, B.tempText(p.max, 0)]; }),
        hits: B.targetLines(c), current: route.cookId === c.id
      };
    });
    var sig = JSON.stringify(rows);
    if (sig === H.listSig) return;
    H.listSig = sig;
    var ul = $('hist-list');
    var focusedId = document.activeElement && ul.contains(document.activeElement) ? document.activeElement.getAttribute('data-cook') : null;
    ul.textContent = '';
    if (!rows.length) {
      var empty = el('li', 'card empty-card');
      empty.appendChild(el('p', 'empty-title', 'No cooks yet'));
      empty.appendChild(el('p', 'sub', 'A cook is recorded as soon as it starts: switch on the thermometer with a probe plugged in.'));
      ul.appendChild(empty);
    }
    rows.forEach(function (r) {
      var li = el('li', 'hist-entry');
      var a = el('a', 'card hist-card');
      a.href = '#/history/' + r.id;
      a.setAttribute('data-cook', String(r.id));
      if (r.current) a.setAttribute('aria-current', 'true');
      var top = el('span', 'hist-card-top');
      top.appendChild(el('span', 'hist-title', r.title));
      if (r.running) top.appendChild(el('span', 'pill pill-ok', 'Cooking now'));
      top.appendChild(icon('chevron-right', 'hist-chevron'));
      a.appendChild(top);
      var meta = el('span', 'hist-card-meta');
      meta.appendChild(icon('thermometer'));
      meta.appendChild(el('span', 'hist-device', r.device));
      meta.appendChild(el('span', 'hist-status', r.meta));
      a.appendChild(meta);
      if (r.peaks.length) {
        var peaks = el('span', 'peaks');
        peaks.appendChild(el('span', 'visually-hidden', 'Highest readings: '));
        r.peaks.forEach(function (p) {
          var chip = el('span', 'peak p' + p[0]);
          chip.appendChild(ring(p[0]));
          chip.appendChild(el('span', 'peak-name', p[1]));
          chip.appendChild(el('span', 'peak-val', p[2] + '\u00b0'));
          peaks.appendChild(chip);
        });
        a.appendChild(peaks);
      }
      r.hits.forEach(function (h) {
        var hit = el('span', 'hist-hit');
        hit.appendChild(icon('target'));
        hit.appendChild(el('span', null, h));
        a.appendChild(hit);
      });
      li.appendChild(a);
      ul.appendChild(li);
    });
    if (focusedId) {
      var again = ul.querySelector('[data-cook="' + focusedId + '"]');
      if (again) again.focus();
    }
  }

  // ----- One cook -----

  function summaryOf(id) {
    return UI.cooks().filter(function (c) { return c.id === id; })[0] || null;
  }

  function openDetail(id) {
    H.id = id;
    H.cook = summaryOf(id);
    H.samples = [];
    H.loading = true;
    H.missing = false;
    H.span = 0;
    H.hidden = {};
    H.formFor = null;
    each(document.querySelectorAll('#cd-seg .seg-btn'), function (x) {
      x.setAttribute('aria-pressed', x.getAttribute('data-span') === '0' ? 'true' : 'false');
    });
    renderDetail();
    loadDetail();
    UI.getJSON('/api/cooks/' + id + '/samples').then(function (d) {
      if (H.id !== id) return;
      H.samples = (d && d.samples) || [];
      H.loading = false;
      renderDetailChart();
    }, function () { if (H.id === id) { H.loading = false; renderDetailChart(); } });
  }

  function loadDetail() {
    var id = H.id;
    if (id == null) return;
    UI.getJSON('/api/cooks/' + id).then(function (c) {
      if (H.id !== id) return;
      H.cook = c;
      renderDetail();
    }, function (err) {
      if (H.id !== id) return;
      if (err.status === 404) { H.missing = true; H.cook = null; renderDetail(); }
    });
  }

  // While the cook on screen is still running, keep its chart and events up to date.
  function tickDetail() {
    var route = UI.route();
    if (route.view !== 'history' || H.id == null || !H.cook || H.cook.ended_at || document.hidden || !UI.conn.online) return;
    var id = H.id;
    if (!H.loading && H.samples.length) {
      UI.getJSON('/api/cooks/' + id + '/samples?since=' + encodeURIComponent(H.samples[H.samples.length - 1][0])).then(function (d) {
        if (H.id !== id || !d || !d.samples || !d.samples.length) return;
        B.mergeSamples(H.samples, d.samples);
        renderDetailChart();
      }, function () {});
    }
    if (++H.ticks % 3 === 0) loadDetail();
  }

  function formDirty() {
    var c = H.cook || {};
    return $('cd-name').value.trim() !== (c.name || '') || $('cd-notes').value.trim() !== (c.notes || '');
  }

  function updateForm() {
    $('cd-save').disabled = !formDirty() || !UI.conn.online;
    setText($('cd-count'), $('cd-notes').value.length + ' / 2000');
  }

  function renderDetail() {
    var route = UI.route();
    var open = route.view === 'history' && route.cookId != null;
    $('hist-layout').setAttribute('data-detail', open ? '1' : '0');
    $('cook-detail').hidden = !open;
    if (!open) return;
    var c = H.cook, now = nowTs();
    $('cd-missing').hidden = !H.missing;
    $('cd-body').hidden = H.missing || !c;
    if (H.missing) {
      setText($('cd-missing'), 'That cook isn\u2019t on ' + B.theHost() + ' any more. It may have been deleted, or cleared out after the retention period.');
      return;
    }
    if (!c) return;
    var running = !c.ended_at;
    var title = B.cookTitle(c, now);
    setText($('cd-title'), title);
    $('cd-live').hidden = !running;
    var meta = [c.device_name || 'Thermometer'];
    if (c.name && c.started_at) meta.push(B.fmtDay(c.started_at, now));
    meta.push(lowerFirst(B.cookStatusText(c, now)));
    setText($('cd-meta'), meta.join(', '));

    var hits = B.targetLines(c);
    var tl = $('cd-targets');
    var hsig = hits.join('|');
    if (tl.getAttribute('data-sig') !== hsig) {
      tl.setAttribute('data-sig', hsig);
      tl.textContent = '';
      hits.forEach(function (h) {
        var li = el('li', 'hist-hit');
        li.appendChild(icon('target'));
        li.appendChild(el('span', null, h));
        tl.appendChild(li);
      });
    }
    tl.hidden = !hits.length;

    // Per-probe figures.
    var reached = {};
    ((c.stats && c.stats.targets_reached) || []).forEach(function (t) { reached[t.probe] = t; });
    var stats = (c.stats && c.stats.probes) || [];
    var ssig = JSON.stringify([stats, c.probe_names, reached]);
    var tb = $('cd-stats');
    if (tb.getAttribute('data-sig') !== ssig) {
      tb.setAttribute('data-sig', ssig);
      tb.textContent = '';
      stats.forEach(function (p) {
        var tr = el('tr', isNum(p.max) ? '' : 'is-empty');
        var th = el('th');
        th.scope = 'row';
        var cell = el('span', 'stat-probe');
        cell.appendChild(ring(p.number));
        cell.appendChild(el('span', 'stat-name', B.cookProbeName(c, p.number)));
        th.appendChild(cell);
        tr.appendChild(th);
        if (isNum(p.max)) {
          tr.appendChild(el('td', 'n', B.tempText(p.min) + '\u00a0' + B.deg()));
          tr.appendChild(el('td', 'n', B.tempText(p.max) + '\u00a0' + B.deg()));
          var t = reached[p.number];
          tr.appendChild(el('td', null, t ? (isNum(t.target) ? B.tempLimit(t.target) + '\u00a0' + B.deg() : 'Reached') +
            (isNum(t.after_seconds) ? ' after ' + fmtDuration(t.after_seconds) : '') : '\u2013'));
        } else {
          var td = el('td', 'muted', 'Not plugged in');
          td.colSpan = 3;
          tr.appendChild(td);
        }
        tb.appendChild(tr);
      });
    }

    // Timeline.
    var events = c.events;
    var ol = $('cd-events');
    var esig = JSON.stringify(events || null) + running;
    if (ol.getAttribute('data-sig') !== esig) {
      ol.setAttribute('data-sig', esig);
      ol.textContent = '';
      if (!events) ol.appendChild(el('li', 'empty', 'Loading\u2026'));
      else if (!events.length) {
        ol.appendChild(el('li', 'empty', running ? 'Nothing to report yet. Alerts that fire during this cook are listed here.'
          : 'A quiet cook: no alerts fired.'));
      } else events.forEach(function (ev) {
        var info = B.eventInfo(ev, c);
        var li = el('li', 'event event-' + info.tone);
        var when = el('span', 'event-when');
        when.appendChild(el('span', 'event-clock', info.clock));
        when.appendChild(el('span', 'event-after', info.after));
        li.appendChild(when);
        var what = el('span', 'event-what');
        what.appendChild(el('span', 'event-title', info.title));
        if (info.detail) what.appendChild(el('span', 'event-detail', info.detail));
        li.appendChild(what);
        ol.appendChild(li);
      });
    }

    // Name and notes: filled once per cook, so typing is never overwritten by a refresh.
    if (H.formFor !== c.id && 'notes' in c) {
      H.formFor = c.id;
      $('cd-name').value = c.name || '';
      $('cd-notes').value = c.notes || '';
      setText($('cd-error'), '');
    }
    updateForm();

    var del = $('cd-delete');
    del.disabled = running || !UI.conn.online;
    setText($('cd-delete-help'), running ? 'This cook is still running. End the cook first, then you can delete it.'
      : 'Removes its chart, readings and notes from ' + B.theHost() + ' for good.');
    var csv = $('cd-csv');
    UI.setDownload(csv, '/api/cooks/' + encodeURIComponent(c.id) + '/csv', 'cook-' + c.id + '.csv');
    csv.setAttribute('aria-label', 'Download ' + title + ' as a CSV file');
    renderDetailChart();
  }

  function renderDetailChart() {
    var route = UI.route();
    if (!H.panel || route.view !== 'history' || route.cookId == null || H.missing) return;
    var c = H.cook, rows0 = H.samples;
    if (H.loading || !c || !rows0.length) {
      H.panel.render({ empty: H.loading || !c ? 'Loading the chart\u2026' : 'No readings were recorded for this cook.' });
      return;
    }
    var running = !c.ended_at;
    var endTs = rows0[rows0.length - 1][0];
    if (running && nowTs() > endTs) endTs = nowTs();
    var win = B.chartWindow(rows0[0][0], endTs, H.span, null);
    var rows = B.filterSpan(rows0, H.span, endTs);
    if (!rows.length) rows = rows0.slice(-1);
    var present = [], names = {};
    for (var k = 1; k <= PROBE_COUNT; k++) {
      names[k] = B.cookProbeName(c, k);
      for (var i = 0; i < rows.length; i++) if (isNum(rows[i][k])) { present.push(k); break; }
    }
    var hits = (c.stats && c.stats.targets_reached) || [];
    var hit = hits.filter(function (t) { return present.indexOf(t.probe) >= 0; })[0];
    var focus = hit ? hit.probe : present[0] || null;
    var visible = present.filter(function (q) { return q === focus || !H.hidden[q]; });
    H.panel.render({
      rows: rows, t0: win.t0, t1: win.t1, visible: visible, present: present, hidden: H.hidden, names: names, focus: focus,
      guide: hit && isNum(hit.target) ? { kind: 'target', v: hit.target, label: 'Target ' + B.tempLimit(hit.target) + B.deg() } : null,
      projection: null, now: null, valueLabel: running,
      events: (c.events || []).map(function (ev) { var info = B.eventInfo(ev, c); return { ts: ev.ts, tone: info.tone, title: info.clock + ' ' + info.title }; }),
      label: 'Temperature chart of this cook, ' + B.fmtClock(win.t0) + ' to ' + B.fmtClock(win.t1)
    });
    H.size = [$('cd-chart').clientWidth, $('cd-chart').clientHeight];
  }

  function saveCookForm(ev) {
    ev.preventDefault();
    var c = H.cook;
    if (!c) return;
    var name = $('cd-name').value.trim(), notes = $('cd-notes').value.trim();
    var body = {};
    if (name !== (c.name || '')) body.name = name || null;
    if (notes !== (c.notes || '')) body.notes = notes || null;
    if (!Object.keys(body).length) return;
    setText($('cd-error'), '');
    $('cd-name').removeAttribute('aria-invalid');
    $('cd-notes').removeAttribute('aria-invalid');
    var save = $('cd-save'), id = c.id;
    save.disabled = true;
    UI.post('/api/cooks/' + id, body).then(function (res) {
      if (H.id === id && H.cook) {
        var fresh = (res && res.cook) || {};
        H.cook.name = 'name' in fresh ? fresh.name : (name || null);
        H.cook.notes = 'notes' in fresh ? fresh.notes : (notes || null);
        $('cd-name').value = H.cook.name || '';
        $('cd-notes').value = H.cook.notes || '';
        renderDetail();
      }
      UI.toast('Saved');
      UI.loadCooks();
    }, function (err) {
      setText($('cd-error'), sentence(err.message));
      var field = /notes/.test(err.message) ? $('cd-notes') : /name/.test(err.message) ? $('cd-name') : null;
      if (field) { field.setAttribute('aria-invalid', 'true'); field.focus(); }
      updateForm();
    });
  }

  function askDeleteCook() {
    var c = H.cook;
    if (!c || !c.ended_at) return;
    var title = B.cookTitle(c, nowTs()), id = c.id;
    UI.confirmSheet({
      title: 'Delete this cook?',
      text: title + (c.device_name ? ' on ' + c.device_name : '') + ': its chart, readings and notes are removed from ' + B.theHost() + ' for good.',
      confirm: 'Delete cook', cancel: 'Keep it',
      run: function () {
        return UI.send('DELETE', '/api/cooks/' + id, {}).then(function () {
          UI.toast('Cook deleted');
          H.id = null;
          H.cook = null;
          UI.navigate('#/history', true);
          return UI.loadCooks();
        });
      }
    }, $('cd-delete'));
  }

  function onHistoryRoute(route) {
    if (route.view !== 'history') return;
    if (route.cookId != null) {
      if (H.id !== route.cookId) openDetail(route.cookId);
      else { renderDetail(); loadDetail(); }
    } else {
      H.id = null;
      renderDetail();
    }
    H.listSig = '';
    renderHistList();
    UI.loadCooks();
  }

  // ======================================================================
  // Settings
  // ======================================================================

  var S = { settings: null, loading: false, fieldSig: '', timers: {}, dirty: {}, thSig: '', nearSig: '', probeSig: '', notifySig: '', diagSig: '', updateSig: '', updating: false, checkingUpdate: false, addAddress: null };

  // ----- Thermometers -----

  function renderThermometers() {
    var s = UI.state();
    if (!s) return;
    var list = UI.devices(), alerts = UI.alerts();
    var ul = $('th-list');
    var canAdd = B.feature('add_device'), canRemove = B.feature('remove_device');
    // In Home Assistant thermometers are added there: say where instead of offering the nearby list.
    var hostHelp = $('th-host-help');
    setText(hostHelp, !canAdd && s.devices_help ? s.devices_help : '');
    hostHelp.hidden = canAdd || !s.devices_help;
    var sig = list.map(function (d) { return d.id; }).join('|') + '#' + (s.auto_lock !== false);
    if (sig !== S.thSig) {
      S.thSig = sig;
      ul.textContent = '';
      if (!list.length) {
        ul.appendChild(el('li', 'empty', !canAdd ? 'None yet.' : s.auto_lock !== false
          ? 'None yet. The first thermometer the Pi hears is used automatically: switch yours on and close the BBQ Go app.'
          : 'None added. Add yours from the list below.'));
      }
      list.forEach(function (d) {
        var li = el('li', 'th-row');
        li.setAttribute('data-dev', d.id);
        var form = el('form', 'th-name-form');
        form.noValidate = true;
        var label = el('label', 'visually-hidden', 'Name');
        var input = el('input', 'th-name');
        input.type = 'text';
        input.maxLength = 24;
        input.autocomplete = 'off';
        input.setAttribute('autocapitalize', 'words');
        input.setAttribute('enterkeyhint', 'done');
        input.id = 'th-name-' + d.id;
        label.htmlFor = input.id;
        input.value = d.name;
        var save = el('button', 'btn btn-primary btn-sm th-save', 'Save name');
        save.type = 'submit';
        save.hidden = true;
        form.appendChild(label); form.appendChild(input); form.appendChild(save);
        li.appendChild(form);
        var err = el('p', 'form-error th-error');
        err.setAttribute('role', 'alert');
        err.id = 'th-error-' + d.id;
        li.appendChild(err);
        var meta = el('p', 'th-meta');
        meta.appendChild(bars(0));
        meta.appendChild(el('span', 'th-signal'));
        meta.appendChild(el('span', 'th-status'));
        li.appendChild(meta);
        li.appendChild(el('p', 'th-address sub'));
        var foot = el('div', 'th-foot');
        foot.hidden = !canRemove;
        var rm = el('button', 'btn btn-sm btn-quiet btn-quiet-danger th-remove', 'Remove');
        rm.type = 'button';
        var why = el('p', 'help th-why');
        why.id = 'th-why-' + d.id;
        rm.setAttribute('aria-describedby', why.id);
        foot.appendChild(rm); foot.appendChild(why);
        li.appendChild(foot);
        ul.appendChild(li);

        input.addEventListener('input', function () {
          var cur = UI.devById(d.id);
          save.hidden = !cur || input.value.trim() === cur.name;
          input.removeAttribute('aria-invalid');
          setText(err, '');
        });
        input.addEventListener('keydown', function (ev) {
          if (ev.key === 'Escape') { var cur = UI.devById(d.id); if (cur) { input.value = cur.name; save.hidden = true; setText(err, ''); } }
        });
        form.addEventListener('submit', function (ev) {
          ev.preventDefault();
          renameDevice(d.id, input, save, err);
        });
        rm.addEventListener('click', function () { askRemoveDevice(d.id, rm); });
      });
    }
    list.forEach(function (d, i) {
      var li = ul.children[i];
      if (!li || li.getAttribute('data-dev') !== d.id) return;
      var input = li.querySelector('.th-name'), save = li.querySelector('.th-save');
      // Don't fight the person typing: only follow the Pi's name while the field is untouched.
      if (document.activeElement !== input && save.hidden && input.value !== d.name) input.value = d.name;
      setAttr(input, 'aria-label', 'Name of ' + d.name);
      var l = d.link || {};
      var up = !!l.up && UI.conn.online;
      setAttr(li.querySelector('.signal'), 'data-level', String(up ? B.signalLevel(l.rssi) : 0));
      setText(li.querySelector('.th-signal'), up ? 'Signal ' + B.signalText(l.rssi)
        : isNum(l.silence_seconds) ? 'Last heard ' + B.fmtAgo(l.silence_seconds) : 'Not heard yet');
      setText(li.querySelector('.th-status'), B.deviceGlance(d, alerts, s.now).status);
      setText(li.querySelector('.th-address'), (d.address || 'Unknown address') +
        (d.source === 'config' ? ', listed in config.toml' : ''));
      var why = B.removeBlocker(d);
      var rm = li.querySelector('.th-remove');
      rm.disabled = !!why || !UI.conn.online;
      setAttr(rm, 'aria-label', 'Remove ' + d.name);
      setText(li.querySelector('.th-why'), why);
    });

    // Nearby thermometers that are not registered: never used, only offered.
    if (!canAdd) return;
    var near = s.unknown_devices || [];
    var nl = $('th-nearby');
    var nsig = near.map(function (u) { return u.address; }).join('|');
    if (nsig !== S.nearSig || !nl.children.length) {
      S.nearSig = nsig;
      nl.textContent = '';
      if (!near.length) nl.appendChild(el('li', 'empty', 'No other thermometers nearby.'));
      near.forEach(function (u) {
        var li = el('li', 'th-row th-near');
        li.setAttribute('data-address', u.address);
        var main = el('div', 'th-near-main');
        var top = el('p', 'th-near-top');
        top.appendChild(bars(0));
        top.appendChild(el('span', 'th-signal'));
        main.appendChild(top);
        main.appendChild(el('p', 'th-address sub'));
        li.appendChild(main);
        var add = el('button', 'btn btn-sm th-add', 'Add');
        add.type = 'button';
        add.appendChild(el('span', 'visually-hidden', ' the thermometer at ' + u.address));
        add.addEventListener('click', function () { openAddDialog(u.address, add); });
        li.appendChild(add);
        nl.appendChild(li);
      });
    }
    near.forEach(function (u, i) {
      var li = nl.children[i];
      if (!li || li.getAttribute('data-address') !== u.address) return;
      setAttr(li.querySelector('.signal'), 'data-level', String(B.signalLevel(u.rssi)));
      setText(li.querySelector('.th-signal'), isNum(u.rssi) ? 'Signal ' + B.signalText(u.rssi) : 'Signal unknown');
      setText(li.querySelector('.th-address'), u.address + (isNum(u.seen_ago) ? ', heard ' + B.fmtAgo(u.seen_ago) : ''));
      li.querySelector('.th-add').disabled = !UI.conn.online;
    });
  }

  function otherNames(exceptId) {
    return UI.devices().filter(function (d) { return d.id !== exceptId; }).map(function (d) { return d.name; });
  }

  function renameDevice(id, input, save, err) {
    var d = UI.devById(id);
    if (!d) return;
    var res = B.checkDeviceName(input.value, otherNames(id));
    if (res.error) {
      setText(err, res.error);
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-errormessage', err.id);
      input.focus();
      return;
    }
    if (res.name === d.name) { input.value = d.name; save.hidden = true; return; }
    save.disabled = true;
    UI.post(UI.devPath(id), { name: res.name }).then(function () {
      save.disabled = false;
      save.hidden = true;
      input.value = res.name;
      UI.toast('Renamed to ' + res.name);
      UI.loadCooks();
      return UI.refreshState();
    }, function (e) {
      save.disabled = false;
      setText(err, sentence(e.message));
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-errormessage', err.id);
      input.focus();
    });
  }

  function askRemoveDevice(id, opener) {
    var d = UI.devById(id);
    if (!d || B.removeBlocker(d)) return;
    UI.confirmSheet({
      title: 'Remove ' + d.name + '?',
      text: B.theHost(true) + ' stops listening to this thermometer. Its history is kept. You can add it again later.',
      confirm: 'Remove', cancel: 'Keep it',
      run: function () {
        return UI.send('DELETE', UI.devPath(id), {}).then(function () {
          UI.toast('Removed ' + d.name);
          UI.loadCooks();
          return UI.refreshState();
        });
      }
    }, opener);
  }

  function openAddDialog(address, opener) {
    var s = UI.state();
    S.addAddress = address;
    var u = ((s && s.unknown_devices) || []).filter(function (x) { return x.address === address; })[0] || {};
    setText($('ad-sub'), address + (isNum(u.rssi) ? ', signal ' + B.signalText(u.rssi) : ''));
    setText($('ad-error'), '');
    var input = $('ad-name');
    input.removeAttribute('aria-invalid');
    input.value = B.suggestDeviceName(otherNames(null));
    $('ad-save').disabled = false;
    UI.openModal($('add-dialog'), opener);
    input.focus();
    input.select();
  }

  function submitAddForm(ev) {
    ev.preventDefault();
    var input = $('ad-name'), save = $('ad-save'), address = S.addAddress;
    if (!address) return;
    var fail = function (msg) {
      setText($('ad-error'), sentence(msg));
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-errormessage', 'ad-error');
      input.focus();
    };
    var res = B.checkDeviceName(input.value, otherNames(null));
    if (res.error) { fail(res.error); return; }
    setText($('ad-error'), '');
    save.disabled = true;
    UI.post('/api/devices', { address: address, name: res.name }).then(function () {
      save.disabled = false;
      UI.closeModal($('add-dialog'));
      UI.toast('Added ' + res.name);
      return UI.refreshState();
    }, function (e) {
      save.disabled = false;
      fail(e.message);
    });
  }

  // ----- Probes -----

  function renderSetProbes() {
    var s = UI.state();
    if (!s) return;
    var list = UI.devices(), box = $('set-probe-list');
    var sig = list.map(function (d) { return d.id; }).join('|') + '#' + UI.isMulti();
    if (sig !== S.probeSig) {
      S.probeSig = sig;
      box.textContent = '';
      if (!list.length) box.appendChild(el('p', 'empty', 'Probes appear here once a thermometer has been added.'));
      list.forEach(function (d) {
        var group = el('div', 'set-probe-group');
        group.setAttribute('data-dev', d.id);
        if (UI.isMulti()) group.appendChild(el('h4', 'sub-title'));
        var ul = el('ul', 'set-probe-rows');
        (d.probes || []).forEach(function (p) {
          var li = el('li', 'set-probe p' + p.number);
          li.appendChild(ring(p.number));
          var main = el('span', 'set-probe-main');
          main.appendChild(el('span', 'set-probe-name'));
          main.appendChild(el('span', 'set-probe-sum'));
          li.appendChild(main);
          var b = el('button', 'btn btn-quiet btn-sm probe-setup', 'Set up');
          b.type = 'button';
          b.addEventListener('click', function () { UI.openProbeDialog(d.id, p.number, b); });
          li.appendChild(b);
          ul.appendChild(li);
        });
        group.appendChild(ul);
        box.appendChild(group);
      });
    }
    list.forEach(function (d, i) {
      var group = box.children[i];
      if (!group || group.getAttribute('data-dev') !== d.id) return;
      var h = group.querySelector('.sub-title');
      if (h) setText(h, d.name);
      var rows = group.querySelectorAll('.set-probe');
      (d.probes || []).forEach(function (p, j) {
        var li = rows[j];
        if (!li) return;
        var name = UI.probeName(p);
        setText(li.querySelector('.set-probe-name'), name);
        var sum = B.alertText(p);
        if (p.mode && p.mode !== 'off' && p.drop) sum += ', drop alert ' + B.dropText(p.drop);
        var note = B.presetNote(p, s.presets);
        setText(li.querySelector('.set-probe-sum'), sum + (note && /^Preset/.test(note) ? ' (' + lowerFirst(note) + ')' : ''));
        setAttr(li.querySelector('button'), 'aria-label', 'Set up probe ' + p.number + ', ' + name + (UI.isMulti() ? ', on ' + d.name : ''));
      });
    });
  }

  // ----- Alerts and timings -----

  function loadSettings() {
    if (S.loading) return;
    S.loading = true;
    UI.getJSON('/api/settings').then(function (d) {
      S.loading = false;
      S.settings = d;
      renderSetFields();
    }, function () {
      S.loading = false;
      if (!S.settings) {
        $('set-fields').textContent = '';
        $('set-fields').appendChild(el('p', 'empty', 'Can\u2019t load these from ' + B.theHost() + ' right now.'));
        S.fieldSig = '';
      }
    });
  }

  // drop_c is a temperature difference: shown and typed in the chosen unit, saved in °C.
  function shownVal(f, v) { return f && f.temp === 'delta' && isNum(v) ? B.toUnitDelta(v) : v; }
  function storedVal(f, v) { return f && f.temp === 'delta' && isNum(v) ? B.fromUnitDelta(v) : v; }
  function shownLimits(f, lim) { return lim ? [shownVal(f, lim[0]), shownVal(f, lim[1])] : lim; }
  function unitOf(f) { return f && f.temp ? B.deg() : (f && f.unit) || ''; }

  function fieldMeta(name) {
    var found = null;
    B.settingGroups(S.settings && S.settings.values).forEach(function (g) {
      g.fields.forEach(function (f) { if (f.name === name) found = f; });
    });
    return found;
  }

  function renderSetFields() {
    var st = S.settings;
    if (!st || !st.values) return;
    var groups = B.settingGroups(st.values);
    var box = $('set-fields');
    var sig = groups.map(function (g) { return g.title + ':' + g.fields.map(function (f) { return f.name; }).join(','); }).join('|');
    if (sig !== S.fieldSig) {
      S.fieldSig = sig;
      box.textContent = '';
      groups.forEach(function (g) {
        var fs = el('fieldset', 'set-fieldset');
        fs.appendChild(el('legend', null, g.title));
        g.fields.forEach(function (f) {
          var row = el('div', 'set-field');
          row.setAttribute('data-name', f.name);
          var text = el('div', 'set-field-text');
          var label = el('label', null, f.label);
          label.htmlFor = 'set-' + f.name;
          text.appendChild(label);
          var help = el('p', 'help', f.help);
          help.id = 'set-help-' + f.name;
          text.appendChild(help);
          row.appendChild(text);

          var ctl = el('div', 'stepper');
          var minus = el('button', 'btn step');
          minus.type = 'button';
          minus.appendChild(icon('minus'));
          minus.setAttribute('aria-label', 'Less: ' + f.label);
          var wrap = el('div', 'temp-input');
          var input = el('input');
          input.type = 'text';
          input.id = 'set-' + f.name;
          input.setAttribute('inputmode', f.whole ? 'numeric' : 'decimal');
          input.autocomplete = 'off';
          input.setAttribute('enterkeyhint', 'done');
          input.setAttribute('aria-describedby', 'set-help-' + f.name + ' set-foot-' + f.name);
          wrap.appendChild(input);
          var unit = el('span', 'temp-unit', unitOf(f));
          unit.setAttribute('aria-hidden', 'true');
          wrap.appendChild(unit);
          var plus = el('button', 'btn step');
          plus.type = 'button';
          plus.appendChild(icon('plus'));
          plus.setAttribute('aria-label', 'More: ' + f.label);
          ctl.appendChild(minus); ctl.appendChild(wrap); ctl.appendChild(plus);
          row.appendChild(ctl);

          var foot = el('p', 'set-field-foot');
          foot.id = 'set-foot-' + f.name;
          foot.appendChild(el('span', 'set-default'));
          var reset = el('button', 'btn-link set-reset', 'Reset to default');
          reset.type = 'button';
          reset.hidden = true;
          foot.appendChild(reset);
          row.appendChild(foot);
          var err = el('p', 'form-error');
          err.setAttribute('role', 'alert');
          err.id = 'set-error-' + f.name;
          row.appendChild(err);
          fs.appendChild(row);

          var commit = function () {
            var cur = S.settings.values[f.name], lim = S.settings.limits && S.settings.limits[f.name];
            var res = B.parseSetting(input.value, shownLimits(f, lim), f.whole);
            if (res.error) { fieldError(f.name, res.error); return; }
            var value = storedVal(f, res.value);
            if (lim) value = Math.min(lim[1], Math.max(lim[0], value));
            if (B.sameTemp(value, cur)) { S.dirty[f.name] = false; fieldError(f.name, ''); input.value = B.fmtSetting(shownVal(f, cur)); return; }
            saveSetting(f, value);
          };
          input.addEventListener('change', commit);
          input.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); input.blur(); } });
          input.addEventListener('input', function () { S.dirty[f.name] = true; fieldError(f.name, ''); });
          var step = function (dir) {
            var typed = B.parseTemp(input.value);
            var from = isNum(typed) ? typed : shownVal(f, S.settings.values[f.name]);
            var next = B.stepSetting(from, f.step || 1, dir, shownLimits(f, S.settings.limits && S.settings.limits[f.name]));
            input.value = B.fmtSetting(next);
            S.dirty[f.name] = true;
            fieldError(f.name, '');
            // Several quick taps become one save.
            clearTimeout(S.timers[f.name]);
            S.timers[f.name] = setTimeout(commit, 500);
          };
          minus.addEventListener('click', function () { step(-1); });
          plus.addEventListener('click', function () { step(1); });
          reset.addEventListener('click', function () { saveSetting(f, null); });
        });
        box.appendChild(fs);
      });
    }
    each(box.querySelectorAll('.set-field'), function (row) {
      var name = row.getAttribute('data-name'), f = fieldMeta(name);
      var input = row.querySelector('input');
      var v = st.values[name], def = st.defaults ? st.defaults[name] : null, lim = st.limits ? st.limits[name] : null;
      // A value being typed, stepped or waiting on the Pi is left alone.
      if (document.activeElement !== input && !S.dirty[name]) input.value = B.fmtSetting(shownVal(f, v));
      var unit = unitOf(f) ? '\u00a0' + unitOf(f) : '';
      var sdef = shownVal(f, def), slim = shownLimits(f, lim);
      setText(row.querySelector('.set-default'), (isNum(def) ? (v === def ? 'This is the default' : 'Default ' + B.fmtSetting(sdef) + unit) : '') +
        (slim ? (isNum(def) ? ', ' : '') + 'allowed ' + B.fmtSetting(slim[0]) + ' to ' + B.fmtSetting(slim[1]) : '') + '.');
      var reset = row.querySelector('.set-reset');
      reset.hidden = !isNum(def) || v === def;
      setAttr(reset, 'aria-label', 'Reset ' + (f ? f.label : name) + ' to the default, ' + B.fmtSetting(sdef) + unit);
      each(row.querySelectorAll('button, input'), function (c) { c.disabled = !UI.conn.online; });
    });
  }

  function fieldError(name, msg) {
    var err = $('set-error-' + name), input = $('set-' + name);
    if (!err || !input) return;
    setText(err, msg ? sentence(msg) : '');
    if (msg) { input.setAttribute('aria-invalid', 'true'); input.setAttribute('aria-errormessage', err.id); }
    else input.removeAttribute('aria-invalid');
  }

  // value null puts the setting back to its default.
  function saveSetting(f, value) {
    var body = {};
    body[f.name] = value;
    clearTimeout(S.timers[f.name]);
    S.dirty[f.name] = true;
    UI.post('/api/settings', body).then(function (res) {
      S.dirty[f.name] = false;
      S.settings = res;
      fieldError(f.name, '');
      var input = $('set-' + f.name);
      if (input) input.value = B.fmtSetting(shownVal(f, res.values[f.name]));
      renderSetFields();
      var shown = B.fmtSetting(shownVal(f, res.values[f.name])) + (unitOf(f) ? '\u00a0' + unitOf(f) : '');
      UI.toast(value === null ? f.label + ': back to the default, ' + shown : 'Saved. ' + f.label + ': ' + shown);
      UI.refreshState();
    }, function (err) {
      // The Pi names the setting by its internal name; the message sits under the right field already.
      fieldError(f.name, String(err.message).replace(new RegExp('^' + f.name + '\\s+'), 'This '));
    });
  }

  // ----- Notifications and connection -----

  function dlRows(dl, rows, sigKey) {
    var sig = JSON.stringify(rows);
    if (sig === S[sigKey]) return;
    S[sigKey] = sig;
    dl.textContent = '';
    rows.forEach(function (row) {
      var item = el('div', 'diag-row');
      item.appendChild(el('dt', null, row[0]));
      item.appendChild(el('dd', row[2] ? 'tone-' + row[2] : null, row[1]));
      dl.appendChild(item);
    });
  }

  function renderNotify() {
    var s = UI.state();
    if (!s) return;
    var n = s.notify || {}, rows = [];
    var status, ntfy = B.feature('ntfy');
    if (ntfy) {
      if (!n.enabled) status = 'Not set up. Alerts only show on this page. To get them on your phone, add an ntfy topic to config.toml on the Pi and restart the bbq service.';
      else if (n.failing) status = 'Failing. Keep this page open so you don\u2019t miss an alert.';
      else status = n.last_success ? 'Working' : 'Set up, nothing sent yet';
      rows.push(['Phone alerts (ntfy)', status, !n.enabled || n.failing ? 'warn' : 'ok']);
    } else {
      // Home Assistant picks the phones; show which, and where to change them.
      if (n.phones) {
        var names = n.phones.map(function (ph) { return typeof ph === 'string' ? ph : (ph && (ph.name || ph.id)) || ''; })
          .filter(function (x) { return x; });
        rows.push(['Phones', names.length ? names.join(', ') : 'None chosen yet', names.length ? '' : 'warn']);
      }
      if (n.enabled && n.failing) rows.push(['Phone alerts', 'Failing. Keep this page open so you don\u2019t miss an alert.', 'warn']);
    }
    var help = $('notify-help');
    setText(help, !ntfy && n.help ? n.help : '');
    help.hidden = ntfy || !n.help;
    if (n.enabled && n.last_success) rows.push(['Last sent', B.fmtDay(n.last_success, s.now)]);
    if (n.enabled && n.last_error) rows.push([n.failing ? 'The problem' : 'Last problem', sentence(n.last_error), n.failing ? 'warn' : '']);
    if (n.enabled && n.pending) rows.push(['Waiting to send', String(n.pending)]);
    dlRows($('notify-list'), rows, 'notifySig');
    $('btn-test').disabled = !UI.conn.online;
  }

  function sendTest() {
    var b = $('btn-test'), out = $('test-result');
    b.disabled = true;
    setText(out, 'Sending\u2026');
    out.className = 'inline-result';
    UI.post('/api/test-notification', {}).then(function () {
      b.disabled = false;
      out.className = 'inline-result tone-ok';
      setText(out, 'Sent. It should reach your phone within a few seconds.');
    }, function (err) {
      b.disabled = false;
      out.className = 'inline-result tone-warn';
      setText(out, err.status === 409 ? 'Not sent: phone alerts aren\u2019t set up. Add an ntfy topic to config.toml on the Pi and restart the bbq service.'
        : err.status === 429 ? 'Not sent: one went out a moment ago. ' + sentence(err.message)
          : 'Not sent. ' + sentence(err.message));
    });
  }

  function renderDiag() {
    var s = UI.state();
    if (!s) return;
    var rows = [], hc = s.healthchecks || {}, radio = s.radio || {}, conn = UI.conn;
    var multi = UI.isMulti();
    rows.push(['This page and ' + B.theHost(), !conn.online ? 'Can\u2019t reach ' + B.theHost() + '. Last update ' + B.fmtClock(conn.lastUpdate || s.now) + '.'
      : conn.sse ? 'Connected, live updates' : 'Connected, checking every few seconds', conn.online ? '' : 'warn']);
    UI.devices().forEach(function (d) {
      var l = d.link || {};
      var q = B.signalQuality(l.rssi);
      var pre = multi ? d.name + ': ' : '';
      rows.push([pre + 'Signal', B.signalText(l.rssi), q === 'poor' || q === 'weak' ? 'warn' : '']);
      rows.push([pre + 'Last reading', isNum(l.silence_seconds) ? B.fmtAgo(l.silence_seconds) : 'None yet', l.up ? '' : 'warn']);
      rows.push([multi ? d.name + ': Address' : 'Thermometer', (multi ? '' : d.name + ', ') + (d.address || 'unknown address')]);
    });
    if (!UI.devices().length) {
      rows.push(['Thermometers', s.auto_lock !== false && B.feature('add_device') ? 'None heard yet. The first one heard is used.' : 'None added yet', 'warn']);
    }
    var near = (s.unknown_devices || []).length;
    if (near && B.feature('add_device')) {
      rows.push(['Nearby, not added', near + (near === 1 ? ' other thermometer is' : ' other thermometers are') +
        ' in range and ignored. You can add one under Thermometers.']);
    }
    if (s.source === 'ble') {
      rows.push(['Bluetooth on the Pi', radio.ok === false ? 'Not working' + (radio.error ? ': ' + radio.error : '')
        : radio.ok ? 'Listening' : 'Starting', radio.ok === false ? 'warn' : '']);
    }
    rows.push(['Data source', B.sourceText(s.source)]);
    var hcText;
    if (!hc.enabled) hcText = 'Not set up';
    else if (!hc.active) hcText = 'Paused (only runs during a cook)';
    else if (hc.last_ping_ok === false) hcText = 'Failing' + (hc.last_error ? ': ' + hc.last_error : '');
    else if (hc.last_ping_ok) hcText = 'Pinging, last ping OK';
    else hcText = 'Starting';
    if (B.feature('healthchecks')) rows.push(['Pi watchdog (healthchecks.io)', hcText, hc.enabled && hc.last_ping_ok === false ? 'warn' : '']);
    if (B.feature('public_url')) rows.push(['Address for your phone', s.public_url || 'Not set']);
    dlRows($('diag-list'), rows, 'diagSig');
  }

  // ----- About -----

  function renderAbout() {
    var s = UI.state();
    if (!s) return;
    var up = s.update || {}, rows = [];
    var current = up.current || (s.version ? 'v' + s.version : 'Unknown');
    rows.push(['Version', current]);
    if (isNum(up.installed_at) && B.feature('update')) rows.push(['Updated on this Pi', B.fmtDay(up.installed_at, s.now)]);
    var rel = up.latest;
    if (rel && rel.version === current && rel.published) {
      var t = Date.parse(rel.published);
      if (isFinite(t)) rows.push(['Released', B.fmtDay(t / 1000, s.now).replace(/, .*$/, '')]);
    }
    dlRows($('about-list'), rows, 'aboutSig');
  }

  // ----- Software update -----

  function renderUpdate() {
    var s = UI.state();
    if (!s || !B.feature('update')) return;
    var up = s.update || {}, job = up.job || {}, rows = [];
    var running = !!(up.requested || job.state === 'running');
    var cooking = B.anyCooking(s);
    if (running) {
      rows.push(['Status', (job.message || 'Starting the update') + '\u2026', '']);
    } else if (!up.enabled) {
      rows.push(['Status', s.source === 'ble' ? 'Update checks are off ([updates] check = false in config.toml)'
        : 'Not checked: the Pi is running a simulation or a replay']);
    } else if (up.after_cook && up.latest) {
      rows.push(['Status', 'Updates to ' + up.latest.version + ' by itself when the cook ends', 'ok']);
    } else if (up.available && up.latest) {
      rows.push(['Status', up.latest.version + ' is available', 'ok']);
    } else if (up.checked_at && !up.error) {
      rows.push(['Status', 'Up to date']);
    } else if (!up.checked_at) {
      rows.push(['Status', 'Not checked yet']);
    }
    if (up.error && !running) rows.push(['Last check', sentence(up.error), 'warn']);
    else if (up.checked_at) rows.push(['Last checked', B.fmtDay(up.checked_at, s.now)]);
    if (!running && job.state === 'failed') rows.push(['Last update', sentence(job.message || 'Failed'), 'warn']);
    else if (!running && job.state === 'done' && job.version === up.current) rows.push(['Last update', 'Updated to ' + job.version + ' ' + B.fmtDay(job.at, s.now), 'ok']);
    if (up.available && !up.can_install) {
      rows.push(['How to update', 'This Pi was set up before in-app updates. Update it once by hand ' +
        '(see the install guide, \u201cUpdate\u201d); after that you can update from here.']);
    }
    dlRows($('update-list'), rows, 'updateSig');

    var notes = $('update-notes');
    var showNotes = !!(up.available && up.latest && !running);
    notes.hidden = !showNotes;
    if (showNotes) {
      notes.textContent = '';
      if (up.latest.notes) notes.appendChild(document.createTextNode(up.latest.notes + ' '));
      var a = el('a', null, 'What\u2019s new in ' + up.latest.version);
      a.href = up.latest.url; a.target = '_blank'; a.rel = 'noopener';
      notes.appendChild(a);
    }

    var b = $('btn-update');
    b.hidden = !(up.available && up.can_install) || running || !!up.after_cook;
    b.disabled = !UI.conn.online || S.updating;
    b.title = cooking ? 'The cook carries on; the Pi updates as soon as it ends' : '';
    setText(b, cooking ? 'Update when this cook ends' : 'Update to ' + (up.latest ? up.latest.version : 'latest'));
    var x = $('btn-update-cancel');
    x.hidden = !up.after_cook || running;
    x.disabled = !UI.conn.online;
    var c = $('btn-update-check');
    c.hidden = !up.enabled || running;
    c.disabled = !UI.conn.online || S.checkingUpdate;
  }

  function checkUpdate() {
    var out = $('update-result');
    S.checkingUpdate = true;
    renderUpdate();
    out.className = 'inline-result';
    setText(out, 'Checking\u2026');
    UI.post('/api/update/check', {}).then(function (res) {
      var up = res.update || {};
      out.className = 'inline-result' + (up.error ? ' tone-warn' : ' tone-ok');
      setText(out, up.error ? sentence(up.error) : up.available ? up.latest.version + ' is available.' : 'You have the latest version.');
    }, function (err) {
      out.className = 'inline-result tone-warn';
      setText(out, sentence(err.message));
    }).then(function () {
      S.checkingUpdate = false;
      return UI.refreshState();
    });
  }

  function installUpdate() {
    var s = UI.state() || {}, up = s.update || {};
    if (!up.latest) return;
    var later = B.anyCooking(s);
    var ok = window.confirm(later
      ? 'Update the Pi to ' + up.latest.version + ' when this cook ends?\n\nNothing changes during the cook. ' +
        'When you end it (or it ends by itself), the Pi installs the update, which takes a few minutes. ' +
        'Your settings and history are kept.'
      : 'Update the Pi to ' + up.latest.version + '?\n\nThe Pi downloads it from GitHub and installs it. ' +
        'Readings and alerts stop for a few minutes while it does. Your settings and history are kept.');
    if (!ok) return;
    var out = $('update-result');
    S.updating = true;
    renderUpdate();
    out.className = 'inline-result';
    setText(out, 'Starting the update\u2026');
    UI.post('/api/update/install', {}).then(function (res) {
      out.className = 'inline-result tone-ok';
      setText(out, res && res.when === 'after_cook'
        ? 'Planned. The Pi updates by itself when the cook ends.'
        : 'Updating. This page reconnects by itself when it\u2019s done.');
    }, function (err) {
      out.className = 'inline-result tone-warn';
      setText(out, 'Not started: ' + sentence(err.message));
    }).then(function () {
      S.updating = false;
      return UI.refreshState();
    });
  }

  function cancelUpdate() {
    var out = $('update-result');
    UI.post('/api/update/cancel', {}).then(function () {
      out.className = 'inline-result';
      setText(out, 'The Pi won\u2019t update after the cook. You can update any time from here.');
    }, function (err) {
      out.className = 'inline-result tone-warn';
      setText(out, sentence(err.message));
    }).then(function () { return UI.refreshState(); });
  }

  // ----- Units -----

  function renderUnits() {
    var u = B.getUnit();
    each(document.querySelectorAll('#units-seg .seg-btn'), function (b) {
      b.setAttribute('aria-pressed', b.getAttribute('data-unit') === u ? 'true' : 'false');
      b.disabled = !UI.conn.online;
    });
  }

  function saveUnits(u) {
    if (u === B.getUnit()) return;
    setText($('units-result'), 'Saving\u2026');
    // The page reloads in the new unit once the Pi reports it (see ui.js receive).
    UI.post('/api/settings', { units: u }).then(function () { UI.refreshState(); }, function (err) {
      setText($('units-result'), 'Not saved: ' + err.message);
    });
  }

  function renderSettings() {
    if (UI.route().view !== 'settings') return;
    renderUnits();
    renderThermometers();
    renderSetProbes();
    renderNotify();
    renderDiag();
    renderAbout();
    renderUpdate();
    if (S.settings) renderSetFields();
  }

  // ======================================================================
  // Wiring
  // ======================================================================

  UI.on('init', function () {
    H.panel = new Chart.Panel({
      box: $('cd-chart'), legend: $('cd-legend'), readout: $('cd-readout'),
      onToggle: function (n) { H.hidden[n] = !H.hidden[n]; renderDetailChart(); }
    });
    each(document.querySelectorAll('#cd-seg .seg-btn'), function (b) {
      b.addEventListener('click', function () {
        H.span = +b.getAttribute('data-span');
        each(document.querySelectorAll('#cd-seg .seg-btn'), function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
        renderDetailChart();
      });
    });
    $('cd-form').addEventListener('submit', saveCookForm);
    $('cd-name').addEventListener('input', function () { $('cd-name').removeAttribute('aria-invalid'); updateForm(); });
    $('cd-notes').addEventListener('input', function () { $('cd-notes').removeAttribute('aria-invalid'); updateForm(); });
    $('cd-delete').addEventListener('click', askDeleteCook);
    $('btn-test').addEventListener('click', sendTest);
    $('btn-update').addEventListener('click', installUpdate);
    $('btn-update-check').addEventListener('click', checkUpdate);
    $('btn-update-cancel').addEventListener('click', cancelUpdate);
    each(document.querySelectorAll('#units-seg .seg-btn'), function (b) {
      b.addEventListener('click', function () { saveUnits(b.getAttribute('data-unit')); });
    });
    $('add-form').addEventListener('submit', submitAddForm);
    $('ad-cancel').addEventListener('click', function () { UI.closeModal($('add-dialog')); });
    $('ad-name').addEventListener('input', function () { $('ad-name').removeAttribute('aria-invalid'); });
    if (typeof ResizeObserver !== 'undefined') {
      var rt = null;
      new ResizeObserver(function (entries) {
        var r = entries[0].contentRect;
        if (Math.abs(r.width - H.size[0]) > 2 || Math.abs(r.height - H.size[1]) > 2) {
          clearTimeout(rt);
          rt = setTimeout(renderDetailChart, 120);
        }
      }).observe($('cd-chart'));
    }
    setInterval(tickDetail, 5000);
  });

  UI.on('route', function (route) {
    onHistoryRoute(route);
    if (route.view === 'settings') { renderSettings(); loadSettings(); }
  });

  UI.on('cooks', function () {
    var route = UI.route();
    if (route.view !== 'history') return;
    renderHistList();
    // The list can know about a rename or an ended cook before the open cook does.
    if (H.id != null && H.cook) {
      var sum = summaryOf(H.id);
      if (sum && !!sum.ended_at !== !!H.cook.ended_at) loadDetail();
    }
  });

  var rulesSig = '';
  UI.on('state', function (s) {
    var route = UI.route();
    if (route.view === 'settings') {
      renderSettings();
      // Someone else (or another tab) changed a timing: fetch the new values.
      var sig = JSON.stringify(s.rules || {});
      if (sig !== rulesSig) { if (rulesSig) loadSettings(); rulesSig = sig; }
    } else if (route.view === 'history' && route.cookId != null) {
      updateForm();
      $('cd-delete').disabled = !H.cook || !H.cook.ended_at || !UI.conn.online;
    }
  });

  UI.start();
})();
