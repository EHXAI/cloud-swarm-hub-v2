/* Cloud Swarm Hub — Swarm Cinema Architecture v5 Dashboard Module.
   Classic browser script: attaches window.SwarmCinemaStudio and exports via module.exports under Node.
   Zero external assets or URLs; system fonts and native HTML5 video only. */
(function (global) {
  "use strict";

  var I18N_CINEMA = {
    en: {
      generateTitle: "Generate Video",
      editTitle: "Non-Destructive Edit",
      importTitle: "Import Media",
      accountBudgetTitle: "Account Rolling Budget & Chat Policy",
      promptLabel: "Prompt",
      promptPh: "Describe the film, style, lighting, voiceover, and pacing...",
      durationLabel: "Duration (s)",
      aspectLabel: "Aspect Ratio",
      tierLabel: "Quality Tier",
      budgetLabel: "Generation Budget",
      budgetZero: "Zero (0 gen / code only)",
      budgetEconomy: "Economy (1 attempt / 30s)",
      budgetBalanced: "Balanced (3 attempts / 90s / 1 regen)",
      budgetCinematic: "Cinematic (5 attempts / 150s / 2 regen)",
      accountTagLabel: "Account Tag",
      engineLabel: "Build Method",
      engineAuto: "Auto (Director selects)",
      generateBtn: "Create Cinema Project",
      editProjectLabel: "Project",
      editAssetPh: "Or Base Asset ID (optional)",
      startSecLabel: "Start (s)",
      endSecLabel: "End (s)",
      editLayerLabel: "Edit Layer",
      editLayerAuto: "Auto",
      editLayerSubtitle: "Subtitle (0 gen)",
      editLayerPriceText: "Price / Text (0 gen)",
      editLayerOverlay: "Overlay / Logo (0 gen)",
      editLayerColorMask: "Color / Mask (0 gen)",
      editLayerGenerative: "Generative (uses budget)",
      editableLayerKeyPh: "Editable Layer Key (e.g. price_card, optional)",
      editInstructionPh: "What to change in this window only (e.g., update price to 190T)...",
      keepAudioLabel: "Keep original audio",
      subtitleOnlyLabel: "Subtitle-only (0 generative cost)",
      editBtn: "Queue Non-Destructive Edit",
      importFileLabel: "Media File (MP4/PNG/WAV)",
      importKindLabel: "Kind",
      importBtn: "Upload via Scoped Ticket",
      acctMaxAttemptsLabel: "Max Attempts / Window",
      acctWindowHoursLabel: "Window (hours)",
      acctChatPolicyLabel: "Chat Policy",
      chatPolicyStrict: "Strict (block chat dispatch)",
      chatPolicyOwnerApproved: "Owner-Approved Chat",
      saveAccountBudgetBtn: "Save Account Cap",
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
      stageLabel: "Stage",
      downloadBtn: "Download Final Cut",
      cancelBtn: "Cancel Project",
      rejectedHistoryLabel: "Rejected takes comparison",
      manualPromptLabel: "Strict-mode manual prompt (0 auto dispatch)",
      noCloudWarning: "Cloud renderer offline",
      videoSlotsLabel: "video",
      renderSlotsLabel: "render",
      cooldownLabel: "video cooldown",
      waitingLabel: "Waiting",
      meterSentMsgs: "Sent Chat Messages",
      meterActualAttempts: "Actual Gen Attempts",
      meterVideoSeconds: "Video Seconds",
      meterReportedUsage: "Account Usage Indicator",
      unknownValue: "Unknown",
      controlledShort: "controlled",
      receiptedShort: "receipted",
      unknownShort: "unknown",
      requestedSecShort: "req",
      deliveredSecShort: "deliv",
      inputSecShort: "in",
      editedSecShort: "edit",
      deltaLabel: "delta",
      remainingBudgetLabel: "Effective Remaining Budget",
      projectCapLabel: "Project Cap",
      accountCapLabel: "Account Window",
      unlimitedLabel: "unlimited",
      uncertainHaltBanner: "Dispatch halted: unresolved uncertain consumption on this project/account. Reconcile before issuing new takes.",
      reconcileBtn: "Reconcile Attempt",
      policyControlsLabel: "Owner Policy",
      allowRegenLabel: "Allow Regen",
      allowChatLabel: "Allow Chat Dispatch",
      savePolicyBtn: "Update Policy",
      timelineSegmentsLabel: "Timeline Segments (Cuts -> Raw Takes)",
      editableLayersLabel: "Editable Layers (0-Gen Reuse)",
      reusedTag: "reused",
      diskLabel: "disk",
    },
    fa: {
      generateTitle: "تولید ویدیو",
      editTitle: "ویرایش غیرمخرب (فریم‌دقیق و لایه‌ای)",
      importTitle: "وارد کردن رسانه",
      accountBudgetTitle: "سقف پنجره‌ای اکانت و سیاست چت",
      promptLabel: "پرامپت فیلم",
      promptPh: "سناریو، نورپردازی، لحن، موسیقی، نریشن و ریتم فیلم را بنویسید...",
      durationLabel: "مدت (ثانیه)",
      aspectLabel: "نسبت تصویر",
      tierLabel: "سطح کیفیت",
      budgetLabel: "بودجه تولید ویدیو",
      budgetZero: "Zero (۰ تولید / فقط کد و ادیت)",
      budgetEconomy: "Economy (۱ تلاش / ۳۰ ثانیه)",
      budgetBalanced: "Balanced (۳ تلاش / ۹۰ ثانیه / ۱ بازتولید)",
      budgetCinematic: "Cinematic (۵ تلاش / ۱۵۰ ثانیه / ۲ بازتولید)",
      accountTagLabel: "برچسب اکانت",
      engineLabel: "روش ساخت",
      engineAuto: "خودکار (انتخاب کارگردان)",
      generateBtn: "ساخت پروژه سینمایی",
      editProjectLabel: "پروژه",
      editAssetPh: "یا شناسه‌ی دارایی پایه (اختیاری)",
      startSecLabel: "شروع (ثانیه)",
      endSecLabel: "پایان (ثانیه)",
      editLayerLabel: "لایه ویرایش",
      editLayerAuto: "خودکار",
      editLayerSubtitle: "زیرنویس (۰ تولید)",
      editLayerPriceText: "قیمت / متن (۰ تولید)",
      editLayerOverlay: "روکش / لوگو (۰ تولید)",
      editLayerColorMask: "رنگ / ماسک (۰ تولید)",
      editLayerGenerative: "تولیدی (مصرف بودجه)",
      editableLayerKeyPh: "کلید لایه قابل‌ویرایش (مثلاً price_card، اختیاری)",
      editInstructionPh: "تغییر دقیق در همین بازه (مثلاً تغییر قیمت به ۱۹۰ تومان)...",
      keepAudioLabel: "حفظ صدای اصلی",
      subtitleOnlyLabel: "فقط زیرنویس (۰ مصرف تولیدی)",
      editBtn: "ثبت نسخه ویرایش غیرمخرب",
      importFileLabel: "فایل رسانه (MP4/PNG/WAV)",
      importKindLabel: "نوع دارایی",
      importBtn: "آپلود امن با بلیت کوتاه‌عمر",
      acctMaxAttemptsLabel: "حداکثر تلاش در پنجره",
      acctWindowHoursLabel: "پنجره زمانی (ساعت)",
      acctChatPolicyLabel: "سیاست چت",
      chatPolicyStrict: "سخت‌گیرانه (مسدودسازی چت بدون رسید)",
      chatPolicyOwnerApproved: "چت با تأیید مالک",
      saveAccountBudgetBtn: "ذخیره سقف اکانت",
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
      stageLabel: "مرحله",
      downloadBtn: "دانلود خروجی نهایی",
      cancelBtn: "لغو پروژه",
      rejectedHistoryLabel: "مقایسه برداشت‌های ردشده",
      manualPromptLabel: "پرامپت دستی حالت سخت‌گیرانه (۰ ارسال خودکار)",
      noCloudWarning: "رندرکننده ابری آفلاین",
      videoSlotsLabel: "ویدیو",
      renderSlotsLabel: "رندر",
      cooldownLabel: "کول‌داون ویدیو",
      waitingLabel: "وضعیت انتظار",
      meterSentMsgs: "پیام‌های چت ارسالی",
      meterActualAttempts: "تلاش‌های واقعی تولید",
      meterVideoSeconds: "ثانیه‌های ویدیو",
      meterReportedUsage: "شاخص مصرف اکانت",
      unknownValue: "نامعلوم",
      controlledShort: "کنترل‌شده",
      receiptedShort: "رسیددار",
      unknownShort: "نامعلوم",
      requestedSecShort: "درخواستی",
      deliveredSecShort: "تحویلی",
      inputSecShort: "ورودی",
      editedSecShort: "تایم‌لاین",
      deltaLabel: "اختلاف",
      remainingBudgetLabel: "بودجه مؤثر باقی‌مانده",
      projectCapLabel: "سقف پروژه",
      accountCapLabel: "پنجره اکانت",
      unlimitedLabel: "نامحدود",
      uncertainHaltBanner: "توقف ارسال: مصرف نامشخصِ تسویه‌نشده روی این پروژه/اکانت وجود دارد. پیش از تلاش جدید تسویه کنید.",
      reconcileBtn: "تسویه تلاش نامشخص",
      policyControlsLabel: "کنترل مالک",
      allowRegenLabel: "مجوز بازتولید",
      allowChatLabel: "مجوز ارسال چت",
      savePolicyBtn: "اعمال سیاست",
      timelineSegmentsLabel: "بخش‌های تایم‌لاین (برش‌ها ← برداشت خام)",
      editableLayersLabel: "لایه‌های قابل‌ویرایش (استفاده مجدد بدون تولید)",
      reusedTag: "بازاستفاده",
      diskLabel: "دیسک",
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

  function renderMeteringBlock(p, t, escapeHtml) {
    var m = p.metering || {};
    var sent = m.sent_messages || {};
    var act = m.actual_attempts || {};
    var sec = m.video_seconds || {};
    var rep = m.reported_usage || {};
    var bs = p.budget_status || {};
    var projCap = bs.project_cap || {};
    var acctCap = bs.account_cap || {};

    var sentCount = sent.count != null ? sent.count : 0;
    var totalActualIsUnknown = act.total_actual_attempts === null || act.total_actual_attempts === undefined
      ? (Number(act.unknown_count_items || 0) > 0)
      : false;
    var totalActualDisplay = totalActualIsUnknown
      ? '<span class="cinema-metric-unknown">' + esc(escapeHtml, t("unknownValue")) + "</span>"
      : '<span class="mono">' + esc(escapeHtml, act.total_actual_attempts != null ? act.total_actual_attempts : (p.take_attempts ? p.take_attempts.length : 0)) + "</span>";

    var delivIsUnknown = sec.delivered_output_seconds === null && Number(act.unknown_count_items || 0) > 0;
    var delivDisplay = sec.delivered_output_seconds === null
      ? '<span class="cinema-metric-unknown">' + esc(escapeHtml, t("unknownValue")) + "</span>"
      : esc(escapeHtml, (sec.delivered_output_seconds != null ? sec.delivered_output_seconds : 0) + "s");

    var latestObs = rep.latest_observation || null;
    var usageMain;
    if (!latestObs && rep.attributed_delta == null) {
      usageMain = '<span class="cinema-metric-unknown">' + esc(escapeHtml, t("unknownValue")) + "</span>";
    } else {
      var valTxt = latestObs && latestObs.indicator_value != null
        ? (latestObs.indicator_value + (latestObs.indicator_unit ? " " + latestObs.indicator_unit : ""))
        : t("unknownValue");
      var deltaTxt = rep.attributed_delta != null
        ? (t("deltaLabel") + ": " + rep.attributed_delta)
        : (t("deltaLabel") + ": " + t("unknownValue"));
      usageMain = '<span class="mono">' + esc(escapeHtml, valTxt) + '</span> <span class="muted">(' + esc(escapeHtml, deltaTxt) + ")</span>";
    }

    var effRemAtt = bs.effective_remaining_attempts != null ? bs.effective_remaining_attempts : "—";
    var effRemSec = bs.effective_remaining_seconds != null ? bs.effective_remaining_seconds + "s" : "—";
    var projMaxAtt = projCap.max_attempts != null ? projCap.max_attempts : (p.max_generative_takes != null ? p.max_generative_takes : "—");
    var projUsedAtt = projCap.used_attempts != null ? projCap.used_attempts : 0;
    var acctCapTxt = acctCap.max_attempts != null
      ? ((acctCap.used_attempts_in_window || 0) + "/" + acctCap.max_attempts)
      : t("unlimitedLabel");

    var html = '<div class="cinema-metering-grid">' +
      '<div class="cinema-metric-box">' +
        '<div class="cinema-metric-label">' + esc(escapeHtml, t("meterSentMsgs")) + "</div>" +
        '<div class="cinema-metric-val mono">' + esc(escapeHtml, sentCount) + "</div>" +
      "</div>" +
      '<div class="cinema-metric-box">' +
        '<div class="cinema-metric-label">' + esc(escapeHtml, t("meterActualAttempts")) + "</div>" +
        '<div class="cinema-metric-val">' + totalActualDisplay + "</div>" +
        '<div class="cinema-metric-sub mono">' +
          esc(escapeHtml, t("controlledShort") + ":" + (act.controlled_dispatches || 0)) + " · " +
          esc(escapeHtml, t("receiptedShort") + ":" + (act.receipted_jobs || 0)) + " · " +
          esc(escapeHtml, t("unknownShort") + ":" + (act.unknown_count_items || 0)) +
        "</div>" +
      "</div>" +
      '<div class="cinema-metric-box">' +
        '<div class="cinema-metric-label">' + esc(escapeHtml, t("meterVideoSeconds")) + "</div>" +
        '<div class="cinema-metric-val mono">' +
          esc(escapeHtml, t("requestedSecShort") + ":" + (sec.requested_output_seconds || 0) + "s · " + t("deliveredSecShort") + ":") +
          (delivIsUnknown ? " " : "") + delivDisplay +
        "</div>" +
        '<div class="cinema-metric-sub mono">' +
          esc(escapeHtml, t("inputSecShort") + ":" + (sec.input_video_seconds || 0) + "s · " + t("editedSecShort") + ":" + (sec.edited_timeline_seconds || 0) + "s") +
        "</div>" +
      "</div>" +
      '<div class="cinema-metric-box">' +
        '<div class="cinema-metric-label">' + esc(escapeHtml, t("meterReportedUsage")) + "</div>" +
        '<div class="cinema-metric-val">' + usageMain + "</div>" +
      "</div>" +
    "</div>";

    html += '<div class="cinema-budget-bar mono">' +
      "<span><strong>" + esc(escapeHtml, t("remainingBudgetLabel")) + ":</strong> " + esc(escapeHtml, effRemAtt) + " / " + esc(escapeHtml, effRemSec) + "</span>" +
      "<span>" + esc(escapeHtml, t("projectCapLabel")) + ": " + esc(escapeHtml, projUsedAtt + "/" + projMaxAtt) + "</span>" +
      "<span>" + esc(escapeHtml, t("accountCapLabel")) + " (" + esc(escapeHtml, acctCap.account_tag || p.account_tag || "default") + "): " + esc(escapeHtml, acctCapTxt) + "</span>" +
    "</div>";

    return html;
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
    var acctBudgets = (state && Array.isArray(state.cinema_account_budgets)) ? state.cinema_account_budgets : [];

    var cloudNodes = nodes.filter(function (n) {
      var caps = (n.capabilities || []).map(function (c) { return String(c).toLowerCase(); });
      var mediaCap = caps.indexOf("video_gen") !== -1 || caps.indexOf("ffmpeg_code") !== -1 || caps.indexOf("render") !== -1;
      return n.execution_env === "cloud" && mediaCap && n.status !== "offline" && n.status !== "quota_exhausted";
    });

    var fleetHtml = '<div class="cinema-fleet-bar">' +
      '<div class="cinema-fleet-head"><strong>' + esc(escapeHtml, t("fleetTitle")) + '</strong>' +
      '<span class="meta-tag mono">' + cloudNodes.length + "</span></div>";
    if (!cloudNodes.length) {
      fleetHtml += '<div class="cinema-waiting-banner">' + esc(escapeHtml, t("fleetEmpty")) + "</div>";
    } else {
      fleetHtml += '<div class="cinema-fleet-chips">' + cloudNodes.map(function (n) {
        var cooldown = n.video_quota_until ? ' <span class="tag tag-warn">' + esc(escapeHtml, t("cooldownLabel")) + "</span>" : "";
        var ctrlMode = n.video_control_mode ? '<span class="tag mono">' + esc(escapeHtml, n.video_control_mode) + "</span>" : "";
        var chatPol = (n.video_control_mode === "chat_only" && n.chat_policy)
          ? '<span class="tag mono">' + esc(escapeHtml, n.chat_policy) + "</span>"
          : "";
        var probeDisk = n.media_probe && n.media_probe.free_disk_mb != null
          ? '<span class="tag mono">' + esc(escapeHtml, t("diskLabel") + " " + n.media_probe.free_disk_mb + "MB") + "</span>"
          : "";
        return '<span class="cinema-node-chip">' +
          '<span class="mono">' + esc(escapeHtml, n.id) + "</span>" +
          '<span class="tag tag-provider-' + esc(escapeHtml, n.provider) + '">' + esc(escapeHtml, n.provider) + "</span>" +
          ctrlMode + chatPol +
          '<span class="tag mono">' + esc(escapeHtml, t("videoSlotsLabel")) + " " + (n.active_video_slots || 0) + "/" + (n.video_slots || 0) + "</span>" +
          '<span class="tag mono">' + esc(escapeHtml, t("renderSlotsLabel")) + " " + (n.active_render_slots || 0) + "/" + (n.render_slots || 0) + "</span>" +
          probeDisk + cooldown + "</span>";
      }).join("") + "</div>";
    }
    fleetHtml += "</div>";

    var projectOptions = '<option value="">—</option>' + projects.map(function (p) {
      return '<option value="' + esc(escapeHtml, p.id) + '">' + esc(escapeHtml, p.id + " · " + p.title) + "</option>";
    }).join("");

    var acctListHtml = acctBudgets.length
      ? '<div class="cinema-fleet-chips">' + acctBudgets.map(function (b) {
          var capStr = b.max_attempts != null ? ((b.used_attempts_in_window || 0) + "/" + b.max_attempts) : t("unlimitedLabel");
          var hrs = Math.round(Number(b.window_seconds || 86400) / 3600);
          return '<span class="cinema-node-chip mono">' +
            "<strong>" + esc(escapeHtml, b.account_tag) + "</strong>" +
            '<span class="tag">' + esc(escapeHtml, capStr + " / " + hrs + "h") + "</span>" +
            '<span class="tag">' + esc(escapeHtml, b.chat_policy || "strict") + "</span>" +
            (b.uncertain_halt ? '<span class="tag tag-warn">HALT</span>' : "") +
          "</span>";
        }).join("") + "</div>"
      : "";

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
          '<label class="field-label"><span>' + esc(escapeHtml, t("budgetLabel")) + '</span>' +
            '<select id="cin-gen-budget">' +
              '<option value="zero">' + esc(escapeHtml, t("budgetZero")) + "</option>" +
              '<option value="economy" selected>' + esc(escapeHtml, t("budgetEconomy")) + "</option>" +
              '<option value="balanced">' + esc(escapeHtml, t("budgetBalanced")) + "</option>" +
              '<option value="cinematic">' + esc(escapeHtml, t("budgetCinematic")) + "</option>" +
            "</select></label>" +
          '<label class="field-label"><span>' + esc(escapeHtml, t("engineLabel")) + '</span>' +
            '<select id="cin-gen-engine"><option value="">' + esc(escapeHtml, t("engineAuto")) + '</option><option value="muse_cinema">muse_cinema</option><option value="motion_code">motion_code</option><option value="hybrid">hybrid</option><option value="ffmpeg_master">ffmpeg_master</option></select></label>' +
          '<label class="field-label"><span>' + esc(escapeHtml, t("accountTagLabel")) + '</span>' +
            '<input id="cin-gen-account" type="text" dir="ltr" value="default" /></label>' +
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
          '<label class="field-label"><span>' + esc(escapeHtml, t("editLayerLabel")) + '</span>' +
            '<select id="cin-edit-layer">' +
              '<option value="auto" selected>' + esc(escapeHtml, t("editLayerAuto")) + "</option>" +
              '<option value="price_text">' + esc(escapeHtml, t("editLayerPriceText")) + "</option>" +
              '<option value="subtitle">' + esc(escapeHtml, t("editLayerSubtitle")) + "</option>" +
              '<option value="overlay">' + esc(escapeHtml, t("editLayerOverlay")) + "</option>" +
              '<option value="color_mask">' + esc(escapeHtml, t("editLayerColorMask")) + "</option>" +
              '<option value="generative">' + esc(escapeHtml, t("editLayerGenerative")) + "</option>" +
            "</select></label>" +
        "</div>" +
        '<input id="cin-edit-layer-key" type="text" dir="ltr" placeholder="' + esc(escapeHtml, t("editableLayerKeyPh")) + '" />' +
        '<input id="cin-edit-instruction" type="text" placeholder="' + esc(escapeHtml, t("editInstructionPh")) + '" required />' +
        '<div class="cinema-checks">' +
          '<label class="cinema-check"><input id="cin-edit-keep-audio" type="checkbox" checked /> <span>' + esc(escapeHtml, t("keepAudioLabel")) + "</span></label>" +
          '<label class="cinema-check"><input id="cin-edit-subtitle-only" type="checkbox" /> <span>' + esc(escapeHtml, t("subtitleOnlyLabel")) + "</span></label>" +
        "</div>" +
        '<button type="submit" class="btn btn-secondary">' + esc(escapeHtml, t("editBtn")) + "</button>" +
      "</form>" +

      '<div class="stack-sm">' +
        '<form id="cinema-import-form" class="cinema-card stack-sm">' +
          "<h3>" + esc(escapeHtml, t("importTitle")) + "</h3>" +
          '<label class="field-label"><span>' + esc(escapeHtml, t("importFileLabel")) + '</span>' +
            '<input id="cin-import-file" type="file" required /></label>' +
          '<label class="field-label"><span>' + esc(escapeHtml, t("importKindLabel")) + '</span>' +
            '<select id="cin-import-kind"><option value="video" selected>video</option><option value="image">image</option><option value="audio">audio</option><option value="subtitle">subtitle</option></select></label>' +
          '<button type="submit" class="btn btn-secondary">' + esc(escapeHtml, t("importBtn")) + "</button>" +
        "</form>" +

        '<form id="cinema-account-budget-form" class="cinema-card stack-sm">' +
          "<h3>" + esc(escapeHtml, t("accountBudgetTitle")) + "</h3>" +
          '<div class="form-grid">' +
            '<label class="field-label"><span>' + esc(escapeHtml, t("accountTagLabel")) + '</span>' +
              '<input id="cin-acct-tag" type="text" dir="ltr" value="default" required /></label>' +
            '<label class="field-label"><span>' + esc(escapeHtml, t("acctMaxAttemptsLabel")) + '</span>' +
              '<input id="cin-acct-max-attempts" type="number" min="0" max="500" placeholder="1" /></label>' +
            '<label class="field-label"><span>' + esc(escapeHtml, t("acctWindowHoursLabel")) + '</span>' +
              '<input id="cin-acct-window-hours" type="number" min="1" max="720" value="24" /></label>' +
            '<label class="field-label"><span>' + esc(escapeHtml, t("acctChatPolicyLabel")) + '</span>' +
              '<select id="cin-acct-chat-policy">' +
                '<option value="strict" selected>' + esc(escapeHtml, t("chatPolicyStrict")) + "</option>" +
                '<option value="owner_approved_chat">' + esc(escapeHtml, t("chatPolicyOwnerApproved")) + "</option>" +
              "</select></label>" +
          "</div>" +
          '<button type="submit" class="btn btn-secondary btn-small">' + esc(escapeHtml, t("saveAccountBudgetBtn")) + "</button>" +
          acctListHtml +
        "</form>" +
      "</div>" +
    "</div>";

    var projectsHtml = '<div class="cinema-projects-wrap"><h3>' + esc(escapeHtml, t("projectsTitle")) + " (" + projects.length + ")</h3>";
    if (!projects.length) {
      projectsHtml += '<div class="empty-state">' + esc(escapeHtml, t("emptyProjects")) + "</div>";
    } else {
      projectsHtml += '<div class="cinema-projects-list">' + projects.map(function (p) {
        var shots = Array.isArray(p.shots) ? p.shots : [];
        var revs = Array.isArray(p.revisions) ? p.revisions : [];
        var segments = Array.isArray(p.timeline_segments) ? p.timeline_segments : [];
        var layers = Array.isArray(p.editable_layers) ? p.editable_layers : [];
        var attempts = Array.isArray(p.take_attempts) ? p.take_attempts : [];
        var budgetTier = p.generation_budget || "economy";
        var ctrlPath = p.control_path || ((p.metering && p.metering.control_path) || "controlled");
        var uncHalt = Boolean(p.budget_status && p.budget_status.uncertain_halt);
        var unresolvedAttempts = attempts.filter(function (a) { return a.status === "uncertain" && !a.reconciled; });
        var doneCount = shots.filter(function (s) { return s.phase === "done" || s.status === "done"; }).length;
        var streamUrl = p.final_asset_id
          ? "/api/cinema/media/" + encodeURIComponent(p.final_asset_id) + "/stream" + (token ? "?token=" + encodeURIComponent(token) : "")
          : "";
        var waitingBanner = p.waiting_reason
          ? '<div class="cinema-waiting-banner">' + esc(escapeHtml, t("waitingLabel") + ": " + p.waiting_reason) + "</div>"
          : "";
        var uncertainBanner = uncHalt
          ? '<div class="cinema-uncertain-banner">' +
              "<span>" + esc(escapeHtml, t("uncertainHaltBanner")) + "</span>" +
              unresolvedAttempts.map(function (a) {
                return '<button type="button" class="btn btn-secondary btn-small" data-cinema-reconcile="' + esc(escapeHtml, a.id) + '">' +
                  esc(escapeHtml, t("reconcileBtn") + " (" + a.id + ")") + "</button>";
              }).join("") +
            "</div>"
          : "";
        var meteringHtml = renderMeteringBlock(p, t, escapeHtml);

        var segmentsHtml = segments.length
          ? '<div class="cinema-segments-box"><div class="cinema-subhead">' + esc(escapeHtml, t("timelineSegmentsLabel")) + "</div>" +
              '<div class="cinema-fleet-chips">' + segments.map(function (seg) {
                var srcRef = seg.source_asset_id || seg.source_shot_id || seg.segment_type;
                return '<span class="cinema-node-chip mono">' +
                  "#" + esc(escapeHtml, seg.seq_index) + " " + esc(escapeHtml, seg.title) +
                  ' <span class="tag">' + esc(escapeHtml, seg.timeline_start_sec + "-" + seg.timeline_end_sec + "s") + "</span>" +
                  ' <span class="tag">' + esc(escapeHtml, srcRef + " [" + (seg.source_in_sec || 0) + ".." + (seg.source_out_sec || 0) + "s]") + "</span>" +
                  (seg.reused_from_archive ? '<span class="tag">' + esc(escapeHtml, t("reusedTag")) + "</span>" : "") +
                  (seg.editable_layer_key ? '<span class="tag">' + esc(escapeHtml, seg.editable_layer_key) + "</span>" : "") +
                "</span>";
              }).join("") + "</div></div>"
          : "";

        var layersHtml = layers.length
          ? '<div class="cinema-layers-row"><span class="muted">' + esc(escapeHtml, t("editableLayersLabel")) + ":</span> " +
              layers.map(function (ly) {
                return '<span class="tag mono">' + esc(escapeHtml, ly.layer_key + " (" + ly.layer_type + ")") + "</span>";
              }).join("") + "</div>"
          : "";

        var policyFormHtml = '<form class="cinema-policy-bar" data-cinema-policy-form="' + esc(escapeHtml, p.id) + '">' +
          '<span class="muted">' + esc(escapeHtml, t("policyControlsLabel")) + ":</span>" +
          '<select data-policy-budget="' + esc(escapeHtml, p.id) + '">' +
            ["zero", "economy", "balanced", "cinematic"].map(function (bKey) {
              return '<option value="' + bKey + '"' + (bKey === budgetTier ? " selected" : "") + ">" + bKey + "</option>";
            }).join("") +
          "</select>" +
          '<label class="cinema-check"><input type="checkbox" data-policy-regen="' + esc(escapeHtml, p.id) + '"' + (p.allow_regeneration ? " checked" : "") + " /> <span>" + esc(escapeHtml, t("allowRegenLabel")) + "</span></label>" +
          '<label class="cinema-check"><input type="checkbox" data-policy-chat="' + esc(escapeHtml, p.id) + '"' + (p.allow_uncontrolled_chat ? " checked" : "") + " /> <span>" + esc(escapeHtml, t("allowChatLabel")) + "</span></label>" +
          '<button type="submit" class="btn btn-ghost btn-small">' + esc(escapeHtml, t("savePolicyBtn")) + "</button>" +
        "</form>";

        var previewHtml = streamUrl
          ? '<div class="cinema-preview-box">' +
              '<video class="cinema-video-preview" controls playsinline preload="metadata" src="' + esc(escapeHtml, streamUrl) + '"></video>' +
            "</div>"
          : "";
        var shotsHtml = shots.length
          ? '<div class="cinema-shot-grid">' + shots.map(function (s) {
              var scoreTxt = s.last_score != null ? (t("scoreLabel") + ": " + s.last_score + "/100") : "";
              var stageBadge = s.render_stage ? '<span class="tag mono">' + esc(escapeHtml, t("stageLabel") + ":" + s.render_stage) + "</span>" : "";
              var rejList = Array.isArray(s.rejected_history) ? s.rejected_history : [];
              var rejHtml = rejList.length
                ? '<details class="cinema-rejected-box"><summary>' + esc(escapeHtml, t("rejectedHistoryLabel")) + " (" + rejList.length + ")</summary><ul>" +
                    rejList.map(function (r) {
                      return "<li>v" + esc(escapeHtml, r.asset_version) + " · Q=" + esc(escapeHtml, r.quality_score != null ? r.quality_score : "—") +
                        " · " + esc(escapeHtml, r.notes || (r.reasons || []).join(", ")) + "</li>";
                    }).join("") + "</ul></details>"
                : "";
              var manualPromptHtml = s.manual_prompt
                ? '<details class="cinema-manual-prompt"><summary>' + esc(escapeHtml, t("manualPromptLabel")) + "</summary>" +
                    '<pre class="mono">' + esc(escapeHtml, s.manual_prompt) + "</pre></details>"
                : "";
              return '<div class="cinema-shot-card">' +
                '<div class="cinema-shot-head">' +
                  '<span class="mono">#' + esc(escapeHtml, s.seq_index) + " " + esc(escapeHtml, s.title) + "</span>" +
                  '<span class="tag cinema-phase-' + esc(escapeHtml, s.phase) + '">' + esc(escapeHtml, s.phase) + "</span>" +
                "</div>" +
                '<div class="node-tags">' +
                  '<span class="tag mono">' + esc(escapeHtml, s.engine) + "</span>" +
                  '<span class="tag cinema-tier-badge cinema-tier-' + esc(escapeHtml, s.quality_tier) + '">' + esc(escapeHtml, s.quality_tier) + "</span>" +
                  stageBadge +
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
                manualPromptHtml +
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
              '<span class="tag cinema-budget-badge cinema-budget-' + esc(escapeHtml, budgetTier) + '">' + esc(escapeHtml, budgetTier) + "</span>" +
              '<span class="tag mono">' + esc(escapeHtml, ctrlPath) + "</span>" +
              '<span class="tag mono">' + esc(escapeHtml, p.aspect_ratio) + " · " + esc(escapeHtml, p.duration_sec) + "s</span>" +
              '<span class="tag cinema-phase-' + esc(escapeHtml, p.status) + '">' + esc(escapeHtml, p.status) + "</span>" +
              '<span class="tag mono">' + esc(escapeHtml, t("shotsLabel")) + " " + doneCount + "/" + shots.length + "</span>" +
            "</div>" +
          "</div>" +
          (revTags ? '<div class="node-tags">' + revTags + "</div>" : "") +
          uncertainBanner +
          waitingBanner +
          meteringHtml +
          policyFormHtml +
          segmentsHtml +
          layersHtml +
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
        var budgetEl = containerEl.querySelector("#cin-gen-budget");
        var engEl = containerEl.querySelector("#cin-gen-engine");
        var acctEl = containerEl.querySelector("#cin-gen-account");
        var prompt = promptEl ? promptEl.value.trim() : "";
        if (!prompt) return;
        var tierVal = tierEl ? tierEl.value : "pro";
        ctx.onGenerate({
          prompt: prompt,
          duration_sec: Number(durEl ? durEl.value : 15) || 15,
          aspect_ratio: aspectEl ? aspectEl.value : "16:9",
          quality: tierVal,
          quality_tier: tierVal,
          generation_budget: budgetEl ? budgetEl.value : "economy",
          account_tag: (acctEl && acctEl.value.trim()) ? acctEl.value.trim() : "default",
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
        var layerEl = containerEl.querySelector("#cin-edit-layer");
        var layerKeyEl = containerEl.querySelector("#cin-edit-layer-key");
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
          edit_layer: layerEl ? layerEl.value : "auto",
          editable_layer_key: layerKeyEl && layerKeyEl.value.trim() ? layerKeyEl.value.trim() : null,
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
        ctx.onImportFile(file, kindEl ? kindEl.value : "video");
      });
    }

    var acctForm = containerEl.querySelector("#cinema-account-budget-form");
    if (acctForm && typeof ctx.onSetAccountBudget === "function") {
      acctForm.addEventListener("submit", function (e) {
        e.preventDefault();
        var tagEl = containerEl.querySelector("#cin-acct-tag");
        var maxEl = containerEl.querySelector("#cin-acct-max-attempts");
        var hrsEl = containerEl.querySelector("#cin-acct-window-hours");
        var polEl = containerEl.querySelector("#cin-acct-chat-policy");
        var acctTag = tagEl ? tagEl.value.trim() : "default";
        if (!acctTag) return;
        var rawMax = maxEl ? maxEl.value.trim() : "";
        var hrs = Math.max(1, Number(hrsEl ? hrsEl.value : 24) || 24);
        ctx.onSetAccountBudget(acctTag, {
          max_attempts: rawMax === "" ? null : Math.max(0, Number(rawMax)),
          window_seconds: Math.round(hrs * 3600),
          chat_policy: polEl ? polEl.value : "strict",
          updated_by: "owner",
        });
      });
    }

    containerEl.querySelectorAll("[data-cinema-policy-form]").forEach(function (formEl) {
      formEl.addEventListener("submit", function (e) {
        e.preventDefault();
        if (typeof ctx.onUpdateProjectPolicy !== "function") return;
        var pid = formEl.getAttribute("data-cinema-policy-form");
        var bSel = formEl.querySelector("[data-policy-budget]");
        var rChk = formEl.querySelector("[data-policy-regen]");
        var cChk = formEl.querySelector("[data-policy-chat]");
        ctx.onUpdateProjectPolicy(pid, {
          generation_budget: bSel ? bSel.value : undefined,
          allow_regeneration: rChk ? Boolean(rChk.checked) : undefined,
          allow_uncontrolled_chat: cChk ? Boolean(cChk.checked) : undefined,
        });
      });
    });

    containerEl.querySelectorAll("[data-cinema-reconcile]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (typeof ctx.onReconcileAttempt === "function") {
          ctx.onReconcileAttempt(btn.getAttribute("data-cinema-reconcile"));
        }
      });
    });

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
