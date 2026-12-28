#!/usr/bin/env bash
# QwenDive Ubuntu X11 Isolated Client Launcher
# Modes:
#   ./client/start_qwendive_ubuntu.sh                  # Main desktop (:1); set QWENDIVE_SSH_HOST to auto-open an SSH tunnel
#   ./client/start_qwendive_ubuntu.sh --wake           # Wake immediately on startup
#   ./client/start_qwendive_ubuntu.sh --xephyr --wake  # Isolated 1920x1080 Xephyr (:2) sandbox window
#   ./client/start_qwendive_ubuntu.sh --stop           # Stop QwenDive client, Xephyr sandbox, and SSH tunnel
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_PY="${QWENDIVE_PYTHON:-${REPO_ROOT}/../.venv/bin/python}"
if [ ! -x "${VENV_PY}" ]; then
  VENV_PY="${REPO_ROOT}/.venv/bin/python"
fi

if [ -f "${REPO_ROOT}/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "${REPO_ROOT}/.env"
  set +a
fi

SSH_HOST="${QWENDIVE_SSH_HOST:-}"
TUNNEL_PORT="${QWENDIVE_LOCAL_PORT:-8151}"
REMOTE_PORT="${QWENDIVE_REMOTE_PORT:-8151}"
RUNTIME_DIR="${QWENDIVE_PROFILE_DIR:-${HOME}/.qwendive}"
PA_ISOLATED_LIB="${QWENDIVE_PORTAUDIO_LIB:-}"
if [ -n "${PA_ISOLATED_LIB}" ] && [ -d "${PA_ISOLATED_LIB}" ]; then
  export LD_LIBRARY_PATH="${PA_ISOLATED_LIB}:${LD_LIBRARY_PATH:-}"
fi
mkdir -p "${RUNTIME_DIR}"
TUNNEL_PID_FILE="${RUNTIME_DIR}/ssh_tunnel.pid"
XEPHYR_PID_FILE="${RUNTIME_DIR}/xephyr.pid"

stop_all() {
  systemctl --user stop qwendive-client.service 2>/dev/null || true
  pkill -f "client/qwendive_app.py" 2>/dev/null || true
  if [ -f "${XEPHYR_PID_FILE}" ]; then
    kill "$(cat "${XEPHYR_PID_FILE}")" 2>/dev/null || true
    rm -f "${XEPHYR_PID_FILE}"
  fi
  if [ -f "${TUNNEL_PID_FILE}" ]; then
    kill "$(cat "${TUNNEL_PID_FILE}")" 2>/dev/null || true
    rm -f "${TUNNEL_PID_FILE}"
  fi
  if [ -n "${SSH_HOST}" ]; then
    pkill -f "ssh .*127.0.0.1:${TUNNEL_PORT}:127.0.0.1:${REMOTE_PORT} ${SSH_HOST}" 2>/dev/null || true
  fi
  echo "[QwenDive] Stopped client, Xephyr sandbox (if active), and SSH tunnel."
}

USE_XEPHYR=0
USE_SYSTEMD=0
APP_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --stop)
      stop_all
      exit 0
      ;;
    --xephyr)
      USE_XEPHYR=1
      ;;
    --systemd)
      USE_SYSTEMD=1
      ;;
    *)
      APP_ARGS+=("$arg")
      ;;
  esac
done

# 1. Optionally open an authenticated loopback SSH tunnel when QWENDIVE_SSH_HOST is set
if [ -n "${SSH_HOST}" ] && ! python3 -c "import socket; s=socket.create_connection(('127.0.0.1', ${TUNNEL_PORT}), 0.8); s.close()" 2>/dev/null; then
  echo "[QwenDive] Opening SSH tunnel 127.0.0.1:${TUNNEL_PORT} -> ${SSH_HOST}:127.0.0.1:${REMOTE_PORT} ..."
  nohup setsid ssh -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
    -N -L "127.0.0.1:${TUNNEL_PORT}:127.0.0.1:${REMOTE_PORT}" "${SSH_HOST}" </dev/null >"${RUNTIME_DIR}/ssh_tunnel.log" 2>&1 &
  echo $! > "${TUNNEL_PID_FILE}"
  for _ in $(seq 1 25); do
    if python3 -c "import socket; s=socket.create_connection(('127.0.0.1', ${TUNNEL_PORT}), 0.5); s.close()" 2>/dev/null; then
      break
    fi
    sleep 0.2
  done
fi

# 2. Optional Xephyr (:2) isolated 1920x1080 virtual desktop sandbox
TARGET_DISPLAY="${DISPLAY:-:1}"
if [ "${USE_XEPHYR}" -eq 1 ]; then
  SANDBOX_DISPLAY="${QWENDIVE_SANDBOX_DISPLAY:-:2}"
  if ! [ -S "/tmp/.X11-unix/X${SANDBOX_DISPLAY#:}" ]; then
    echo "[QwenDive] Launching isolated Xephyr virtual desktop on ${SANDBOX_DISPLAY} (1920x1080)..."
    nohup setsid env DISPLAY="${DISPLAY:-:1}" Xephyr "${SANDBOX_DISPLAY}" -screen 1920x1080 -br -ac -noreset -title "QwenDive Isolated Desktop (${SANDBOX_DISPLAY})" </dev/null >/dev/null 2>&1 &
    echo $! > "${XEPHYR_PID_FILE}"
    sleep 0.8
  fi
  export QWENDIVE_XEPHYR_MODE=1
  TARGET_DISPLAY="${SANDBOX_DISPLAY}"
fi

export DISPLAY="${TARGET_DISPLAY}"
export PYTHONPATH="${REPO_ROOT}:${PYTHONPATH:-}"

if [ "${USE_SYSTEMD}" -eq 1 ] && command -v systemd-run >/dev/null 2>&1; then
  systemctl --user stop qwendive-client.service 2>/dev/null || true
  exec systemd-run --user --unit=qwendive-client --collect \
    -p MemoryMax=2G -p CPUQuota=200% \
    --setenv=DISPLAY="${DISPLAY}" \
    --setenv=XAUTHORITY="${XAUTHORITY:-}" \
    --setenv=XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" \
    --setenv=QWENDIVE_XEPHYR_MODE="${QWENDIVE_XEPHYR_MODE:-0}" \
    --setenv=LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}" \
    --working-directory="${REPO_ROOT}" \
    "${VENV_PY}" "${REPO_ROOT}/client/qwendive_app.py" "${APP_ARGS[@]}"
else
  cd "${REPO_ROOT}"
  exec "${VENV_PY}" "${REPO_ROOT}/client/qwendive_app.py" "${APP_ARGS[@]}"
fi
