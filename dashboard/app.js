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
    return status;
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
    if (!nodes.length) {
      rosterEl.innerHTML = `<div class="empty-state">${escapeHtml(t("emptyRoster"))}</div>`;
    } else {
      rosterEl.innerHTML = nodes
        .map((n) => {
          const pct = Math.min(100, Math.round((n.active_slots / Math.max(1, n.max_slots)) * 100));
          const roleOptions = ["coordinator", "coder", "verifier"]
            .map((r) => `<option value="${r}" ${n.role === r ? "selected" : ""}>${r}</option>`)
            .join("");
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
              </div>
              <div class="node-footer">
                <span class="mono">${escapeHtml(t("slots"))} ${n.active_slots}/${n.max_slots}</span>
                <div class="slot-bar"><div class="slot-fill" style="width:${pct}%"></div></div>
              </div>
            </div>`;
        })
        .join("");

      rosterEl.querySelectorAll(".role-select").forEach((sel) => {
        sel.addEventListener("change", async (e) => {
          const nodeA = e.target.dataset.node;
          const newRole = e.target.value;
          try {
            await api("POST", "/api/roles/swap", { node_a: nodeA, new_role: newRole });
          } catch (err) {
            console.error(err);
          }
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
      tasksEl.innerHTML = filtered
        .map((task) => {
          const paths = (task.owned_paths || []).length ? task.owned_paths.join(", ") : t("unrestricted");
          const branch = task.branch_name ? `<span class="tag mono">${escapeHtml(task.branch_name)}</span>` : "";
          const owner = task.assigned_to ? `<span class="tag mono">@${escapeHtml(task.assigned_to)}</span>` : "";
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
                ${owner}
                ${branch}
              </div>
              <div class="path-list" dir="ltr" title="File Ownership Lock">${escapeHtml(t("lockPrefix"))} ${escapeHtml(paths)}</div>
            </article>`;
        })
        .join("");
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

  // Event Listeners
  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    token = $("token-input").value.trim();
    localStorage.setItem(STORAGE_KEY, token);
    try {
      const state = await api("GET", "/api/state");
      renderState(state);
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

  // Boot
  applyLanguage(lang);
  if (!token) {
    showAuthModal();
  } else {
    connectWebSocket();
  }
})();
