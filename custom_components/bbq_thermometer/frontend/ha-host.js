// Loaded before the page's scripts when Home Assistant shows the page: tells it
// where its API is and how to reach it (see BBQ_HOST in page_files/app.js).
(function () {
  'use strict';
  var API = '/api/bbq_thermometer';

  // Home Assistant's frontend object, set by panel.js in the parent window.
  function hass() {
    return new Promise(function (resolve, reject) {
      var waited = 0;
      (function look() {
        var h = null;
        try { h = window.parent && window.parent.__bbqHass; } catch (e) { h = null; }
        if (h && h.auth && h.connection) { resolve(h); return; }
        if ((waited += 50) > 15000) { reject(new Error('Open this page from Home Assistant\u2019s sidebar.')); return; }
        setTimeout(look, 50);
      })();
    });
  }

  function token(h) {
    var auth = h.auth;
    var ready = auth.expired ? auth.refreshAccessToken() : Promise.resolve();
    return ready.then(function () { return auth.accessToken; });
  }

  window.BBQ_HOST = {
    name: 'home_assistant',
    label: 'Home Assistant',
    url: function (path) { return path.replace(/^\/api\//, API + '/'); },
    fetch: function (url, opts) {
      return hass().then(token).then(function (t) {
        opts = opts || {};
        var headers = new Headers(opts.headers || {});
        headers.set('Authorization', 'Bearer ' + t);
        opts.headers = headers;
        return fetch(url, opts);
      });
    },
    subscribe: function (onState, onError) {
      var stop = null, closed = false;
      hass().then(function (h) {
        return h.connection.subscribeMessage(function (state) { onState(state); },
                                             { type: 'bbq_thermometer/subscribe' });
      }).then(function (unsub) {
        if (closed) unsub(); else stop = unsub;
      }, function (err) { if (!closed) onError(err); });
      return function () {
        closed = true;
        if (stop) { try { stop(); } catch (e) { /* already gone */ } }
      };
    },
    download: function (path, filename) {
      return hass().then(function (h) {
        return h.callWS({ type: 'auth/sign_path', path: path.replace(/^\/api\//, API + '/'), expires: 60 });
      }).then(function (res) {
        var a = document.createElement('a');
        a.href = res.path;
        if (filename) a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
      });
    },
    features: {}
  };
})();
