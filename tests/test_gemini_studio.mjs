import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const studio = require("../dashboard/gemini_studio.js");
const {
  I18N_STUDIO, parseSlashCommand, getSlashSuggestions, getMentionSuggestions,
  renderMarkdownLite, buildSwarmSvgMarkup, groupTasksKanban,
} = studio;

test("exports the full SwarmGeminiStudio API", () => {
  for (const name of [
    "I18N_STUDIO", "parseSlashCommand", "getSlashSuggestions",
    "getMentionSuggestions", "renderMarkdownLite", "showToast",
    "buildSwarmSvgMarkup", "renderSwarmStudio", "groupTasksKanban",
    "renderTeamworkKanban", "renderTaskDrawer", "renderQuickMentions",
    "renderCommandPalette",
  ]) assert.equal(typeof studio[name], name === "I18N_STUDIO" ? "object" : "function", name);
});

test("zero external URLs in the module", () => {
  const src = readFileSync(new URL("../dashboard/gemini_studio.js", import.meta.url), "utf8");
  assert.ok(!src.includes("http://") && !src.includes("https://"));
  assert.ok(!src.toLowerCase().includes("cdn"));
});

test("parseSlashCommand: /goal variants", () => {
  assert.deepEqual(parseSlashCommand("/goal Build API | with tests"),
    { kind: "goal", title: "Build API", description: "with tests" });
  assert.deepEqual(parseSlashCommand("/goal Build API::with tests"),
    { kind: "goal", title: "Build API", description: "with tests" });
  assert.deepEqual(parseSlashCommand("/goal Build API"),
    { kind: "goal", title: "Build API", description: "" });
});

test("parseSlashCommand: /task", () => {
  assert.deepEqual(parseSlashCommand("/task Fix WS | dashboard/app.js, tests/x.py | reconnect bug"),
    { kind: "task", title: "Fix WS", owned_paths: ["dashboard/app.js", "tests/x.py"], description: "reconnect bug" });
});

test("parseSlashCommand: /swarm and /teamwork", () => {
  assert.deepEqual(parseSlashCommand("/swarm"), { kind: "view", view: "swarm" });
  assert.deepEqual(parseSlashCommand("/teamwork"), { kind: "view", view: "teamwork" });
  assert.equal(parseSlashCommand("/swarm ship it").text, "@coordinator [SWARM] ship it");
  assert.equal(parseSlashCommand("/swarm @muse-2 ship it").text, "@muse-2 ship it");
  assert.deepEqual(parseSlashCommand("/teamwork hello team"),
    { kind: "message", view: "teamwork", text: "hello team" });
});

test("parseSlashCommand: /policy /swap /reconnect", () => {
  assert.deepEqual(parseSlashCommand("/policy balanced"), { kind: "policy", policy: "balanced" });
  assert.equal(parseSlashCommand("/policy bogus").kind, "noop");
  assert.deepEqual(parseSlashCommand("/swap muse-2 ag-2"),
    { kind: "swap", node_a: "muse-2", node_b: "ag-2" });
  assert.equal(parseSlashCommand("/swap muse-2").kind, "noop");
  assert.deepEqual(parseSlashCommand("/reconnect"), { kind: "reconnect" });
});

test("parseSlashCommand: plain text routing", () => {
  assert.equal(parseSlashCommand("hello", "swarm").text, "@coordinator hello");
  assert.equal(parseSlashCommand("@muse-3 hello", "swarm").text, "@muse-3 hello");
  assert.equal(parseSlashCommand("hello", "teamwork").text, "hello");
  assert.deepEqual(parseSlashCommand("   "), { kind: "noop" });
  assert.equal(parseSlashCommand("/bogus x").kind, "noop");
});

test("getSlashSuggestions filters by prefix", () => {
  const all = getSlashSuggestions("");
  assert.ok(all.length >= 7);
  assert.ok(all.every((s) => s.cmd && s.usage && s.descKey));
  assert.deepEqual(getSlashSuggestions("/go").map((s) => s.cmd), ["/goal"]);
  assert.deepEqual(getSlashSuggestions("zzz"), []);
});

test("getMentionSuggestions includes roles and nodes, deduped", () => {
  const nodes = [{ id: "muse-2" }, { id: "ag-1" }, { id: "muse-2" }];
  assert.deepEqual(getMentionSuggestions("", nodes),
    ["@coordinator", "@verifier", "@all", "@muse-2", "@ag-1"]);
  assert.deepEqual(getMentionSuggestions("@muse", nodes), ["@muse-2"]);
  assert.deepEqual(getMentionSuggestions("coord", []), ["@coordinator"]);
});

test("renderMarkdownLite: code, bold, mentions", () => {
  const html = renderMarkdownLite("run `pytest -q` **now** @coordinator");
  assert.ok(html.includes('<code class="inline-code">pytest -q</code>'));
  assert.ok(html.includes("<strong>now</strong>"));
  assert.ok(html.includes('<span class="mention">@coordinator</span>'));
});

test("renderMarkdownLite escapes XSS", () => {
  const html = renderMarkdownLite('<script>alert(1)</script> <img src=x onerror=alert(2)>');
  assert.ok(!html.includes("<script>"));
  assert.ok(!html.includes("<img"));
  assert.ok(html.includes("&lt;script&gt;"));
});

const STATE = {
  nodes: [
    { id: "ag-1", role: "coordinator", provider: "antigravity", tier: "high", status: "working", active_slots: 0, max_slots: 1 },
    { id: "muse-2", role: "coder", provider: "muse", tier: "fast", status: "working", active_slots: 1, max_slots: 1 },
    { id: "ag-2", role: "verifier", provider: "antigravity", tier: "high", status: "sleeping", active_slots: 0, max_slots: 1 },
  ],
  tasks: [
    { id: "t1", title: "Fix", status: "in_progress", assigned_to: "muse-2", wave: 3 },
    { id: "t2", title: "Check", status: "review", assigned_to: "muse-2", wave: 3 },
  ],
};

test("buildSwarmSvgMarkup: lanes, nodes, active edges", () => {
  const svg = buildSwarmSvgMarkup(STATE, "muse-2");
  assert.ok(svg.includes('viewBox="0 0 860 320"'));
  for (const id of ["ag-1", "muse-2", "ag-2"]) {
    assert.ok(svg.includes(`data-topo-node="${id}"`), id);
  }
  for (const lane of ["COORDINATOR", "CODER", "VERIFIER"]) assert.ok(svg.includes(lane), lane);
  assert.ok(svg.includes("topo-edge active"), "coordinator->active coder edge");
  assert.ok(svg.includes("selected"), "selected node highlighted");
  assert.ok(svg.includes("topo-slot-fill"), "slot fill bar");
});

test("buildSwarmSvgMarkup escapes node data (XSS)", () => {
  const evil = { nodes: [{ id: 'x"><script>alert(1)</script>', role: "coder", provider: "<b>", tier: "fast", status: "working", active_slots: 0, max_slots: 1 }], tasks: [] };
  const svg = buildSwarmSvgMarkup(evil, null);
  assert.ok(!svg.includes("<script>"));
  assert.ok(svg.includes("&lt;script&gt;"));
});

test("groupTasksKanban buckets statuses", () => {
  const groups = groupTasksKanban([
    { id: "1", status: "pending" }, { id: "2", status: "assigned" },
    { id: "3", status: "in_progress" }, { id: "4", status: "review" },
    { id: "5", status: "done" }, { id: "6", status: "failed" },
  ]);
  assert.deepEqual(groups.pending.map((t) => t.id), ["1"]);
  assert.deepEqual(groups.active.map((t) => t.id), ["2", "3"]);
  assert.deepEqual(groups.review.map((t) => t.id), ["4"]);
  assert.deepEqual(groups.done.map((t) => t.id), ["5", "6"]);
  assert.deepEqual(groupTasksKanban([]), { pending: [], active: [], review: [], done: [] });
});

test("I18N_STUDIO en/fa key parity", () => {
  assert.deepEqual(Object.keys(I18N_STUDIO.fa).sort(), Object.keys(I18N_STUDIO.en).sort());
  for (const lang of ["en", "fa"]) {
    for (const [key, value] of Object.entries(I18N_STUDIO[lang])) {
      assert.ok(typeof value === "string" && value.length > 0, `${lang}.${key}`);
    }
  }
});
