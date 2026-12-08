"""Wave 2A: Gemini-like dashboard with SWARM + TEAMWORK views.

Static assertions over dashboard/index.html, styles.css and app.js:
tabs/views present and wired, existing controls/IDs preserved, no external
assets, bilingual labels, escaped rendering, Wave 1A reconnect preserved.
"""

import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "dashboard" / "styles.css").read_text(encoding="utf-8")
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")


def test_node_syntax_check():
    node = shutil.which("node")
    if not node:
        return
    proc = subprocess.run(
        [node, "--check", str(ROOT / "dashboard" / "app.js")],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_view_tabs_present():
    for view in ("overview", "swarm", "teamwork"):
        assert f'data-view-target="{view}"' in HTML
    assert ">SWARM<" in HTML and ">TEAMWORK<" in HTML
    assert 'role="tablist"' in HTML
    assert '<body data-view="overview">' in HTML


def test_swarm_and_teamwork_panels_present():
    assert 'id="swarm-topology-panel"' in HTML
    assert 'id="swarm-topology"' in HTML
    assert 'id="teamwork-summary-panel"' in HTML
    assert 'id="teamwork-summary"' in HTML


def test_tab_wiring_and_persistence():
    assert "function setView(view)" in JS
    assert "document.body.dataset.view = currentView;" in JS
    assert 'querySelectorAll(".view-tab")' in JS
    assert "btn.dataset.viewTarget" in JS
    assert "aria-selected" in JS
    assert "cloud_swarm_view" in JS  # view survives reload
    # Invalid values fall back to overview instead of a blank page.
    assert '["overview", "swarm", "teamwork"].includes(view)' in JS


def test_views_render_from_live_state():
    assert "function renderSwarmTopology(nodes)" in JS
    assert "function renderTeamworkSummary(state, activeGoal)" in JS
    assert "renderSwarmTopology(nodes);" in JS
    assert "renderTeamworkSummary(state, activeGoal);" in JS
    # Topology groups by role, highlights coordinator, dims offline.
    for role in ("coordinator", "coder", "verifier"):
        assert f'"{role}"' in JS
    assert "topo-coordinator" in JS and "topo-offline" in JS
    assert "n.active_slots" in JS and "n.last_seen" in JS
    # Teamwork summary: goal/wave, task counts by status, bundles, board, blackboard.
    assert "byStatus[task.status]" in JS
    assert "state.bundles" in JS and "state.messages" in JS
    assert "contextEntries.length" in JS


def test_rendered_values_are_escaped():
    topo = JS[JS.index("function renderSwarmTopology"):JS.index("function renderTeamworkSummary")]
    assert "escapeHtml(n.id)" in topo
    assert "escapeHtml(n.provider)" in topo
    summary = JS[JS.index("function renderTeamworkSummary"):JS.index("function showAuthModal")]
    assert "escapeHtml(activeGoal.title)" in summary


def test_existing_controls_and_ids_preserved():
    for element_id in (
        "auth-modal", "auth-form", "token-input", "ws-status",
        "goal-form", "goal-title", "goal-desc", "goal-repo", "repo-indicator",
        "roster-list", "roster-search", "roster-role-filter",
        "roster-provider-filter", "roster-status-filter", "btn-compact",
        "swap-a", "swap-b", "btn-swap",
        "tasks-container", "status-filters",
        "messages-feed", "chat-form", "chat-input",
        "bundles-list", "bundles-count", "bundle-modal", "bundle-files",
        "context-list", "context-form", "context-key", "context-value",
        "btn-refresh-context", "add-agent-modal", "add-agent-form",
        "aa-prompt", "btn-add-agent", "btn-token",
        "m-goal", "m-agents", "m-tasks", "m-bundles",
        "pol-save_ag", "pol-balanced", "pol-all_hands", "lang-en", "lang-fa",
    ):
        assert f'id="{element_id}"' in HTML, f"missing #{element_id}"
    # Handlers for those controls still wired in app.js.
    for marker in ('$("goal-form")', '$("chat-form")', '$("context-form")',
                   '$("btn-swap")', '$("auth-form")', "openBundle"):
        assert marker in JS, marker


def test_no_external_assets():
    for src, name in ((HTML, "index.html"), (CSS, "styles.css"), (JS, "app.js")):
        assert "http://" not in src, name
        assert "https://" not in src, name
        assert "fonts.googleapis" not in src, name
        assert "cdn" not in src.lower(), name
    assert "@import" not in CSS
    assert 'src="/static/app.js"' in HTML
    assert 'href="/static/styles.css"' in HTML


def test_bilingual_view_labels():
    for key in ("viewOverview", "swarmTopologySub", "teamworkSummarySub",
                "roleCoordinator", "twGoal", "twTasksByStatus"):
        assert JS.count(f"{key}:") >= 2, f"{key} must exist in en and fa"
    assert 'data-i18n="viewOverview"' in HTML
    assert 'dir="rtl"' not in HTML  # dir is switched at runtime for fa
    assert 'document.documentElement.dir = lang === "fa" ? "rtl" : "ltr";' in JS


def test_view_css_rules():
    assert 'body[data-view="swarm"] #swarm-topology-panel' in CSS
    assert 'body[data-view="teamwork"] #teamwork-summary-panel' in CSS
    assert ".view-tab.active" in CSS
    assert ".topo-coordinator" in CSS and ".topo-offline" in CSS
    assert "prefers-color-scheme: light" in CSS  # light + dark friendly
    assert "@media (max-width:" in CSS  # responsive
    # RTL-safe logical property for the topology accent edge.
    assert "border-inline-start" in CSS


def test_wave1a_reconnect_logic_preserved():
    for marker in (
        "wsGeneration", "discardSocket", "scheduleReconnect",
        "WS_FIRST_RETRY_MS = 500", "WS_MAX_RETRY_MS = 15000",
        'socket.send("ping")', "armWatchdog",
        'window.addEventListener("online"',
        'document.addEventListener("visibilitychange"',
        "evt.code === 4401", "wsAuthFailed",
    ):
        assert marker in JS, marker
    assert "setTimeout(connectWebSocket, 3000)" not in JS


def test_reconnect_countdown_is_calm():
    assert "function startRetryCountdown(delayMs)" in JS
    assert "if (delayMs < 2000) return;" in JS  # no flicker on fast retries
    assert "startRetryCountdown(delay);" in JS
