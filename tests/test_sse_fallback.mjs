import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { create } = require("../dashboard/sse_fallback.js");

const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));

class MockEventSource {
  static instances = [];
  constructor(url) {
    this.url = url;
    this.listeners = new Map();
    this.closed = false;
    MockEventSource.instances.push(this);
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  emit(type, event = {}) {
    for (const fn of this.listeners.get(type) || []) fn(event);
  }
  close() {
    this.closed = true;
  }
}

function harness(apiImpl, extra = {}) {
  MockEventSource.instances = [];
  const states = [];
  const modes = [];
  let authErrors = 0;
  const ctrl = create({
    getToken: () => "tok en",
    api: apiImpl,
    onState: (state, meta) => states.push({ state, meta }),
    onModeChange: (m) => modes.push(m),
    onAuthError: () => { authErrors += 1; },
    EventSourceCtor: MockEventSource,
    pollIntervalMs: 15,
    hiddenPollIntervalMs: 40,
    ...extra,
  });
  return { ctrl, states, modes, auth: () => authErrors };
}

test("fetchInitialState updates lastVersion and calls onState", async () => {
  const calls = [];
  const { ctrl, states } = harness(async (method, path) => {
    calls.push([method, path]);
    return { version: 7, nodes: [] };
  });
  const state = await ctrl.fetchInitialState();
  assert.equal(state.version, 7);
  assert.deepEqual(calls, [["GET", "/api/state"]]);
  assert.equal(ctrl.getState().lastVersion, 7);
  assert.equal(states.length, 1);
  assert.equal(states[0].meta.source, "http");
  assert.equal(typeof states[0].meta.latencyMs, "number");
});

test("fetchInitialState 401 invokes onAuthError", async () => {
  const { ctrl, auth } = harness(async () => {
    const e = new Error("unauthorized");
    e.status = 401;
    throw e;
  });
  await assert.rejects(ctrl.fetchInitialState());
  assert.equal(auth(), 1);
});

test("activate opens SSE with token, handles snapshot/state, reports wsLiveSse", async () => {
  const { ctrl, states, modes } = harness(async () => ({ version: 1 }));
  ctrl.activate();
  assert.equal(MockEventSource.instances.length, 1);
  const es = MockEventSource.instances[0];
  assert.equal(es.url, "/api/events?token=tok%20en");
  es.emit("open");
  es.emit("snapshot", { data: JSON.stringify({ type: "snapshot", version: 3, state: { version: 3, a: 1 } }) });
  es.emit("state", { data: JSON.stringify({ type: "state", version: 4, state: { version: 4, a: 2 } }) });
  assert.equal(states.length, 2);
  assert.equal(states[1].meta.source, "sse");
  assert.equal(ctrl.getState().lastVersion, 4);
  assert.equal(ctrl.getState().mode, "sse");
  assert.ok(modes.some((m) => m.active && m.mode === "sse" && m.labelKey === "wsLiveSse"));
  ctrl.deactivate();
});

test("stale EventSource errors after deactivate are ignored via generation guard", async () => {
  let apiCalls = 0;
  const { ctrl, modes } = harness(async () => { apiCalls += 1; return { version: 1 }; });
  ctrl.activate();
  const es = MockEventSource.instances[0];
  ctrl.deactivate();
  assert.equal(es.closed, true);
  es.emit("error");
  es.emit("error");
  es.emit("error");
  await tick(40);
  assert.equal(apiCalls, 0); // never fell over to polling
  assert.equal(ctrl.getState().active, false);
  assert.ok(modes.some((m) => !m.active && m.mode === "ws" && m.labelKey === "wsLive"));
});

test("repeated SSE errors fall over to delta poll, unchanged skipped", async () => {
  const paths = [];
  const { ctrl, states, modes } = harness(async (method, path) => {
    paths.push(path);
    if (path === "/api/state") return { version: 5 };
    return { unchanged: true, version: 5 };
  });
  await ctrl.fetchInitialState();
  ctrl.activate();
  const es = MockEventSource.instances[0];
  es.emit("error");
  assert.equal(es.closed, false);
  es.emit("error");
  await tick(50);
  assert.equal(es.closed, true);
  assert.ok(paths.some((p) => p === "/api/state?since_version=5"));
  assert.equal(states.length, 1); // unchanged responses do not re-render
  assert.equal(ctrl.getState().mode, "poll");
  assert.ok(modes.some((m) => m.mode === "poll" && m.labelKey === "wsLiveSync"));
  ctrl.deactivate();
});

test("HTTP 401 stops polling and invokes onAuthError", async () => {
  let calls = 0;
  const { ctrl, auth } = harness(async () => {
    calls += 1;
    const e = new Error("nope");
    e.status = 401;
    throw e;
  }, { EventSourceCtor: null });
  ctrl.activate(); // no EventSource -> polling immediately
  await tick(60);
  assert.equal(auth(), 1);
  assert.equal(calls, 1); // polling stopped after 401
  assert.equal(ctrl.getState().active, false);
});

test("deactivate cleanly stops SSE and polling timers", async () => {
  let calls = 0;
  const { ctrl } = harness(async () => {
    calls += 1;
    return { unchanged: true, version: 2 };
  }, { EventSourceCtor: null });
  ctrl.activate();
  await tick(40);
  const before = calls;
  assert.ok(before >= 2);
  ctrl.deactivate();
  await tick(60);
  assert.equal(calls, before);
  assert.equal(ctrl.getState().active, false);
  assert.equal(ctrl.getState().mode, "ws");
});

test("syncNow force does full sync and reports ok/unchanged", async () => {
  const paths = [];
  const { ctrl, states } = harness(async (method, path) => {
    paths.push(path);
    return path.includes("since_version")
      ? { unchanged: true, version: 9 }
      : { version: 9, fresh: true };
  });
  await ctrl.fetchInitialState();
  const delta = await ctrl.syncNow(false);
  assert.equal(delta.ok, true);
  assert.equal(delta.unchanged, true);
  const full = await ctrl.syncNow(true);
  assert.equal(full.ok, true);
  assert.equal(full.unchanged, false);
  assert.deepEqual(paths, ["/api/state", "/api/state?since_version=9", "/api/state"]);
  assert.equal(states.length, 2);
});
