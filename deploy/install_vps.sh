#!/usr/bin/env bash
# Idempotent Debian/Ubuntu VPS installer for Cloud Swarm Hub
# Sets up: Locked `swarm` user (Password + optional Key, BOTH pinned to ForceCommand `bin-swarm-gate`),
# Secret random Dashboard URL, and hardened Systemd service.
set -euo pipefail

APP_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SWARM_HOME="/opt/swarm"
SWARM_USER="swarm"
AGENT_PUBKEY=""
SWARM_PORT_ARG="80"
SWARM_HOST_ARG="0.0.0.0"
REPO_URL_ARG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --agent-pubkey)
      AGENT_PUBKEY="$2"
      shift 2
      ;;
    --port)
      SWARM_PORT_ARG="$2"
      shift 2
      ;;
    --host)
      SWARM_HOST_ARG="$2"
      shift 2
      ;;
    --repo-url)
      REPO_URL_ARG="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

# --- .env helpers (idempotent; safe to re-run the installer) ---
# Append KEY=value only when KEY is absent (never clobbers operator edits).
ensure_env_default() {
  local key="$1" value="$2"
  if ! sudo grep -q "^${key}=" "${SWARM_HOME}/.env" 2>/dev/null; then
    echo "${key}=${value}" | sudo tee -a "${SWARM_HOME}/.env" >/dev/null
  fi
}

# Set KEY=value, removing every previous KEY= line first (deduplication).
set_env_var() {
  local key="$1" value="$2" tmp
  tmp="$(mktemp)"
  sudo grep -v "^${key}=" "${SWARM_HOME}/.env" >"${tmp}" || true
  echo "${key}=${value}" >>"${tmp}"
  sudo tee "${SWARM_HOME}/.env" <"${tmp}" >/dev/null
  rm -f "${tmp}"
}

# Collapse duplicate KEY= lines in .env, keeping the last occurrence of
# each key and preserving comments/blank lines and overall order.
dedupe_env_file() {
  sudo python3 - "${SWARM_HOME}/.env" <<'PYEOF'
import sys
from pathlib import Path

path = Path(sys.argv[1])
lines = path.read_text(encoding="utf-8").splitlines()
last_index = {}
for i, line in enumerate(lines):
    if "=" in line and not line.lstrip().startswith("#"):
        last_index[line.split("=", 1)[0].strip()] = i
kept = [
    line
    for i, line in enumerate(lines)
    if "=" not in line
    or line.lstrip().startswith("#")
    or last_index.get(line.split("=", 1)[0].strip()) == i
]
path.write_text("\n".join(kept) + "\n", encoding="utf-8")
PYEOF
}

echo "[1/7] Ensuring system dependencies (git, python3-venv, sqlite3, rsync)..."
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -qq
sudo apt-get install -y -qq git python3-venv python3-pip sqlite3 rsync openssh-client

echo "[2/7] Creating locked system user '${SWARM_USER}' (no sudo, no interactive shell)..."
if ! id "${SWARM_USER}" >/dev/null 2>&1; then
  sudo useradd --system --create-home --home-dir "${SWARM_HOME}" --shell /bin/sh "${SWARM_USER}"
fi

echo "[3/7] Syncing Cloud Swarm Hub application to ${SWARM_HOME}/app..."
sudo mkdir -p "${SWARM_HOME}/app" "${SWARM_HOME}/data" "${SWARM_HOME}/worktrees" "${SWARM_HOME}/repo" "${SWARM_HOME}/.ssh"
sudo rsync -a --delete \
  --exclude '.venv' \
  --exclude '.git' \
  --exclude '__pycache__' \
  --exclude 'data' \
  --exclude '.env' \
  "${APP_SRC}/" "${SWARM_HOME}/app/"

echo "[4/7] Creating Python virtualenv and installing dependencies..."
if [[ ! -x "${SWARM_HOME}/.venv/bin/python" ]]; then
  sudo python3 -m venv "${SWARM_HOME}/.venv"
fi
sudo "${SWARM_HOME}/.venv/bin/pip" install -q --upgrade pip
sudo "${SWARM_HOME}/.venv/bin/pip" install -q -r "${SWARM_HOME}/app/requirements.txt"

echo "[5/7] Generating random credentials (API Token, Secret Dashboard URL, Locked Agent SSH Password)..."
if [[ ! -f "${SWARM_HOME}/.env" ]]; then
  TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  DASH_SLUG="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
  SWARM_PASS="$(python3 -c 'import secrets, string; a=string.ascii_letters+string.digits; print("".join(secrets.choice(a) for _ in range(24)))')"
  sudo tee "${SWARM_HOME}/.env" >/dev/null <<EOF
SWARM_API_TOKEN=${TOKEN}
SWARM_DASHBOARD_PATH=${DASH_SLUG}
SWARM_SSH_PASSWORD=${SWARM_PASS}
SWARM_HOST=${SWARM_HOST_ARG}
SWARM_PORT=${SWARM_PORT_ARG}
SWARM_DB_PATH=${SWARM_HOME}/data/swarm.db
SWARM_ROUTING_POLICY=save_ag
SWARM_LEASE_SECONDS=1200
SWARM_WORKTREE_DIR=${SWARM_HOME}/worktrees
SWARM_BASE_BRANCH=main
SWARM_AUTO_PUSH=0
SWARM_OFFLINE_SECONDS=180
SWARM_BUNDLE_OFFLINE_SECONDS=1800
SWARM_VERIFIER_RATIO=4
SWARM_ACK_TIMEOUT_SECONDS=120
EOF
else
  if ! sudo grep -q '^SWARM_DASHBOARD_PATH=' "${SWARM_HOME}/.env"; then
    DASH_SLUG="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
    echo "SWARM_DASHBOARD_PATH=${DASH_SLUG}" | sudo tee -a "${SWARM_HOME}/.env" >/dev/null
  fi
  if ! sudo grep -q '^SWARM_SSH_PASSWORD=' "${SWARM_HOME}/.env"; then
    SWARM_PASS="$(python3 -c 'import secrets, string; a=string.ascii_letters+string.digits; print("".join(secrets.choice(a) for _ in range(24)))')"
    echo "SWARM_SSH_PASSWORD=${SWARM_PASS}" | sudo tee -a "${SWARM_HOME}/.env" >/dev/null
  fi
fi

# v2 & Cinema v5 defaults for existing installs too (only added when absent; VPS never installs/runs ffmpeg).
sudo mkdir -p "${SWARM_HOME}/data/media"
ensure_env_default SWARM_OFFLINE_SECONDS 180
ensure_env_default SWARM_BUNDLE_OFFLINE_SECONDS 1800
ensure_env_default SWARM_VERIFIER_RATIO 4
ensure_env_default SWARM_ACK_TIMEOUT_SECONDS 120
ensure_env_default SWARM_MEDIA_DIR "${SWARM_HOME}/data/media"
ensure_env_default SWARM_MEDIA_MAX_FILE_BYTES 536870912
ensure_env_default SWARM_MEDIA_TTL_HOURS 72
ensure_env_default SWARM_ACCOUNT_BUDGET_WINDOW_SECONDS 86400

# Optional repo wiring: --repo-url <git_ssh_or_https_url>
# Initializes a deploy key, points the Hub at ${SWARM_HOME}/repo with
# auto-push enabled, clones the repo when the directory is still empty,
# and deduplicates .env keys so re-running never stacks stale values.
if [[ -n "${REPO_URL_ARG}" ]]; then
  sudo mkdir -p "${SWARM_HOME}/.ssh" "${SWARM_HOME}/repo"
  if [[ ! -f "${SWARM_HOME}/.ssh/deploy_key" ]]; then
    sudo ssh-keygen -t ed25519 -N "" -C "swarm-hub-deploy" -f "${SWARM_HOME}/.ssh/deploy_key" >/dev/null
  fi
  sudo chmod 600 "${SWARM_HOME}/.ssh/deploy_key"
  sudo chmod 644 "${SWARM_HOME}/.ssh/deploy_key.pub"
  set_env_var SWARM_REPO_DIR "${SWARM_HOME}/repo"
  set_env_var SWARM_REPO_URL "${REPO_URL_ARG}"
  set_env_var SWARM_AUTO_PUSH 1
  set_env_var SWARM_GIT_SSH_COMMAND "ssh -i ${SWARM_HOME}/.ssh/deploy_key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
  dedupe_env_file
  if [[ ! -d "${SWARM_HOME}/repo/.git" ]]; then
    if [[ -z "$(sudo ls -A "${SWARM_HOME}/repo")" ]]; then
      echo "Cloning ${REPO_URL_ARG} into ${SWARM_HOME}/repo (add the deploy public key to the repo if this fails)..."
      sudo env GIT_SSH_COMMAND="ssh -i ${SWARM_HOME}/.ssh/deploy_key -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" \
        git clone "${REPO_URL_ARG}" "${SWARM_HOME}/repo" || \
        echo "WARNING: repo clone failed; add ${SWARM_HOME}/.ssh/deploy_key.pub as a deploy key, then re-run with --repo-url." >&2
    else
      echo "WARNING: ${SWARM_HOME}/repo is non-empty and not a git repo; leaving it untouched." >&2
    fi
  fi
fi

# Apply the generated random password strictly to the locked `swarm` account
LIVE_SWARM_PASS="$(sudo grep '^SWARM_SSH_PASSWORD=' "${SWARM_HOME}/.env" | cut -d= -f2)"
echo "${SWARM_USER}:${LIVE_SWARM_PASS}" | sudo chpasswd

# Wrapper script invoked by SSH ForceCommand
sudo tee "${SWARM_HOME}/bin-swarm-gate" >/dev/null <<'EOF'
#!/bin/sh
set -eu
export PYTHONPATH="/opt/swarm/app"
export SWARM_ENV_FILE="/opt/swarm/.env"
exec /opt/swarm/.venv/bin/python -m hub.gate
EOF
sudo chmod 755 "${SWARM_HOME}/bin-swarm-gate"

if [[ -n "${AGENT_PUBKEY}" && -f "${AGENT_PUBKEY}" ]]; then
  PUB_LINE="$(tr -d '\r\n' < "${AGENT_PUBKEY}")"
  FORCED="restrict,command=\"${SWARM_HOME}/bin-swarm-gate\" ${PUB_LINE}"
  sudo touch "${SWARM_HOME}/.ssh/authorized_keys"
  if ! sudo grep -Fq "${PUB_LINE}" "${SWARM_HOME}/.ssh/authorized_keys"; then
    echo "${FORCED}" | sudo tee -a "${SWARM_HOME}/.ssh/authorized_keys" >/dev/null
  fi
fi

sudo chown -R "${SWARM_USER}:${SWARM_USER}" "${SWARM_HOME}"
sudo chmod 700 "${SWARM_HOME}/.ssh"
if [[ -f "${SWARM_HOME}/.ssh/authorized_keys" ]]; then
  sudo chmod 600 "${SWARM_HOME}/.ssh/authorized_keys"
fi
sudo chmod 600 "${SWARM_HOME}/.env"

echo "[6/7] Configuring scoped OpenSSH ForceCommand + PasswordAuthentication ONLY for user '${SWARM_USER}'..."
sudo mkdir -p /etc/ssh/sshd_config.d
sudo tee /etc/ssh/sshd_config.d/99-swarm.conf >/dev/null <<EOF
# Managed by Cloud Swarm Hub:
# Global concurrency hardening for 50-100+ simultaneous agents.
# NOTE: MaxStartups / MaxSessions / ClientAlive* are GLOBAL sshd options
# and MUST appear BEFORE the Match block below, or sshd -t will fail.
MaxStartups 60:30:200
MaxSessions 100
ClientAliveInterval 30
ClientAliveCountMax 6

# Allows password or key auth strictly for the locked '${SWARM_USER}' user,
# while ForceCommand blocks all interactive shells and arbitrary commands.
Match User ${SWARM_USER}
    PasswordAuthentication yes
    KbdInteractiveAuthentication no
    PubkeyAuthentication yes
    ForceCommand ${SWARM_HOME}/bin-swarm-gate
    AllowTcpForwarding no
    X11Forwarding no
    AllowAgentForwarding no
    PermitTTY no
EOF
sudo chmod 644 /etc/ssh/sshd_config.d/99-swarm.conf

# Ensure main sshd_config includes sshd_config.d
if ! sudo grep -Eq '^\s*Include\s+/etc/ssh/sshd_config\.d/\*\.conf' /etc/ssh/sshd_config; then
  sudo sed -i '1i Include /etc/ssh/sshd_config.d/*.conf' /etc/ssh/sshd_config
fi
sudo sshd -t
sudo systemctl reload ssh 2>/dev/null || sudo systemctl reload sshd

echo "[7/7] Installing and starting systemd service 'swarm-hub'..."
sudo cp "${SWARM_HOME}/app/deploy/swarm-hub.service" /etc/systemd/system/swarm-hub.service
sudo systemctl daemon-reload
sudo systemctl enable swarm-hub.service
sudo systemctl restart swarm-hub.service
sleep 2
sudo systemctl is-active --quiet swarm-hub.service

LIVE_PORT="$(sudo grep '^SWARM_PORT=' "${SWARM_HOME}/.env" | cut -d= -f2)"
LIVE_SLUG="$(sudo grep '^SWARM_DASHBOARD_PATH=' "${SWARM_HOME}/.env" | cut -d= -f2)"
PUBLIC_IP="$(curl -sf --max-time 3 https://api.ipify.org 2>/dev/null || echo '<VPS_IP>')"

echo "Cloud Swarm Hub is LIVE!"
if [[ "${LIVE_PORT}" == "80" ]]; then
  echo "Dashboard URL: http://${PUBLIC_IP}/${LIVE_SLUG}"
else
  echo "Dashboard URL: http://${PUBLIC_IP}:${LIVE_PORT}/${LIVE_SLUG}"
fi
echo "Agent SSH User: ${SWARM_USER}@${PUBLIC_IP} (Password-auth + ForceCommand enabled)"
if [[ -n "${REPO_URL_ARG}" && -f "${SWARM_HOME}/.ssh/deploy_key.pub" ]]; then
  echo "Repo: ${REPO_URL_ARG} -> ${SWARM_HOME}/repo (SWARM_AUTO_PUSH=1)"
  echo "Deploy public key (add it to the repo with write access):"
  sudo cat "${SWARM_HOME}/.ssh/deploy_key.pub"
fi
