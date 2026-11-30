#!/usr/bin/env bash
# Pull the latest code and restart.  Run on the server:  bash /opt/fitness_tracker/deploy/update.sh
set -euo pipefail
cd /opt/fitness_tracker
git pull --ff-only
.venv/bin/pip install -q -r requirements.txt
cp deploy/fitness.service /etc/systemd/system/fitness.service
systemctl daemon-reload
systemctl restart fitness
sleep 2
echo "fitness service: $(systemctl is-active fitness)"
