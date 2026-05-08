#!/bin/bash

set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

APP_NAME="合同审查官"
VENV_ROOT="$SCRIPT_DIR/.venv"
HASH_FILE="$VENV_ROOT/requirements.sha256"
INSTALL_LOG="$VENV_ROOT/install.log"
VENV_PYTHON="$VENV_ROOT/bin/python3"
STREAMLIT_EXE="$VENV_ROOT/bin/streamlit"
PREFERRED_PORT=8501

fail_launch() {
  local message="$1"
  local detail="${2:-}"
  echo "[ERROR] $message"
  if [[ -n "$detail" ]]; then
    echo "[INFO] $detail"
  fi
  exit 1
}

get_python_version() {
  local python_path="$1"
  "$python_path" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")' 2>/dev/null
}

is_supported_python() {
  local version_text="$1"
  local major minor
  major="${version_text%%.*}"
  minor="$(echo "$version_text" | cut -d. -f2)"

  if [[ -z "$major" || -z "$minor" ]]; then
    return 1
  fi

  if (( major != 3 )); then
    return 1
  fi

  if (( minor < 11 )); then
    return 1
  fi

  return 0
}

find_python_command() {
  local candidates=(
    "python3.13"
    "python3.12"
    "python3.11"
    "python3"
    "/opt/homebrew/bin/python3"
    "/usr/local/bin/python3"
    "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"
    "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3"
    "/Library/Frameworks/Python.framework/Versions/3.11/bin/python3"
  )
  local candidate resolved_path version_text

  for candidate in "${candidates[@]}"; do
    if [[ "$candidate" == /* ]]; then
      resolved_path="$candidate"
    else
      resolved_path="$(command -v "$candidate" 2>/dev/null || true)"
    fi

    if [[ -z "$resolved_path" || ! -x "$resolved_path" ]]; then
      continue
    fi

    version_text="$(get_python_version "$resolved_path")"
    if [[ -n "$version_text" ]] && is_supported_python "$version_text"; then
      echo "$resolved_path"
      return 0
    fi
  done

  return 1
}

test_venv_healthy() {
  local python_path="$1"
  if [[ ! -x "$python_path" ]]; then
    return 1
  fi

  "$python_path" -c "import sys; print(sys.executable)" >/dev/null 2>&1
}

reset_venv() {
  if [[ -e "$VENV_ROOT" ]]; then
    echo "[INFO] Existing .venv is invalid for this machine. Rebuilding..."
    rm -rf "$VENV_ROOT"
  fi
}

get_file_hash() {
  local file_path="$1"
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$file_path" | awk '{print $1}'
    return 0
  fi

  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$file_path" | awk '{print $1}'
    return 0
  fi

  "$PYTHON_CMD" - "$file_path" <<'PY'
import hashlib
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
print(hashlib.sha256(path.read_bytes()).hexdigest())
PY
}

get_available_port() {
  local start_port="${1:-8501}"
  local max_attempts="${2:-30}"
  local current_port="$start_port"
  local attempt=0

  while (( attempt < max_attempts )); do
    if "$VENV_PYTHON" - "$current_port" <<'PY'
import socket
import sys

port = int(sys.argv[1])
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    sock.bind(("127.0.0.1", port))
except OSError:
    sys.exit(1)
finally:
    sock.close()
PY
    then
      echo "$current_port"
      return 0
    fi

    current_port=$((current_port + 1))
    attempt=$((attempt + 1))
  done

  return 1
}

PYTHON_CMD="$(find_python_command)" || fail_launch "Python 3.11+ was not found." "Install Python 3.11, 3.12, or 3.13, then run the launcher again."
PYTHON_VERSION="$(get_python_version "$PYTHON_CMD")"

if ! test_venv_healthy "$VENV_PYTHON"; then
  reset_venv
fi

if [[ ! -x "$VENV_PYTHON" ]]; then
  echo "[1/5] Creating virtual environment..."
  echo "[INFO] Using Python $PYTHON_VERSION from $PYTHON_CMD"
  "$PYTHON_CMD" -m venv "$VENV_ROOT" || fail_launch "Failed to create virtual environment." "Possible causes: broken Python installation, insufficient permissions, or low disk space."
fi

echo "[2/5] Checking dependency status..."
mkdir -p "$VENV_ROOT"

if ! test_venv_healthy "$VENV_PYTHON"; then
  reset_venv
  echo "[2/5] Recreating virtual environment for current machine..."
  "$PYTHON_CMD" -m venv "$VENV_ROOT" || fail_launch "Failed to rebuild virtual environment." "The copied .venv likely points to another machine or another operating system."
fi

REQ_HASH="$(get_file_hash "$SCRIPT_DIR/requirements.txt")"
INSTALLED_HASH=""
if [[ -f "$HASH_FILE" ]]; then
  INSTALLED_HASH="$(head -n 1 "$HASH_FILE" | tr -d '\r\n')"
fi

NEED_INSTALL="true"
if [[ -x "$STREAMLIT_EXE" && "$REQ_HASH" == "$INSTALLED_HASH" ]]; then
  NEED_INSTALL="false"
fi

if [[ "$NEED_INSTALL" == "true" ]]; then
  echo "[3/5] Installing or updating dependencies..."
  {
    echo "===== ${APP_NAME} install log ====="
    echo "Time: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "Python: $PYTHON_CMD"
    echo
  } > "$INSTALL_LOG"

  "$VENV_PYTHON" -m pip install --upgrade pip >> "$INSTALL_LOG" 2>&1 || fail_launch "pip upgrade failed." "See .venv/install.log for details. Check network, permissions, or pip environment."
  "$VENV_PYTHON" -m pip install -r "$SCRIPT_DIR/requirements.txt" >> "$INSTALL_LOG" 2>&1 || fail_launch "Dependency installation failed." "See .venv/install.log for details. Common causes: network timeout, incompatible Python version, insufficient permissions, or antivirus blocking."

  printf '%s\n' "$REQ_HASH" > "$HASH_FILE"
else
  echo "[3/5] Dependencies unchanged, skipping reinstall."
fi

APP_PORT="$(get_available_port "$PREFERRED_PORT" 30)" || fail_launch "No available local port was found." "Ports from 8501 to 8530 are all occupied. Close another app or widen the search range."
APP_URL="http://localhost:${APP_PORT}"
if [[ "$APP_PORT" != "$PREFERRED_PORT" ]]; then
  echo "[INFO] Port $PREFERRED_PORT is busy. Using port $APP_PORT instead."
fi

echo "[4/5] Preparing browser launch..."
(
  sleep 6
  open "$APP_URL" >/dev/null 2>&1 || true
) &

echo "[5/5] Starting ${APP_NAME}..."
echo "[URL] $APP_URL"
exec "$VENV_PYTHON" -m streamlit run "$SCRIPT_DIR/main.py" --server.headless true --server.port "$APP_PORT"
