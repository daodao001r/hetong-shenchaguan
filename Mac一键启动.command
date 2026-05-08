#!/bin/bash

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

if [[ ! -f "$SCRIPT_DIR/launch_legalshield_desktop_mac.command" ]]; then
  echo "[ERROR] 缺少启动文件：launch_legalshield_desktop_mac.command"
  read -r -p "Press Enter to close..."
  exit 1
fi

chmod +x "$SCRIPT_DIR/launch_legalshield_desktop_mac.command" 2>/dev/null || true
exec /bin/bash "$SCRIPT_DIR/launch_legalshield_desktop_mac.command"
