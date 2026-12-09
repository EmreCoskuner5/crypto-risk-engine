#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 server for the live trader.
#
# Run as root (or with sudo) on the server:
#   curl -fsSL https://raw.githubusercontent.com/EmreCoskuner5/crypto-risk-engine/main/deploy/setup_server.sh | sudo bash
#
# It creates a `bot` user, clones the repo into /home/bot/crypto-risk-engine,
# builds the virtualenv and installs the systemd service. The service does not
# start until .env has been copied over (see deploy/README.md).
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/EmreCoskuner5/crypto-risk-engine.git}"
BOT_USER=bot
APP_DIR=/home/$BOT_USER/crypto-risk-engine
TZ_NAME="${TZ_NAME:-Europe/Prague}"   # trade_history.csv uses local time; keep it the same as the Mac

if [[ $EUID -ne 0 ]]; then
  echo "Run this as root or with sudo." >&2
  exit 1
fi

echo "[1/7] System packages"
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -y -q \
  python3 python3-venv python3-pip git curl ufw unattended-upgrades
timedatectl set-timezone "$TZ_NAME"

echo "[2/7] Swap (1 GB) so pip installs do not run out of memory"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 1G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "[3/7] User '$BOT_USER' with the same SSH keys as root"
if ! id -u "$BOT_USER" >/dev/null 2>&1; then
  adduser --disabled-password --gecos "" "$BOT_USER"
fi
install -d -m 700 -o "$BOT_USER" -g "$BOT_USER" /home/$BOT_USER/.ssh
# Take the keys of whoever logged in: root on DigitalOcean/Hetzner, the admin user
# (e.g. azureuser) on Azure/AWS, where root's file only says "log in as ...".
KEY_SRC=/root/.ssh/authorized_keys
if [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != root ]]; then
  KEY_SRC="$(getent passwd "$SUDO_USER" | cut -d: -f6)/.ssh/authorized_keys"
fi
# Drop forced-command prefixes (no-port-forwarding,...,command="...") and keep the keys.
KEYS=""
if [[ -f $KEY_SRC ]]; then
  KEYS=$(grep -oE '(sk-)?(ssh-(ed25519|rsa)|ecdsa-sha2-[a-z0-9-]+)(@openssh\.com)? [A-Za-z0-9+/=]+.*' "$KEY_SRC" || true)
fi
if [[ -n $KEYS ]]; then
  printf '%s\n' "$KEYS" | install -m 600 -o "$BOT_USER" -g "$BOT_USER" /dev/stdin /home/$BOT_USER/.ssh/authorized_keys
else
  echo "  warning: no SSH key found in $KEY_SRC; add your public key to /home/$BOT_USER/.ssh/authorized_keys yourself" >&2
fi

echo "[4/7] Code"
if [[ -d $APP_DIR/.git ]]; then
  sudo -u "$BOT_USER" git -C "$APP_DIR" pull --ff-only
else
  sudo -u "$BOT_USER" git clone "$REPO_URL" "$APP_DIR"
fi

echo "[5/7] Python virtualenv"
sudo -u "$BOT_USER" python3 -m venv "$APP_DIR/venv"
sudo -u "$BOT_USER" "$APP_DIR/venv/bin/pip" install -q --upgrade pip
sudo -u "$BOT_USER" "$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
sudo -u "$BOT_USER" mkdir -p "$APP_DIR/data/journal"

echo "[6/7] systemd service"
install -m 644 "$APP_DIR/deploy/crypto-bot.service" /etc/systemd/system/crypto-bot.service
systemctl daemon-reload
systemctl enable crypto-bot >/dev/null
# Let the bot user start/stop/restart only this service, without a password.
cat > /etc/sudoers.d/crypto-bot <<EOF
$BOT_USER ALL=(root) NOPASSWD: /usr/bin/systemctl start crypto-bot, /usr/bin/systemctl stop crypto-bot, /usr/bin/systemctl restart crypto-bot, /usr/bin/systemctl status crypto-bot
EOF
chmod 440 /etc/sudoers.d/crypto-bot
visudo -cf /etc/sudoers.d/crypto-bot >/dev/null

echo "[7/7] Firewall: SSH only (metrics stay on 127.0.0.1)"
ufw allow OpenSSH >/dev/null
ufw --force enable >/dev/null

cat <<EOF

Done. Next, from your Mac (see deploy/README.md):
  1. copy .env and the state files to $BOT_USER@<server>:crypto-risk-engine/
  2. ssh $BOT_USER@<server> 'sudo systemctl start crypto-bot'
EOF
