/* Cloud Swarm Hub — Bilingual (EN / FA) Live Dashboard Controller */
(() => {
  const STORAGE_KEY = "cloud_swarm_api_token";
  const LANG_KEY = "cloud_swarm_lang";
  let token = localStorage.getItem(STORAGE_KEY) || "";
  let lang = localStorage.getItem(LANG_KEY) || "en";
  let currentState = null;
  let taskFilter = "all";
  let ws = null;
  let reconnectTimer = null;
  let lastWsOnline = false;
  let lastWsKey = "wsOffline";
  let rosterSearch = "";
  let rosterRole = "all";
  let rosterProvider = "all";
  let rosterStatus = "all";
  let compactGrid = false;
  let contextEntries = [];

  const I18N = {
    en: {
      authTitle: "Connect to Cloud Swarm Hub",
      authSubtitle: "Enter your SWARM_API_TOKEN to unlock live WebSocket telemetry and controls.",
      apiTokenLabel: "API Token",
      tokenPlaceholder: "Enter SWARM_API_TOKEN",
      connectBtn: "Connect",
      codingSplit: "Coding Split",
      polSaveAg: "Save AG (Muse Heavy)",
      polBalanced: "Balanced",
      polAllHands: "All-Hands",
      tokenBtn: "Token",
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
      wsLive: "Live",
      wsOffline: "Offline",
      wsAuth: "Auth Required",
      wsInvalid: "Invalid Token",
      wsReconnecting: "Reconnecting...",
      repoReady: "Git Mirror: Ready",
      repoOff: "Git Mirror: Off",
      statusSleeping: "Sleeping • 0 tokens",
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
    },
    fa: {
      authTitle: "اتصال به Cloud Swarm Hub",
      authSubtitle: "توکن SWARM_API_TOKEN را وارد کنید تا داشبورد زنده و کنترل‌های تیم باز شود.",
      apiTokenLabel: "توکن API",
      tokenPlaceholder: "مقدار SWARM_API_TOKEN را وارد کنید",
      connectBtn: "اتصال",
      codingSplit: "تقسیم کدنویسی",
      polSaveAg: "ذخیره AG (کدنویسی با Muse)",
      polBalanced: "متوازن ۵۰/۵۰",
      polAllHands: "حداکثر سرعت",
      tokenBtn: "توکن",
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
      wsLive: "آنلاین",
      wsOffline: "آفلاین",
      wsAuth: "نیاز به توکن",
      wsInvalid: "توکن نامعتبر",
      wsReconnecting: "اتصال مجدد...",
      repoReady: "آینه Git: فعال",
      repoOff: "آینه Git: غیرفعال",
      statusSleeping: "خواب • ۰ توکن",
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
    },
  };

  const $ = (id) => document.getElementById(id);
  const t = (key) => (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;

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
    return escapeHtml(text).replace(
      /@([a-zA-Z0-9][a-zA-Z0-9._-]*)/g,
      '<span class="mention">@$1</span>'
    );
  }

  function setWsStatus(online, labelKey) {
    lastWsOnline = online;
    lastWsKey = labelKey || (online ? "wsLive" : "wsOffline");
    const el = $("ws-status");
    el.textContent = t(lastWsKey);
    el.className = "status-chip " + (online ? "status-online" : "status-offline");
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
      throw new Error("Unauthorized");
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

  function renderState(state) {
    currentState = state;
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
                ${badges}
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
          } catch (err) { console.error(err); }
        });
      });
      rosterEl.querySelectorAll(".drain-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try { await api("POST", `/api/nodes/${encodeURIComponent(btn.dataset.node)}/drain`, {}); }
          catch (err) { alert(err.message); }
        });
      });
      rosterEl.querySelectorAll(".remove-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm(`${t("confirmRemove")} ${btn.dataset.node}?`)) return;
          try { await api("DELETE", `/api/nodes/${encodeURIComponent(btn.dataset.node)}`); }
          catch (err) { alert(err.message); }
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
        const cards = filtered.filter((task) => task.wave === wave).map((task) => {
          const paths = (task.owned_paths || []).length ? task.owned_paths.join(", ") : t("unrestricted");
          const bundle = bundles.find((b) => b.branch_name && b.branch_name === task.branch_name)
            || bundles.find((b) => (b.task_ids || []).includes(task.id));
          const branch = task.branch_name
            ? `<button type="button" class="tag mono branch-btn" data-bundle="${escapeHtml(bundle ? bundle.id : "")}" data-branch="${escapeHtml(task.branch_name)}">${escapeHtml(task.branch_name)}</button>` : "";
          const owner = task.assigned_to ? `<span class="tag mono">@${escapeHtml(task.assigned_to)}</span>` : "";
          const reviewer = task.reviewer_id ? `<span class="tag mono">${escapeHtml(t("reviewerLabel"))}: @${escapeHtml(task.reviewer_id)}</span>` : "";
          const testBadge = task.test_command ? `<span class="tag mono" dir="ltr" title="${escapeHtml(task.test_command)}">test: ${escapeHtml(task.test_command)}</span>` : "";
          const cancel = task.status !== "done"
            ? `<button type="button" class="btn btn-ghost btn-small cancel-task-btn" data-task="${escapeHtml(task.id)}">${escapeHtml(t("cancelBtn"))}</button>` : "";
          return `
            <article class="task-card">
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
                ${owner}${reviewer}${branch}${testBadge}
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
          <div class="wave-cards">${cards}</div>
        </section>`;
      }).join("");

      tasksEl.querySelectorAll(".cancel-task-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm(`${t("confirmCancelTask")} ${btn.dataset.task}?`)) return;
          try { await api("DELETE", `/api/tasks/${encodeURIComponent(btn.dataset.task)}`); }
          catch (err) { alert(err.message); }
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
    if (!messages.length) {
      feedEl.innerHTML = `<div class="empty-state">${escapeHtml(t("emptyMessages"))}</div>`;
    } else {
      const wasAtBottom = feedEl.scrollHeight - feedEl.scrollTop - feedEl.clientHeight < 60;
      feedEl.innerHTML = messages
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

  function connectWebSocket() {
    if (reconnectTimer) clearTimeout(reconnectTimer);
    if (ws) {
      try { ws.close(); } catch (_) {}
      ws = null;
    }
    if (!token) {
      setWsStatus(false, "wsAuth");
      showAuthModal();
      return;
    }

    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${location.host}/ws?token=${encodeURIComponent(token)}`;
    ws = new WebSocket(url);

    ws.onopen = () => {
      setWsStatus(true, "wsLive");
      hideAuthModal();
    };

    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.state) renderState(msg.state);
      } catch (err) {
        console.error("WS parse error", err);
      }
    };

    ws.onclose = (evt) => {
      if (evt.code === 4401) {
        setWsStatus(false, "wsInvalid");
        showAuthModal(t("authErr"));
        return;
      }
      setWsStatus(false, "wsReconnecting");
      reconnectTimer = setTimeout(connectWebSocket, 3000);
    };

    ws.onerror = () => {
      setWsStatus(false, "wsOffline");
    };
  }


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
        } catch (err) { alert(err.message); }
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

  function fallbackJoinPrompt({ provider, role, tier, max_slots, agent_id }) {
    const host = location.hostname || "<VPS_IP>";
    return [
      `Join the Cloud Swarm Hub as a ${provider} agent using the swarm-teamwork skill, in a persistent autonomous loop.`,
      ``,
      `export SWARM_SSH_TARGET="swarm@${host}"`,
      `export SWARM_SSH_PASSWORD="<SWARM_SSH_PASSWORD>"`,
      `python3 skills/swarm-teamwork/scripts/swarm_client.py register --id ${agent_id} --provider ${provider} --tier ${tier} --role ${role} --max-slots ${max_slots}`,
      `# Export the returned id as SWARM_AGENT_ID (id "auto" = unlimited zero-numbering scaling).`,
      `# Then loop forever: swarm_wait.py --agent "$SWARM_AGENT_ID" --mode single --auto-ack`,
      `# -> start claimed tasks automatically (ask only @coordinator on the board if blocked)`,
      `# -> implement/test strictly inside owned_paths -> deliver + report to @coordinator -> wait again.`,
    ].join("\n");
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

  document.querySelectorAll(".policy-btn[data-policy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api("PATCH", "/api/policy", { routing_policy: btn.dataset.policy });
      } catch (err) {
        console.error(err);
      }
    });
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
    } catch (err) {
      alert("Failed to launch goal: " + err.message);
    }
  });

  $("btn-swap").addEventListener("click", async () => {
    const node_a = $("swap-a").value;
    const node_b = $("swap-b").value;
    if (!node_a || !node_b || node_a === node_b) return;
    try {
      await api("POST", "/api/roles/swap", { node_a, node_b });
    } catch (err) {
      alert("Swap failed: " + err.message);
    }
  });

  $("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const content = $("chat-input").value.trim();
    if (!content) return;
    try {
      await api("POST", "/api/messages", { sender_id: "user", kind: "chat", content });
      $("chat-input").value = "";
    } catch (err) {
      alert("Failed to send message: " + err.message);
    }
  });

  document.querySelectorAll(".filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      taskFilter = btn.dataset.filter;
      document.querySelectorAll(".filter-btn").forEach((b) => b.classList.toggle("active", b === btn));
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
  $("btn-add-agent").addEventListener("click", () => $("add-agent-modal").classList.remove("hidden"));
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
    } catch (err) { alert(err.message); }
  });

  // Boot
  applyLanguage(lang);
  if (!token) {
    showAuthModal();
  } else {
    connectWebSocket();
  }
})();
