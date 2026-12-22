import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const studio = require("../dashboard/gemini_studio.js");
const cinema = require("../dashboard/cinema_studio.js");

test("cinema_studio exports API with zero external assets and EN/FA key parity", () => {
  assert.equal(typeof cinema.I18N_CINEMA, "object");
  assert.equal(typeof cinema.buildCinemaSummaryHtml, "function");
  assert.equal(typeof cinema.renderCinemaStudio, "function");

  const src = readFileSync(new URL("../dashboard/cinema_studio.js", import.meta.url), "utf8");
  assert.ok(!src.includes("http://") && !src.includes("https://"), "no external URLs");
  assert.ok(!src.toLowerCase().includes("cdn"), "no CDN references");

  assert.deepEqual(
    Object.keys(cinema.I18N_CINEMA.fa).sort(),
    Object.keys(cinema.I18N_CINEMA.en).sort()
  );
});

test("parseSlashCommand supports /video generate and /video edit", () => {
  assert.deepEqual(studio.parseSlashCommand("/video"), { kind: "view", view: "cinema" });
  assert.deepEqual(
    studio.parseSlashCommand("/video Coffee commercial | 30 | 9:16 | ultra"),
    {
      kind: "video_generate",
      prompt: "Coffee commercial",
      duration_sec: 30,
      aspect_ratio: "9:16",
      quality_tier: "ultra",
    }
  );
  assert.deepEqual(
    studio.parseSlashCommand("/video edit cin-123 | 8-12 | make the cup red"),
    {
      kind: "video_edit",
      project_id: "cin-123",
      start_sec: 8,
      end_sec: 12,
      instruction: "make the cup red",
    }
  );
  const suggestions = studio.getSlashSuggestions("/vi");
  assert.deepEqual(suggestions.map((s) => s.cmd), ["/video"]);
});

test("buildCinemaSummaryHtml renders projects, waiting banner, rejected history, and escapes XSS", () => {
  const html = cinema.buildCinemaSummaryHtml(
    {
      nodes: [],
      cinema_projects: [
        {
          id: "cin-abc",
          title: 'Ad <script>alert(1)</script>',
          quality_tier: "pro",
          aspect_ratio: "16:9",
          duration_sec: 15,
          status: "needs_review",
          waiting_reason: "code_fix_budget_exhausted:3/3",
          final_asset_id: "asset-final",
          revisions: [{ version_number: 1, mode: "generate", status: "needs_review" }],
          shots: [
            {
              seq_index: 1,
              title: "Intro <b>Shot</b>",
              engine: "motion_code",
              quality_tier: "pro",
              phase: "needs_review",
              author_node_id: "ag-1",
              renderer_node_id: "muse-1",
              reviewer_node_id: "ag-2",
              code_fix_count: 3,
              max_code_fixes: 3,
              gen_take_count: 0,
              max_generative_takes: 3,
              last_score: 76,
              waiting_reason: "code_fix_budget_exhausted:3/3",
              rejected_history: [
                { asset_version: 1, quality_score: 70, notes: "Bad font" },
              ],
            },
          ],
        },
      ],
    },
    { lang: "fa", token: "tok-1" }
  );

  assert.ok(!html.includes("<script>"), "XSS escaped");
  assert.ok(html.includes("&lt;script&gt;"));
  assert.ok(html.includes("cinema-waiting-banner"), "offline cloud renderer warning + waiting reason");
  assert.ok(html.includes("code_fix_budget_exhausted:3/3"));
  assert.ok(html.includes('data-cinema-download="cin-abc"'));
  assert.ok(html.includes("/api/cinema/media/asset-final/stream?token=tok-1"));
  assert.ok(html.includes("Bad font"), "rejected take history displayed");
});
