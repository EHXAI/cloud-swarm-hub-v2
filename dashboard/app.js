/* Cloud Swarm Hub — Bilingual (EN / FA) Gemini-Inspired Live Studio Controller */
(() => {
  const STORAGE_KEY = "cloud_swarm_api_token";
  const LANG_KEY = "cloud_swarm_lang";
  const THEME_KEY = "cloud_swarm_theme";
  const BOARD_MODE_KEY = "cloud_swarm_board_mode";
  let token = localStorage.getItem(STORAGE_KEY) || "";
  let lang = localStorage.getItem(LANG_KEY) || "en";
  let theme = localStorage.getItem(THEME_KEY) || "auto";
  let boardMode = localStorage.getItem(BOARD_MODE_KEY) || "waves";
  let currentState = null;
  let taskFilter = "all";
  let msgFilter = "all";
  let selectedSwarmNodeId = null;
  let activeDrawerTaskId = null;
  let ws = null;
  let reconnectTimer = null;
  // WebSocket reconnect state. Invariant: at most one live socket and one
  // reconnect timer exist at any time; events from a stale (replaced) socket
  // are ignored via the generation/identity guard in connectWebSocket().
  let wsGeneration = 0;
  let reconnectAttempt = 0;
  let heartbeatTimer = null;
  let watchdogTimer = null;
  let connectTimer = null;
  let wsAuthFailed = false;
  const WS_FIRST_RETRY_MS = 500;
  const WS_MAX_RETRY_MS = 15000;
  const WS_HEARTBEAT_MS = 20000;
  const WS_WATCHDOG_MS = 35000;
  const WS_CONNECT_TIMEOUT_MS = 8000;
  let lastWsOnline = false;
  let lastWsKey = "wsOffline";
  let lastPingSentAt = 0;
  let lastLatencyMs = null;
  let fallbackMode = "ws";
  let fallbackActive = false;
  let rosterSearch = "";
  let rosterRole = "all";
  let rosterProvider = "all";
  let rosterStatus = "all";
  let compactGrid = false;
  let currentView = "overview";
  let retryCountdownTimer = null;
  let contextEntries = [];
  let liveFallback = null;
  const Studio = window.SwarmGeminiStudio || null;
  const Pipeline = window.SwarmPipelineStudio || null;
  const CinemaStudio = window.SwarmCinemaStudio || null;

  const I18N = {
    en: {
      authTitle: "Connect to Cloud Swarm Hub",
      authSubtitle: "Enter your SWARM_API_TOKEN to unlock live telemetry, SWARM topology, and TEAMWORK controls.",
      apiTokenLabel: "API Token",
      tokenPlaceholder: "Enter SWARM_API_TOKEN",
      connectBtn: "Connect",
      codingSplit: "Coding Split",
      polSaveAg: "Save AG",
      polBalanced: "Balanced",
      polAllHands: "All-Hands",
      tokenBtn: "Token",
      cmdBtn: "Commands",
      metricGoal: "Active Goal",
      metricAgents: "Online Agents",
      metricTasks: "Tasks Done",
      metricBundles: "Muse Bundles",
      noGoal: "No active goal",
      launchGoal: "Launch Goal",
      goalTitlePh: "Goal title (e.g., Build SaaS Billing Engine)",
      goalDescPh: "Architecture notes, requirements, acceptance criteria...",
      goalRepoPh: "Optional GitHub repo URL",
      dispatchGoalBtn: "Dispatch to Coordinator",
      teamRoster: "Team Roster",
      emptyRoster: "Waiting for Antigravity / Muse agents to connect via SSH-RPC...",
      quickSwap: "Quick Role Swap",
      swapBtn: "Swap",
      waveBoard: "Wave & Task Board",
      viewWaves: "Waves",
      viewKanban: "Kanban",
      filterAll: "All",
      filterActive: "Active",
      filterReview: "Review",
      filterDone: "Done",
      emptyTasks: "No tasks match this filter yet.",
      sharedBoard: "Shared @mention Board",
      liveStream: "Live Stream",
      emptyMessages: "Board messages, @mentions, and failover events appear here live.",
      chatPh: "Message team (e.g., @coordinator prioritize auth tests)...",
      sendBtn: "Send",
      wsLive: "Live · WS",
      wsLiveSse: "Live · SSE",
      wsLiveSync: "Live · Sync",
      wsOffline: "Offline",
      wsAuth: "Auth Required",
      wsInvalid: "Invalid Token",
      wsReconnecting: "Reconnecting...",
      repoReady: "Git Mirror: Ready",
      repoOff: "Git Mirror: Off",
      statusSleeping: "Sleeping · 0 tokens",
      statusWorking: "Working",
      statusExhausted: "Quota Exhausted",
      transportBundle: "1-shot bundle",
      transportGit: "git branch",
      slots: "Slots",
      nodesUnit: "nodes",
      wavePrefix: "Wave",
      lockPrefix: "lock:",
      unrestricted: "unrestricted",
      authErr: "Authentication failed. Please check SWARM_API_TOKEN.",
      addAgentBtn: "+ Add Agent",
      addAgentTitle: "Add Agent",
      addAgentSubtitle: "Generate a ready-to-paste join prompt. Default ID \"auto\" scales to unlimited agents with zero manual numbering.",
      providerLabel: "Provider", roleLabel: "Role", tierLabel: "Tier",
      maxSlotsLabel: "Max Slots", agentIdLabel: "Agent ID (auto = unlimited)",
      generatePromptBtn: "Generate Prompt", joinPromptLabel: "Join Prompt",
      copyBtn: "Copy Prompt", copiedMsg: "Copied!", closeBtn: "Close",
      rosterSearchPh: "Search id, name, tags...",
      filterAllRoles: "All roles", filterAllProviders: "All providers", filterAllStatuses: "All statuses",
      compactBtn: "Compact Grid", drainBtn: "Drain", removeBtn: "Remove",
      confirmRemove: "Remove agent", confirmCancelTask: "Cancel task",
      statusDraining: "Draining", statusOfflineLabel: "Offline", statusOnlineLabel: "Online",
      agoSuffix: "ago", doneShort: "done", failedShort: "failed", lastSeenLabel: "seen",
      priorityLabel: "P", attemptsLabel: "attempts", reviewerLabel: "reviewer",
      cancelBtn: "Cancel", bundlesTitle: "Bundles", emptyBundles: "No bundles submitted yet.",
      bundleTitle: "Bundle", bundleFiles: "Files", testOutputLabel: "Test Output",
      syntaxOk: "syntax OK", syntaxBad: "syntax errors", pushedLabel: "pushed", storedLabel: "stored on Hub",
      contextTitle: "Contracts & Context", contextSubtitle: "Shared blackboard",
      refreshBtn: "Refresh", emptyContext: "No context entries yet.",
      contextKeyPh: "Key (e.g. wave0.contracts)", contextValuePh: "Value / contract / decision...",
      contextSaveBtn: "Add / Update Entry", deleteBtn: "Delete",
      updatedByLabel: "by", noMatchingAgents: "No agents match these filters.",
      waveProgress: "done", inspectBtn: "Inspect",
      viewOverview: "Overview", swarmTopologySub: "Live agent topology",
      viewHighPrecision: "High Precision",
      hpSubtitle: "Parallel weighted multi-verifier quorum",
      modelLabel: "Model", verifierScoreLabel: "Verifier Score",
      engineActiveLabel: "Active engine",
      engineSwarmTitle: "SWARM engine",
      engineSwarmDesc: "Flat maximum-throughput parallel mesh across healthy coders with owned_paths locks and standard verification.",
      engineTeamworkTitle: "TEAMWORK engine",
      engineTeamworkDesc: "Structured role pipeline: Wave 0 contracts, specialist coders, independent verifier gate, wave advance. Coder self-approval is forbidden.",
      engineHighPrecisionTitle: "High Precision engine",
      engineHighPrecisionDesc: "Heavy multi-agent swarm with blind double-verification, weighted multi-verifier quorum, and bounded escalation (3 coder cycles, 2 coordinator interventions, final weighted vote).",
      quorumBadgeLabel: "Quorum", passesBadgeLabel: "Passes",
      teamworkSummarySub: "Goal, waves and delivery pipeline",
      roleCoordinator: "Coordinator", roleCoder: "Coders", roleVerifier: "Verifiers",
      twGoal: "Goal", twTasksByStatus: "Tasks by status", twBundles: "Bundles",
      twMessages: "Board messages", twContext: "Blackboard entries",
      studioComposerPh: "Ask @coordinator, or type /mode, /goal, /task, /policy, /swap...",
      runCmdBtn: "Run", syncNowPill: "Sync Now",
      paletteTitle: "Command Palette", palettePh: "Jump to view, agent, policy, or slash command...",
      newTaskBtn: "+ New Task", newTaskTitle: "Create Task",
      taskTitlePh: "Task title", taskDescPh: "Implementation instructions & requirements...",
      taskKindLabel: "Kind", taskDiffLabel: "Difficulty", taskWaveLabel: "Wave",
      taskProviderLabel: "Preferred Provider", providerAuto: "Auto (policy)",
      taskPathsPh: "Owned paths (comma-separated, e.g. dashboard/app.js)",
      taskTestPh: "Test command (optional, e.g. pytest tests -q)",
      taskCriteriaPh: "Acceptance criteria (optional)", createTaskBtn: "Queue Task",
      taskInspectorLabel: "Task Inspector",
      filterMsgAll: "All", filterMsgChat: "Chat", filterMsgHandoff: "Handoffs",
      filterMsgQuestion: "Questions", filterMsgSystem: "System",
      toastSynced: "Connection synced", toastGoalSent: "Goal dispatched",
      toastTaskQueued: "Task queued", toastTaskUpdated: "Task updated",
      toastPolicySet: "Routing policy updated", toastSwapped: "Roles updated",
      toastNoGoal: "Create an active Goal first",
      viewCinema: "Cinema Studio",
      cinemaSubtitle: "Cinema v5 · Budget-controlled zero-VPS video studio",
      toastVideoQueued: "Cinema project created",
      toastVideoEditQueued: "Non-destructive edit queued",
      toastVideoImported: "Media uploaded to Cinema Media Store",
      toastVideoCancelled: "Cinema project cancelled",
      toastAccountBudgetSaved: "Account rolling budget saved",
      toastProjectPolicySaved: "Project budget policy updated",
      toastAttemptReconciled: "Uncertain attempt reconciled",
    },
    fa: {
      authTitle: "اتصال به Cloud Swarm Hub",
      authSubtitle: "توکن SWARM_API_TOKEN را وارد کنید تا داشبورد زنده، گراف SWARM و کنترل‌های TEAMWORK باز شود.",
      apiTokenLabel: "توکن API",
      tokenPlaceholder: "مقدار SWARM_API_TOKEN را وارد کنید",
      connectBtn: "اتصال",
      codingSplit: "تقسیم کدنویسی",
      polSaveAg: "ذخیره AG",
      polBalanced: "متوازن",
      polAllHands: "حداکثر سرعت",
      tokenBtn: "توکن",
      cmdBtn: "دستورات",
      metricGoal: "هدف فعال",
      metricAgents: "ایجنت‌های آنلاین",
      metricTasks: "تسک‌های تکمیل‌شده",
      metricBundles: "بسته‌های Muse",
      noGoal: "هدف فعالی ثبت نشده",
      launchGoal: "ثبت هدف جدید",
      goalTitlePh: "عنوان هدف (مثلاً ساخت موتور پرداخت)",
      goalDescPh: "نیازمندی‌ها، نکات معماری و معیارهای پذیرش...",
      goalRepoPh: "آدرس اختیاری ریپازیتوری GitHub",
      dispatchGoalBtn: "ارسال به Coordinator",
      teamRoster: "اعضای تیم (Roster)",
      emptyRoster: "در انتظار اتصال ایجنت‌های Antigravity و Muse از طریق SSH-RPC...",
      quickSwap: "تعویض سریع نقش",
      swapBtn: "تعویض",
      waveBoard: "بورد موج‌ها و تسک‌ها",
      viewWaves: "موج‌ها",
      viewKanban: "کانبان",
      filterAll: "همه",
      filterActive: "فعال",
      filterReview: "بازرسی",
      filterDone: "انجام‌شده",
      emptyTasks: "تسکی در این فیلتر وجود ندارد.",
      sharedBoard: "بورد پیام مشترک (@mention)",
      liveStream: "جریان زنده",
      emptyMessages: "پیام‌های ایجنت‌ها، @mentionها و رویدادهای Failover اینجا زنده نمایش داده می‌شوند.",
      chatPh: "ارسال پیام به تیم (مثلاً @coordinator اول تست‌های Auth را اولویت بده)...",
      sendBtn: "ارسال",
      wsLive: "آنلاین · WS",
      wsLiveSse: "آنلاین · SSE",
      wsLiveSync: "آنلاین · Sync",
      wsOffline: "آفلاین",
      wsAuth: "نیاز به توکن",
      wsInvalid: "توکن نامعتبر",
      wsReconnecting: "اتصال مجدد...",
      repoReady: "آینه Git: فعال",
      repoOff: "آینه Git: غیرفعال",
      statusSleeping: "خواب · ۰ توکن",
      statusWorking: "در حال کار",
      statusExhausted: "اتمام سهمیه",
      transportBundle: "بسته تک‌مرحله‌ای",
      transportGit: "برنچ Git",
      slots: "اسلات",
      nodesUnit: "نود",
      wavePrefix: "موج",
      lockPrefix: "قفل فایل:",
      unrestricted: "آزاد",
      authErr: "احراز هویت ناموفق بود. لطفاً SWARM_API_TOKEN را بررسی کنید.",
      addAgentBtn: "+ افزودن ایجنت",
      addAgentTitle: "افزودن ایجنت",
      addAgentSubtitle: "پرامپت آماده‌ی اتصال بسازید. شناسه‌ی پیش‌فرض «auto» بدون شماره‌گذاری دستی تا بی‌نهایت ایجنت مقیاس می‌گیرد.",
      providerLabel: "ارائه‌دهنده", roleLabel: "نقش", tierLabel: "سطح",
      maxSlotsLabel: "حداکثر اسلات", agentIdLabel: "شناسه ایجنت (auto = نامحدود)",
      generatePromptBtn: "ساخت پرامپت", joinPromptLabel: "پرامپت اتصال",
      copyBtn: "کپی پرامپت", copiedMsg: "کپی شد!", closeBtn: "بستن",
      rosterSearchPh: "جستجو بر اساس شناسه، نام، برچسب...",
      filterAllRoles: "همه نقش‌ها", filterAllProviders: "همه ارائه‌دهنده‌ها", filterAllStatuses: "همه وضعیت‌ها",
      compactBtn: "نمای فشرده", drainBtn: "تخلیه (Drain)", removeBtn: "حذف",
      confirmRemove: "حذف ایجنت", confirmCancelTask: "لغو تسک",
      statusDraining: "در حال تخلیه", statusOfflineLabel: "آفلاین", statusOnlineLabel: "آنلاین",
      agoSuffix: "پیش", doneShort: "انجام‌شده", failedShort: "ناموفق", lastSeenLabel: "آخرین مشاهده",
      priorityLabel: "اولویت", attemptsLabel: "تلاش", reviewerLabel: "بازرس",
      cancelBtn: "لغو", bundlesTitle: "بسته‌ها (Bundles)", emptyBundles: "هنوز بسته‌ای ثبت نشده.",
      bundleTitle: "بسته", bundleFiles: "فایل‌ها", testOutputLabel: "خروجی تست",
      syntaxOk: "سینتکس سالم", syntaxBad: "خطای سینتکس", pushedLabel: "پوش‌شده", storedLabel: "ذخیره‌شده در هاب",
      contextTitle: "قراردادها و کانتکست", contextSubtitle: "تخته‌ی مشترک تیم",
      refreshBtn: "بازخوانی", emptyContext: "هنوز ورودی کانتکستی ثبت نشده.",
      contextKeyPh: "کلید (مثلاً wave0.contracts)", contextValuePh: "مقدار / قرارداد / تصمیم...",
      contextSaveBtn: "افزودن / به‌روزرسانی", deleteBtn: "حذف",
      updatedByLabel: "توسط", noMatchingAgents: "ایجنت مطابق این فیلترها نیست.",
      waveProgress: "انجام‌شده", inspectBtn: "مشاهده",
      viewOverview: "نمای کلی", swarmTopologySub: "توپولوژی زنده‌ی ایجنت‌ها",
      viewHighPrecision: "دقت زیاد",
      hpSubtitle: "حد نصاب موازی چندبازرسه با امتیاز وزنی",
      modelLabel: "مدل", verifierScoreLabel: "امتیاز بازرس",
      engineActiveLabel: "موتور فعال",
      engineSwarmTitle: "موتور SWARM",
      engineSwarmDesc: "شبکه‌ی موازی تخت با بیشترین توان میان کدنویس‌های سالم، قفل مسیرهای فایل و بازرسی استاندارد.",
      engineTeamworkTitle: "موتور TEAMWORK",
      engineTeamworkDesc: "خط لوله‌ی نقش‌محور: قراردادهای موج صفر، کدنویس‌های متخصص، دروازه‌ی بازرس مستقل و پیشروی موج. تأیید خود کدنویس ممنوع است.",
      engineHighPrecisionTitle: "موتور دقت زیاد",
      engineHighPrecisionDesc: "سوارم سنگین چندایجنت با بازرسی کور دوگانه، حد نصاب وزنی چندبازرسه و تشدید محدود (۳ چرخه‌ی کدنویس، ۲ مداخله‌ی هماهنگ‌کننده، رأی وزنی نهایی).",
      quorumBadgeLabel: "امتیاز", passesBadgeLabel: "پاس",
      teamworkSummarySub: "هدف، موج‌ها و خط تحویل کار",
      roleCoordinator: "هماهنگ‌کننده", roleCoder: "کدنویس‌ها", roleVerifier: "بازرس‌ها",
      twGoal: "هدف", twTasksByStatus: "تسک‌ها بر اساس وضعیت", twBundles: "بسته‌ها",
      twMessages: "پیام‌های بورد", twContext: "ورودی‌های تخته‌ی مشترک",
      studioComposerPh: "از @coordinator بپرسید یا /mode، /goal، /task، /policy، /swap بنویسید...",
      runCmdBtn: "اجرا", syncNowPill: "همگام‌سازی فوری",
      paletteTitle: "پالت فرمان سریع", palettePh: "پرش به نما، ایجنت، سیاست یا فرمان...",
      newTaskBtn: "+ تسک جدید", newTaskTitle: "ساخت تسک جدید",
      taskTitlePh: "عنوان تسک", taskDescPh: "دستورالعمل پیاده‌سازی و نیازمندی‌ها...",
      taskKindLabel: "نوع", taskDiffLabel: "سطح سختی", taskWaveLabel: "موج",
      taskProviderLabel: "ارائه‌دهنده ترجیحی", providerAuto: "خودکار (طبق سیاست)",
      taskPathsPh: "مسیرهای فایل (با کاما جدا شود)",
      taskTestPh: "دستور تست (اختیاری)",
      taskCriteriaPh: "معیارهای پذیرش (اختیاری)", createTaskBtn: "افزودن به صف",
      taskInspectorLabel: "بازرس تسک",
      filterMsgAll: "همه", filterMsgChat: "گفتگو", filterMsgHandoff: "تحویل کار",
      filterMsgQuestion: "سوال‌ها", filterMsgSystem: "سیستم",
      toastSynced: "اتصال همگام‌سازی شد", toastGoalSent: "هدف ثبت شد",
      toastTaskQueued: "تسک در صف ثبت شد", toastTaskUpdated: "تسک به‌روزرسانی شد",
      toastPolicySet: "سیاست توزیع تغییر کرد", toastSwapped: "نقش‌ها تغییر کرد",
      toastNoGoal: "ابتدا یک هدف فعال ثبت کنید",
      viewCinema: "استودیو سینما",
      cinemaSubtitle: "سینما v5 · استودیوی فیلم‌سازی بودجه‌محور بدون رندر روی سرور",
      toastVideoQueued: "پروژه سینمایی ثبت شد",
      toastVideoEditQueued: "نسخه‌ی ویرایش غیرمخرب ثبت شد",
      toastVideoImported: "رسانه در مخزن Cinema آپلود شد",
      toastVideoCancelled: "پروژه سینمایی لغو شد",
      toastAccountBudgetSaved: "سقف پنجره‌ای اکانت ذخیره شد",
      toastProjectPolicySaved: "سیاست بودجه پروژه به‌روزرسانی شد",
      toastAttemptReconciled: "تلاش نامشخص تسویه شد",
    },
  };

  const $ = (id) => document.getElementById(id);
  const t = (key) => {
    const base = (I18N[lang] && I18N[lang][key]) || I18N.en[key];
    if (base !== undefined) return base;
    if (Studio && Studio.I18N_STUDIO) {
      return (Studio.I18N_STUDIO[lang] && Studio.I18N_STUDIO[lang][key])
        || Studio.I18N_STUDIO.en[key]
        || key;
    }
    return key;
  };

  function notify(message, kind = "info") {
    if (Studio && typeof Studio.showToast === "function") {
      Studio.showToast(message, kind);
    }
  }

  function applyTheme(nextTheme) {
    theme = ["dark", "light", "auto"].includes(nextTheme) ? nextTheme : "auto";
    try { localStorage.setItem(THEME_KEY, theme); } catch (_) {}
    if (theme === "auto") {
      document.documentElement.removeAttribute("data-theme");
    } else {
      document.documentElement.setAttribute("data-theme", theme);
    }
    const btn = $("btn-theme");
    if (btn) {
      btn.textContent = theme === "light" ? "☀" : (theme === "dark" ? "☾" : "◐");
    }
  }

  function applyLanguage(newLang) {
    lang = newLang === "fa" ? "fa" : "en";
    localStorage.setItem(LANG_KEY, lang);
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "fa" ? "rtl" : "ltr";

    document.querySelectorAll("[data-lang]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.lang === lang);
    });
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      el.placeholder = t(el.dataset.i18nPlaceholder);
    });

    setWsStatus(lastWsOnline, lastWsKey);
    if (currentState) renderState(currentState);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function highlightMentions(text) {
    if (Studio && typeof Studio.renderMarkdownLite === "function") {
      return Studio.renderMarkdownLite(text, escapeHtml);
    }
    return escapeHtml(text).replace(
      /@([a-zA-Z0-9][a-zA-Z0-9._-]*)/g,
      '<span class="mention">@$1</span>'
    );
  }

  function updateLatencyBadge() {
    const el = $("composer-latency");
    if (!el) return;
    if (lastLatencyMs != null) {
      el.textContent = `${fallbackActive ? fallbackMode.toUpperCase() : "WS"} · ${lastLatencyMs}ms`;
    } else {
      el.textContent = "";
    }
  }

  function setWsStatus(online, labelKey) {
    // When proxy-proof SSE or delta HTTP fallback is live, never degrade the
    // calm green status chip back to a noisy "Reconnecting..." label while WS
    // probes quietly in the background.
    if (!online && labelKey === "wsReconnecting" && fallbackActive && (fallbackMode === "sse" || fallbackMode === "poll")) {
      online = true;
      labelKey = fallbackMode === "sse" ? "wsLiveSse" : "wsLiveSync";
    }
    lastWsOnline = online;
    lastWsKey = labelKey || (online ? "wsLive" : "wsOffline");
    const el = $("ws-status");
    if (!el) return;
    const suffix = online && lastLatencyMs != null ? ` · ${lastLatencyMs}ms` : "";
    el.textContent = t(lastWsKey) + suffix;
    const cls = online
      ? "status-online"
      : (lastWsKey === "wsReconnecting" ? "status-syncing" : "status-offline");
    el.className = "status-chip " + cls;
    updateLatencyBadge();
  }

  // ---- Views: Overview / SWARM / TEAMWORK / High Precision (real backend modes) ----
  const COLLABORATION_MODES = ["swarm", "teamwork", "high_precision"];

  function setView(view) {
    currentView = (["overview", "swarm", "teamwork", "high_precision"].includes(view) || view === "cinema") ? view : "overview";
    document.body.dataset.view = currentView;
    try { localStorage.setItem("cloud_swarm_view", currentView); } catch (_) {}
    document.querySelectorAll(".view-tab").forEach((btn) => {
      const active = btn.dataset.viewTarget === currentView;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
  }

  async function switchCollaborationMode(mode) {
    if (!COLLABORATION_MODES.includes(mode)) {
      setView(mode);
      return;
    }
    setView(mode);
    if (currentState) {
      renderModeEngineBanner({ ...currentState, collaboration_mode: mode });
    }
    try {
      await api("PATCH", "/api/collaboration-mode", { collaboration_mode: mode });
    } catch (err) {
      notify(err.message, "error");
    }
  }

  function renderModeEngineBanner(state) {
    const el = $("mode-engine-banner");
    if (!el) return;
    const mode = COLLABORATION_MODES.includes(state && state.collaboration_mode)
      ? state.collaboration_mode
      : "swarm";
    const titleKey = mode === "teamwork"
      ? "engineTeamworkTitle"
      : (mode === "high_precision" ? "engineHighPrecisionTitle" : "engineSwarmTitle");
    const descKey = mode === "teamwork"
      ? "engineTeamworkDesc"
      : (mode === "high_precision" ? "engineHighPrecisionDesc" : "engineSwarmDesc");
    const warning = state && state.swarm_sizing && state.swarm_sizing.bottleneck_warning;
    el.dataset.mode = mode;
    el.innerHTML =
      `<span class="meta-tag">${escapeHtml(t("engineActiveLabel"))}</span>` +
      `<strong>${escapeHtml(t(titleKey))}</strong>` +
      `<span>${escapeHtml(t(descKey))}</span>` +
      (warning ? `<span class="sizing-warning" role="alert">${escapeHtml(warning)}</span>` : "");
  }

  function setBoardMode(mode) {
    boardMode = mode === "kanban" ? "kanban" : "waves";
    try { localStorage.setItem(BOARD_MODE_KEY, boardMode); } catch (_) {}
    document.querySelectorAll("[data-board-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.boardMode === boardMode);
    });
    const wavesEl = $("tasks-container");
    const kanbanEl = $("kanban-container");
    if (wavesEl) wavesEl.classList.toggle("hidden", boardMode === "kanban");
    if (kanbanEl) kanbanEl.classList.toggle("hidden", boardMode !== "kanban");
    if (currentState) renderState(currentState);
  }

  function renderSwarmTopology(nodes) {
    const el = $("swarm-topology");
    if (!el) return;
    const columns = [
      ["coordinator", t("roleCoordinator")],
      ["coder", t("roleCoder")],
      ["verifier", t("roleVerifier")],
    ];
    el.innerHTML = columns.map(([role, label]) => {
      const members = nodes.filter((n) => n.role === role);
      const cards = members.length ? members.map((n) => `
        <div class="topo-node${role === "coordinator" ? " topo-coordinator" : ""}${n.status === "offline" ? " topo-offline" : ""}">
          <span class="topo-node-id mono">${escapeHtml(n.id)}</span>
          <span class="topo-node-meta">${escapeHtml(n.provider)}/${escapeHtml(n.tier)} · ${escapeHtml(formatStatusLabel(n.status))}</span>
          <span class="topo-node-meta mono">${escapeHtml(t("slots"))} ${n.active_slots}/${n.max_slots} · ${escapeHtml(t("lastSeenLabel"))} ${escapeHtml(relativeAge(n.last_seen))}</span>
        </div>`).join("") : `<div class="empty-state">—</div>`;
      return `<div class="topo-col"><h3 class="topo-col-title">${escapeHtml(label)} <span class="mono">(${members.length})</span></h3>${cards}</div>`;
    }).join("");
  }

  function renderTeamworkSummary(state, activeGoal) {
    const el = $("teamwork-summary");
    if (!el) return;
    const tasks = state.tasks || [];
    const byStatus = {};
    tasks.forEach((task) => { byStatus[task.status] = (byStatus[task.status] || 0) + 1; });
    const statusChips = ["pending", "assigned", "in_progress", "review", "done", "failed"]
      .map((st) => `<span class="tag status-${st}">${escapeHtml(st)}: <span class="mono">${byStatus[st] || 0}</span></span>`).join("");
    const waves = [...new Set(tasks.map((task) => task.wave))].sort((a, b) => a - b);
    el.innerHTML = `
      <div class="tw-card"><span class="metric-label">${escapeHtml(t("twGoal"))}</span>
        <span class="tw-value">${activeGoal ? escapeHtml(activeGoal.title) : escapeHtml(t("noGoal"))}</span>
        <span class="muted mono">${activeGoal ? `${escapeHtml(t("wavePrefix"))} ${activeGoal.current_wave}` : ""}${waves.length ? ` · ${escapeHtml(t("wavePrefix"))} ${waves.map((w) => escapeHtml(String(w))).join(", ")}` : ""}</span></div>
      <div class="tw-card"><span class="metric-label">${escapeHtml(t("twTasksByStatus"))}</span>
        <div class="node-tags">${statusChips}</div></div>
      <div class="tw-card"><span class="metric-label">${escapeHtml(t("twBundles"))}</span>
        <span class="tw-value mono">${(state.bundles || []).length}</span></div>
      <div class="tw-card"><span class="metric-label">${escapeHtml(t("twMessages"))}</span>
        <span class="tw-value mono">${(state.messages || []).length}</span></div>
      <div class="tw-card"><span class="metric-label">${escapeHtml(t("twContext"))}</span>
        <span class="tw-value mono">${contextEntries.length}</span></div>`;
  }

  function showAuthModal(msg) {
    $("auth-modal").classList.remove("hidden");
    const errEl = $("auth-error");
    if (msg) {
      errEl.textContent = msg;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }
    $("token-input").value = token;
    $("token-input").focus();
  }

  function hideAuthModal() {
    $("auth-modal").classList.add("hidden");
  }

  async function api(method, path, body) {
    const headers = {
      "X-Swarm-Token": token,
      "Accept": "application/json",
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    const res = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (res.status === 401) {
      showAuthModal(t("authErr"));
      const err = new Error("Unauthorized (401)");
      err.status = 401;
      throw err;
    }
    if (!res.ok) {
      const txt = await res.text();
      throw new Error(txt || `HTTP ${res.status}`);
    }
    return res.json();
  }

  function formatStatusLabel(status) {
    if (status === "sleeping") return t("statusSleeping");
    if (status === "working") return t("statusWorking");
    if (status === "quota_exhausted") return t("statusExhausted");
    if (status === "draining") return t("statusDraining");
    if (status === "offline") return t("statusOfflineLabel");
    return status;
  }

  function relativeAge(iso) {
    if (!iso) return "—";
    const then = Date.parse(iso);
    if (Number.isNaN(then)) return iso;
    const sec = Math.max(0, Math.round((Date.now() - then) / 1000));
    if (sec < 60) return `${sec}s ${t("agoSuffix")}`;
    if (sec < 3600) return `${Math.round(sec / 60)}m ${t("agoSuffix")}`;
    if (sec < 86400) return `${Math.round(sec / 3600)}h ${t("agoSuffix")}`;
    return `${Math.round(sec / 86400)}d ${t("agoSuffix")}`;
  }

  function nodeMatchesFilters(n) {
    if (rosterRole !== "all" && n.role !== rosterRole) return false;
    if (rosterProvider !== "all" && n.provider !== rosterProvider) return false;
    if (rosterStatus === "online") {
      if (["offline", "quota_exhausted"].includes(n.status)) return false;
    } else if (rosterStatus !== "all" && n.status !== rosterStatus) return false;
    if (rosterSearch) {
      const hay = [n.id, n.name, n.role, n.provider, ...(n.tags || []), ...(n.capabilities || [])]
        .join(" ").toLowerCase();
      if (!hay.includes(rosterSearch.toLowerCase())) return false;
    }
    return true;
  }

  function openAddAgentPreset(preset) {
    if (preset) {
      if (preset.provider && $("aa-provider")) $("aa-provider").value = preset.provider;
      if (preset.role && $("aa-role")) $("aa-role").value = preset.role;
      if (preset.tier && $("aa-tier")) $("aa-tier").value = preset.tier;
      if ($("aa-model")) $("aa-model").value = preset.model_name || "";
      if ($("aa-score")) {
        $("aa-score").value = preset.verifier_score != null ? String(preset.verifier_score) : "";
      }
    }
    $("add-agent-modal").classList.remove("hidden");
  }

  function openNewTaskModal() {
    const activeGoal = ((currentState && currentState.goals) || []).find((g) => g.status === "active")
      || ((currentState && currentState.goals) || [])[0];
    const hint = $("nt-goal-hint");
    if (hint) {
      hint.textContent = activeGoal
        ? `${t("twGoal")}: ${activeGoal.title} (${t("wavePrefix")} ${activeGoal.current_wave})`
        : t("toastNoGoal");
    }
    if (activeGoal && $("nt-wave")) {
      $("nt-wave").value = String(Math.max(1, activeGoal.current_wave || 1));
    }
    $("new-task-modal").classList.remove("hidden");
    if ($("nt-title")) $("nt-title").focus();
  }

  function closeTaskDrawer() {
    activeDrawerTaskId = null;
    const bd = $("task-drawer-backdrop");
    if (bd) bd.classList.add("hidden");
  }

  function openTaskDrawer(taskId) {
    if (!currentState || !Studio) return;
    const task = (currentState.tasks || []).find((item) => item.id === taskId);
    if (!task) return;
    activeDrawerTaskId = task.id;
    const bundles = currentState.bundles || [];
    const linked = bundles.find((b) => (b.task_ids || []).includes(task.id) || (b.branch_name && b.branch_name === task.branch_name));
    const enriched = linked ? { ...task, bundle_id: linked.id } : task;
    Studio.renderTaskDrawer($("task-drawer-body"), enriched, currentState, {
      t,
      escapeHtml,
      onOpenBundle: (bid) => {
        closeTaskDrawer();
        if (linked) openBundle(linked.id);
        else if (bid && String(bid).startsWith("bundle-")) openBundle(bid);
        else notify(t("emptyBundles"), "info");
      },
      onTaskAction: async (action, targetTask) => {
        try {
          if (action === "cancel") {
            if (!confirm(`${t("confirmCancelTask")} ${targetTask.id}?`)) return;
            await api("DELETE", `/api/tasks/${encodeURIComponent(targetTask.id)}`);
            closeTaskDrawer();
          } else if (action === "tie_break_done" || action === "tie_break_failed") {
            await api("PATCH", `/api/tasks/${encodeURIComponent(targetTask.id)}`, {
              tie_break_verdict: action === "tie_break_done" ? "done" : "failed",
              coordinator_id: "coordinator",
            });
          } else {
            const statusMap = { approve: "done", review: "review", requeue: "pending" };
            const nextStatus = statusMap[action];
            if (!nextStatus) return;
            await api("PATCH", `/api/tasks/${encodeURIComponent(targetTask.id)}`, { status: nextStatus });
          }
          notify(t("toastTaskUpdated"), "ok");
        } catch (err) {
          notify(err.message, "error");
        }
      },
    });
    const bd = $("task-drawer-backdrop");
    if (bd) bd.classList.remove("hidden");
  }

  function renderStudioEnhancements(state) {
    const nodes = state.nodes || [];

    // TEAMWORK SVG pipeline + High Precision quorum studio
    if (Pipeline) {
      if (typeof Pipeline.renderTeamworkPipeline === "function") {
        Pipeline.renderTeamworkPipeline($("teamwork-pipeline-root"), state, {
          t,
          lang,
          escapeHtml,
          onInspectTask: openTaskDrawer,
          onSelectNode: (id) => {
            selectedSwarmNodeId = id;
            setView("swarm");
            if (currentState) renderStudioEnhancements(currentState);
          },
        });
      }
      if (typeof Pipeline.renderHighPrecisionStudio === "function") {
        Pipeline.renderHighPrecisionStudio($("high-precision-root"), state, {
          t,
          lang,
          escapeHtml,
          onInspectTask: openTaskDrawer,
          onSelectNode: (id) => {
            selectedSwarmNodeId = id;
            setView("swarm");
            if (currentState) renderStudioEnhancements(currentState);
          },
          onOpenAddAgent: openAddAgentPreset,
          onUpdateNode: async (nodeId, patch) => {
            try {
              await api("PATCH", `/api/nodes/${encodeURIComponent(nodeId)}`, patch);
              notify(t("toastSaved"), "ok");
            } catch (err) {
              notify(err.message, "error");
            }
          },
          onTieBreak: async (taskId, verdict) => {
            try {
              await api("PATCH", `/api/tasks/${encodeURIComponent(taskId)}`, {
                tie_break_verdict: verdict,
                coordinator_id: "coordinator",
              });
              notify(t("toastTaskUpdated"), "ok");
            } catch (err) {
              notify(err.message, "error");
            }
          },
        });
      }
    }

    if (!Studio) return;

    // Interactive SWARM Studio (SVG topology + inspector + presets + telemetry)
    const studioRoot = $("swarm-studio-root");
    if (studioRoot) {
      Studio.renderSwarmStudio(studioRoot, state, {
        t,
        escapeHtml,
        selectedNodeId: selectedSwarmNodeId,
        policy: state.routing_policy,
        onSelectNode: (nodeId) => {
          selectedSwarmNodeId = nodeId;
          if (currentState) renderStudioEnhancements(currentState);
        },
        onPolicyChange: async (policy) => {
          try {
            await api("PATCH", "/api/policy", { routing_policy: policy });
            notify(t("toastPolicySet"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onOpenAddAgent: (preset) => openAddAgentPreset(preset),
        onMentionAgent: (nodeId) => {
          setView("teamwork");
          const input = $("chat-input");
          if (input) {
            input.value = `@${nodeId} ` + input.value;
            input.focus();
          }
        },
        onDrainNode: async (nodeId) => {
          try {
            await api("POST", `/api/nodes/${encodeURIComponent(nodeId)}/drain`, {});
            notify(`${t("drainBtn")}: ${nodeId}`, "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onRemoveNode: async (nodeId) => {
          if (!confirm(`${t("confirmRemove")} ${nodeId}?`)) return;
          try {
            await api("DELETE", `/api/nodes/${encodeURIComponent(nodeId)}`);
            selectedSwarmNodeId = null;
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onRoleChange: async (nodeId, newRole) => {
          try {
            await api("POST", "/api/roles/swap", { node_a: nodeId, new_role: newRole });
            notify(t("toastSwapped"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
      });
    }

    // Kanban board host
    const kanbanHost = $("kanban-container");
    if (kanbanHost && boardMode === "kanban") {
      Studio.renderTeamworkKanban(kanbanHost, state, {
        t,
        escapeHtml,
        onInspectTask: (taskId) => openTaskDrawer(taskId),
        onNewTask: () => openNewTaskModal(),
      });
    }

    // Quick @mentions bar above Teamwork chat composer
    const mentionBar = $("quick-mentions-bar");
    if (mentionBar) {
      Studio.renderQuickMentions(mentionBar, nodes, (snippet) => {
        const input = $("chat-input");
        if (!input) return;
        input.value = (input.value ? input.value + " " : "") + snippet;
        input.focus();
      });
    }

    // Cinema Studio v5 host (uses the exact same unified CinemaService API as MCP)
    const cinemaHost = $("cinema-studio-root");
    if (cinemaHost && CinemaStudio && typeof CinemaStudio.renderCinemaStudio === "function") {
      CinemaStudio.renderCinemaStudio(cinemaHost, state, {
        lang,
        escapeHtml,
        token,
        onGenerate: async (payload) => {
          try {
            await api("POST", "/api/cinema/generate", payload);
            notify(t("toastVideoQueued"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onEdit: async (payload) => {
          try {
            await api("POST", "/api/cinema/edit", payload);
            notify(t("toastVideoEditQueued"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onImportFile: async (file, kind) => {
          try {
            const ticketRes = await api("POST", "/api/cinema/import", {
              mode: "upload_ticket",
              filename: file.name,
              kind: kind || "video",
              expected_size_bytes: file.size,
            });
            const putResp = await fetch(ticketRes.upload_url, {
              method: "PUT",
              body: file,
            });
            if (!putResp.ok) {
              const errTxt = await putResp.text();
              throw new Error(errTxt || `Upload HTTP ${putResp.status}`);
            }
            notify(t("toastVideoImported"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onSetAccountBudget: async (accountTag, payload) => {
          try {
            await api("PUT", `/api/cinema/accounts/${encodeURIComponent(accountTag)}/budget`, payload);
            notify(t("toastAccountBudgetSaved"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onUpdateProjectPolicy: async (projectId, payload) => {
          try {
            await api("PATCH", `/api/cinema/projects/${encodeURIComponent(projectId)}/policy`, payload);
            notify(t("toastProjectPolicySaved"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onReconcileAttempt: async (attemptId) => {
          try {
            await api("POST", `/api/cinema/attempts/${encodeURIComponent(attemptId)}/reconcile`, {
              status: "failed_after_dispatch",
              reconciled_by: "owner",
              notes: "Reconciled from Dashboard UI",
            });
            notify(t("toastAttemptReconciled"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onDownloadResult: async (projectId) => {
          try {
            const res = await api("GET", `/api/cinema/projects/${encodeURIComponent(projectId)}/result`);
            if (res && res.ready && res.download_url) {
              window.open(res.download_url, "_blank", "noopener");
            } else {
              notify((res && res.waiting_reason) || t("toastError"), "warn");
            }
          } catch (err) {
            notify(err.message, "error");
          }
        },
        onCancelProject: async (projectId) => {
          try {
            await api("POST", `/api/cinema/projects/${encodeURIComponent(projectId)}/cancel`, {});
            notify(t("toastVideoCancelled"), "ok");
          } catch (err) {
            notify(err.message, "error");
          }
        },
      });
    }

    // Keep open task drawer fresh
    if (activeDrawerTaskId && $("task-drawer-backdrop") && !$("task-drawer-backdrop").classList.contains("hidden")) {
      openTaskDrawer(activeDrawerTaskId);
    }
  }

  function renderState(state) {
    currentState = state;
    if (Array.isArray(state.context)) {
      contextEntries = state.context;
      renderContext();
    }
    const nodes = state.nodes || [];
    const tasks = state.tasks || [];
    const goals = state.goals || [];
    const bundles = state.bundles || [];
    const messages = state.messages || [];

    document.querySelectorAll(".policy-btn[data-policy]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.policy === state.routing_policy);
    });

    const activeGoal = goals.find((g) => g.status === "active") || goals[0];
    $("m-goal").textContent = activeGoal
      ? `${activeGoal.title} (${t("wavePrefix")} ${activeGoal.current_wave})`
      : t("noGoal");
    const healthyNodes = nodes.filter((n) => n.status !== "quota_exhausted" && n.status !== "offline").length;
    $("m-agents").textContent = `${healthyNodes} / ${nodes.length}`;
    const doneTasks = tasks.filter((tItem) => tItem.status === "done").length;
    $("m-tasks").textContent = `${doneTasks} / ${tasks.length}`;
    $("m-bundles").textContent = String(bundles.length);
    $("repo-indicator").textContent = state.repo_configured ? t("repoReady") : t("repoOff");
    $("roster-count").textContent = `${nodes.length} ${t("nodesUnit")}`;
    renderModeEngineBanner(state);
    renderSwarmTopology(nodes);
    renderTeamworkSummary(state, activeGoal);
    renderStudioEnhancements(state);

    const rosterEl = $("roster-list");
    rosterEl.classList.toggle("compact-grid", compactGrid);
    const visibleNodes = nodes.filter(nodeMatchesFilters);
    $("roster-count").textContent = `${visibleNodes.length} / ${nodes.length} ${t("nodesUnit")}`;
    if (!nodes.length) {
      rosterEl.innerHTML = `<div class="empty-state">${escapeHtml(t("emptyRoster"))}</div>`;
    } else if (!visibleNodes.length) {
      rosterEl.innerHTML = `<div class="empty-state">${escapeHtml(t("noMatchingAgents"))}</div>`;
    } else {
      rosterEl.innerHTML = visibleNodes
        .map((n) => {
          const pct = Math.min(100, Math.round((n.active_slots / Math.max(1, n.max_slots)) * 100));
          const roleOptions = ["coordinator", "coder", "verifier"]
            .map((r) => `<option value="${r}" ${n.role === r ? "selected" : ""}>${r}</option>`)
            .join("");
          const badges = [...(n.capabilities || []), ...(n.tags || [])]
            .map((b) => `<span class="tag tag-badge">${escapeHtml(b)}</span>`).join("");
          const modelBadge = n.model_name
            ? `<span class="tag mono">${escapeHtml(n.model_name)}</span>` : "";
          const scoreBadge = n.verifier_score != null
            ? `<span class="tag mono" title="${escapeHtml(t("verifierScoreLabel"))}">+${escapeHtml(n.verifier_score)}</span>` : "";
          return `
            <div class="node-card">
              <div class="node-top">
                <span class="node-id mono">${escapeHtml(n.id)}</span>
                <select class="role-select" data-node="${escapeHtml(n.id)}" aria-label="Role for ${escapeHtml(n.id)}" style="width:auto;padding:2px 6px;font-size:11.5px;">
                  ${roleOptions}
                </select>
              </div>
              <div class="node-tags">
                <span class="tag tag-provider-${escapeHtml(n.provider)}">${escapeHtml(n.provider)}</span>
                <span class="tag">${escapeHtml(n.tier)}</span>
                <span class="tag">${n.transport === "bundle" ? t("transportBundle") : t("transportGit")}</span>
                <span class="tag tag-status-${escapeHtml(n.status)}">${escapeHtml(formatStatusLabel(n.status))}</span>
                ${modelBadge}${scoreBadge}${badges}
              </div>
              <div class="node-meta mono">
                <span>${escapeHtml(t("lastSeenLabel"))} ${escapeHtml(relativeAge(n.last_seen))}</span>
                <span>✓ ${n.tasks_completed || 0} ${escapeHtml(t("doneShort"))}</span>
                <span>✗ ${n.tasks_failed || 0} ${escapeHtml(t("failedShort"))}</span>
              </div>
              <div class="node-footer">
                <span class="mono">${escapeHtml(t("slots"))} ${n.active_slots}/${n.max_slots}</span>
                <div class="slot-bar"><div class="slot-fill" style="width:${pct}%"></div></div>
              </div>
              <div class="node-actions">
                <button type="button" class="btn btn-secondary btn-small drain-btn" data-node="${escapeHtml(n.id)}">${escapeHtml(t("drainBtn"))}</button>
                <button type="button" class="btn btn-ghost btn-small remove-btn" data-node="${escapeHtml(n.id)}">${escapeHtml(t("removeBtn"))}</button>
              </div>
            </div>`;
        })
        .join("");

      rosterEl.querySelectorAll(".role-select").forEach((sel) => {
        sel.addEventListener("change", async (e) => {
          try {
            await api("POST", "/api/roles/swap", { node_a: e.target.dataset.node, new_role: e.target.value });
            notify(t("toastSwapped"), "ok");
          } catch (err) { notify(err.message, "error"); }
        });
      });
      rosterEl.querySelectorAll(".drain-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try { await api("POST", `/api/nodes/${encodeURIComponent(btn.dataset.node)}/drain`, {}); }
          catch (err) { notify(err.message, "error"); }
        });
      });
      rosterEl.querySelectorAll(".remove-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm(`${t("confirmRemove")} ${btn.dataset.node}?`)) return;
          try { await api("DELETE", `/api/nodes/${encodeURIComponent(btn.dataset.node)}`); }
          catch (err) { notify(err.message, "error"); }
        });
      });
    }

    const prevA = $("swap-a").value;
    const prevB = $("swap-b").value;
    const opts = nodes.map((n) => `<option value="${escapeHtml(n.id)}">${escapeHtml(n.id)} (${escapeHtml(n.role)})</option>`).join("");
    $("swap-a").innerHTML = opts || '<option value="">—</option>';
    $("swap-b").innerHTML = opts || '<option value="">—</option>';
    if (prevA) $("swap-a").value = prevA;
    if (prevB) $("swap-b").value = prevB;
    else if (nodes.length >= 2) $("swap-b").value = nodes[1].id;

    const filtered = tasks.filter((task) => {
      if (taskFilter === "active") return ["pending", "assigned", "in_progress"].includes(task.status);
      if (taskFilter === "review") return task.status === "review";
      if (taskFilter === "done") return ["done", "failed"].includes(task.status);
      return true;
    });

    const tasksEl = $("tasks-container");
    if (!filtered.length) {
      tasksEl.innerHTML = `<div class="empty-state">${escapeHtml(t("emptyTasks"))}</div>`;
    } else {
      const waves = [...new Set(filtered.map((task) => task.wave))].sort((a, b) => a - b);
      tasksEl.innerHTML = waves.map((wave) => {
        const waveAll = tasks.filter((task) => task.wave === wave);
        const waveDone = waveAll.filter((task) => task.status === "done").length;
        const pct = Math.round((waveDone / Math.max(1, waveAll.length)) * 100);
        const cards = filtered.filter((task) => task.wave === wave).map((task) => {
          const paths = (task.owned_paths || []).length ? task.owned_paths.join(", ") : t("unrestricted");
          const bundle = bundles.find((b) => b.branch_name && b.branch_name === task.branch_name)
            || bundles.find((b) => (b.task_ids || []).includes(task.id));
          const branch = task.branch_name
            ? `<button type="button" class="tag mono branch-btn" data-bundle="${escapeHtml(bundle ? bundle.id : "")}" data-branch="${escapeHtml(task.branch_name)}">${escapeHtml(task.branch_name)}</button>` : "";
          const owner = task.assigned_to ? `<span class="tag mono">@${escapeHtml(task.assigned_to)}</span>` : "";
          const reviewer = task.reviewer_id ? `<span class="tag mono">${escapeHtml(t("reviewerLabel"))}: @${escapeHtml(task.reviewer_id)}</span>` : "";
          const testBadge = task.test_command ? `<span class="tag mono" dir="ltr" title="${escapeHtml(task.test_command)}">test: ${escapeHtml(task.test_command)}</span>` : "";
          const showQuorum = (task.required_verify_score || 0) > 2
            || (task.min_verify_passes || 0) > 1
            || (task.coder_reject_cycles || 0) > 0
            || (task.coordinator_interventions || 0) > 0
            || state.collaboration_mode === "high_precision";
          const quorumBadge = showQuorum
            ? `<span class="tag mono vote-tally-badge">${escapeHtml(t("quorumBadgeLabel"))} ${task.current_verify_score || 0}/${task.required_verify_score ?? 2} pts · ${escapeHtml(t("passesBadgeLabel"))} ${task.completed_verify_passes || 0}/${task.min_verify_passes ?? 1} · R${task.review_round ?? 1} · Cycles ${task.coder_reject_cycles || 0}/3 · Coord ${task.coordinator_interventions || 0}/2</span>`
            : "";
          const cancel = task.status !== "done"
            ? `<button type="button" class="btn btn-ghost btn-small cancel-task-btn" data-task="${escapeHtml(task.id)}">${escapeHtml(t("cancelBtn"))}</button>` : "";
          return `
            <article class="task-card clickable" data-open-task="${escapeHtml(task.id)}">
              <div class="task-head">
                <span class="task-title">${escapeHtml(task.title)}</span>
                <span class="tag mono">W${task.wave}</span>
              </div>
              <p class="task-desc">${escapeHtml(task.description)}</p>
              <div class="node-tags">
                <span class="tag status-${escapeHtml(task.status)}">${escapeHtml(task.status)}</span>
                <span class="tag diff-${escapeHtml(task.difficulty)}">${escapeHtml(task.difficulty)}</span>
                <span class="tag">${escapeHtml(task.kind)}</span>
                <span class="tag mono">${escapeHtml(t("priorityLabel"))}${task.priority ?? 50}</span>
                <span class="tag mono">${escapeHtml(t("attemptsLabel"))} ${task.attempt_count || 0}/${task.max_retries ?? 3}</span>
                ${owner}${reviewer}${branch}${testBadge}${quorumBadge}
              </div>
              <div class="path-list" dir="ltr" title="File Ownership Lock">${escapeHtml(t("lockPrefix"))} ${escapeHtml(paths)}</div>
              <div class="node-actions">${cancel}</div>
            </article>`;
        }).join("");
        return `<section class="wave-group">
          <div class="wave-head">
            <span class="wave-title">${escapeHtml(t("wavePrefix"))} ${wave}</span>
            <span class="meta-tag mono">${waveDone}/${waveAll.length} ${escapeHtml(t("waveProgress"))}</span>
          </div>
          <div class="wave-progress-bar"><div class="wave-progress-fill" style="width:${pct}%"></div></div>
          <div class="wave-cards">${cards}</div>
        </section>`;
      }).join("");

      tasksEl.querySelectorAll("[data-open-task]").forEach((card) => {
        card.addEventListener("click", (e) => {
          if (e.target.closest("button")) return;
          openTaskDrawer(card.dataset.openTask);
        });
      });
      tasksEl.querySelectorAll(".cancel-task-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm(`${t("confirmCancelTask")} ${btn.dataset.task}?`)) return;
          try { await api("DELETE", `/api/tasks/${encodeURIComponent(btn.dataset.task)}`); }
          catch (err) { notify(err.message, "error"); }
        });
      });
      tasksEl.querySelectorAll(".branch-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          if (btn.dataset.bundle) openBundle(btn.dataset.bundle);
        });
      });
    }

    const bundlesEl = $("bundles-list");
    if (bundlesEl) {
      $("bundles-count").textContent = String(bundles.length);
      bundlesEl.innerHTML = bundles.length ? bundles.map((b) => `
        <button type="button" class="bundle-item" data-bundle="${escapeHtml(b.id)}">
          <span class="mono">${escapeHtml(b.id)}</span>
          <span class="tag">${escapeHtml(b.agent_id)}</span>
          <span class="tag">${b.syntax_ok ? escapeHtml(t("syntaxOk")) : escapeHtml(t("syntaxBad"))}</span>
          <span class="tag">${b.pushed ? escapeHtml(t("pushedLabel")) : escapeHtml(t("storedLabel"))}</span>
          <span class="muted">${escapeHtml(b.summary || "")}</span>
        </button>`).join("")
        : `<div class="empty-state">${escapeHtml(t("emptyBundles"))}</div>`;
      bundlesEl.querySelectorAll(".bundle-item").forEach((el) => {
        el.addEventListener("click", () => openBundle(el.dataset.bundle));
      });
    }

    const feedEl = $("messages-feed");
    const visibleMessages = msgFilter === "all"
      ? messages
      : messages.filter((m) => m.kind === msgFilter);
    if (!visibleMessages.length) {
      feedEl.innerHTML = `<div class="empty-state">${escapeHtml(t("emptyMessages"))}</div>`;
    } else {
      const wasAtBottom = feedEl.scrollHeight - feedEl.scrollTop - feedEl.clientHeight < 60;
      feedEl.innerHTML = visibleMessages
        .map((m) => {
          const time = (m.created_at || "").slice(11, 19);
          return `
            <div class="msg-item msg-kind-${escapeHtml(m.kind)}">
              <div class="msg-head">
                <span class="msg-sender mono">${escapeHtml(m.sender_id)} · ${escapeHtml(m.kind)}</span>
                <span class="muted mono">${escapeHtml(time)}</span>
              </div>
              <div class="msg-body">${highlightMentions(m.content)}</div>
            </div>`;
        })
        .join("");
      if (wasAtBottom) {
        feedEl.scrollTop = feedEl.scrollHeight;
      }
    }
  }

  function ensureLiveFallback() {
    if (liveFallback || !window.SwarmLiveFallback) return liveFallback;
    liveFallback = window.SwarmLiveFallback.create({
      getToken: () => token,
      api,
      onState: (state, meta) => {
        if (meta && meta.latencyMs != null) lastLatencyMs = meta.latencyMs;
        if (state) renderState(state);
      },
      onModeChange: (info) => {
        fallbackActive = Boolean(info && info.active);
        fallbackMode = (info && info.mode) || "ws";
        if (info && info.latencyMs != null) lastLatencyMs = info.latencyMs;
        if (fallbackActive && (fallbackMode === "sse" || fallbackMode === "poll")) {
          if (retryCountdownTimer) { clearInterval(retryCountdownTimer); retryCountdownTimer = null; }
          setWsStatus(true, info.labelKey || (fallbackMode === "sse" ? "wsLiveSse" : "wsLiveSync"));
        } else if (fallbackActive && fallbackMode === "offline") {
          setWsStatus(false, "wsOffline");
        }
      },
      onAuthError: () => {
        wsAuthFailed = true;
        setWsStatus(false, "wsInvalid");
        showAuthModal(t("authErr"));
      },
    });
    return liveFallback;
  }

  function clearWsTimers() {
    if (heartbeatTimer) { clearInterval(heartbeatTimer); heartbeatTimer = null; }
    if (watchdogTimer) { clearTimeout(watchdogTimer); watchdogTimer = null; }
    if (connectTimer) { clearTimeout(connectTimer); connectTimer = null; }
    if (retryCountdownTimer) { clearInterval(retryCountdownTimer); retryCountdownTimer = null; }
  }

  // Detach handlers before closing so an intentional close can never fire
  // onclose/onerror and schedule a duplicate reconnect.
  function discardSocket(socket) {
    if (!socket) return;
    socket.onopen = null;
    socket.onmessage = null;
    socket.onclose = null;
    socket.onerror = null;
    try { socket.close(); } catch (_) {}
  }

  // Fast first retry (~500ms), then exponential backoff with +/-20% jitter,
  // capped at WS_MAX_RETRY_MS. Exactly one reconnect timer at a time.
  function scheduleReconnect() {
    if (wsAuthFailed || reconnectTimer) return;
    const base = WS_FIRST_RETRY_MS * Math.pow(2, reconnectAttempt);
    const jittered = base * (0.8 + Math.random() * 0.4);
    const delay = Math.min(WS_MAX_RETRY_MS, Math.round(jittered));
    reconnectAttempt += 1;
    // Engage proxy-proof SSE -> delta HTTP fallback after the first failed retry
    // so the UI stays live and responsive even when WebSockets are blocked.
    if (reconnectAttempt >= 2) {
      const fb = ensureLiveFallback();
      if (fb) fb.activate();
    }
    startRetryCountdown(delay);
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      connectWebSocket(true);
    }, delay);
  }

  // Calm status: only show a countdown for longer waits, never flicker.
  function startRetryCountdown(delayMs) {
    if (retryCountdownTimer) { clearInterval(retryCountdownTimer); retryCountdownTimer = null; }
    if (delayMs < 2000) return;
    const deadline = Date.now() + delayMs;
    const tick = () => {
      if (lastWsKey !== "wsReconnecting") return;
      const remain = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      $("ws-status").textContent = `${t("wsReconnecting")} ${remain}s`;
    };
    tick();
    retryCountdownTimer = setInterval(tick, 250);
  }

  function connectWebSocket(isRetry = false) {
    if (!isRetry) wsAuthFailed = false;
    if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
    clearWsTimers();
    // Bump the generation first: every handler of the previous socket is
    // now stale and will be ignored even if it fires after we replace it.
    const generation = ++wsGeneration;
    discardSocket(ws);
    ws = null;
    if (!token) {
      setWsStatus(false, "wsAuth");
      showAuthModal();
      return;
    }
    if (wsAuthFailed) return;

    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${location.host}/ws?token=${encodeURIComponent(token)}`;
    const socket = new WebSocket(url);
    ws = socket;
    const isCurrent = () => generation === wsGeneration && ws === socket;

    // A socket stuck in CONNECTING (dead network, hung proxy) must not
    // leave the dashboard in "reconnecting" forever.
    connectTimer = setTimeout(() => {
      connectTimer = null;
      if (!isCurrent() || socket.readyState === WebSocket.OPEN) return;
      discardSocket(socket);
      ws = null;
      const fb = ensureLiveFallback();
      if (fb) fb.activate();
      setWsStatus(false, "wsReconnecting");
      scheduleReconnect();
    }, WS_CONNECT_TIMEOUT_MS);

    // Dead-connection watchdog: any inbound frame (state, pong) re-arms it.
    // If nothing arrives within the window the socket is a zombie, so force
    // it closed and reconnect instead of showing a stale "live" status.
    const armWatchdog = () => {
      if (watchdogTimer) clearTimeout(watchdogTimer);
      watchdogTimer = setTimeout(() => {
        watchdogTimer = null;
        if (!isCurrent()) return;
        discardSocket(socket);
        ws = null;
        clearWsTimers();
        setWsStatus(false, "wsReconnecting");
        scheduleReconnect();
      }, WS_WATCHDOG_MS);
    };

    socket.onopen = () => {
      if (!isCurrent()) return;
      if (connectTimer) { clearTimeout(connectTimer); connectTimer = null; }
      reconnectAttempt = 0;
      if (liveFallback) liveFallback.deactivate();
      fallbackActive = false;
      fallbackMode = "ws";
      setWsStatus(true, "wsLive");
      hideAuthModal();
      armWatchdog();
      if (heartbeatTimer) clearInterval(heartbeatTimer);
      heartbeatTimer = setInterval(() => {
        if (!isCurrent() || socket.readyState !== WebSocket.OPEN) return;
        lastPingSentAt = Date.now();
        try { socket.send("ping"); } catch (_) { discardSocket(socket); }
      }, WS_HEARTBEAT_MS);
    };

    socket.onmessage = (evt) => {
      if (!isCurrent()) return;
      reconnectAttempt = 0;
      armWatchdog();
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "ping") {
          try { socket.send("pong"); } catch (_) {}
          return;
        }
        if (msg.type === "pong") {
          if (lastPingSentAt > 0) {
            lastLatencyMs = Math.max(1, Date.now() - lastPingSentAt);
            setWsStatus(true, "wsLive");
          }
          return;
        }
        if (msg.state) renderState(msg.state);
      } catch (err) {
        console.error("WS parse error", err);
      }
    };

    socket.onclose = (evt) => {
      if (!isCurrent()) return;
      ws = null;
      clearWsTimers();
      if (evt.code === 4401) {
        // Bad token: stop retrying entirely until the user reconnects
        // manually through the auth form.
        wsAuthFailed = true;
        if (liveFallback) liveFallback.deactivate();
        setWsStatus(false, "wsInvalid");
        showAuthModal(t("authErr"));
        return;
      }
      setWsStatus(false, "wsReconnecting");
      scheduleReconnect();
    };

    socket.onerror = () => {
      if (!isCurrent()) return;
      // Do not flap the status to "offline" on a transient error: the
      // browser always follows with onclose, which owns status + retry.
      // Closing here just makes that close (and the fast retry) happen now.
      try { socket.close(); } catch (_) {}
    };
  }

  // Recover instantly when the network returns or the tab becomes visible
  // again instead of waiting out the backoff timer.
  function reconnectNowIfNeeded() {
    if (wsAuthFailed || !token) return;
    if (ws && ws.readyState === WebSocket.OPEN) {
      lastPingSentAt = Date.now();
      try { ws.send("ping"); } catch (_) {}
      return;
    }
    reconnectAttempt = 0;
    connectWebSocket(true);
    const fb = ensureLiveFallback();
    if (fb) fb.syncNow(false);
  }
  window.addEventListener("online", reconnectNowIfNeeded);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") reconnectNowIfNeeded();
  });

  async function openBundle(bundleId) {
    if (!bundleId) return;
    let detail = (currentState?.bundles || []).find((b) => b.id === bundleId) || { id: bundleId };
    try {
      detail = await api("GET", `/api/bundles/${encodeURIComponent(bundleId)}`);
    } catch (err) {
      console.warn("bundle detail fallback", err);
    }
    $("bundle-title").textContent = `${t("bundleTitle")} ${detail.id || bundleId}`;
    $("bundle-meta").innerHTML = [
      detail.agent_id ? `<span class="tag mono">@${escapeHtml(detail.agent_id)}</span>` : "",
      `<span class="tag">${detail.syntax_ok ? escapeHtml(t("syntaxOk")) : escapeHtml(t("syntaxBad"))}</span>`,
      `<span class="tag">${detail.pushed ? escapeHtml(t("pushedLabel")) : escapeHtml(t("storedLabel"))}</span>`,
      detail.branch_name ? `<span class="tag mono">${escapeHtml(detail.branch_name)}</span>` : "",
      detail.test_command ? `<span class="tag mono" dir="ltr">${escapeHtml(detail.test_command)}</span>` : "",
    ].join("");
    $("bundle-summary").textContent = detail.summary || "";
    const files = detail.files || [];
    $("bundle-files").innerHTML = files.length
      ? files.map((f) => `<div class="bundle-file"><span class="mono" dir="ltr">${escapeHtml(f.action || "update")} ${escapeHtml(f.path)}</span><pre class="test-output" dir="ltr">${escapeHtml((f.content || "").slice(0, 4000))}</pre></div>`).join("")
      : `<div class="empty-state">${escapeHtml(t("emptyBundles"))}</div>`;
    $("bundle-test-output").textContent = detail.test_output || "";
    $("bundle-modal").classList.remove("hidden");
  }

  function renderContext() {
    const el = $("context-list");
    if (!el) return;
    el.innerHTML = contextEntries.length ? contextEntries.map((e) => `
      <div class="context-item">
        <div class="msg-head">
          <span class="mono" dir="ltr">${escapeHtml(e.key)}</span>
          <button type="button" class="btn btn-ghost btn-small context-delete-btn" data-key="${escapeHtml(e.key)}">${escapeHtml(t("deleteBtn"))}</button>
        </div>
        <div class="msg-body">${escapeHtml(e.value)}</div>
        <div class="muted mono">${escapeHtml(t("updatedByLabel"))} ${escapeHtml(e.updated_by || "")} · ${escapeHtml(relativeAge(e.updated_at))}</div>
      </div>`).join("")
      : `<div class="empty-state">${escapeHtml(t("emptyContext"))}</div>`;
    el.querySelectorAll(".context-delete-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api("DELETE", `/api/context/${encodeURIComponent(btn.dataset.key)}`);
          await loadContext();
        } catch (err) { notify(err.message, "error"); }
      });
    });
  }

  async function loadContext() {
    if (!token) return;
    try {
      const data = await api("GET", "/api/context");
      if (Array.isArray(data)) contextEntries = data;
      else if (Array.isArray(data.entries)) contextEntries = data.entries;
      else if (data.context && typeof data.context === "object") {
        contextEntries = Object.entries(data.context).map(([key, value]) =>
          typeof value === "object" && value !== null ? { key, ...value } : { key, value: String(value) });
      } else contextEntries = [];
    } catch (err) {
      console.warn("context load fallback", err);
      contextEntries = [];
    }
    renderContext();
  }

  function fallbackJoinPrompt({ provider, role, tier, max_slots, agent_id, model_name, verifier_score }) {
    const modelArg = model_name ? ` --model ${model_name}` : "";
    const scoreArg = verifier_score != null ? ` --verifier-score ${verifier_score}` : "";
    const host = location.hostname || "<VPS_IP>";
    return [
      `Join the Cloud Swarm Hub as a ${provider} agent using the swarm-teamwork skill, in a persistent autonomous loop.`,
      ``,
      `export SWARM_SSH_TARGET="swarm@${host}"`,
      `export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"`,
      `python3 skills/swarm-teamwork/scripts/swarm_client.py register --id ${agent_id} --provider ${provider} --tier ${tier} --role ${role} --max-slots ${max_slots}${modelArg}${scoreArg}`,
      `# Export the returned id as SWARM_AGENT_ID (id "auto" = unlimited zero-numbering scaling).`,
      `# Then loop forever: swarm_wait.py --agent "$SWARM_AGENT_ID" --mode single --auto-ack`,
      `# -> start claimed tasks automatically (ask only @coordinator on the board if blocked)`,
      `# -> implement/test strictly inside owned_paths -> deliver + report to @coordinator -> wait again.`,
    ].join("\n");
  }

  async function executeStudioCommand(rawText) {
    if (!Studio || typeof Studio.parseSlashCommand !== "function") {
      await api("POST", "/api/messages", { sender_id: "user", kind: "chat", content: rawText });
      return;
    }
    const parsed = Studio.parseSlashCommand(rawText, currentView);
    if (parsed.kind === "noop") {
      if (parsed.reason === "help") openPalette("/");
      return;
    }
    if (parsed.kind === "mode") {
      await switchCollaborationMode(parsed.mode);
      return;
    }
    if (parsed.kind === "view") {
      if (COLLABORATION_MODES.includes(parsed.view)) await switchCollaborationMode(parsed.view);
      else setView(parsed.view);
      return;
    }
    if (parsed.kind === "reconnect") {
      reconnectNowIfNeeded();
      notify(t("toastSynced"), "ok");
      return;
    }
    if (parsed.kind === "policy") {
      await api("PATCH", "/api/policy", { routing_policy: parsed.policy });
      notify(t("toastPolicySet"), "ok");
      return;
    }
    if (parsed.kind === "swap") {
      await api("POST", "/api/roles/swap", { node_a: parsed.node_a, node_b: parsed.node_b });
      notify(t("toastSwapped"), "ok");
      return;
    }
    if (parsed.kind === "goal") {
      await api("POST", "/api/goals", {
        title: parsed.title,
        description: parsed.description || parsed.title,
        repo_url: null,
      });
      notify(t("toastGoalSent"), "ok");
      return;
    }
    if (parsed.kind === "task") {
      const activeGoal = ((currentState && currentState.goals) || []).find((g) => g.status === "active")
        || ((currentState && currentState.goals) || [])[0];
      if (!activeGoal) {
        notify(t("toastNoGoal"), "warn");
        return;
      }
      await api("POST", "/api/tasks", {
        goal_id: activeGoal.id,
        created_by: "user",
        tasks: [{
          title: parsed.title,
          description: parsed.description || parsed.title,
          owned_paths: parsed.owned_paths || [],
          wave: Math.max(1, activeGoal.current_wave || 1),
          kind: "feature",
          difficulty: "medium",
        }],
      });
      notify(t("toastTaskQueued"), "ok");
      return;
    }
    if (parsed.kind === "video_generate") {
      const q = parsed.quality_tier || "pro";
      await api("POST", "/api/cinema/generate", {
        prompt: parsed.prompt,
        duration_sec: parsed.duration_sec || 15,
        aspect_ratio: parsed.aspect_ratio || "16:9",
        quality: q,
        quality_tier: q,
        generation_budget: parsed.generation_budget || "economy",
      });
      setView("cinema");
      notify(t("toastVideoQueued"), "ok");
      return;
    }
    if (parsed.kind === "video_edit") {
      await api("POST", "/api/cinema/edit", {
        project_id: parsed.project_id,
        start_sec: parsed.start_sec,
        end_sec: parsed.end_sec,
        instruction: parsed.instruction,
        edit_layer: parsed.edit_layer || "auto",
      });
      setView("cinema");
      notify(t("toastVideoEditQueued"), "ok");
      return;
    }
    if (parsed.kind === "message") {
      if (COLLABORATION_MODES.includes(parsed.view)) setView(parsed.view);
      await api("POST", "/api/messages", { sender_id: "user", kind: "chat", content: parsed.text });
    }
  }

  function updateComposerAutocomplete() {
    const input = $("studio-composer-input");
    const pop = $("composer-autocomplete");
    if (!input || !pop || !Studio) return;
    const val = input.value;
    let items = [];
    if (val.startsWith("/") && !val.includes(" ")) {
      items = Studio.getSlashSuggestions(val).map((s) => ({
        insert: s.cmd + " ",
        label: s.usage,
        desc: t(s.descKey),
      }));
    } else {
      const m = val.match(/@([a-zA-Z0-9._-]*)$/);
      if (m) {
        const prefix = val.slice(0, m.index);
        items = Studio.getMentionSuggestions(m[1], (currentState && currentState.nodes) || []).map((tag) => ({
          insert: prefix + tag + " ",
          label: tag,
          desc: "",
        }));
      }
    }
    if (!items.length) {
      pop.classList.add("hidden");
      pop.innerHTML = "";
      return;
    }
    pop.innerHTML = items.map((item, idx) => `
      <button type="button" class="ac-item" data-ac-idx="${idx}">
        <span class="mono">${escapeHtml(item.label)}</span>
        <span class="muted">${escapeHtml(item.desc)}</span>
      </button>`).join("");
    pop.classList.remove("hidden");
    pop.querySelectorAll(".ac-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        const chosen = items[Number(btn.dataset.acIdx)];
        if (chosen) {
          input.value = chosen.insert;
          input.focus();
          pop.classList.add("hidden");
        }
      });
    });
  }

  function openPalette(initialQuery = "") {
    const modal = $("palette-modal");
    const input = $("palette-input");
    if (!modal || !input) return;
    modal.classList.remove("hidden");
    input.value = initialQuery;
    renderPaletteItems(initialQuery);
    input.focus();
  }

  function closePalette() {
    const modal = $("palette-modal");
    if (modal) modal.classList.add("hidden");
  }

  function renderPaletteItems(query) {
    const box = $("palette-results");
    if (!box || !Studio) return;
    Studio.renderCommandPalette(box, query, currentState, {
      t,
      escapeHtml,
      onSwitchMode: (mode) => {
        closePalette();
        if (COLLABORATION_MODES.includes(mode)) switchCollaborationMode(mode);
        else setView(mode);
      },
      onSelectNode: (nodeId) => {
        selectedSwarmNodeId = nodeId;
        setView("swarm");
        if (currentState) renderStudioEnhancements(currentState);
        closePalette();
      },
      onPolicyChange: async (policy) => {
        closePalette();
        try {
          await api("PATCH", "/api/policy", { routing_policy: policy });
          notify(t("toastPolicySet"), "ok");
        } catch (err) { notify(err.message, "error"); }
      },
      onReconnect: () => {
        closePalette();
        reconnectNowIfNeeded();
        notify(t("toastSynced"), "ok");
      },
      onOpenAddAgent: (preset) => { closePalette(); openAddAgentPreset(preset); },
      onSlashCommand: (cmd) => {
        closePalette();
        const input = $("studio-composer-input");
        if (input) {
          input.value = cmd + " ";
          input.focus();
          updateComposerAutocomplete();
        }
      },
    });
  }

  // Event Listeners
  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    token = $("token-input").value.trim();
    localStorage.setItem(STORAGE_KEY, token);
    try {
      const state = await api("GET", "/api/state");
      renderState(state);
      loadContext();
      hideAuthModal();
      connectWebSocket();
    } catch (_) {
      // handled in api()
    }
  });

  $("btn-token").addEventListener("click", () => showAuthModal());

  $("ws-status").addEventListener("click", async () => {
    if (!token) { showAuthModal(); return; }
    reconnectNowIfNeeded();
    const fb = ensureLiveFallback();
    if (fb) {
      const r = await fb.syncNow(true);
      if (r && r.ok) {
        lastLatencyMs = r.latencyMs;
        setWsStatus(true, fallbackActive ? (fallbackMode === "sse" ? "wsLiveSse" : "wsLiveSync") : "wsLive");
        notify(t("toastSynced"), "ok");
      }
    }
  });

  if ($("btn-theme")) {
    $("btn-theme").addEventListener("click", () => {
      const order = ["dark", "light", "auto"];
      const next = order[(order.indexOf(theme) + 1) % order.length];
      applyTheme(next);
    });
  }

  if ($("btn-palette")) $("btn-palette").addEventListener("click", () => openPalette(""));
  if ($("btn-close-palette")) $("btn-close-palette").addEventListener("click", closePalette);
  if ($("palette-input")) {
    $("palette-input").addEventListener("input", (e) => renderPaletteItems(e.target.value));
  }
  if ($("palette-modal")) {
    $("palette-modal").addEventListener("click", (e) => { if (e.target === $("palette-modal")) closePalette(); });
  }

  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openPalette("");
    } else if (e.key === "Escape") {
      closePalette();
      closeTaskDrawer();
      if ($("new-task-modal")) $("new-task-modal").classList.add("hidden");
    }
  });

  if ($("studio-composer-input")) {
    $("studio-composer-input").addEventListener("input", updateComposerAutocomplete);
  }
  if ($("studio-composer-form")) {
    $("studio-composer-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = $("studio-composer-input");
      const raw = input.value.trim();
      if (!raw) return;
      try {
        await executeStudioCommand(raw);
        input.value = "";
        if ($("composer-autocomplete")) $("composer-autocomplete").classList.add("hidden");
      } catch (err) {
        notify(err.message, "error");
      }
    });
  }

  document.querySelectorAll("[data-composer-insert]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = $("studio-composer-input");
      if (!input) return;
      input.value = btn.dataset.composerInsert;
      input.focus();
      updateComposerAutocomplete();
    });
  });

  document.querySelectorAll('[data-composer-action="reconnect"]').forEach((btn) => {
    btn.addEventListener("click", () => {
      reconnectNowIfNeeded();
      notify(t("toastSynced"), "ok");
    });
  });

  document.querySelectorAll(".policy-btn[data-policy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api("PATCH", "/api/policy", { routing_policy: btn.dataset.policy });
        notify(t("toastPolicySet"), "ok");
      } catch (err) {
        notify(err.message, "error");
      }
    });
  });

  document.querySelectorAll("[data-board-mode]").forEach((btn) => {
    btn.addEventListener("click", () => setBoardMode(btn.dataset.boardMode));
  });

  document.querySelectorAll("[data-lang]").forEach((btn) => {
    btn.addEventListener("click", () => applyLanguage(btn.dataset.lang));
  });

  $("goal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("goal-title").value.trim();
    const description = $("goal-desc").value.trim();
    const repo_url = $("goal-repo").value.trim() || null;
    if (!title || !description) return;
    try {
      await api("POST", "/api/goals", { title, description, repo_url });
      $("goal-title").value = "";
      $("goal-desc").value = "";
      notify(t("toastGoalSent"), "ok");
    } catch (err) {
      notify("Failed to launch goal: " + err.message, "error");
    }
  });

  if ($("btn-new-task")) $("btn-new-task").addEventListener("click", openNewTaskModal);
  if ($("btn-new-task-top")) $("btn-new-task-top").addEventListener("click", openNewTaskModal);
  if ($("btn-close-new-task")) {
    $("btn-close-new-task").addEventListener("click", () => $("new-task-modal").classList.add("hidden"));
  }
  if ($("new-task-form")) {
    $("new-task-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const activeGoal = ((currentState && currentState.goals) || []).find((g) => g.status === "active")
        || ((currentState && currentState.goals) || [])[0];
      if (!activeGoal) { notify(t("toastNoGoal"), "warn"); return; }
      const owned = $("nt-paths").value.split(",").map((s) => s.trim()).filter(Boolean);
      const item = {
        title: $("nt-title").value.trim(),
        description: $("nt-desc").value.trim(),
        kind: $("nt-kind").value,
        difficulty: $("nt-diff").value,
        wave: Math.max(0, parseInt($("nt-wave").value, 10) || 1),
        owned_paths: owned,
      };
      const prov = $("nt-provider").value.trim();
      if (prov) item.preferred_provider = prov;
      const testCmd = $("nt-test").value.trim();
      if (testCmd) item.test_command = testCmd;
      const crit = $("nt-criteria").value.trim();
      if (crit) item.acceptance_criteria = crit;
      try {
        await api("POST", "/api/tasks", { goal_id: activeGoal.id, created_by: "user", tasks: [item] });
        $("new-task-form").reset();
        $("new-task-modal").classList.add("hidden");
        notify(t("toastTaskQueued"), "ok");
      } catch (err) {
        notify(err.message, "error");
      }
    });
  }

  if ($("btn-close-task-drawer")) $("btn-close-task-drawer").addEventListener("click", closeTaskDrawer);
  if ($("task-drawer-backdrop")) {
    $("task-drawer-backdrop").addEventListener("click", (e) => {
      if (e.target === $("task-drawer-backdrop")) closeTaskDrawer();
    });
  }

  $("btn-swap").addEventListener("click", async () => {
    const node_a = $("swap-a").value;
    const node_b = $("swap-b").value;
    if (!node_a || !node_b || node_a === node_b) return;
    try {
      await api("POST", "/api/roles/swap", { node_a, node_b });
      notify(t("toastSwapped"), "ok");
    } catch (err) {
      notify("Swap failed: " + err.message, "error");
    }
  });

  $("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const content = $("chat-input").value.trim();
    if (!content) return;
    try {
      if (content.startsWith("/")) {
        await executeStudioCommand(content);
      } else {
        await api("POST", "/api/messages", { sender_id: "user", kind: "chat", content });
      }
      $("chat-input").value = "";
    } catch (err) {
      notify("Failed to send message: " + err.message, "error");
    }
  });

  document.querySelectorAll(".filter-btn[data-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      taskFilter = btn.dataset.filter;
      document.querySelectorAll(".filter-btn[data-filter]").forEach((b) => b.classList.toggle("active", b === btn));
      if (currentState) renderState(currentState);
    });
  });

  document.querySelectorAll("[data-msg-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      msgFilter = btn.dataset.msgFilter;
      document.querySelectorAll("[data-msg-filter]").forEach((b) => b.classList.toggle("active", b === btn));
      if (currentState) renderState(currentState);
    });
  });

  // Roster filters (scalable to 100+ nodes)
  $("roster-search").addEventListener("input", (e) => {
    rosterSearch = e.target.value.trim();
    if (currentState) renderState(currentState);
  });
  $("roster-role-filter").addEventListener("change", (e) => {
    rosterRole = e.target.value;
    if (currentState) renderState(currentState);
  });
  $("roster-provider-filter").addEventListener("change", (e) => {
    rosterProvider = e.target.value;
    if (currentState) renderState(currentState);
  });
  $("roster-status-filter").addEventListener("change", (e) => {
    rosterStatus = e.target.value;
    if (currentState) renderState(currentState);
  });
  $("btn-compact").addEventListener("click", () => {
    compactGrid = !compactGrid;
    $("btn-compact").classList.toggle("active", compactGrid);
    if (currentState) renderState(currentState);
  });

  // Add Agent generator
  $("btn-add-agent").addEventListener("click", () => openAddAgentPreset(null));
  $("btn-close-add-agent").addEventListener("click", () => $("add-agent-modal").classList.add("hidden"));
  $("btn-close-bundle").addEventListener("click", () => $("bundle-modal").classList.add("hidden"));
  $("add-agent-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      provider: $("aa-provider").value,
      role: $("aa-role").value,
      tier: $("aa-tier").value,
      max_slots: Math.min(20, Math.max(1, parseInt($("aa-slots").value, 10) || 1)),
      agent_id: $("aa-agent-id").value.trim() || "auto",
    };
    const aaModel = $("aa-model") ? $("aa-model").value.trim() : "";
    if (aaModel) payload.model_name = aaModel;
    const aaScore = $("aa-score") ? parseInt($("aa-score").value, 10) : NaN;
    if (!Number.isNaN(aaScore) && aaScore >= 1 && aaScore <= 20) {
      payload.verifier_score = aaScore;
    }
    try {
      const data = await api("POST", "/api/join-prompt", payload);
      $("aa-prompt").value = data.prompt || data.cli_snippet || fallbackJoinPrompt(payload);
      $("aa-status").textContent = "";
    } catch (err) {
      // Clean client-side fallback when the backend endpoint is not deployed yet.
      console.warn("join-prompt fallback", err);
      $("aa-prompt").value = fallbackJoinPrompt(payload);
      $("aa-status").textContent = "";
    }
  });
  $("btn-copy-prompt").addEventListener("click", async () => {
    const text = $("aa-prompt").value;
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {
      $("aa-prompt").select();
      document.execCommand("copy");
    }
    $("aa-status").textContent = t("copiedMsg");
    notify(t("copiedMsg"), "ok");
  });

  // Shared blackboard
  $("btn-refresh-context").addEventListener("click", loadContext);
  $("context-details").addEventListener("toggle", (e) => { if (e.target.open) loadContext(); });
  $("context-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = $("context-key").value.trim();
    const value = $("context-value").value.trim();
    if (!key || !value) return;
    try {
      await api("PUT", `/api/context/${encodeURIComponent(key)}`, { value, updated_by: "user" });
      $("context-key").value = "";
      $("context-value").value = "";
      await loadContext();
      notify(t("toastSaved"), "ok");
    } catch (err) { notify(err.message, "error"); }
  });

  document.querySelectorAll(".view-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetMode = btn.dataset.viewTarget;
      if (COLLABORATION_MODES.includes(targetMode)) {
        switchCollaborationMode(targetMode);
      } else {
        setView("overview");
      }
    });
  });

  // Boot
  applyTheme(theme);
  setView(localStorage.getItem("cloud_swarm_view") || "overview");
  setBoardMode(boardMode);
  applyLanguage(lang);
  if (!token) {
    showAuthModal();
  } else {
    const fb = ensureLiveFallback();
    if (fb) {
      fb.fetchInitialState().catch(() => {});
    }
    loadContext();
    connectWebSocket();
  }
})();
