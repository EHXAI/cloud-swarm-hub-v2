/* Cloud Swarm Hub — Gemini Studio module (Wave 3A).
   Classic browser script: attaches window.SwarmGeminiStudio (alias
   window.SwarmGeminiUI) and exports via module.exports under Node.
   Zero external assets or URLs; system fonts and inline SVG only. */
(function (global) {
  "use strict";

  var I18N_STUDIO = {
    en: {
      composerPh: "Ask the swarm, or type / for commands…",
      cmdGoal: "Launch a goal", cmdTask: "Create a task",
      cmdSwarm: "Message the swarm / open SWARM", cmdTeamwork: "Post to TEAMWORK board",
      cmdMode: "Switch collaboration mode",
      cmdVideo: "Generate or edit a Cinema Studio video",
      cmdPolicy: "Set routing policy", cmdSwap: "Swap agent roles",
      cmdReconnect: "Reconnect live stream", cmdHelp: "Show commands",
      swarmTitle: "SWARM", teamworkTitle: "TEAMWORK", overviewTitle: "Overview",
      highPrecisionTitle: "High Precision", quorumLabel: "Quorum",
      passesLabel: "Passes", roundLabel: "Round", coderCyclesLabel: "Coder Cycles",
      coordHelpLabel: "Coord Help", resolutionLabel: "Resolution",
      verifierBreakdown: "Verifier breakdown", tieBreakDone: "Tie-Break: Approve",
      tieBreakFailed: "Tie-Break: Fail", awaitingTieBreak: "Awaiting coordinator tie-break",
      topologyTitle: "Live topology", inspectorTitle: "Agent inspector",
      presetsTitle: "Routing presets", telemetryTitle: "Fleet telemetry",
      quickSpawn: "Quick spawn", mentionBtn: "Mention", drainBtn: "Drain",
      removeBtn: "Remove", roleLabel: "Role", activeTasks: "Active tasks",
      kanbanPending: "Pending", kanbanActive: "Active",
      kanbanReview: "Review", kanbanDone: "Done",
      newTaskBtn: "+ New Task", taskDrawerTitle: "Task",
      approveBtn: "Approve", reviewBtn: "Request review",
      requeueBtn: "Re-queue", cancelBtn: "Cancel", bundleBtn: "Bundle",
      filterAll: "All", filterChat: "Chat", filterHandoffs: "Handoffs",
      filterQuestions: "Questions", filterSystem: "System",
      themeToggle: "Toggle theme", paletteTitle: "Command palette",
      palettePh: "Jump to a view, agent, policy…",
      toastSaved: "Saved", toastError: "Something went wrong",
      reconnectNow: "Reconnect now", addAgent: "Add agent",
      codersVerifiers: "Coders : Verifiers", noAgents: "No agents yet",
      noTasks: "No tasks", slotsLabel: "slots",
    },
    fa: {
      composerPh: "از تیم بپرسید یا برای فرمان‌ها / تایپ کنید…",
      cmdGoal: "ثبت هدف جدید", cmdTask: "ساخت تسک",
      cmdSwarm: "پیام به تیم / باز کردن SWARM", cmdTeamwork: "ارسال به بورد TEAMWORK",
      cmdMode: "تغییر حالت همکاری",
      cmdVideo: "ساخت یا ویرایش ویدیو در Cinema Studio",
      cmdPolicy: "تنظیم سیاست مسیریابی", cmdSwap: "تعویض نقش ایجنت‌ها",
      cmdReconnect: "اتصال مجدد جریان زنده", cmdHelp: "نمایش فرمان‌ها",
      swarmTitle: "SWARM", teamworkTitle: "TEAMWORK", overviewTitle: "نمای کلی",
      highPrecisionTitle: "دقت زیاد", quorumLabel: "امتیاز",
      passesLabel: "پاس", roundLabel: "دور", coderCyclesLabel: "چرخه‌های کدنویس",
      coordHelpLabel: "مداخله Coordinator", resolutionLabel: "نحوه حل",
      verifierBreakdown: "جزئیات بازرس‌ها", tieBreakDone: "رأی نهایی: تأیید",
      tieBreakFailed: "رأی نهایی: رد", awaitingTieBreak: "در انتظار رأی نهایی Coordinator",
      topologyTitle: "توپولوژی زنده", inspectorTitle: "بازرس ایجنت",
      presetsTitle: "پیش‌تنظیم‌های مسیریابی", telemetryTitle: "تله‌متری ناوگان",
      quickSpawn: "افزودن سریع", mentionBtn: "منشن", drainBtn: "تخلیه",
      removeBtn: "حذف", roleLabel: "نقش", activeTasks: "تسک‌های فعال",
      kanbanPending: "در انتظار", kanbanActive: "فعال",
      kanbanReview: "بازرسی", kanbanDone: "انجام‌شده",
      newTaskBtn: "+ تسک جدید", taskDrawerTitle: "تسک",
      approveBtn: "تأیید", reviewBtn: "درخواست بازرسی",
      requeueBtn: "بازگردانی به صف", cancelBtn: "لغو", bundleBtn: "بسته",
      filterAll: "همه", filterChat: "گفتگو", filterHandoffs: "تحویل‌ها",
      filterQuestions: "پرسش‌ها", filterSystem: "سیستم",
      themeToggle: "تغییر تم", paletteTitle: "پالت فرمان",
      palettePh: "پرش به نما، ایجنت، سیاست…",
      toastSaved: "ذخیره شد", toastError: "خطایی رخ داد",
      reconnectNow: "اتصال مجدد", addAgent: "افزودن ایجنت",
      codersVerifiers: "کدنویس : بازرس", noAgents: "هنوز ایجنتی نیست",
      noTasks: "تسکی نیست", slotsLabel: "اسلات",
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

  var POLICIES = ["save_ag", "balanced", "all_hands"];
  var SLASH_COMMANDS = [
    { cmd: "/goal", usage: "/goal <title> | <desc>", descKey: "cmdGoal" },
    { cmd: "/task", usage: "/task <title> | <owned_paths_csv> | <desc>", descKey: "cmdTask" },
    { cmd: "/mode", usage: "/mode swarm|teamwork|high_precision", descKey: "cmdMode" },
    { cmd: "/video", usage: "/video <prompt> | <dur_s> | <aspect> | <standard|pro|ultra> | [zero|economy|balanced|cinematic]", descKey: "cmdVideo" },
    { cmd: "/policy", usage: "/policy save_ag|balanced|all_hands", descKey: "cmdPolicy" },
    { cmd: "/swap", usage: "/swap <node_a> <node_b>", descKey: "cmdSwap" },
    { cmd: "/reconnect", usage: "/reconnect", descKey: "cmdReconnect" },
    { cmd: "/help", usage: "/help", descKey: "cmdHelp" },
  ];

  function splitPiped(rest) {
    if (rest.indexOf("::") !== -1) return rest.split("::").map(function (s) { return s.trim(); });
    return rest.split("|").map(function (s) { return s.trim(); });
  }

  function parseSlashCommand(input, activeView) {
    var text = String(input == null ? "" : input).trim();
    if (!text) return { kind: "noop" };
    if (text[0] !== "/") {
      if (activeView === "swarm" && text.indexOf("@") === -1) {
        return { kind: "message", view: "swarm", text: "@coordinator " + text };
      }
      return { kind: "message", view: activeView || "overview", text: text };
    }
    var match = text.match(/^\/(\S+)\s*([\s\S]*)$/);
    var cmd = match[1].toLowerCase();
    var rest = (match[2] || "").trim();
    switch (cmd) {
      case "goal": {
        if (!rest) return { kind: "noop", reason: "empty_goal" };
        var g = splitPiped(rest);
        return { kind: "goal", title: g[0], description: g.slice(1).join(" | ") };
      }
      case "task": {
        if (!rest) return { kind: "noop", reason: "empty_task" };
        var parts = rest.split("|").map(function (s) { return s.trim(); });
        return {
          kind: "task", title: parts[0],
          owned_paths: (parts[1] || "").split(",").map(function (s) { return s.trim(); }).filter(Boolean),
          description: parts.slice(2).join(" | "),
        };
      }
      case "swarm":
        if (!rest) return { kind: "mode", mode: "swarm", view: "swarm" };
        return { kind: "message", view: "swarm", text: rest };
      case "teamwork":
        if (!rest) return { kind: "mode", mode: "teamwork", view: "teamwork" };
        return { kind: "message", view: "teamwork", text: rest };
      case "high_precision":
      case "precision":
        if (!rest) return { kind: "mode", mode: "high_precision", view: "high_precision" };
        return { kind: "message", view: "high_precision", text: rest };
      case "cinema":
        if (!rest) return { kind: "view", view: "cinema" };
        return { kind: "video_generate", prompt: rest, duration_sec: 15, aspect_ratio: "16:9", quality_tier: "pro" };
      case "video": {
        if (!rest) return { kind: "view", view: "cinema" };
        if (/^edit\s+/i.test(rest)) {
          var editBody = rest.replace(/^edit\s+/i, "").trim();
          var ep = splitPiped(editBody);
          var range = (ep[1] || "0-4").match(/^(\d+(?:\.\d+)?)\s*[-:]\s*(\d+(?:\.\d+)?)$/);
          var startSec = range ? Number(range[1]) : 0;
          var endSec = range ? Number(range[2]) : 4;
          if (!ep[0] || !ep[2] || endSec <= startSec) return { kind: "noop", reason: "invalid_video_edit" };
          var validLayers = ["auto", "subtitle", "price_text", "overlay", "color_mask", "generative"];
          var lastToken = ep.length >= 4 ? String(ep[ep.length - 1] || "").toLowerCase() : "";
          var hasLayer = lastToken && validLayers.indexOf(lastToken) !== -1;
          var editRes = {
            kind: "video_edit",
            project_id: ep[0],
            start_sec: startSec,
            end_sec: endSec,
            instruction: hasLayer ? ep.slice(2, -1).join(" | ") : ep.slice(2).join(" | "),
          };
          if (hasLayer) editRes.edit_layer = lastToken;
          return editRes;
        }
        var vp = splitPiped(rest);
        var durVal = vp[1] ? Number(String(vp[1]).replace(/s$/i, "")) : 15;
        var aspectVal = ["16:9", "9:16", "1:1"].indexOf(vp[2]) !== -1 ? vp[2] : "16:9";
        var tierRaw = (vp[3] || "pro").toLowerCase();
        var tierVal = ["standard", "pro", "ultra"].indexOf(tierRaw) !== -1 ? tierRaw : "pro";
        var genRes = {
          kind: "video_generate",
          prompt: vp[0],
          duration_sec: Number.isFinite(durVal) && durVal >= 2 ? durVal : 15,
          aspect_ratio: aspectVal,
          quality_tier: tierVal,
        };
        if (vp[4]) {
          var budgetRaw = String(vp[4]).toLowerCase();
          if (["zero", "economy", "balanced", "cinematic"].indexOf(budgetRaw) !== -1) {
            genRes.generation_budget = budgetRaw;
          }
        }
        return genRes;
      }
      case "mode": {
        var modeName = rest.split(/\s+/)[0];
        if (["swarm", "teamwork", "high_precision"].indexOf(modeName) === -1) {
          return { kind: "noop", reason: "invalid_mode" };
        }
        return { kind: "mode", mode: modeName, view: modeName };
      }
      case "policy": {
        var policy = rest.split(/\s+/)[0];
        if (POLICIES.indexOf(policy) === -1) return { kind: "noop", reason: "invalid_policy" };
        return { kind: "policy", policy: policy };
      }
      case "swap": {
        var nodes = rest.split(/\s+/).filter(Boolean);
        if (nodes.length < 2) return { kind: "noop", reason: "swap_needs_two_nodes" };
        return { kind: "swap", node_a: nodes[0], node_b: nodes[1] };
      }
      case "reconnect":
        return { kind: "reconnect" };
      case "help":
        return { kind: "noop", reason: "help", suggestions: getSlashSuggestions("") };
      default:
        return { kind: "noop", reason: "unknown_command", command: cmd };
    }
  }

  function getSlashSuggestions(query) {
    var q = String(query == null ? "" : query).trim().toLowerCase().replace(/^\//, "");
    return SLASH_COMMANDS.filter(function (c) {
      return !q || c.cmd.slice(1).indexOf(q) === 0;
    }).map(function (c) { return { cmd: c.cmd, usage: c.usage, descKey: c.descKey }; });
  }

  function getMentionSuggestions(query, nodes) {
    var q = String(query == null ? "" : query).trim().toLowerCase().replace(/^@/, "");
    var ids = (nodes || []).map(function (n) { return typeof n === "string" ? n : n && n.id; })
      .filter(Boolean);
    var all = ["@coordinator", "@verifier", "@all"].concat(ids.map(function (id) { return "@" + id; }));
    var seen = {};
    return all.filter(function (m) {
      if (seen[m]) return false;
      seen[m] = true;
      return !q || m.slice(1).toLowerCase().indexOf(q) !== -1;
    });
  }

  function renderMarkdownLite(text, escapeHtml) {
    var html = esc(escapeHtml, text == null ? "" : text);
    html = html.replace(/`([^`]+)`/g, '<code class="inline-code">$1</code>');
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/@([A-Za-z0-9][A-Za-z0-9._-]*)/g,
      '<span class="mention">@$1</span>');
    return html;
  }

  function showToast(message, kind, durationMs) {
    if (typeof document === "undefined") return null;
    var stack = document.getElementById("toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.id = "toast-stack";
      stack.className = "toast-stack";
      document.body.appendChild(stack);
    }
    var toast = document.createElement("div");
    toast.className = "toast toast-" + (kind || "info");
    toast.setAttribute("role", "status");
    toast.textContent = String(message == null ? "" : message);
    stack.appendChild(toast);
    setTimeout(function () { toast.remove(); }, durationMs || 3200);
    return toast;
  }

  var PROVIDER_COLORS = {
    antigravity: "#8ab4f8", muse: "#f9ab78", claude: "#e8a2c0",
    gemini: "#81c995", gpt: "#a8c7fa", custom: "#c4c7c5",
  };
  var STATUS_COLORS = {
    working: "#34a853", sleeping: "#9aa0a6", offline: "#5f6368",
    draining: "#f9ab00", quota_exhausted: "#d93025", online: "#34a853",
  };
  var LANES = [
    { role: "coordinator", y: 56 },
    { role: "coder", y: 160 },
    { role: "verifier", y: 264 },
  ];

  function lanePositions(nodes) {
    var pos = {};
    LANES.forEach(function (lane) {
      var members = nodes.filter(function (n) { return n.role === lane.role; });
      members.forEach(function (n, i) {
        pos[n.id] = { x: Math.round(((i + 1) * 860) / (members.length + 1)), y: lane.y, node: n };
      });
    });
    return pos;
  }

  function buildSwarmSvgMarkup(state, selectedNodeId, escapeHtml) {
    var nodes = (state && state.nodes) || [];
    var tasks = (state && state.tasks) || [];
    var pos = lanePositions(nodes);
    var coordinators = nodes.filter(function (n) { return n.role === "coordinator"; });
    var coders = nodes.filter(function (n) { return n.role === "coder"; });
    var verifiers = nodes.filter(function (n) { return n.role === "verifier"; });
    var activeCoderIds = {};
    tasks.forEach(function (task) {
      if (["assigned", "in_progress"].indexOf(task.status) !== -1 && task.assigned_to) {
        activeCoderIds[task.assigned_to] = true;
      }
    });
    var hasReview = tasks.some(function (task) { return task.status === "review"; });

    function edge(from, to, active) {
      var a = pos[from.id], b = pos[to.id];
      if (!a || !b) return "";
      var midY = Math.round((a.y + b.y) / 2);
      return '<path class="topo-edge' + (active ? " active" : "") + '" d="M ' + a.x + " " + (a.y + 24) +
        " C " + a.x + " " + midY + ", " + b.x + " " + midY + ", " + b.x + " " + (b.y - 24) +
        '" fill="none" stroke="' + (active ? "#8ab4f8" : "#5f6368") +
        '" stroke-width="' + (active ? 2.5 : 1.2) + '"' +
        (active ? ' stroke-dasharray="6 4"><animate attributeName="stroke-dashoffset" from="20" to="0" dur="1.2s" repeatCount="indefinite"/></path>' : "/>");
    }

    var edges = "";
    coordinators.forEach(function (coord) {
      coders.forEach(function (coder) {
        var active = Boolean(activeCoderIds[coder.id] || coder.active_slots > 0);
        edges += edge(coord, coder, active);
      });
    });
    coders.forEach(function (coder) {
      verifiers.forEach(function (verifier) {
        edges += edge(coder, verifier, hasReview);
      });
    });

    var laneLabels = LANES.map(function (lane) {
      return '<text class="topo-lane-label" x="12" y="' + (lane.y + 4) +
        '" fill="#9aa0a6" font-size="11" letter-spacing="2">' +
        esc(escapeHtml, lane.role.toUpperCase()) + "</text>";
    }).join("");

    var nodeMarkup = nodes.filter(function (n) { return pos[n.id]; }).map(function (n) {
      var p = pos[n.id];
      var color = PROVIDER_COLORS[n.provider] || PROVIDER_COLORS.custom;
      var statusColor = STATUS_COLORS[n.status] || "#9aa0a6";
      var maxSlots = Math.max(1, n.max_slots || 1);
      var fillW = Math.round(120 * Math.min(1, (n.active_slots || 0) / maxSlots));
      var selected = n.id === selectedNodeId;
      return '<g class="topo-node' + (selected ? " selected" : "") +
        '" data-topo-node="' + esc(escapeHtml, n.id) + '" transform="translate(' + p.x + "," + p.y + ')"' +
        (n.status === "offline" ? ' opacity="0.45"' : "") + ">" +
        '<rect x="-75" y="-24" width="150" height="48" rx="12" fill="#1f1f20" stroke="' +
        (selected ? "#8ab4f8" : color) + '" stroke-width="' + (selected ? 2.5 : 1.4) + '"/>' +
        '<circle cx="-60" cy="-8" r="5" fill="' + statusColor + '"/>' +
        '<text x="-48" y="-4" fill="#e3e3e3" font-size="13" font-weight="600">' +
        esc(escapeHtml, n.id) + "</text>" +
        '<text x="-60" y="12" fill="#9aa0a6" font-size="10.5">' +
        esc(escapeHtml, (n.provider || "") + "/" + (n.tier || "") + " · " + (n.status || "")) + "</text>" +
        '<rect x="-60" y="17" width="120" height="4" rx="2" fill="#3c4043"/>' +
        '<rect class="topo-slot-fill" x="-60" y="17" width="' + fillW + '" height="4" rx="2" fill="' + color + '"/>' +
        "</g>";
    }).join("");

    return '<svg class="topo-svg" viewBox="0 0 860 320" role="img" ' +
      'aria-label="SWARM topology" preserveAspectRatio="xMidYMid meet">' +
      laneLabels + edges + nodeMarkup + "</svg>";
  }

  function wire(containerEl, selector, event, handler) {
    if (!containerEl || typeof containerEl.querySelectorAll !== "function") return;
    containerEl.querySelectorAll(selector).forEach(function (el) {
      el.addEventListener(event, function () { handler(el); });
    });
  }

  function renderSwarmStudio(containerEl, state, ctx) {
    if (!containerEl) return;
    ctx = ctx || {};
    var t = typeof ctx.t === "function" ? ctx.t : function (k) { return I18N_STUDIO.en[k] || k; };
    var escapeHtml = ctx.escapeHtml;
    var nodes = (state && state.nodes) || [];
    var tasks = (state && state.tasks) || [];
    var selected = nodes.find(function (n) { return n.id === ctx.selectedNodeId; }) ||
      nodes.find(function (n) { return n.role === "coordinator"; }) || nodes[0];
    var policy = ctx.policy || (state && state.routing_policy) || "save_ag";

    var inspector = "";
    if (selected) {
      var mine = tasks.filter(function (task) {
        return task.assigned_to === selected.id &&
          ["assigned", "in_progress", "review"].indexOf(task.status) !== -1;
      });
      var roleOptions = ["coordinator", "coder", "verifier"].map(function (r) {
        return '<option value="' + r + '"' + (selected.role === r ? " selected" : "") + ">" + r + "</option>";
      }).join("");
      inspector = '<div class="topo-inspector" id="swarm-agent-inspector">' +
        "<h3>" + esc(escapeHtml, t("inspectorTitle")) + ": " + esc(escapeHtml, selected.id) + "</h3>" +
        '<div class="node-tags"><span class="tag">' + esc(escapeHtml, selected.provider) + "/" +
        esc(escapeHtml, selected.tier) + '</span><span class="tag">' + esc(escapeHtml, selected.status) +
        '</span><span class="tag mono">' + esc(escapeHtml, t("slotsLabel")) + " " +
        (selected.active_slots || 0) + "/" + (selected.max_slots || 1) + "</span></div>" +
        '<label class="field-label">' + esc(escapeHtml, t("roleLabel")) +
        ' <select class="inspector-role" data-node="' + esc(escapeHtml, selected.id) + '">' + roleOptions + "</select></label>" +
        "<h4>" + esc(escapeHtml, t("activeTasks")) + " (" + mine.length + ")</h4>" +
        (mine.length ? "<ul>" + mine.map(function (task) {
          return "<li>" + esc(escapeHtml, task.title) + ' <span class="tag">' + esc(escapeHtml, task.status) + "</span></li>";
        }).join("") + "</ul>" : '<div class="empty-state">' + esc(escapeHtml, t("noTasks")) + "</div>") +
        '<div class="node-actions">' +
        '<button type="button" class="btn btn-secondary btn-small" data-inspector-action="mention" data-node="' + esc(escapeHtml, selected.id) + '">' + esc(escapeHtml, t("mentionBtn")) + "</button>" +
        '<button type="button" class="btn btn-secondary btn-small" data-inspector-action="drain" data-node="' + esc(escapeHtml, selected.id) + '">' + esc(escapeHtml, t("drainBtn")) + "</button>" +
        '<button type="button" class="btn btn-danger btn-small" data-inspector-action="remove" data-node="' + esc(escapeHtml, selected.id) + '">' + esc(escapeHtml, t("removeBtn")) + "</button>" +
        "</div></div>";
    }

    var presets = POLICIES.map(function (p) {
      return '<button type="button" class="preset-card' + (p === policy ? " active" : "") +
        '" data-preset-policy="' + p + '">' + p + "</button>";
    }).join("");

    var byProvider = {};
    nodes.forEach(function (n) { byProvider[n.provider] = (byProvider[n.provider] || 0) + 1; });
    var providerBars = Object.keys(byProvider).sort().map(function (provider) {
      var pct = nodes.length ? Math.round((byProvider[provider] / nodes.length) * 100) : 0;
      return '<div class="provider-bar"><span>' + esc(escapeHtml, provider) + '</span>' +
        '<div class="slot-bar"><div class="slot-fill" style="width:' + pct + '%"></div></div>' +
        '<span class="mono">' + byProvider[provider] + "</span></div>";
    }).join("");
    var coderCount = nodes.filter(function (n) { return n.role === "coder"; }).length;
    var verifierCount = nodes.filter(function (n) { return n.role === "verifier"; }).length;
    var spawns = [
      { provider: "muse", role: "coder", tier: "fast", label: "+ Muse Coder" },
      { provider: "antigravity", role: "coder", tier: "high", label: "+ Antigravity Coder" },
      { provider: "antigravity", role: "verifier", tier: "high", label: "+ Verifier" },
    ].map(function (s) {
      return '<button type="button" class="btn btn-secondary btn-small" data-spawn-provider="' + s.provider +
        '" data-spawn-role="' + s.role + '" data-spawn-tier="' + s.tier + '">' + esc(escapeHtml, s.label) + "</button>";
    }).join("");

    containerEl.innerHTML =
      '<div class="swarm-header"><h2>' + esc(escapeHtml, t("swarmTitle")) + "</h2></div>" +
      '<div class="swarm-topo-grid"><div class="topo-stage" id="swarm-topology-stage">' +
      buildSwarmSvgMarkup(state, selected && selected.id, escapeHtml) + "</div>" + inspector + "</div>" +
      "<h3>" + esc(escapeHtml, t("presetsTitle")) + '</h3><div class="preset-grid">' + presets + "</div>" +
      "<h3>" + esc(escapeHtml, t("telemetryTitle")) + '</h3><div class="telemetry-grid">' + providerBars +
      '<div class="provider-bar"><span>' + esc(escapeHtml, t("codersVerifiers")) + '</span><span class="mono">' +
      coderCount + " : " + verifierCount + "</span></div></div>" +
      '<div class="node-actions"><span class="muted">' + esc(escapeHtml, t("quickSpawn")) + "</span>" + spawns + "</div>";

    wire(containerEl, "[data-topo-node]", "click", function (el) {
      if (ctx.onSelectNode) ctx.onSelectNode(el.getAttribute("data-topo-node"));
    });
    wire(containerEl, "[data-preset-policy]", "click", function (el) {
      if (ctx.onPolicyChange) ctx.onPolicyChange(el.getAttribute("data-preset-policy"));
    });
    wire(containerEl, "[data-spawn-provider]", "click", function (el) {
      if (ctx.onOpenAddAgent) ctx.onOpenAddAgent({
        provider: el.getAttribute("data-spawn-provider"),
        role: el.getAttribute("data-spawn-role"),
        tier: el.getAttribute("data-spawn-tier"),
      });
    });
    wire(containerEl, "[data-inspector-action]", "click", function (el) {
      var action = el.getAttribute("data-inspector-action");
      var nodeId = el.getAttribute("data-node");
      if (action === "mention" && ctx.onMentionAgent) ctx.onMentionAgent(nodeId);
      if (action === "drain" && ctx.onDrainNode) ctx.onDrainNode(nodeId);
      if (action === "remove" && ctx.onRemoveNode) ctx.onRemoveNode(nodeId);
    });
    wire(containerEl, ".inspector-role", "change", function (el) {
      if (ctx.onRoleChange) ctx.onRoleChange(el.getAttribute("data-node"), el.value);
    });
  }

  function groupTasksKanban(tasks) {
    var groups = { pending: [], active: [], review: [], done: [] };
    (tasks || []).forEach(function (task) {
      if (task.status === "pending") groups.pending.push(task);
      else if (task.status === "assigned" || task.status === "in_progress") groups.active.push(task);
      else if (task.status === "review") groups.review.push(task);
      else if (task.status === "done" || task.status === "failed") groups.done.push(task);
      else groups.pending.push(task);
    });
    return groups;
  }

  function renderTeamworkKanban(containerEl, state, ctx) {
    if (!containerEl) return;
    ctx = ctx || {};
    var t = typeof ctx.t === "function" ? ctx.t : function (k) { return I18N_STUDIO.en[k] || k; };
    var escapeHtml = ctx.escapeHtml;
    var groups = groupTasksKanban((state && state.tasks) || []);
    var columns = [
      ["pending", t("kanbanPending")], ["active", t("kanbanActive")],
      ["review", t("kanbanReview")], ["done", t("kanbanDone")],
    ];
    containerEl.innerHTML =
      '<div class="teamwork-header"><h2>' + esc(escapeHtml, t("teamworkTitle")) + "</h2>" +
      '<button type="button" class="btn btn-primary btn-small" data-action="new-task">' +
      esc(escapeHtml, t("newTaskBtn")) + "</button></div>" +
      '<div class="kanban-board">' + columns.map(function (col) {
        var cards = groups[col[0]].map(function (task) {
          return '<article class="task-card clickable" data-task-id="' + esc(escapeHtml, task.id) +
            '" tabindex="0"><div class="task-card-title">' + esc(escapeHtml, task.title) + "</div>" +
            '<div class="node-tags"><span class="tag status-' + esc(escapeHtml, task.status) + '">' +
            esc(escapeHtml, task.status) + '</span><span class="tag mono">W' + esc(escapeHtml, task.wave) + "</span>" +
            (task.assigned_to ? '<span class="tag">@' + esc(escapeHtml, task.assigned_to) + "</span>" : "") +
            "</div></article>";
        }).join("");
        return '<section class="kanban-col"><h3 class="kanban-col-head">' + esc(escapeHtml, col[1]) +
          ' <span class="mono">(' + groups[col[0]].length + ')</span></h3><div class="wave-cards">' +
          (cards || '<div class="empty-state">' + esc(escapeHtml, t("noTasks")) + "</div>") + "</div></section>";
      }).join("") + "</div>" +
      '<div class="task-drawer-backdrop hidden"><aside class="task-drawer" id="task-drawer"></aside></div>';

    wire(containerEl, "[data-task-id]", "click", function (el) {
      if (ctx.onInspectTask) ctx.onInspectTask(el.getAttribute("data-task-id"));
    });
    wire(containerEl, '[data-action="new-task"]', "click", function () {
      if (ctx.onNewTask) ctx.onNewTask();
    });
  }

  function renderTaskDrawer(drawerEl, task, state, ctx) {
    if (!drawerEl) return;
    ctx = ctx || {};
    var t = typeof ctx.t === "function" ? ctx.t : function (k) { return I18N_STUDIO.en[k] || k; };
    var escapeHtml = ctx.escapeHtml;
    if (!task) { drawerEl.innerHTML = ""; return; }
    var voteSummary = task.vote_summary || {};
    var quorumLine =
      t("quorumLabel") + " " + (task.current_verify_score || 0) + "/" +
      (task.required_verify_score == null ? 2 : task.required_verify_score) + " pts · " +
      t("passesLabel") + " " + (task.completed_verify_passes || 0) + "/" +
      (task.min_verify_passes == null ? 1 : task.min_verify_passes) + " · " +
      t("roundLabel") + " " + (task.review_round || 1) + " · " +
      t("coderCyclesLabel") + " " + (task.coder_reject_cycles || 0) + "/3 · " +
      t("coordHelpLabel") + " " + (task.coordinator_interventions || 0) + "/2";
    var verifRows = (task.verifications && task.verifications.length)
      ? task.verifications
      : (voteSummary.votes || []);
    var breakdown = verifRows.length
      ? '<div class="verifier-breakdown"><h4>' + esc(escapeHtml, t("verifierBreakdown")) + "</h4><ul>" +
        verifRows.map(function (v) {
          return "<li>@" + esc(escapeHtml, v.verifier_id) +
            ' <span class="tag mono">+' + esc(escapeHtml, v.verifier_score) + "</span>" +
            ' <span class="tag">' + esc(escapeHtml, v.verdict) + "</span>" +
            (v.severity && v.severity !== "none"
              ? ' <span class="tag">' + esc(escapeHtml, v.severity) + "</span>" : "") +
            (v.notes ? ' <span class="muted">' + esc(escapeHtml, v.notes) + "</span>" : "") +
            "</li>";
        }).join("") + "</ul></div>"
      : "";
    var tieBreak = voteSummary.awaiting_tie_break
      ? '<div class="tie-break-actions"><span class="tag">' +
        esc(escapeHtml, t("awaitingTieBreak")) + "</span>" +
        '<button type="button" class="btn btn-primary btn-small" data-task-action="tie_break_done">' +
        esc(escapeHtml, t("tieBreakDone")) + "</button>" +
        '<button type="button" class="btn btn-danger btn-small" data-task-action="tie_break_failed">' +
        esc(escapeHtml, t("tieBreakFailed")) + "</button></div>"
      : "";
    var actions = [
      ["approve", t("approveBtn")], ["review", t("reviewBtn")],
      ["requeue", t("requeueBtn")], ["cancel", t("cancelBtn")],
      ["bundle", t("bundleBtn")],
    ].map(function (a) {
      return '<button type="button" class="btn btn-secondary btn-small" data-task-action="' + a[0] + '">' +
        esc(escapeHtml, a[1]) + "</button>";
    }).join("");
    drawerEl.innerHTML =
      '<div class="panel-head"><h3>' + esc(escapeHtml, t("taskDrawerTitle")) + ": " +
      esc(escapeHtml, task.title) + '</h3><span class="tag status-' + esc(escapeHtml, task.status) + '">' +
      esc(escapeHtml, task.status) + "</span></div>" +
      '<p class="task-desc">' + renderMarkdownLite(task.description || "", escapeHtml) + "</p>" +
      '<div class="node-tags"><span class="tag mono">W' + esc(escapeHtml, task.wave) + "</span>" +
      (task.assigned_to ? '<span class="tag">@' + esc(escapeHtml, task.assigned_to) + "</span>" : "") +
      (task.reviewer_id ? '<span class="tag">@' + esc(escapeHtml, task.reviewer_id) + "</span>" : "") + "</div>" +
      '<div class="mono muted">' + (task.owned_paths || []).map(function (p) {
        return esc(escapeHtml, p);
      }).join(", ") + "</div>" +
      (task.acceptance_criteria
        ? '<p class="muted">' + renderMarkdownLite(task.acceptance_criteria, escapeHtml) + "</p>" : "") +
      '<div class="quorum-telemetry mono">' + esc(escapeHtml, quorumLine) +
      ' <span class="tag">' + esc(escapeHtml, t("resolutionLabel")) + ": " +
      esc(escapeHtml, task.resolution_mode || "normal") + "</span></div>" +
      breakdown + tieBreak +
      '<div class="node-actions">' + actions + "</div>";
    wire(drawerEl, "[data-task-action]", "click", function (el) {
      var action = el.getAttribute("data-task-action");
      if (action === "bundle" && ctx.onOpenBundle) ctx.onOpenBundle(task.bundle_id || task.id);
      else if (ctx.onTaskAction) ctx.onTaskAction(action, task);
    });
  }

  function renderQuickMentions(barEl, nodes, onInsert) {
    if (!barEl) return;
    var mentions = getMentionSuggestions("", nodes || []);
    barEl.innerHTML = mentions.map(function (m) {
      return '<button type="button" class="mention-chip" data-mention="' +
        defaultEscapeHtml(m) + '">' + defaultEscapeHtml(m) + "</button>";
    }).join("");
    wire(barEl, "[data-mention]", "click", function (el) {
      if (typeof onInsert === "function") onInsert(el.getAttribute("data-mention") + " ");
    });
  }

  function renderCommandPalette(paletteEl, query, state, ctx) {
    if (!paletteEl) return;
    ctx = ctx || {};
    var t = typeof ctx.t === "function" ? ctx.t : function (k) { return I18N_STUDIO.en[k] || k; };
    var escapeHtml = ctx.escapeHtml;
    var q = String(query == null ? "" : query).trim().toLowerCase();
    var items = [
      { action: "view", value: "overview", label: t("overviewTitle") },
      { action: "view", value: "swarm", label: t("swarmTitle") },
      { action: "view", value: "teamwork", label: t("teamworkTitle") },
      { action: "view", value: "high_precision", label: t("highPrecisionTitle") + " · دقت زیاد (high_precision)" },
      { action: "reconnect", value: "", label: t("reconnectNow") },
      { action: "add-agent", value: "", label: t("addAgent") },
    ];
    POLICIES.forEach(function (p) { items.push({ action: "policy", value: p, label: "/policy " + p }); });
    ((state && state.nodes) || []).forEach(function (n) {
      items.push({ action: "agent", value: n.id, label: "@" + n.id + " (" + n.role + ")" });
    });
    getSlashSuggestions(q).forEach(function (s) {
      items.push({ action: "slash", value: s.cmd, label: s.usage });
    });
    var seen = {};
    var visible = items.filter(function (item) {
      var key = item.action + ":" + item.value + ":" + item.label;
      if (seen[key]) return false;
      seen[key] = true;
      return !q || item.label.toLowerCase().indexOf(q) !== -1 ||
        item.value.toLowerCase().indexOf(q) !== -1;
    });
    paletteEl.innerHTML =
      '<div class="palette-head">' + esc(escapeHtml, t("paletteTitle")) + "</div>" +
      visible.map(function (item) {
        return '<button type="button" class="palette-item" data-palette-action="' + item.action +
          '" data-palette-value="' + esc(escapeHtml, item.value) + '">' +
          esc(escapeHtml, item.label) + "</button>";
      }).join("");
    wire(paletteEl, "[data-palette-action]", "click", function (el) {
      var action = el.getAttribute("data-palette-action");
      var value = el.getAttribute("data-palette-value");
      if (action === "view" && ctx.onSwitchMode) ctx.onSwitchMode(value);
      else if (action === "agent" && ctx.onSelectNode) ctx.onSelectNode(value);
      else if (action === "policy" && ctx.onPolicyChange) ctx.onPolicyChange(value);
      else if (action === "reconnect" && ctx.onReconnect) ctx.onReconnect();
      else if (action === "add-agent" && ctx.onOpenAddAgent) ctx.onOpenAddAgent({});
      else if (action === "slash" && ctx.onSlashCommand) ctx.onSlashCommand(value);
    });
  }

  var SwarmGeminiStudio = {
    I18N_STUDIO: I18N_STUDIO,
    I18N_EXT: I18N_STUDIO,
    parseSlashCommand: parseSlashCommand,
    getSlashSuggestions: getSlashSuggestions,
    getMentionSuggestions: getMentionSuggestions,
    renderMarkdownLite: renderMarkdownLite,
    showToast: showToast,
    buildSwarmSvgMarkup: buildSwarmSvgMarkup,
    renderSwarmStudio: renderSwarmStudio,
    groupTasksKanban: groupTasksKanban,
    renderTeamworkKanban: renderTeamworkKanban,
    renderTaskDrawer: renderTaskDrawer,
    renderQuickMentions: renderQuickMentions,
    renderCommandPalette: renderCommandPalette,
  };

  global.SwarmGeminiStudio = SwarmGeminiStudio;
  global.SwarmGeminiUI = SwarmGeminiStudio;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = SwarmGeminiStudio;
  }
})(typeof window !== "undefined" ? window : globalThis);
