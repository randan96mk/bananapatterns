#!/bin/bash
# 🚀 Auto-deploy: install the systemd timer that runs deploy/auto_update.sh every 2 minutes (on the server, once):
#   sudo ./deploy/install_auto_update.sh
# Idempotent: running it again rewrites the two units and restarts the timer. Remove with uninstall_auto_update.sh.
set -eu
if [ "$(id -u)" -ne 0 ] || [ -z "${SUDO_USER:-}" ] || [ "${SUDO_USER}" = "root" ]; then
    echo "Run it with sudo from your own user: sudo ./deploy/install_auto_update.sh" >&2
    exit 1
fi
command -v systemctl >/dev/null 2>&1 || { echo "systemctl not found: this needs a systemd server (Ubuntu)." >&2; exit 1; }
REPO="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_DIR=/etc/systemd/system
SERVICE="$UNIT_DIR/bananapatterns-update.service"
TIMER="$UNIT_DIR/bananapatterns-update.timer"
chmod +x "$REPO/deploy/auto_update.sh"

echo "Writing $SERVICE (runs as $SUDO_USER in $REPO)"
cat >"$SERVICE" <<EOF
[Unit]
Description=Banana Patterns auto-deploy: pull main and rebuild when it moved
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=oneshot
User=$SUDO_USER
WorkingDirectory=$REPO
ExecStart=$REPO/deploy/auto_update.sh
EOF

echo "Writing $TIMER (every 2 minutes)"
cat >"$TIMER" <<EOF
[Unit]
Description=Banana Patterns auto-deploy check every 2 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=2min
Persistent=true

[Install]
WantedBy=timers.target
EOF

echo "Reloading systemd and starting the timer"
systemctl daemon-reload
systemctl enable --now bananapatterns-update.timer
systemctl restart bananapatterns-update.timer
systemctl --no-pager status bananapatterns-update.timer || true
echo ""
echo "Check it with:"
echo "  systemctl list-timers bananapatterns-update.timer"
echo "  journalctl -u bananapatterns-update.service -n 50"
echo "  tail -f $REPO/logs/auto_update.log"
