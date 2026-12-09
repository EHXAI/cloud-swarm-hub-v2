import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const studio = require("../dashboard/gemini_studio.js");
const pipeline = require("../dashboard/pipeline_studio.js");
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

test("zero external URLs in the modules", () => {
  for (const file of ["../dashboard/gemini_studio.js", "../dashboard/pipeline_studio.js"]) {
    const src = readFileSync(new URL(file, import.meta.url), "utf8");
    assert.ok(!src.includes("http://") && !src.includes("https://"), file);
    assert.ok(!src.toLowerCase().includes("cdn"), file);
    assert.ok(!src.includes("[SWARM]") && !src.includes("[TEAMWORK]"), file);
  }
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

test("parseSlashCommand: clean composer modes (no [SWARM]/[TEAMWORK] tags)", () => {
  assert.deepEqual(parseSlashCommand("/swarm"),
    { kind: "mode", mode: "swarm", view: "swarm" });
  assert.deepEqual(parseSlashCommand("/teamwork"),
    { kind: "mode", mode: "teamwork", view: "teamwork" });
  assert.deepEqual(parseSlashCommand("/high_precision"),
    { kind: "mode", mode: "high_precision", view: "high_precision" });
  assert.deepEqual(parseSlashCommand("/precision"),
    { kind: "mode", mode: "high_precision", view: "high_precision" });
  assert.deepEqual(parseSlashCommand("/mode teamwork"),
    { kind: "mode", mode: "teamwork", view: "teamwork" });
  assert.deepEqual(parseSlashCommand("/mode high_precision"),
    { kind: "mode", mode: "high_precision", view: "high_precision" });
  assert.equal(parseSlashCommand("/mode bogus").kind, "noop");
  assert.equal(parseSlashCommand("/mode").kind, "noop");

  const swarmMsg = parseSlashCommand("/swarm ship it");
  assert.deepEqual(swarmMsg, { kind: "message", view: "swarm", text: "ship it" });
  assert.ok(!swarmMsg.text.includes("[SWARM]"));
  assert.equal(parseSlashCommand("/swarm @muse-2 ship it").text, "@muse-2 ship it");
  const teamworkMsg = parseSlashCommand("/teamwork hello team");
  assert.deepEqual(teamworkMsg,
    { kind: "message", view: "teamwork", text: "hello team" });
  assert.ok(!teamworkMsg.text.includes("[TEAMWORK]"));
  assert.deepEqual(parseSlashCommand("/high_precision audit this"),
    { kind: "message", view: "high_precision", text: "audit this" });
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
  const cmds = all.map((s) => s.cmd);
  assert.ok(cmds.includes("/mode"), "clean /mode command advertised");
  assert.ok(!cmds.includes("/swarm") && !cmds.includes("/teamwork"),
    "no /swarm or /teamwork composer commands");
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

const PIPELINE_STATE = {
  collaboration_mode: "high_precision",
  goals: [{ id: "g1", title: "Goal <b>X</b>", status: "active", current_wave: 2 }],
  nodes: [
    { id: "ag-1", role: "coordinator", provider: "antigravity", tier: "high", status: "working", verifier_score: 5 },
    { id: "muse-3", role: "coder", provider: "muse", tier: "fast", status: "working", verifier_score: 2 },
    { id: "ver-neon", role: "verifier", provider: "antigravity", tier: "high", status: "sleeping", model_name: "neon", verifier_score: 6 },
    { id: "ver-hydro", role: "verifier", provider: "antigravity", tier: "high", status: "sleeping", model_name: "hydrogen", verifier_score: 4 },
    { id: "ver-muse", role: "verifier", provider: "muse", tier: "fast", status: "sleeping", model_name: "muse", verifier_score: 2 },
  ],
  tasks: [
    { id: "t1", title: "Wave one", status: "done", wave: 1, assigned_to: "muse-3", depends_on: [] },
    {
      id: "t2", title: "Review <script>alert(1)</script>", status: "review", wave: 2,
      assigned_to: "muse-3", depends_on: ["t1"],
      required_verify_score: 8, current_verify_score: 6,
      min_verify_passes: 2, completed_verify_passes: 1, review_round: 1,
      coder_reject_cycles: 0, coordinator_interventions: 0,
      verifications: [
        { verifier_id: "ver-neon", verifier_score: 6, verdict: "approve", review_round: 1 },
        { verifier_id: "ver-hydro", verifier_score: 4, verdict: "leased", review_round: 1 },
        { verifier_id: "ver-muse", verifier_score: 2, verdict: "leased", review_round: 1 },
      ],
      vote_summary: { approve_weight: 6, reject_weight: 0 },
    },
  ],
  bundles: [{ id: "bundle-1" }],
  messages: [],
  context: [],
  swarm_sizing: {
    collaboration_mode: "high_precision", recommended_coders: 10,
    recommended_verifiers: 10, online_coders: 1, online_verifiers: 3,
    online_verifier_pool_score: 12, pending_verify_demand: 2,
    bottleneck_warning: null,
  },
};

test("pipeline_studio exports the SwarmPipelineStudio API", () => {
  for (const name of [
    "I18N_PIPELINE", "buildTeamworkPipelineSvg", "renderTeamworkPipeline",
    "buildQuorumSvgMarkup", "renderHighPrecisionStudio",
  ]) assert.equal(typeof pipeline[name], name === "I18N_PIPELINE" ? "object" : "function", name);
});

test("buildTeamworkPipelineSvg: stages, bezier deps, RTL-safe, XSS escaped", () => {
  const svg = pipeline.buildTeamworkPipelineSvg(PIPELINE_STATE, { lang: "en" });
  assert.ok(svg.includes('id="teamwork-pipeline-svg"'));
  assert.ok(svg.includes("direction:ltr") && svg.includes("unicode-bidi:isolate"));
  for (const stage of ["GOAL", "COORDINATOR", "VERIFIER", "COMPLETED"]) {
    assert.ok(svg.includes(stage), stage);
  }
  assert.ok(svg.includes('data-pipeline-task="t2"'), "clickable wave task node");
  assert.ok(svg.includes("data-pipeline-node="), "clickable agent node");
  assert.ok(svg.includes('class="pipeline-edge'), "dependency edge");
  assert.ok(/d="M [^"]* C /.test(svg), "cubic bezier dependency curve");
  assert.ok(!svg.includes("<script>"), "task title escaped");
  assert.ok(svg.includes("&lt;script&gt;"));
  assert.ok(!svg.includes("<b>X</b>"), "goal title escaped");
});

test("buildQuorumSvgMarkup: weighted animated beams + tally, RTL-safe, XSS", () => {
  const svg = pipeline.buildQuorumSvgMarkup(PIPELINE_STATE, { lang: "en" });
  assert.ok(svg.includes('id="quorum-graph-svg"'));
  assert.ok(svg.includes("direction:ltr") && svg.includes("unicode-bidi:isolate"));
  for (const weight of ["+6", "+4", "+2"]) assert.ok(svg.includes(weight), weight);
  assert.ok(svg.includes("quorum-beam"), "weighted beams");
  assert.ok(svg.includes("<animate"), "animated beams");
  assert.ok(svg.includes('data-quorum-task="t2"'));
  assert.ok(svg.includes("data-quorum-node="));
  assert.ok(!svg.includes("<script>"), "task title escaped");
});

test("renderTeamworkPipeline + renderHighPrecisionStudio (fa)", () => {
  const mk = () => ({ innerHTML: "", querySelectorAll: () => [] });
  const pipeEl = mk();
  pipeline.renderTeamworkPipeline(pipeEl, PIPELINE_STATE, { lang: "fa" });
  assert.ok(pipeEl.innerHTML.includes('id="teamwork-pipeline-svg"'));

  const hpEl = mk();
  pipeline.renderHighPrecisionStudio(hpEl, PIPELINE_STATE, { lang: "fa" });
  assert.ok(hpEl.innerHTML.includes('id="quorum-graph-svg"'));
  assert.ok(hpEl.innerHTML.includes("vote-tally-badge"), "vote tally badges");
  assert.ok(hpEl.innerHTML.includes("data-hp-spawn"), "verifier spawn presets");
  assert.ok(hpEl.innerHTML.includes("verifier-pool"), "verifier pool cards");
  assert.ok(!hpEl.innerHTML.includes("<script>"), "XSS escaped in studio");
});

test("I18N_PIPELINE en/fa key parity", () => {
  const { I18N_PIPELINE } = pipeline;
  assert.deepEqual(Object.keys(I18N_PIPELINE.fa).sort(),
    Object.keys(I18N_PIPELINE.en).sort());
  for (const lang of ["en", "fa"]) {
    for (const [key, value] of Object.entries(I18N_PIPELINE[lang])) {
      assert.ok(typeof value === "string" && value.length > 0, `${lang}.${key}`);
    }
  }
});
