/* Cloud Swarm Hub — TEAMWORK Pipeline SVG & High Precision Multi-Verifier Quorum Studio.
   Classic browser script: attaches window.SwarmPipelineStudio and exports via module.exports under Node.
   Zero external URLs or assets; system fonts and inline SVG only; RTL-safe via direction: ltr on SVG. */
(function (global) {
  "use strict";

  var I18N_PIPELINE = {
    en: {
      pipelineTitle: "TEAMWORK Pipeline",
      hpTitle: "High Precision Studio",
      quorumGraphTitle: "Multi-Verifier Quorum Graph",
      verifierPoolTitle: "Verifier Pool & Weights",
      sizingTitle: "Swarm Sizing & Capacity",
      reviewQueueTitle: "Review & Escalation Queue",
      spawnNeon: "+ Neon (6)",
      spawnHydrogen: "+ Hydrogen (4)",
      spawnMuse: "+ Muse (2)",
      quorumPts: "Quorum",
      passesLabel: "Passes",
      roundLabel: "Round",
      coderCyclesLabel: "Coder Cycles",
      coordHelpLabel: "Coord Help",
      tieBreakDone: "Tie-Break: Approve",
      tieBreakFail: "Tie-Break: Fail",
      saveWeightBtn: "Save",
      inspectBtn: "Inspect",
      noReviewTasks: "No tasks currently in verification.",
      noVerifiers: "No verifiers registered yet.",
      noEscalations: "No active reviews or escalations in queue.",
      goalStage: "GOAL",
      contractsStage: "COORDINATOR & BLACKBOARD",
      verifierGateStage: "VERIFIER GATE",
      doneStage: "COMPLETED / BUNDLES",
      recCodersLabel: "Rec. Coders",
      recVerifiersLabel: "Rec. Verifiers",
      poolScoreLabel: "Pool Score",
      verifyDemandLabel: "Verify Demand",
      modelLabel: "Model",
      scoreLabel: "Weight",
      approveWeightLabel: "Approve",
      rejectWeightLabel: "Reject",
      blindNoteLabel: "blind (awaiting submit)",
      resolutionLabel: "Resolution",
      hardGateFailLabel: "Hard Gate Failed",
      awaitingTieBreakLabel: "Awaiting Coordinator Tie-Break",
      escalatedLabel: "Escalated to Coordinator",
      waveShort: "W",
      entriesLabel: "entries",
      bundlesLabel: "bundles",
    },
    fa: {
      pipelineTitle: "خط لوله تیمی (TEAMWORK)",
      hpTitle: "استودیوی دقت زیاد",
      quorumGraphTitle: "گراف حد نصاب چندبازرسه",
      verifierPoolTitle: "استخر بازرس‌ها و امتیازها",
      sizingTitle: "ظرفیت و اندازه‌بندی سوارم",
      reviewQueueTitle: "صف بازرسی و ارجاع",
      spawnNeon: "+ Neon (6)",
      spawnHydrogen: "+ Hydrogen (4)",
      spawnMuse: "+ Muse (2)",
      quorumPts: "امتیاز",
      passesLabel: "پاس",
      roundLabel: "دور",
      coderCyclesLabel: "چرخه‌های کدنویس",
      coordHelpLabel: "مداخله Coordinator",
      tieBreakDone: "رأی نهایی: تأیید",
      tieBreakFail: "رأی نهایی: رد",
      saveWeightBtn: "ذخیره",
      inspectBtn: "مشاهده",
      noReviewTasks: "تسکی در صف بازرسی نیست.",
      noVerifiers: "هنوز بازرسی ثبت نشده.",
      noEscalations: "تسکی در صف بازرسی یا ارجاع نیست.",
      goalStage: "هدف",
      contractsStage: "هماهنگ‌کننده و تخته‌سیاه",
      verifierGateStage: "دروازه بازرسی",
      doneStage: "تکمیل‌شده / بسته‌ها",
      recCodersLabel: "کدنویس پیشنهادی",
      recVerifiersLabel: "بازرس پیشنهادی",
      poolScoreLabel: "امتیاز استخر",
      verifyDemandLabel: "نیاز بازرسی",
      modelLabel: "مدل",
      scoreLabel: "وزن",
      approveWeightLabel: "تأیید",
      rejectWeightLabel: "رد",
      blindNoteLabel: "محرمانه (در انتظار رأی)",
      resolutionLabel: "وضعیت تصمیم",
      hardGateFailLabel: "خطای سخت تست/سینتکس",
      awaitingTieBreakLabel: "نیازمند رأی نهایی Coordinator",
      escalatedLabel: "ارجاع به Coordinator",
      waveShort: "موج ",
      entriesLabel: "ورودی",
      bundlesLabel: "بسته",
    },
  };

  var TASK_STATUS_COLORS = {
    pending: "#9aa0a6",
    assigned: "#f9ab00",
    in_progress: "#8ab4f8",
    review: "#5bb974",
    done: "#34a853",
    failed: "#ea4335",
  };

  var VERDICT_COLORS = {
    leased: "#f9ab00",
    approve: "#34a853",
    approve_with_nits: "#81c995",
    reject: "#ea4335",
  };

  function defaultEscapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function makeTranslator(ctx) {
    var lang = (ctx && ctx.lang) === "fa" ? "fa" : "en";
    var dict = I18N_PIPELINE[lang] || I18N_PIPELINE.en;
    return function (key) {
      if (ctx && typeof ctx.t === "function") {
        var custom = ctx.t(key);
        if (custom && custom !== key) return custom;
      }
      return dict[key] || I18N_PIPELINE.en[key] || key;
    };
  }

  function truncate(str, maxLen) {
    var s = String(str == null ? "" : str);
    if (s.length <= maxLen) return s;
    return s.slice(0, Math.max(1, maxLen - 1)) + "…";
  }

  function formatModelTag(node) {
    if (!node) return "Verifier";
    var raw = String(node.model_name || "").trim();
    var lower = raw.toLowerCase();
    if (lower.indexOf("neon") !== -1) return "Neon";
    if (lower.indexOf("hydrogen") !== -1) return "Hydrogen";
    if (lower === "muse" || node.provider === "muse") return "Muse";
    if (raw) return raw;
    return (node.provider || "agent") + "/" + (node.tier || "high");
  }

  function computeFallbackSizing(state) {
    var nodes = (state && state.nodes) || [];
    var tasks = (state && state.tasks) || [];
    var mode = (state && state.collaboration_mode) || "swarm";
    var onlineCoders = nodes.filter(function (n) {
      return n.role === "coder" && ["offline", "quota_exhausted"].indexOf(n.status) === -1;
    });
    var onlineVerifiers = nodes.filter(function (n) {
      return n.role === "verifier" && ["offline", "quota_exhausted", "draining"].indexOf(n.status) === -1;
    });
    var poolScore = onlineVerifiers.reduce(function (sum, n) {
      return sum + (Number(n.verifier_score) || 2);
    }, 0);
    var reviewTasks = tasks.filter(function (t) { return t.status === "review"; });
    var demand = reviewTasks.reduce(function (sum, t) {
      var req = Number(t.required_verify_score) || 2;
      var cur = Number(t.current_verify_score) || 0;
      return sum + Math.max(0, req - cur);
    }, 0);
    var recCoders = Math.max(2, Math.min(50, tasks.length || 4));
    var recVerifiers = mode === "high_precision" ? Math.max(2, Math.ceil(recCoders / 2)) : Math.max(1, Math.floor(recCoders / 4));
    var warning = null;
    if (mode === "high_precision" && onlineVerifiers.length < 2 && tasks.length > 0) {
      warning = "High Precision recommends >= 2 online verifiers for blind double-verification.";
    } else if (demand > poolScore && reviewTasks.length > 0) {
      warning = "Pending verify demand (" + demand + " pts) exceeds online verifier pool score (" + poolScore + " pts).";
    }
    return {
      collaboration_mode: mode,
      recommended_coders: recCoders,
      recommended_verifiers: recVerifiers,
      online_coders: onlineCoders.length,
      online_verifiers: onlineVerifiers.length,
      online_verifier_pool_score: poolScore,
      pending_verify_demand: demand,
      bottleneck_warning: warning,
    };
  }

  function wireEvents(root, selector, eventName, handler) {
    if (!root || typeof root.querySelectorAll !== "function") return;
    root.querySelectorAll(selector).forEach(function (el) {
      el.addEventListener(eventName, function (evt) { handler(el, evt); });
    });
  }

  // ---------- 1. TEAMWORK Interactive SVG Pipeline Graph ----------

  function buildTeamworkPipelineSvg(state, options) {
    var ctx = options || {};
    var esc = typeof ctx.escapeHtml === "function" ? ctx.escapeHtml : defaultEscapeHtml;
    var t = makeTranslator(ctx);

    var goals = (state && state.goals) || [];
    var activeGoal = goals.find(function (g) { return g.status === "active"; }) || goals[0] || null;
    var nodes = (state && state.nodes) || [];
    var tasks = (state && state.tasks) || [];
    var bundles = (state && state.bundles) || [];
    var contextList = Array.isArray(state && state.context)
      ? state.context
      : Object.keys((state && state.context) || {});

    var coord = nodes.find(function (n) { return n.role === "coordinator" && n.status !== "offline"; })
      || nodes.find(function (n) { return n.role === "coordinator"; })
      || null;
    var verifiers = nodes.filter(function (n) { return n.role === "verifier" && n.status !== "offline"; });

    var waveNums = [];
    var seenW = {};
    tasks.forEach(function (task) {
      var w = Number(task.wave != null ? task.wave : 1);
      if (!seenW[w]) { seenW[w] = true; waveNums.push(w); }
    });
    waveNums.sort(function (a, b) { return a - b; });
    if (!waveNums.length) waveNums = [1];

    var waveCount = waveNums.length;
    var maxPerWave = 1;
    waveNums.forEach(function (w) {
      var cnt = tasks.filter(function (tk) { return Number(tk.wave != null ? tk.wave : 1) === w; }).length;
      if (cnt > maxPerWave) maxPerWave = cnt;
    });

    var stageGap = 195;
    var leftMargin = 20;
    var cardW = 152;
    var cardH = 54;
    var totalCols = 4 + waveCount; // Goal, Coord/Blackboard, Wave 1..N, Verifier Gate, Done/Bundles
    var svgW = Math.max(960, leftMargin * 2 + totalCols * stageGap - 20);
    var rowStep = 68;
    var svgH = Math.max(300, 92 + maxPerWave * rowStep + 32);
    var midY = Math.round(svgH / 2);

    var colX = {
      goal: leftMargin,
      coord: leftMargin + stageGap,
      wavesStart: leftMargin + stageGap * 2,
      verifier: leftMargin + stageGap * (2 + waveCount),
      done: leftMargin + stageGap * (3 + waveCount),
    };

    var taskPos = {};
    var waveHeaders = "";
    var taskMarkup = "";

    waveNums.forEach(function (w, wIdx) {
      var x = colX.wavesStart + wIdx * stageGap;
      var wTasks = tasks.filter(function (tk) { return Number(tk.wave != null ? tk.wave : 1) === w; });
      waveHeaders += '<text x="' + (x + cardW / 2) + '" y="26" text-anchor="middle" fill="#9aa0a6" font-size="11" letter-spacing="1.5">' +
        esc(t("waveShort") + w) + " (" + wTasks.length + ")</text>";

      var startY = Math.round((svgH - Math.max(1, wTasks.length) * rowStep + (rowStep - cardH)) / 2);
      wTasks.forEach(function (task, tIdx) {
        var y = Math.max(46, startY + tIdx * rowStep);
        var color = TASK_STATUS_COLORS[task.status] || "#9aa0a6";
        var coderLabel = task.assigned_to ? "@" + task.assigned_to : task.status;
        taskPos[task.id] = { x: x, y: y, cx: x + cardW / 2, cy: y + cardH / 2, task: task };

        taskMarkup +=
          '<g class="pipeline-node pipeline-task" data-pipeline-task="' + esc(task.id) + '" tabindex="0" ' +
          'transform="translate(' + x + "," + y + ')">' +
          '<rect width="' + cardW + '" height="' + cardH + '" rx="10" fill="#1f1f20" stroke="' + color + '" stroke-width="1.6"/>' +
          '<rect x="0" y="0" width="5" height="' + cardH + '" rx="2" fill="' + color + '"/>' +
          '<text x="13" y="20" fill="#e3e3e3" font-size="12" font-weight="600">' + esc(truncate(task.title, 18)) + "</text>" +
          '<text x="13" y="37" fill="#9aa0a6" font-size="10.5">' + esc(truncate(coderLabel, 14)) + " · " + esc(task.status) + "</text>" +
          '<text x="' + (cardW - 10) + '" y="37" text-anchor="end" fill="' + color + '" font-size="10" font-weight="600">' +
          esc((task.current_verify_score || 0) + "/" + (task.required_verify_score || 2)) + "</text>" +
          "</g>";
      });
    });

    function bezierEdge(x1, y1, x2, y2, color, active) {
      var cx1 = Math.round(x1 + (x2 - x1) * 0.45);
      var cx2 = Math.round(x1 + (x2 - x1) * 0.55);
      return '<path class="pipeline-edge' + (active ? " active" : "") + '" d="M ' + x1 + " " + y1 +
        " C " + cx1 + " " + y1 + ", " + cx2 + " " + y2 + ", " + x2 + " " + y2 +
        '" fill="none" stroke="' + (color || "#5f6368") + '" stroke-width="' + (active ? 2.2 : 1.3) + '"' +
        (active ? ' stroke-dasharray="6 4"><animate attributeName="stroke-dashoffset" from="20" to="0" dur="1.3s" repeatCount="indefinite"/></path>' : "/>");
    }

    var edges = "";
    var goalAnchor = { x: colX.goal + cardW, y: midY };
    var coordIn = { x: colX.coord, y: midY };
    var coordOut = { x: colX.coord + cardW, y: midY };
    var verIn = { x: colX.verifier, y: midY };
    var verOut = { x: colX.verifier + cardW, y: midY };
    var doneIn = { x: colX.done, y: midY };

    edges += bezierEdge(goalAnchor.x, goalAnchor.y, coordIn.x, coordIn.y, "#8ab4f8", Boolean(activeGoal));

    tasks.forEach(function (task) {
      var tp = taskPos[task.id];
      if (!tp) return;
      var isRunning = ["assigned", "in_progress", "review"].indexOf(task.status) !== -1;
      var deps = Array.isArray(task.depends_on) ? task.depends_on : [];
      var wiredDep = false;
      deps.forEach(function (depId) {
        var dp = taskPos[depId];
        if (dp) {
          wiredDep = true;
          edges += bezierEdge(dp.x + cardW, dp.cy, tp.x, tp.cy, TASK_STATUS_COLORS[dp.task.status] || "#8ab4f8", dp.task.status === "done" || isRunning);
        }
      });
      if (!wiredDep) {
        edges += bezierEdge(coordOut.x, coordOut.y, tp.x, tp.cy, TASK_STATUS_COLORS[task.status] || "#5f6368", isRunning);
      }
      if (task.status === "review" || task.status === "done") {
        edges += bezierEdge(tp.x + cardW, tp.cy, verIn.x, verIn.y, TASK_STATUS_COLORS[task.status], task.status === "review");
      }
    });

    var reviewCount = tasks.filter(function (tk) { return tk.status === "review"; }).length;
    var doneCount = tasks.filter(function (tk) { return tk.status === "done"; }).length;
    edges += bezierEdge(verOut.x, verOut.y, doneIn.x, doneIn.y, doneCount > 0 ? "#34a853" : "#5f6368", doneCount > 0 && reviewCount > 0);

    var stageLabels =
      '<text x="' + (colX.goal + cardW / 2) + '" y="26" text-anchor="middle" fill="#9aa0a6" font-size="11" letter-spacing="1.4">' + esc(t("goalStage")) + "</text>" +
      '<text x="' + (colX.coord + cardW / 2) + '" y="26" text-anchor="middle" fill="#9aa0a6" font-size="11" letter-spacing="1.2">' + esc(truncate(t("contractsStage"), 20)) + "</text>" +
      waveHeaders +
      '<text x="' + (colX.verifier + cardW / 2) + '" y="26" text-anchor="middle" fill="#9aa0a6" font-size="11" letter-spacing="1.4">' + esc(t("verifierGateStage")) + "</text>" +
      '<text x="' + (colX.done + cardW / 2) + '" y="26" text-anchor="middle" fill="#9aa0a6" font-size="11" letter-spacing="1.2">' + esc(truncate(t("doneStage"), 18)) + "</text>";

    var goalTitle = activeGoal ? activeGoal.title : t("noTasks");
    var goalWave = activeGoal ? (t("waveShort") + (activeGoal.current_wave != null ? activeGoal.current_wave : 0)) : "—";
    var goalCard =
      '<g class="pipeline-node pipeline-goal" transform="translate(' + colX.goal + "," + (midY - 34) + ')">' +
      '<rect width="' + cardW + '" height="68" rx="12" fill="#1f1f20" stroke="#8ab4f8" stroke-width="1.8"/>' +
      '<text x="12" y="24" fill="#8ab4f8" font-size="11" font-weight="700">' + esc(t("goalStage")) + "</text>" +
      '<text x="12" y="42" fill="#e3e3e3" font-size="12" font-weight="600">' + esc(truncate(goalTitle, 19)) + "</text>" +
      '<text x="12" y="57" fill="#9aa0a6" font-size="10.5">' + esc(goalWave) + "</text></g>";

    var coordId = coord ? coord.id : "coordinator";
    var coordCard =
      '<g class="pipeline-node pipeline-coord" data-pipeline-node="' + esc(coordId) + '" tabindex="0" transform="translate(' + colX.coord + "," + (midY - 34) + ')">' +
      '<rect width="' + cardW + '" height="68" rx="12" fill="#1f1f20" stroke="#a8c7fa" stroke-width="1.6"/>' +
      '<text x="12" y="24" fill="#a8c7fa" font-size="12" font-weight="700">@' + esc(truncate(coordId, 16)) + "</text>" +
      '<text x="12" y="42" fill="#e3e3e3" font-size="11">' + esc("Blackboard: " + contextList.length + " " + t("entriesLabel")) + "</text>" +
      '<text x="12" y="57" fill="#9aa0a6" font-size="10.5">' + esc(coord ? coord.status : "waiting") + "</text></g>";

    var verNodeAttr = verifiers.length ? ' data-pipeline-node="' + esc(verifiers[0].id) + '"' : "";
    var verCard =
      '<g class="pipeline-node pipeline-verifier"' + verNodeAttr + ' tabindex="0" transform="translate(' + colX.verifier + "," + (midY - 34) + ')">' +
      '<rect width="' + cardW + '" height="68" rx="12" fill="#1f1f20" stroke="' + (reviewCount > 0 ? "#f9ab00" : "#5bb974") + '" stroke-width="1.6"/>' +
      '<text x="12" y="24" fill="#81c995" font-size="11" font-weight="700">' + esc(t("verifierGateStage")) + "</text>" +
      '<text x="12" y="42" fill="#e3e3e3" font-size="12" font-weight="600">' + esc("Review: " + reviewCount) + "</text>" +
      '<text x="12" y="57" fill="#9aa0a6" font-size="10.5">' + esc("Verifiers: " + verifiers.length) + "</text></g>";

    var doneCard =
      '<g class="pipeline-node pipeline-done" transform="translate(' + colX.done + "," + (midY - 34) + ')">' +
      '<rect width="' + cardW + '" height="68" rx="12" fill="#1f1f20" stroke="#34a853" stroke-width="1.6"/>' +
      '<text x="12" y="24" fill="#34a853" font-size="11" font-weight="700">' + esc(doneCount + " / " + tasks.length + " Done") + "</text>" +
      '<text x="12" y="42" fill="#e3e3e3" font-size="12" font-weight="600">' + esc(bundles.length + " " + t("bundlesLabel")) + "</text>" +
      '<text x="12" y="57" fill="#9aa0a6" font-size="10.5">' + esc(activeGoal ? activeGoal.status : "idle") + "</text></g>";

    return (
      '<svg id="teamwork-pipeline-svg" class="topo-svg pipeline-svg" viewBox="0 0 ' + svgW + " " + svgH + '" ' +
      'style="direction:ltr;unicode-bidi:isolate" role="img" aria-label="TEAMWORK Pipeline Graph" preserveAspectRatio="xMidYMid meet">' +
      stageLabels + edges + goalCard + coordCard + taskMarkup + verCard + doneCard +
      "</svg>"
    );
  }

  function renderTeamworkPipeline(containerEl, state, ctx) {
    if (!containerEl) return;
    ctx = ctx || {};
    var esc = typeof ctx.escapeHtml === "function" ? ctx.escapeHtml : defaultEscapeHtml;
    var t = makeTranslator(ctx);
    containerEl.innerHTML =
      '<div class="pipeline-stage">' +
      '<div class="panel-head"><h3>' + esc(t("pipelineTitle")) + "</h3></div>" +
      buildTeamworkPipelineSvg(state, ctx) +
      "</div>";

    wireEvents(containerEl, "[data-pipeline-task]", "click", function (el) {
      if (typeof ctx.onInspectTask === "function") ctx.onInspectTask(el.getAttribute("data-pipeline-task"));
    });
    wireEvents(containerEl, "[data-pipeline-node]", "click", function (el) {
      if (typeof ctx.onSelectNode === "function") ctx.onSelectNode(el.getAttribute("data-pipeline-node"));
    });
  }

  // ---------- 2. High Precision («دقت زیاد») Multi-Verifier Quorum Graph & Studio ----------

  function buildQuorumSvgMarkup(state, options) {
    var ctx = options || {};
    var esc = typeof ctx.escapeHtml === "function" ? ctx.escapeHtml : defaultEscapeHtml;
    var t = makeTranslator(ctx);

    var nodes = (state && state.nodes) || [];
    var tasks = (state && state.tasks) || [];
    var reviewTasks = tasks.filter(function (tk) {
      return tk.status === "review" || (tk.vote_summary && tk.vote_summary.awaiting_tie_break);
    });
    var verifierNodes = nodes.filter(function (n) {
      return n.role === "verifier" && n.status !== "offline" && n.status !== "quota_exhausted";
    });
    if (!verifierNodes.length) {
      verifierNodes = nodes.filter(function (n) { return n.role === "coordinator" && n.status !== "offline"; });
    }

    var nodeById = {};
    nodes.forEach(function (n) { nodeById[n.id] = n; });
    reviewTasks.forEach(function (tk) {
      (tk.verifications || []).forEach(function (v) {
        if (Number(v.review_round) === Number(tk.review_round || 1) && v.verifier_id) {
          if (!verifierNodes.some(function (n) { return n.id === v.verifier_id; })) {
            verifierNodes.push(nodeById[v.verifier_id] || {
              id: v.verifier_id, role: "verifier", provider: "custom", tier: "high",
              model_name: null, verifier_score: v.verifier_score || 2, status: "sleeping",
            });
          }
        }
      });
    });

    var leftRows = Math.max(1, reviewTasks.length);
    var rightRows = Math.max(1, verifierNodes.length);
    var maxRows = Math.max(leftRows, rightRows);
    var svgW = 960;
    var rowGap = 78;
    var svgH = Math.max(300, 74 + maxRows * rowGap + 24);

    var taskCardW = 280;
    var taskCardH = 62;
    var verCardW = 230;
    var verCardH = 54;
    var leftX = 28;
    var rightX = svgW - verCardW - 28;

    var taskPos = {};
    var verPos = {};

    var leftMarkup = "";
    if (!reviewTasks.length) {
      leftMarkup =
        '<rect x="' + leftX + '" y="84" width="' + taskCardW + '" height="72" rx="12" fill="#1f1f20" stroke="#5f6368" stroke-dasharray="5 4"/>' +
        '<text x="' + (leftX + taskCardW / 2) + '" y="124" text-anchor="middle" fill="#9aa0a6" font-size="12">' +
        esc(t("noReviewTasks")) + "</text>";
    } else {
      reviewTasks.forEach(function (tk, idx) {
        var y = 52 + idx * rowGap;
        taskPos[tk.id] = { x: leftX, y: y, cx: leftX + taskCardW, cy: y + taskCardH / 2, task: tk };
        var curScore = Number(tk.current_verify_score) || 0;
        var reqScore = Number(tk.required_verify_score) || 2;
        var curPass = Number(tk.completed_verify_passes) || 0;
        var minPass = Number(tk.min_verify_passes) || 1;
        var roundNo = Number(tk.review_round) || 1;
        var vs = tk.vote_summary || {};
        var appW = Number(vs.approve_weight) || 0;
        var rejW = Number(vs.reject_weight) || 0;
        var tallyTxt = "✓" + appW + " / ✗" + rejW;
        var borderCol = vs.awaiting_tie_break ? "#f9ab00" : (rejW > 0 ? "#ea4335" : "#8ab4f8");

        leftMarkup +=
          '<g class="quorum-task-node" data-quorum-task="' + esc(tk.id) + '" tabindex="0" transform="translate(' + leftX + "," + y + ')">' +
          '<rect width="' + taskCardW + '" height="' + taskCardH + '" rx="12" fill="#1f1f20" stroke="' + borderCol + '" stroke-width="1.7"/>' +
          '<text x="12" y="21" fill="#e3e3e3" font-size="12.5" font-weight="600">' + esc(truncate(tk.title, 28)) + "</text>" +
          '<text x="12" y="38" fill="#9aa0a6" font-size="10.5">' +
          esc(curScore + "/" + reqScore + " pts · " + curPass + "/" + minPass + " · R" + roundNo) + "</text>" +
          '<text x="' + (taskCardW - 10) + '" y="38" text-anchor="end" fill="' + (rejW > 0 ? "#f28b82" : "#81c995") + '" font-size="10.5" font-weight="700">' +
          esc(tallyTxt) + "</text>" +
          '<text x="12" y="53" fill="#9aa0a6" font-size="10">' +
          esc((tk.assigned_to ? "@" + tk.assigned_to : "unassigned") + " · Cycles " + (tk.coder_reject_cycles || 0) + "/3 · Coord " + (tk.coordinator_interventions || 0) + "/2") + "</text>" +
          "</g>";
      });
    }

    var rightMarkup = "";
    if (!verifierNodes.length) {
      rightMarkup =
        '<rect x="' + rightX + '" y="84" width="' + verCardW + '" height="72" rx="12" fill="#1f1f20" stroke="#5f6368" stroke-dasharray="5 4"/>' +
        '<text x="' + (rightX + verCardW / 2) + '" y="124" text-anchor="middle" fill="#9aa0a6" font-size="12">' +
        esc(t("noVerifiers")) + "</text>";
    } else {
      verifierNodes.forEach(function (vn, idx) {
        var y = 52 + idx * rowGap;
        verPos[vn.id] = { x: rightX, y: y, cx: rightX, cy: y + verCardH / 2, node: vn };
        var score = Number(vn.verifier_score) || 2;
        var modelLabel = formatModelTag(vn);
        var strokeCol = vn.role === "coordinator" ? "#a8c7fa" : (score >= 6 ? "#8ab4f8" : (score >= 4 ? "#81c995" : "#f9ab78"));
        rightMarkup +=
          '<g class="quorum-verifier-node" data-quorum-node="' + esc(vn.id) + '" tabindex="0" transform="translate(' + rightX + "," + y + ')">' +
          '<rect width="' + verCardW + '" height="' + verCardH + '" rx="12" fill="#1f1f20" stroke="' + strokeCol + '" stroke-width="1.6"/>' +
          '<text x="12" y="22" fill="#e3e3e3" font-size="12.5" font-weight="700">@' + esc(vn.id) + "</text>" +
          '<text x="12" y="40" fill="#9aa0a6" font-size="10.5">' + esc(modelLabel + " · " + (vn.status || "sleeping")) + "</text>" +
          '<rect x="' + (verCardW - 46) + '" y="12" width="36" height="22" rx="11" fill="#303134" stroke="' + strokeCol + '" stroke-width="1"/>' +
          '<text x="' + (verCardW - 28) + '" y="27" text-anchor="middle" fill="' + strokeCol + '" font-size="11.5" font-weight="700">+' + esc(score) + "</text>" +
          "</g>";
      });
    }

    var beamsMarkup = "";
    reviewTasks.forEach(function (tk) {
      var tp = taskPos[tk.id];
      if (!tp) return;
      var roundNo = Number(tk.review_round) || 1;
      var roundVerifs = (tk.verifications || []).filter(function (v) {
        return Number(v.review_round) === roundNo;
      });
      if (!roundVerifs.length && tk.reviewer_id) {
        roundVerifs = [{ verifier_id: tk.reviewer_id, verifier_score: (nodeById[tk.reviewer_id] && nodeById[tk.reviewer_id].verifier_score) || 2, verdict: "leased" }];
      }
      roundVerifs.forEach(function (v, bIdx) {
        var vp = verPos[v.verifier_id];
        if (!vp) return;
        var vNode = vp.node;
        var weight = Number(v.verifier_score || (vNode && vNode.verifier_score) || 2);
        var modelLabel = formatModelTag(vNode || { id: v.verifier_id });
        var verdict = v.verdict || "leased";
        var beamColor = VERDICT_COLORS[verdict] || "#8ab4f8";
        var isLeased = verdict === "leased";
        var x1 = tp.cx;
        var y1 = tp.cy;
        var x2 = vp.cx;
        var y2 = vp.cy;
        var cx1 = Math.round(x1 + (x2 - x1) * 0.42);
        var cx2 = Math.round(x1 + (x2 - x1) * 0.58);
        var mx = Math.round((x1 + x2) / 2);
        var my = Math.round((y1 + y2) / 2) + ((bIdx % 2 === 0 ? -1 : 1) * 8);
        var labelText = "+" + weight + " " + modelLabel;

        beamsMarkup +=
          '<path class="quorum-beam verdict-' + esc(verdict) + '" d="M ' + x1 + " " + y1 +
          " C " + cx1 + " " + y1 + ", " + cx2 + " " + y2 + ", " + x2 + " " + y2 +
          '" fill="none" stroke="' + beamColor + '" stroke-width="' + Math.max(2, Math.min(4.5, 1.5 + weight * 0.4)) + '"' +
          (isLeased ? ' stroke-dasharray="7 5"><animate attributeName="stroke-dashoffset" from="24" to="0" dur="1.1s" repeatCount="indefinite"/></path>' : "/>") +
          '<rect x="' + (mx - 46) + '" y="' + (my - 10) + '" width="92" height="20" rx="10" fill="#1f1f20" stroke="' + beamColor + '" stroke-width="1"/>' +
          '<text x="' + mx + '" y="' + (my + 4) + '" text-anchor="middle" fill="' + beamColor + '" font-size="10.5" font-weight="700">' +
          esc(labelText) + "</text>";
      });
    });

    var headers =
      '<text x="' + leftX + '" y="26" fill="#9aa0a6" font-size="11" letter-spacing="1.4">' + esc(t("reviewQueueTitle").toUpperCase()) + "</text>" +
      '<text x="' + (svgW / 2) + '" y="26" text-anchor="middle" fill="#9aa0a6" font-size="11" letter-spacing="1.4">' + esc(t("quorumGraphTitle").toUpperCase()) + "</text>" +
      '<text x="' + rightX + '" y="26" fill="#9aa0a6" font-size="11" letter-spacing="1.4">' + esc(t("verifierPoolTitle").toUpperCase()) + "</text>";

    return (
      '<svg id="quorum-graph-svg" class="topo-svg quorum-svg" viewBox="0 0 ' + svgW + " " + svgH + '" ' +
      'style="direction:ltr;unicode-bidi:isolate" role="img" aria-label="High Precision Quorum Graph" preserveAspectRatio="xMidYMid meet">' +
      headers + beamsMarkup + leftMarkup + rightMarkup +
      "</svg>"
    );
  }

  function renderHighPrecisionStudio(containerEl, state, ctx) {
    if (!containerEl) return;
    ctx = ctx || {};
    var esc = typeof ctx.escapeHtml === "function" ? ctx.escapeHtml : defaultEscapeHtml;
    var t = makeTranslator(ctx);

    var nodes = (state && state.nodes) || [];
    var tasks = (state && state.tasks) || [];
    var sizing = (state && state.swarm_sizing) || computeFallbackSizing(state);
    var verifiers = nodes.filter(function (n) { return n.role === "verifier"; });
    var focusTasks = tasks.filter(function (tk) {
      return tk.status === "review" ||
        (tk.vote_summary && (tk.vote_summary.awaiting_tie_break || tk.vote_summary.awaiting_coordinator_intervention)) ||
        (tk.status === "failed" && (tk.coordinator_interventions || 0) > 0);
    });

    var sizingHtml =
      '<div class="sizing-bar" id="hp-sizing-bar">' +
      '<div class="sizing-metrics">' +
      '<div class="tw-card"><span class="metric-label">' + esc(t("recCodersLabel")) + '</span><span class="tw-value mono">' + esc(sizing.online_coders + " / " + sizing.recommended_coders) + "</span></div>" +
      '<div class="tw-card"><span class="metric-label">' + esc(t("recVerifiersLabel")) + '</span><span class="tw-value mono">' + esc(sizing.online_verifiers + " / " + sizing.recommended_verifiers) + "</span></div>" +
      '<div class="tw-card"><span class="metric-label">' + esc(t("poolScoreLabel")) + '</span><span class="tw-value mono">' + esc(sizing.online_verifier_pool_score) + " pts</span></div>" +
      '<div class="tw-card"><span class="metric-label">' + esc(t("verifyDemandLabel")) + '</span><span class="tw-value mono">' + esc(sizing.pending_verify_demand) + " pts</span></div>" +
      "</div>" +
      (sizing.bottleneck_warning
        ? '<div class="sizing-warning" role="alert">' + esc(sizing.bottleneck_warning) + "</div>"
        : "") +
      "</div>";

    var presetsHtml =
      '<div class="node-actions">' +
      '<button type="button" class="btn btn-secondary btn-small" data-hp-spawn="neon">' + esc(t("spawnNeon")) + "</button>" +
      '<button type="button" class="btn btn-secondary btn-small" data-hp-spawn="hydrogen">' + esc(t("spawnHydrogen")) + "</button>" +
      '<button type="button" class="btn btn-secondary btn-small" data-hp-spawn="muse">' + esc(t("spawnMuse")) + "</button>" +
      "</div>";

    var poolHtml = verifiers.length
      ? '<div class="verifier-pool-grid">' + verifiers.map(function (vn) {
        var scoreVal = Number(vn.verifier_score) || 2;
        var modelVal = vn.model_name || "";
        return (
          '<article class="verifier-pool-card" data-verifier-card="' + esc(vn.id) + '">' +
          '<div class="node-top">' +
          '<span class="node-id mono">@' + esc(vn.id) + "</span>" +
          '<span class="tag tag-status-' + esc(vn.status) + '">' + esc(vn.status) + "</span>" +
          "</div>" +
          '<div class="node-tags">' +
          '<span class="tag">' + esc(vn.provider) + "/" + esc(vn.tier) + "</span>" +
          '<span class="tag mono">+' + esc(scoreVal) + " pts</span>" +
          '<span class="tag mono">' + esc((vn.active_slots || 0) + "/" + (vn.max_slots || 1)) + "</span>" +
          "</div>" +
          '<form class="inline-weight-form" data-weight-form="' + esc(vn.id) + '">' +
          '<label class="field-label"><span>' + esc(t("modelLabel")) + "</span>" +
          '<input type="text" class="hp-model-input" value="' + esc(modelVal) + '" placeholder="neon / hydrogen / muse" /></label>' +
          '<label class="field-label"><span>' + esc(t("scoreLabel")) + "</span>" +
          '<input type="number" class="hp-score-input" min="1" max="20" value="' + esc(scoreVal) + '" /></label>' +
          '<button type="submit" class="btn btn-primary btn-small">' + esc(t("saveWeightBtn")) + "</button>" +
          "</form>" +
          "</article>"
        );
      }).join("") + "</div>"
      : '<div class="empty-state">' + esc(t("noVerifiers")) + "</div>";

    var queueHtml = focusTasks.length
      ? '<div class="wave-cards">' + focusTasks.map(function (tk) {
        var vs = tk.vote_summary || {};
        var roundNo = Number(tk.review_round) || 1;
        var roundVerifs = (tk.verifications || []).filter(function (v) { return Number(v.review_round) === roundNo; });
        var votesList = (vs.votes && vs.votes.length) ? vs.votes : roundVerifs;
        var votesHtml = votesList.map(function (v) {
          var vCls = v.verdict === "reject" ? "vote-reject" : (v.verdict === "leased" ? "" : "vote-approve");
          return '<span class="vote-tally-badge ' + vCls + ' mono">@' + esc(v.verifier_id) +
            " +" + esc(v.verifier_score || 2) + " " + esc(v.verdict || "leased") + "</span>";
        }).join("");
        var tieBar = vs.awaiting_tie_break
          ? '<div class="tie-break-bar">' +
            '<span class="escalation-badge">' + esc(t("awaitingTieBreakLabel")) + "</span>" +
            '<button type="button" class="btn btn-primary btn-small" data-tie-task="' + esc(tk.id) + '" data-tie-verdict="done">' + esc(t("tieBreakDone")) + "</button>" +
            '<button type="button" class="btn btn-danger btn-small" data-tie-task="' + esc(tk.id) + '" data-tie-verdict="failed">' + esc(t("tieBreakFail")) + "</button>" +
            "</div>"
          : "";
        var metaLine =
          esc(t("quorumPts")) + " " + (tk.current_verify_score || 0) + "/" + (tk.required_verify_score || 2) + " pts · " +
          esc(t("passesLabel")) + " " + (tk.completed_verify_passes || 0) + "/" + (tk.min_verify_passes || 1) + " · " +
          esc(t("roundLabel")) + " " + roundNo + " · " +
          esc(t("coderCyclesLabel")) + " (" + (tk.coder_reject_cycles || 0) + "/3) · " +
          esc(t("coordHelpLabel")) + " (" + (tk.coordinator_interventions || 0) + "/2)";

        return (
          '<article class="task-card" data-hp-task="' + esc(tk.id) + '">' +
          '<div class="task-head"><span class="task-title">' + esc(tk.title) + "</span>" +
          '<span class="tag status-' + esc(tk.status) + '">' + esc(tk.status) + "</span></div>" +
          '<div class="quorum-meta-row mono">' + esc(metaLine) + "</div>" +
          '<div class="node-tags">' +
          '<span class="tag">' + esc(t("resolutionLabel") + ": " + (tk.resolution_mode || "normal")) + "</span>" +
          (vs.hard_gate_failed ? '<span class="escalation-badge">' + esc(t("hardGateFailLabel")) + "</span>" : "") +
          (vs.awaiting_coordinator_intervention ? '<span class="escalation-badge">' + esc(t("escalatedLabel")) + "</span>" : "") +
          votesHtml + "</div>" +
          tieBar +
          '<div class="node-actions">' +
          '<button type="button" class="btn btn-secondary btn-small" data-hp-inspect="' + esc(tk.id) + '">' + esc(t("inspectBtn")) + "</button>" +
          "</div></article>"
        );
      }).join("") + "</div>"
      : '<div class="empty-state">' + esc(t("noEscalations")) + "</div>";

    containerEl.innerHTML =
      '<div class="hp-studio-root">' +
      sizingHtml +
      '<div class="topo-stage quorum-stage">' + buildQuorumSvgMarkup(state, ctx) + "</div>" +
      '<div class="panel-head"><h3>' + esc(t("verifierPoolTitle")) + "</h3>" + presetsHtml + "</div>" +
      poolHtml +
      '<div class="panel-head"><h3>' + esc(t("reviewQueueTitle")) + "</h3></div>" +
      queueHtml +
      "</div>";

    var PRESETS = {
      neon: { provider: "antigravity", role: "verifier", tier: "high", model_name: "neon", verifier_score: 6 },
      hydrogen: { provider: "antigravity", role: "verifier", tier: "high", model_name: "hydrogen", verifier_score: 4 },
      muse: { provider: "muse", role: "verifier", tier: "fast", model_name: "muse", verifier_score: 2 },
    };

    wireEvents(containerEl, "[data-hp-spawn]", "click", function (el) {
      var key = el.getAttribute("data-hp-spawn");
      if (typeof ctx.onOpenAddAgent === "function" && PRESETS[key]) ctx.onOpenAddAgent(PRESETS[key]);
    });
    wireEvents(containerEl, "[data-weight-form]", "submit", function (form, evt) {
      evt.preventDefault();
      var nodeId = form.getAttribute("data-weight-form");
      var modelInput = form.querySelector(".hp-model-input");
      var scoreInput = form.querySelector(".hp-score-input");
      var modelVal = modelInput ? modelInput.value.trim() : "";
      var scoreRaw = scoreInput ? parseInt(scoreInput.value, 10) : NaN;
      var payload = { model_name: modelVal || null };
      if (!Number.isNaN(scoreRaw) && scoreRaw >= 1 && scoreRaw <= 20) {
        payload.verifier_score = scoreRaw;
      }
      if (typeof ctx.onUpdateNode === "function") ctx.onUpdateNode(nodeId, payload);
    });
    wireEvents(containerEl, "[data-tie-task]", "click", function (el) {
      var taskId = el.getAttribute("data-tie-task");
      var verdict = el.getAttribute("data-tie-verdict");
      if (typeof ctx.onTieBreak === "function") ctx.onTieBreak(taskId, verdict);
    });
    wireEvents(containerEl, "[data-hp-inspect]", "click", function (el) {
      if (typeof ctx.onInspectTask === "function") ctx.onInspectTask(el.getAttribute("data-hp-inspect"));
    });
    wireEvents(containerEl, "[data-quorum-task]", "click", function (el) {
      if (typeof ctx.onInspectTask === "function") ctx.onInspectTask(el.getAttribute("data-quorum-task"));
    });
    wireEvents(containerEl, "[data-quorum-node]", "click", function (el) {
      if (typeof ctx.onSelectNode === "function") ctx.onSelectNode(el.getAttribute("data-quorum-node"));
    });
  }

  var SwarmPipelineStudio = {
    I18N_PIPELINE: I18N_PIPELINE,
    buildTeamworkPipelineSvg: buildTeamworkPipelineSvg,
    renderTeamworkPipeline: renderTeamworkPipeline,
    buildQuorumSvgMarkup: buildQuorumSvgMarkup,
    renderHighPrecisionStudio: renderHighPrecisionStudio,
  };

  global.SwarmPipelineStudio = SwarmPipelineStudio;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = SwarmPipelineStudio;
  }
})(typeof window !== "undefined" ? window : globalThis);
