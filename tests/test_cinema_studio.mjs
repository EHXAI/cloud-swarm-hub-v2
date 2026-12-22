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

test("parseSlashCommand supports v5 generation_budget and edit_layer args", () => {
  assert.deepEqual(
    studio.parseSlashCommand("/video Perfume ad | 30 | 9:16 | pro | economy"),
    {
      kind: "video_generate",
      prompt: "Perfume ad",
      duration_sec: 30,
      aspect_ratio: "9:16",
      quality_tier: "pro",
      generation_budget: "economy",
    }
  );
  assert.deepEqual(
    studio.parseSlashCommand("/video edit cin-99 | 24-30 | change price to 190T | price_text"),
    {
      kind: "video_edit",
      project_id: "cin-99",
      start_sec: 24,
      end_sec: 30,
      instruction: "change price to 190T",
      edit_layer: "price_text",
    }
  );
});

test("buildCinemaSummaryHtml renders v5 4-counter metering (Unknown != 0), timeline segments, and uncertain halt", () => {
  const html = cinema.buildCinemaSummaryHtml(
    {
      nodes: [
        {
          id: "muse-chat-1",
          provider: "muse",
          execution_env: "cloud",
          status: "sleeping",
          capabilities: ["video_gen", "ffmpeg_code"],
          video_control_mode: "chat_only",
          chat_policy: "strict",
          video_slots: 1,
          active_video_slots: 0,
          render_slots: 1,
          active_render_slots: 0,
          media_probe: { free_disk_mb: 8192 },
        },
      ],
      cinema_account_budgets: [
        {
          account_tag: "acct-1",
          max_attempts: 1,
          used_attempts_in_window: 1,
          window_seconds: 86400,
          chat_policy: "strict",
          uncertain_halt: true,
        },
      ],
      cinema_projects: [
        {
          id: "cin-v5",
          title: "Perfume Ad v5",
          quality_tier: "pro",
          generation_budget: "economy",
          control_path: "chat_only",
          account_tag: "acct-1",
          aspect_ratio: "9:16",
          duration_sec: 30,
          status: "waiting_for_reconciliation",
          waiting_reason: "uncertain_chat_consumption",
          metering: {
            control_path: "chat_only",
            sent_messages: { count: 1, message_ids: ["cmsg-1"] },
            actual_attempts: {
              controlled_dispatches: 0,
              receipted_jobs: 0,
              unknown_count_items: 1,
              total_actual_attempts: null,
            },
            video_seconds: {
              requested_output_seconds: 18,
              delivered_output_seconds: null,
              input_video_seconds: 0,
              edited_timeline_seconds: 30,
            },
            reported_usage: { latest_observation: null, attributed_delta: null, observations_count: 0 },
          },
          budget_status: {
            generation_budget: "economy",
            effective_remaining_attempts: 0,
            effective_remaining_seconds: 0,
            uncertain_halt: true,
            project_cap: { max_attempts: 1, used_attempts: 1 },
            account_cap: { account_tag: "acct-1", max_attempts: 1, used_attempts_in_window: 1 },
          },
          take_attempts: [{ id: "take-unc-1", status: "uncertain", reconciled: false }],
          timeline_segments: [
            {
              seq_index: 1,
              title: "Cut 1",
              segment_type: "video_take_cut",
              timeline_start_sec: 0,
              timeline_end_sec: 6,
              source_asset_id: "asset-raw-1",
              source_in_sec: 0,
              source_out_sec: 6,
            },
          ],
          editable_layers: [{ layer_key: "price_card", layer_type: "price" }],
          revisions: [],
          shots: [
            {
              seq_index: 1,
              title: "Raw Take",
              engine: "muse_cinema",
              quality_tier: "pro",
              render_stage: "final",
              phase: "waiting_for_reconciliation",
              manual_prompt: "Generate ONE 18s clip only",
            },
          ],
        },
      ],
    },
    { lang: "fa", token: "tok-v5" }
  );

  assert.ok(html.includes("cinema-metering-grid"), "4-counter metering grid rendered");
  assert.ok(html.includes("cinema-metric-unknown"), "Unknown rendered distinctly from 0");
  assert.ok(html.includes("نامعلوم"), "Persian Unknown label rendered");
  assert.ok(html.includes("cinema-uncertain-banner"), "Uncertain halt banner rendered");
  assert.ok(html.includes('data-cinema-reconcile="take-unc-1"'), "Reconcile button rendered");
  assert.ok(html.includes("asset-raw-1 [0..6s]"), "Timeline segment mapped to raw asset");
  assert.ok(html.includes("price_card (price)"), "Editable layer tag rendered");
  assert.ok(html.includes("Generate ONE 18s clip only"), "Strict manual prompt rendered");
  assert.ok(html.includes("chat_only"), "Node video_control_mode shown");
  assert.ok(html.includes("8192MB"), "Probed free disk MB shown");
});

