#!/usr/bin/env bash
# Install or update the BBQ gateway on Raspberry Pi OS (Bookworm or later).
# Run from the repository checkout:  sudo ./deploy/install.sh
# (Later updates can also be installed from the web page: Settings -> Software update.)
# Safe to re-run: it updates the code and keeps /etc/bbq/config.toml and the
# history in /var/lib/bbq.
set -euo pipefail

APP_DIR=/opt/bbq
CONF_DIR=/etc/bbq
CONF="$CONF_DIR/config.toml"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo $0" >&2
    exit 1
fi
if ! command -v apt-get >/dev/null; then
    echo "This script expects Raspberry Pi OS / Debian (apt-get not found)." >&2
    exit 1
fi

echo "==> Installing system packages"
apt-get update -qq
apt-get install -y -qq python3 python3-venv bluez rfkill iw rsync openssl curl >/dev/null

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "Python 3.11 or newer is required (found $(python3 --version)). Use Raspberry Pi OS Bookworm or later." >&2
    exit 1
fi

echo "==> Enabling Bluetooth"
rfkill unblock bluetooth || true
systemctl enable --now bluetooth

echo "==> Creating service user 'bbq'"
if ! id bbq >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /usr/sbin/nologin bbq
fi
usermod -aG bluetooth bbq

echo "==> Copying code to $APP_DIR"
mkdir -p "$APP_DIR"
rsync -a --delete --exclude .venv --exclude archive --exclude '*.db' --exclude '*.csv' \
    --exclude __pycache__ --exclude '.pytest_cache' "$REPO/" "$APP_DIR/"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$APP_DIR/.venv/bin/pip" install --quiet "$APP_DIR"

if [[ ! -f "$CONF" ]]; then
    echo "==> Writing $CONF"
    mkdir -p "$CONF_DIR"
    topic="bbq-$(openssl rand -hex 10)"
    host="$(hostname)"
    sed -e "s|^topic = \"\"|topic = \"$topic\"|" \
        -e "s|^public_url = \"http://bbq-pi:8080\"|public_url = \"http://$host.local:8080\"|" \
        "$REPO/config.example.toml" > "$CONF"
    echo "    ntfy topic: $topic"
else
    echo "==> Keeping existing $CONF"
fi
chown root:bbq "$CONF"
chmod 640 "$CONF"

if [[ -d /etc/NetworkManager/conf.d ]]; then
    echo "==> Disabling Wi-Fi power saving (NetworkManager)"
    printf '[connection]\nwifi.powersave = 2\n' > /etc/NetworkManager/conf.d/bbq-wifi-powersave.conf
    systemctl reload NetworkManager || true
fi
# The NetworkManager setting applies from the next (re)connect; also switch it
# off now on any wireless interface.
if command -v iw >/dev/null; then
    for dev in /sys/class/net/*/wireless; do
        [[ -e "$dev" ]] || continue
        iface="$(basename "$(dirname "$dev")")"
        iw dev "$iface" set power_save off 2>/dev/null && echo "    power saving off on $iface"
    done
fi

echo "==> Installing systemd service"
install -m 644 "$APP_DIR/deploy/bbq.service" /etc/systemd/system/bbq.service
# In-app updates: the page asks, this root job installs the latest release.
install -d -m 755 /usr/local/lib/bbq
install -m 755 "$APP_DIR/deploy/update.sh" /usr/local/lib/bbq/update.sh
install -m 644 "$APP_DIR/deploy/bbq-update.service" /etc/systemd/system/bbq-update.service
install -m 644 "$APP_DIR/deploy/bbq-update.path" /etc/systemd/system/bbq-update.path
systemctl daemon-reload
systemctl enable bbq
systemctl enable --now bbq-update.path
systemctl restart bbq

sleep 3
if systemctl is-active --quiet bbq; then
    echo
    echo "Done. The gateway is running."
    echo "  Web page:     http://$(hostname).local:8080  (or http://$(hostname -I | awk '{print $1}'):8080)"
    echo "  ntfy topic:   $(sed -n 's/^topic = "\(.*\)"/\1/p' "$CONF")"
    echo "  Config:       sudo nano $CONF  (then: sudo systemctl restart bbq)"
    echo "  Logs:         journalctl -u bbq -f"
    if command -v vcgencmd >/dev/null; then
        echo "  Power check:  $(vcgencmd get_throttled)  (want throttled=0x0)"
    fi
else
    echo "The service failed to start. Check: journalctl -u bbq -n 50" >&2
    exit 1
fi
