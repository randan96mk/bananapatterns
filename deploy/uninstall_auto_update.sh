#!/bin/bash
# 🚀 Auto-deploy: remove the systemd timer and service (the app itself keeps running):
#   sudo ./deploy/uninstall_auto_update.sh
# Idempotent: nothing installed is fine. data/auto_update.json and logs/auto_update.log are left in place.
set -eu
if [ "$(id -u)" -ne 0 ]; then
    echo "Run it with sudo: sudo ./deploy/uninstall_auto_update.sh" >&2
    exit 1
fi
command -v systemctl >/dev/null 2>&1 || { echo "systemctl not found: nothing to remove." >&2; exit 1; }
UNIT_DIR=/etc/systemd/system
echo "Stopping and disabling bananapatterns-update.timer"
systemctl disable --now bananapatterns-update.timer 2>/dev/null || true
systemctl stop bananapatterns-update.service 2>/dev/null || true
for f in "$UNIT_DIR/bananapatterns-update.timer" "$UNIT_DIR/bananapatterns-update.service"; do
    if [ -e "$f" ]; then echo "Removing $f"; rm -f "$f"; fi
done
echo "Reloading systemd"
systemctl daemon-reload
echo "Auto-deploy removed. Deploy by hand with ./docker.sh update."
