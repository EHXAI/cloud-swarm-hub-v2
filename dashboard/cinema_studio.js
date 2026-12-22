/* Cloud Swarm Hub — Cinema Studio v3 Dashboard Module.
   Classic browser script: attaches window.SwarmCinemaStudio and exports via module.exports under Node.
   Zero external assets or URLs; system fonts and native HTML5 video only. */
(function (global) {
  "use strict";

  var I18N_CINEMA = {
    en: {
      generateTitle: "Generate Video",
      editTitle: "Non-Destructive Edit",
      importTitle: "Import Media",
      promptLabel: "Prompt",
      promptPh: "Describe the film, style, lighting, voiceover, and pacing...",
      durationLabel: "Duration (s)",
      aspectLabel: "Aspect Ratio",
      tierLabel: "Quality Tier",
      engineLabel: "Engine",
      engineAuto: "Auto (Director selects)",
      generateBtn: "Create Cinema Project",
      editProjectLabel: "Project",
      editAssetPh: "Or Base Asset ID (optional)",
      startSecLabel: "Start (s)",
      endSecLabel: "End (s)",
      editInstructionPh: "What to change in this window only (e.g., turn cup red)...",
      keepAudioLabel: "Keep original audio",
      subtitleOnlyLabel: "Subtitle-only (0 generative cost)",
      editBtn: "Queue Non-Destructive Edit",
      importFileLabel: "Media File (MP4/PNG/WAV)",
      importKindLabel: "Kind",
      importBtn: "Upload via Scoped Ticket",
      fleetTitle: "Cloud Media Renderers",
      fleetEmpty: "No cloud media renderer online — Cinema tasks wait cleanly in waiting_for_renderer while VPS does zero rendering and code queue keeps running.",
      projectsTitle: "Cinema Projects",
      emptyProjects: "No Cinema projects yet. Create one above or use /video in the command bar.",
      shotsLabel: "Shots",
      revisionsLabel: "Revisions",
      codeFixLabel: "Code fixes",
      takesLabel: "Gen takes",
      scoreLabel: "Quality Q",
      authorLabel: "Author",
      rendererLabel: "Renderer",
      reviewerLabel: "Reviewer",
      downloadBtn: "Download Final Cut",
      cancelBtn: "Cancel Project",
      rejectedHistoryLabel: "Rejected takes comparison",
      noCloudWarning: "Cloud renderer offline",
      videoSlotsLabel: "video",
      renderSlotsLabel: "render",
      cooldownLabel: "video cooldown",
      waitingLabel: "Waiting",
    },
    fa: {
      generateTitle: "تولید ویدیو",
      editTitle: "ویرایش غیرمخرب (فریم‌دقیق)",
      importTitle: "وارد کردن رسانه",
      promptLabel: "پرامپت فیلم",
      promptPh: "سناریو، نورپردازی، لحن، موسیقی، نریشن و ریتم فیلم را بنویسید...",
      durationLabel: "مدت (ثانیه)",
      aspectLabel: "نسبت تصویر",
      tierLabel: "سطح کیفیت",
      engineLabel: "موتور تولید",
      engineAuto: "خودکار (انتخاب کارگردان)",
      generateBtn: "ساخت پروژه سینمایی",
      editProjectLabel: "پروژه",
      editAssetPh: "یا شناسه‌ی دارایی پایه (اختیاری)",
      startSecLabel: "شروع (ثانیه)",
      endSecLabel: "پایان (ثانیه)",
      editInstructionPh: "تغییر دقیق در همین بازه (مثلاً رنگ فنجان را قرمز کن)...",
      keepAudioLabel: "حفظ صدای اصلی",
      subtitleOnlyLabel: "فقط زیرنویس (۰ مصرف تولیدی)",
      editBtn: "ثبت نسخه ویرایش غیرمخرب",
      importFileLabel: "فایل رسانه (MP4/PNG/WAV)",
      importKindLabel: "نوع دارایی",
      importBtn: "آپلود امن با بلیت کوتاه‌عمر",
      fleetTitle: "رندرکنندگان ابری رسانه",
      fleetEmpty: "هیچ رندرکننده‌ی ابری آنلاین نیست — تسک‌های فیلم در حالت waiting_for_renderer می‌مانند، سرور هیچ رندری انجام نمی‌دهد و صف کدنویسی بدون توقف ادامه دارد.",
      projectsTitle: "پروژه‌های سینمایی",
      emptyProjects: "هنوز پروژه سینمایی ثبت نشده است. از فرم بالا یا فرمان /video استفاده کنید.",
      shotsLabel: "شات‌ها",
      revisionsLabel: "نسخه‌ها",
      codeFixLabel: "اصلاح کد",
      takesLabel: "برداشت تولیدی",
      scoreLabel: "امتیاز Q",
      authorLabel: "نویسنده",
      rendererLabel: "رندرکننده",
      reviewerLabel: "داور",
      downloadBtn: "دانلود خروجی نهایی",
      cancelBtn: "لغو پروژه",
      rejectedHistoryLabel: "مقایسه برداشت‌های ردشده",
      noCloudWarning: "رندرکننده ابری آفلاین",
      videoSlotsLabel: "ویدیو",
      renderSlotsLabel: "رندر",
      cooldownLabel: "کول‌داون ویدیو",
      waitingLabel: "وضعیت انتظار",
    },
  };

  function defaultEscapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function esc(escapeHtml, value) {
    return (typeof escapeHtml === "function" ? escapeHtml : defaultEscapeHtml)(value);
  }

  function buildCinemaSummaryHtml(state, opts) {
    opts = opts || {};
    var lang = opts.lang === "fa" ? "fa" : "en";
    var dict = I18N_CINEMA[lang] || I18N_CINEMA.en;
    var t = function (k) { return dict[k] || I18N_CINEMA.en[k] || k; };
    var escapeHtml = opts.escapeHtml;
    var token = opts.token || "";
    var projects = (state && Array.isArray(state.cinema_projects)) ? state.cinema_projects : [];
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];

    var cloudNodes = nodes.filter(function (n) {
      var caps = (n.capabilities || []).map(function (c) { return String(c).toLowerCase(); });
      var mediaCap = caps.indexOf("video_gen") !== -1 || caps.indexOf("ffmpeg_code") !== -1 || caps.indexOf("render") !== -1;
      return n.execution_env === "cloud" && mediaCap && n.status !== "offline" && n.status !== "quota_exhausted";
    });

    var fleetHtml = '<div class="cinema-fleet-bar">' +
      '<div class="cinema-fleet-head"><strong>' + esc(escapeHtml, t("fleetTitle")) + '</strong>' +
      '<span class="meta-tag mono">' + cloudNodes.length + '</span></div>';
    if (!cloudNodes.length) {
      fleetHtml += '<div class="cinema-waiting-banner">' + esc(escapeHtml, t("fleetEmpty")) + "</div>";
    } else {
      fleetHtml += '<div class="cinema-fleet-chips">' + cloudNodes.map(function (n) {
        var cooldown = n.video_quota_until ? ' <span class="tag tag-warn">' + esc(escapeHtml, t("cooldownLabel")) + "</span>" : "";
        return '<span class="cinema-node-chip">' +
          '<span class="mono">' + esc(escapeHtml, n.id) + "</span>" +
          '<span class="tag tag-provider-' + esc(escapeHtml, n.provider) + '">' + esc(escapeHtml, n.provider) + "</span>" +
          '<span class="tag mono">' + esc(escapeHtml, t("videoSlotsLabel")) + " " + (n.active_video_slots || 0) + "/" + (n.video_slots || 0) + "</span>" +
          '<span class="tag mono">' + esc(escapeHtml, t("renderSlotsLabel")) + " " + (n.active_render_slots || 0) + "/" + (n.render_slots || 0) + "</span>" +
          cooldown + "</span>";
      }).join("") + "</div>";
    }
    fleetHtml += "</div>";

    var projectOptions = '<option value="">—</option>' + projects.map(function (p) {
      return '<option value="' + esc(escapeHtml, p.id) + '">' + esc(escapeHtml, p.id + " · " + p.title) + "</option>";
    }).join("");

    var formsHtml = '<div class="cinema-forms-grid">' +
      '<form id="cinema-generate-form" class="cinema-card stack-sm">' +
        "<h3>" + esc(escapeHtml, t("generateTitle")) + "</h3>" +
        '<textarea id="cin-gen-prompt" rows="3" placeholder="' + esc(escapeHtml, t("promptPh")) + '" required></textarea>' +
        '<div class="form-grid">' +
          '<label class="field-label"><span>' + esc(escapeHtml, t("durationLabel")) + '</span>' +
            '<input id="cin-gen-duration" type="number" min="2" max="180" step="1" value="15" /></label>' +
          '<label class="field-label"><span>' + esc(escapeHtml, t("aspectLabel")) + '</span>' +
            '<select id="cin-gen-aspect"><option value="16:9" selected>16:9</option><option value="9:16">9:16</option><option value="1:1">1:1</option></select></label>' +
          '<label class="field-label"><span>' + esc(escapeHtml, t("tierLabel")) + '</span>' +
            '<select id="cin-gen-tier"><option value="standard">Standard</option><option value="pro" selected>Pro</option><option value="ultra">Ultra</option></select></label>' +
          '<label class="field-label"><span>' + esc(escapeHtml, t("engineLabel")) + '</span>' +
            '<select id="cin-gen-engine"><option value="">' + esc(escapeHtml, t("engineAuto")) + '</option><option value="muse_cinema">muse_cinema</option><option value="motion_code">motion_code</option><option value="hybrid">hybrid</option><option value="ffmpeg_master">ffmpeg_master</option></select></label>' +
        "</div>" +
        '<button type="submit" class="btn btn-primary">' + esc(escapeHtml, t("generateBtn")) + "</button>" +
      "</form>" +

      '<form id="cinema-edit-form" class="cinema-card stack-sm">' +
        "<h3>" + esc(escapeHtml, t("editTitle")) + "</h3>" +
        '<label class="field-label"><span>' + esc(escapeHtml, t("editProjectLabel")) + '</span>' +
          '<select id="cin-edit-project">' + projectOptions + "</select></label>" +
        '<input id="cin-edit-asset" type="text" dir="ltr" placeholder="' + esc(escapeHtml, t("editAssetPh")) + '" />' +
        '<div class="form-grid">' +
          '<label class="field-label"><span>' + esc(escapeHtml, t("startSecLabel")) + '</span>' +
            '<input id="cin-edit-start" type="number" min="0" step="0.5" value="8" /></label>' +
          '<label class="field-label"><span>' + esc(escapeHtml, t("endSecLabel")) + '</span>' +
            '<input id="cin-edit-end" type="number" min="0.5" step="0.5" value="12" /></label>' +
        "</div>" +
        '<input id="cin-edit-instruction" type="text" placeholder="' + esc(escapeHtml, t("editInstructionPh")) + '" required />' +
        '<div class="cinema-checks">' +
          '<label class="cinema-check"><input id="cin-edit-keep-audio" type="checkbox" checked /> <span>' + esc(escapeHtml, t("keepAudioLabel")) + "</span></label>" +
          '<label class="cinema-check"><input id="cin-edit-subtitle-only" type="checkbox" /> <span>' + esc(escapeHtml, t("subtitleOnlyLabel")) + "</span></label>" +
        "</div>" +
        '<button type="submit" class="btn btn-secondary">' + esc(escapeHtml, t("editBtn")) + "</button>" +
      "</form>" +

      '<form id="cinema-import-form" class="cinema-card stack-sm">' +
        "<h3>" + esc(escapeHtml, t("importTitle")) + "</h3>" +
        '<label class="field-label"><span>' + esc(escapeHtml, t("importFileLabel")) + '</span>' +
          '<input id="cin-import-file" type="file" required /></label>' +
        '<label class="field-label"><span>' + esc(escapeHtml, t("importKindLabel")) + '</span>' +
          '<select id="cin-import-kind"><option value="video" selected>video</option><option value="image">image</option><option value="audio">audio</option><option value="subtitle">subtitle</option></select></label>' +
        '<button type="submit" class="btn btn-secondary">' + esc(escapeHtml, t("importBtn")) + "</button>" +
      "</form>" +
    "</div>";

    var projectsHtml = '<div class="cinema-projects-wrap"><h3>' + esc(escapeHtml, t("projectsTitle")) + " (" + projects.length + ")</h3>";
    if (!projects.length) {
      projectsHtml += '<div class="empty-state">' + esc(escapeHtml, t("emptyProjects")) + "</div>";
    } else {
      projectsHtml += '<div class="cinema-projects-list">' + projects.map(function (p) {
        var shots = Array.isArray(p.shots) ? p.shots : [];
        var revs = Array.isArray(p.revisions) ? p.revisions : [];
        var doneCount = shots.filter(function (s) { return s.phase === "done" || s.status === "done"; }).length;
        var streamUrl = p.final_asset_id
          ? "/api/cinema/media/" + encodeURIComponent(p.final_asset_id) + "/stream" + (token ? "?token=" + encodeURIComponent(token) : "")
          : "";
        var waitingBanner = p.waiting_reason
          ? '<div class="cinema-waiting-banner">' + esc(escapeHtml, t("waitingLabel") + ": " + p.waiting_reason) + "</div>"
          : "";
        var previewHtml = streamUrl
          ? '<div class="cinema-preview-box">' +
              '<video class="cinema-video-preview" controls playsinline preload="metadata" src="' + esc(escapeHtml, streamUrl) + '"></video>' +
            "</div>"
          : "";
        var shotsHtml = shots.length
          ? '<div class="cinema-shot-grid">' + shots.map(function (s) {
              var scoreTxt = s.last_score != null ? (t("scoreLabel") + ": " + s.last_score + "/100") : "";
              var rejList = Array.isArray(s.rejected_history) ? s.rejected_history : [];
              var rejHtml = rejList.length
                ? '<details class="cinema-rejected-box"><summary>' + esc(escapeHtml, t("rejectedHistoryLabel")) + " (" + rejList.length + ")</summary><ul>" +
                    rejList.map(function (r) {
                      return "<li>v" + esc(escapeHtml, r.asset_version) + " · Q=" + esc(escapeHtml, r.quality_score != null ? r.quality_score : "—") +
                        " · " + esc(escapeHtml, r.notes || (r.reasons || []).join(", ")) + "</li>";
                    }).join("") + "</ul></details>"
                : "";
              return '<div class="cinema-shot-card">' +
                '<div class="cinema-shot-head">' +
                  '<span class="mono">#' + esc(escapeHtml, s.seq_index) + " " + esc(escapeHtml, s.title) + "</span>" +
                  '<span class="tag cinema-phase-' + esc(escapeHtml, s.phase) + '">' + esc(escapeHtml, s.phase) + "</span>" +
                "</div>" +
                '<div class="node-tags">' +
                  '<span class="tag mono">' + esc(escapeHtml, s.engine) + "</span>" +
                  '<span class="tag cinema-tier-badge cinema-tier-' + esc(escapeHtml, s.quality_tier) + '">' + esc(escapeHtml, s.quality_tier) + "</span>" +
                  '<span class="tag mono">' + esc(escapeHtml, t("codeFixLabel")) + " " + (s.code_fix_count || 0) + "/" + (s.max_code_fixes || 0) + "</span>" +
                  '<span class="tag mono">' + esc(escapeHtml, t("takesLabel")) + " " + (s.gen_take_count || 0) + "/" + (s.max_generative_takes || 0) + "</span>" +
                  (scoreTxt ? '<span class="tag mono">' + esc(escapeHtml, scoreTxt) + "</span>" : "") +
                "</div>" +
                '<div class="cinema-shot-actors mono">' +
                  (s.author_node_id ? "<span>" + esc(escapeHtml, t("authorLabel") + ": " + s.author_node_id) + "</span>" : "") +
                  (s.renderer_node_id ? "<span>" + esc(escapeHtml, t("rendererLabel") + ": " + s.renderer_node_id) + "</span>" : "") +
                  (s.reviewer_node_id ? "<span>" + esc(escapeHtml, t("reviewerLabel") + ": " + s.reviewer_node_id) + "</span>" : "") +
                "</div>" +
                (s.waiting_reason ? '<div class="cinema-waiting-inline">' + esc(escapeHtml, s.waiting_reason) + "</div>" : "") +
                rejHtml +
              "</div>";
            }).join("") + "</div>"
          : "";
        var revTags = revs.map(function (r) {
          return '<span class="tag mono">v' + esc(escapeHtml, r.version_number) + " " + esc(escapeHtml, r.mode) + " (" + esc(escapeHtml, r.status) + ")</span>";
        }).join("");

        return '<article class="cinema-project-card" data-cinema-project="' + esc(escapeHtml, p.id) + '">' +
          '<div class="cinema-project-head">' +
            '<div><strong class="cinema-project-title">' + esc(escapeHtml, p.title) + '</strong> <span class="mono muted">' + esc(escapeHtml, p.id) + "</span></div>" +
            '<div class="node-tags">' +
              '<span class="tag cinema-tier-badge cinema-tier-' + esc(escapeHtml, p.quality_tier) + '">' + esc(escapeHtml, p.quality_tier) + "</span>" +
              '<span class="tag mono">' + esc(escapeHtml, p.aspect_ratio) + " · " + esc(escapeHtml, p.duration_sec) + "s</span>" +
              '<span class="tag cinema-phase-' + esc(escapeHtml, p.status) + '">' + esc(escapeHtml, p.status) + "</span>" +
              '<span class="tag mono">' + esc(escapeHtml, t("shotsLabel")) + " " + doneCount + "/" + shots.length + "</span>" +
            "</div>" +
          "</div>" +
          (revTags ? '<div class="node-tags">' + revTags + "</div>" : "") +
          waitingBanner +
          previewHtml +
          shotsHtml +
          '<div class="cinema-project-actions">' +
            (p.final_asset_id ? '<button type="button" class="btn btn-primary btn-small" data-cinema-download="' + esc(escapeHtml, p.id) + '">' + esc(escapeHtml, t("downloadBtn")) + "</button>" : "") +
            (p.status !== "cancelled" && p.status !== "done"
              ? '<button type="button" class="btn btn-danger btn-small" data-cinema-cancel="' + esc(escapeHtml, p.id) + '">' + esc(escapeHtml, t("cancelBtn")) + "</button>"
              : "") +
          "</div>" +
        "</article>";
      }).join("") + "</div>";
    }
    projectsHtml += "</div>";

    return fleetHtml + formsHtml + projectsHtml;
  }

  function renderCinemaStudio(containerEl, state, ctx) {
    if (!containerEl) return;
    ctx = ctx || {};
    var active = typeof document !== "undefined" ? document.activeElement : null;
    if (active && containerEl.contains(active) && ["INPUT", "TEXTAREA", "SELECT"].indexOf(active.tagName) !== -1) {
      // Preserve user typing inside Cinema forms during live WebSocket snapshots
      return;
    }
    containerEl.innerHTML = buildCinemaSummaryHtml(state, {
      lang: ctx.lang || "en",
      escapeHtml: ctx.escapeHtml,
      token: ctx.token || "",
    });

    var genForm = containerEl.querySelector("#cinema-generate-form");
    if (genForm && typeof ctx.onGenerate === "function") {
      genForm.addEventListener("submit", function (e) {
        e.preventDefault();
        var promptEl = containerEl.querySelector("#cin-gen-prompt");
        var durEl = containerEl.querySelector("#cin-gen-duration");
        var aspectEl = containerEl.querySelector("#cin-gen-aspect");
        var tierEl = containerEl.querySelector("#cin-gen-tier");
        var engEl = containerEl.querySelector("#cin-gen-engine");
        var prompt = promptEl ? promptEl.value.trim() : "";
        if (!prompt) return;
        ctx.onGenerate({
          prompt: prompt,
          duration_sec: Number(durEl ? durEl.value : 15) || 15,
          aspect_ratio: aspectEl ? aspectEl.value : "16:9",
          quality_tier: tierEl ? tierEl.value : "pro",
          engine_override: engEl && engEl.value ? engEl.value : null,
        });
      });
    }

    var editForm = containerEl.querySelector("#cinema-edit-form");
    if (editForm && typeof ctx.onEdit === "function") {
      editForm.addEventListener("submit", function (e) {
        e.preventDefault();
        var projEl = containerEl.querySelector("#cin-edit-project");
        var assetEl = containerEl.querySelector("#cin-edit-asset");
        var startEl = containerEl.querySelector("#cin-edit-start");
        var endEl = containerEl.querySelector("#cin-edit-end");
        var instrEl = containerEl.querySelector("#cin-edit-instruction");
        var keepEl = containerEl.querySelector("#cin-edit-keep-audio");
        var subEl = containerEl.querySelector("#cin-edit-subtitle-only");
        var instruction = instrEl ? instrEl.value.trim() : "";
        if (!instruction) return;
        ctx.onEdit({
          project_id: projEl && projEl.value ? projEl.value : null,
          base_asset_id: assetEl && assetEl.value.trim() ? assetEl.value.trim() : null,
          start_sec: Number(startEl ? startEl.value : 0),
          end_sec: Number(endEl ? endEl.value : 4),
          instruction: instruction,
          keep_original_audio: keepEl ? Boolean(keepEl.checked) : true,
          subtitle_only: subEl ? Boolean(subEl.checked) : false,
        });
      });
    }

    var importForm = containerEl.querySelector("#cinema-import-form");
    if (importForm && typeof ctx.onImportFile === "function") {
      importForm.addEventListener("submit", function (e) {
        e.preventDefault();
        var fileEl = containerEl.querySelector("#cin-import-file");
        var kindEl = containerEl.querySelector("#cin-import-kind");
        var file = fileEl && fileEl.files && fileEl.files[0];
        if (!file) return;
        ctx.onImportFile(file, kindEl ? kindEl.value : "source_video");
      });
    }

    containerEl.querySelectorAll("[data-cinema-download]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (typeof ctx.onDownloadResult === "function") {
          ctx.onDownloadResult(btn.getAttribute("data-cinema-download"));
        }
      });
    });

    containerEl.querySelectorAll("[data-cinema-cancel]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (typeof ctx.onCancelProject === "function") {
          ctx.onCancelProject(btn.getAttribute("data-cinema-cancel"));
        }
      });
    });
  }

  var api = {
    I18N_CINEMA: I18N_CINEMA,
    buildCinemaSummaryHtml: buildCinemaSummaryHtml,
    renderCinemaStudio: renderCinemaStudio,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (global) global.SwarmCinemaStudio = api;
})(typeof window !== "undefined" ? window : globalThis);
