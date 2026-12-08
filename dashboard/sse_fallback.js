/* Wave 3B: proxy-proof SSE + delta HTTP live fallback.
 * Classic browser script: attaches window.SwarmLiveFallback.
 * In Node it also sets module.exports so node:test can load it.
 * Zero external URLs / CDN links.
 */
(function (global) {
  "use strict";

  function nowMs() {
    return Date.now();
  }

  function isAuthError(err) {
    if (!err) return false;
    if (err.status === 401 || err.statusCode === 401) return true;
    if (err.response && err.response.status === 401) return true;
    return /\b401\b/.test(String(err.message || err));
  }

  function create(options) {
    var opts = options || {};
    var getToken = typeof opts.getToken === "function" ? opts.getToken : function () { return ""; };
    var api = opts.api;
    var onState = typeof opts.onState === "function" ? opts.onState : function () {};
    var onModeChange = typeof opts.onModeChange === "function" ? opts.onModeChange : function () {};
    var onAuthError = typeof opts.onAuthError === "function" ? opts.onAuthError : function () {};
    var ssePath = opts.ssePath || "/api/events";
    var statePath = opts.statePath || "/api/state";
    var pollIntervalMs = opts.pollIntervalMs != null ? opts.pollIntervalMs : 2500;
    var hiddenPollIntervalMs =
      opts.hiddenPollIntervalMs != null ? opts.hiddenPollIntervalMs : 8000;
    var maxSseErrors = opts.maxSseErrors != null ? opts.maxSseErrors : 2;
    var EventSourceCtor =
      opts.EventSourceCtor ||
      (typeof global.EventSource !== "undefined" ? global.EventSource : null);
    var doc =
      opts.doc ||
      (typeof global.document !== "undefined" ? global.document : null);

    var active = false;
    var mode = "ws";
    var lastVersion = null;
    var latencyMs = null;
    var lastSyncAt = null;
    var fallbackGen = 0;
    var eventSource = null;
    var pollTimer = null;
    var sseErrors = 0;
    var authStopped = false;

    function reportMode(nextMode, labelKey, isActive) {
      mode = nextMode;
      onModeChange({
        active: isActive,
        mode: nextMode,
        labelKey: labelKey,
        latencyMs: latencyMs,
        lastSyncAt: lastSyncAt,
      });
    }

    function noteState(state, version) {
      var v = version != null ? version : state && state.version;
      if (typeof v === "number") lastVersion = v;
      lastSyncAt = nowMs();
    }

    function closeEventSource() {
      if (eventSource) {
        try { eventSource.close(); } catch (e) { /* already closed */ }
        eventSource = null;
      }
    }

    function clearPollTimer() {
      if (pollTimer != null) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
    }

    function stopAll() {
      fallbackGen += 1;
      active = false;
      closeEventSource();
      clearPollTimer();
    }

    function handleAuthError() {
      if (authStopped) return;
      authStopped = true;
      stopAll();
      mode = "offline";
      onAuthError();
    }

    async function fetchInitialState() {
      var started = nowMs();
      try {
        var state = await api("GET", statePath);
        latencyMs = nowMs() - started;
        noteState(state);
        onState(state, { source: "http", latencyMs: latencyMs });
        return state;
      } catch (err) {
        latencyMs = nowMs() - started;
        if (isAuthError(err)) handleAuthError();
        throw err;
      }
    }

    async function syncNow(force) {
      var started = nowMs();
      var path = statePath;
      if (!force && lastVersion != null) {
        path += "?since_version=" + encodeURIComponent(lastVersion);
      }
      try {
        var result = await api("GET", path);
        latencyMs = nowMs() - started;
        lastSyncAt = nowMs();
        if (result && result.unchanged) {
          if (typeof result.version === "number") lastVersion = result.version;
          return { ok: true, latencyMs: latencyMs, unchanged: true };
        }
        noteState(result);
        onState(result, { source: "http", latencyMs: latencyMs });
        return { ok: true, latencyMs: latencyMs, unchanged: false };
      } catch (err) {
        latencyMs = nowMs() - started;
        if (isAuthError(err)) handleAuthError();
        return { ok: false, latencyMs: latencyMs, unchanged: false, error: err };
      }
    }

    function pollDelay() {
      var hidden = doc && (doc.hidden || doc.visibilityState === "hidden");
      return hidden ? hiddenPollIntervalMs : pollIntervalMs;
    }

    function schedulePoll(gen) {
      clearPollTimer();
      pollTimer = setTimeout(function () {
        pollTimer = null;
        runPoll(gen);
      }, pollDelay());
      if (pollTimer && typeof pollTimer.unref === "function") pollTimer.unref();
    }

    async function runPoll(gen) {
      if (!active || gen !== fallbackGen) return;
      var result = await syncNow(false);
      if (!active || gen !== fallbackGen || authStopped) return;
      if (result.ok) {
        reportMode("poll", "wsLiveSync", true);
      } else {
        reportMode("offline", "wsOffline", true);
      }
      if (active && gen === fallbackGen) schedulePoll(gen);
    }

    function startPolling(gen) {
      closeEventSource();
      // First delta sync immediately so the UI recovers without waiting a
      // full poll interval, then keep polling on the visibility-aware timer.
      runPoll(gen);
    }

    function onSseMessage(gen, event) {
      if (!active || gen !== fallbackGen) return;
      sseErrors = 0;
      var msg;
      try {
        msg = JSON.parse(event.data);
      } catch (e) {
        return;
      }
      if (!msg || typeof msg !== "object") return;
      var state = msg.state != null ? msg.state : msg;
      noteState(state, msg.version);
      onState(state, { source: "sse", version: msg.version });
      reportMode("sse", "wsLiveSse", true);
    }

    function onSseError(gen) {
      if (!active || gen !== fallbackGen) return; // stale socket: ignore
      sseErrors += 1;
      if (sseErrors >= maxSseErrors) {
        startPolling(gen);
      }
    }

    function activate() {
      if (active) return;
      authStopped = false;
      active = true;
      fallbackGen += 1;
      var gen = fallbackGen;
      sseErrors = 0;

      if (!EventSourceCtor) {
        startPolling(gen);
        return;
      }
      var token = getToken() || "";
      var sep = ssePath.indexOf("?") === -1 ? "?" : "&";
      var url = ssePath + sep + "token=" + encodeURIComponent(token);
      var es;
      try {
        es = new EventSourceCtor(url);
      } catch (e) {
        startPolling(gen);
        return;
      }
      eventSource = es;
      var handler = function (event) { onSseMessage(gen, event); };
      if (typeof es.addEventListener === "function") {
        es.addEventListener("snapshot", handler);
        es.addEventListener("state", handler);
        es.addEventListener("message", handler);
        es.addEventListener("error", function () { onSseError(gen); });
        es.addEventListener("open", function () {
          if (!active || gen !== fallbackGen) return;
          sseErrors = 0;
          lastSyncAt = nowMs();
          reportMode("sse", "wsLiveSse", true);
        });
      } else {
        es.onmessage = handler;
        es.onerror = function () { onSseError(gen); };
      }
    }

    function deactivate() {
      var wasActive = active;
      stopAll();
      mode = "ws";
      if (wasActive) {
        onModeChange({
          active: false,
          mode: "ws",
          labelKey: "wsLive",
          latencyMs: latencyMs,
          lastSyncAt: lastSyncAt,
        });
      }
    }

    function getState() {
      return {
        active: active,
        mode: mode,
        lastVersion: lastVersion,
        latencyMs: latencyMs,
        lastSyncAt: lastSyncAt,
      };
    }

    return {
      fetchInitialState: fetchInitialState,
      activate: activate,
      deactivate: deactivate,
      syncNow: syncNow,
      getState: getState,
    };
  }

  var apiExport = { create: create };
  global.SwarmLiveFallback = apiExport;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = apiExport;
  }
})(typeof window !== "undefined" ? window : globalThis);
