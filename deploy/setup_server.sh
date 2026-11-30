#!/usr/bin/env bash
# One-shot installer for the fitness tracker on a Debian/Ubuntu server. Run as root.
#   git clone <repo> /opt/fitness_tracker && bash /opt/fitness_tracker/deploy/setup_server.sh <hostname>
# e.g. bash /opt/fitness_tracker/deploy/setup_server.sh 192-119-82-215.sslip.io
# (Optional 2nd argument: a .tar.gz bundle to unpack into /opt/fitness_tracker instead of using a git clone.)
# Safe to re-run: it keeps your data/ and .env, and never overwrites other Caddy sites.
set -euo pipefail

HOST="${1:?usage: setup_server.sh <hostname> [bundle.tar.gz]}"
BUNDLE="${2:-}"
APP=/opt/fitness_tracker
PORT=8090
export DEBIAN_FRONTEND=noninteractive

[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
if [ -n "$BUNDLE" ]; then
  [ -f "$BUNDLE" ] || { echo "Bundle not found: $BUNDLE"; exit 1; }
else
  [ -f "$APP/app.py" ] || { echo "The code isn't in $APP. Clone the repo there first (see the README)."; exit 1; }
fi

echo "==> 1/7 Checking ports"
if ss -ltn | awk '{print $4}' | grep -qE ":${PORT}$"; then
  if ! systemctl is-active --quiet fitness; then echo "Port $PORT is used by something else; edit PORT in this script."; exit 1; fi
fi
MODE=caddy   # which web server fronts the app: caddy (installed by this script) or your existing nginx
for p in 80 443; do
  others=$(ss -ltnp | grep -E ":${p}\s" | grep -v caddy || true)
  [ -z "$others" ] && continue
  if echo "$others" | grep -qv nginx; then
    echo "Port $p is used by something other than nginx/Caddy:"; echo "$others"; exit 1
  fi
  MODE=nginx
done
echo "Web server: $MODE"

echo "==> 2/7 Installing system packages"
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip curl gpg debian-keyring debian-archive-keyring apt-transport-https >/dev/null
if [ "$MODE" = nginx ]; then
  apt-get install -y -qq certbot python3-certbot-nginx >/dev/null
elif ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -qq
  apt-get install -y -qq caddy >/dev/null
fi

echo "==> 3/7 App code in $APP"
mkdir -p "$APP"
if [ -n "$BUNDLE" ]; then tar xzf "$BUNDLE" -C "$APP"; else echo "using the git clone"; fi

echo "==> 4/7 Python environment"
[ -d "$APP/.venv" ] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --upgrade pip
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"

echo "==> 5/7 Configuration"
if [ ! -f "$APP/.env" ]; then
  cat > "$APP/.env" <<EOF
APP_TZ=Asia/Singapore
FITNESS_HTTPS_ONLY=true
# FITNESS_PASSWORD=   (optional extra lock after the e-then-F taps)
EOF
fi
chmod 600 "$APP/.env"
mkdir -p "$APP/data"; chmod 700 "$APP/data"
[ -d "$APP/garmin_tokens" ] && chmod -R go-rwx "$APP/garmin_tokens" || true

echo "==> 6/7 Service + HTTPS"
sed "s/8090/${PORT}/" "$APP/deploy/fitness.service" > /etc/systemd/system/fitness.service
systemctl daemon-reload
systemctl enable --now fitness >/dev/null 2>&1
systemctl restart fitness
if [ "$MODE" = nginx ]; then
  # Add one new site for our hostname; your existing nginx sites are not touched.
  CONF=/etc/nginx/sites-available/fitness
  [ -d /etc/nginx/sites-available ] || CONF=/etc/nginx/conf.d/fitness.conf
  cat > "$CONF" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $HOST;
    client_max_body_size 40m;
    location / {
        proxy_pass http://127.0.0.1:${PORT};
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
    }
}
EOF
  if [ "$CONF" = /etc/nginx/sites-available/fitness ]; then ln -sf "$CONF" /etc/nginx/sites-enabled/fitness; fi
  nginx -t
  systemctl reload nginx
  if [ ! -d "/etc/letsencrypt/live/$HOST" ]; then
    certbot --nginx -d "$HOST" --non-interactive --agree-tos --register-unsafely-without-email --redirect
  fi
else
  touch /etc/caddy/Caddyfile
  if ! grep -qF "$HOST" /etc/caddy/Caddyfile; then
    cat >> /etc/caddy/Caddyfile <<EOF

$HOST {
    encode gzip
    request_body {
        max_size 40MB
    }
    reverse_proxy 127.0.0.1:${PORT}
}
EOF
  fi
  caddy validate --config /etc/caddy/Caddyfile >/dev/null
  systemctl enable --now caddy >/dev/null 2>&1
  systemctl reload caddy
fi
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; fi

echo "==> 7/7 Nightly backup (3am, keeps 14 days)"
mkdir -p /root/backups
cat > /etc/cron.d/fitness-backup <<EOF
0 3 * * * root tar czf /root/backups/fitness-\$(date +\%F).tgz -C $APP data && find /root/backups -name 'fitness-*.tgz' -mtime +14 -delete
EOF

echo "Waiting for the app and the HTTPS certificate..."
for i in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' "https://$HOST/" || true)
  [ "$code" = 200 ] && break
  sleep 3
done
WEB=$([ "$MODE" = nginx ] && echo nginx || echo caddy)
echo "App service: $(systemctl is-active fitness)   $WEB: $(systemctl is-active $WEB)   https://$HOST/ -> HTTP $code"
[ "$code" = 200 ] && echo "DONE: open https://$HOST/ on your iPhone." || { echo "Not answering yet. Check: journalctl -u fitness -n 30 ; journalctl -u $WEB -n 30"; exit 1; }
