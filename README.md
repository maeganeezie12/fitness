# Fitness Tracker

Mobile-first web app (installable PWA) for logging workouts, planning with a checklist, goals, photos and records.
FastAPI + SQLite + server-rendered templates. Single user.

## Getting in
The front page is just the word **Fitness**. Tap the **e**, then the **F**, within 10 seconds, and you're in
(stays signed in for 30 days; More → Sign out to lock it again). Wrong taps reset the sequence and are rate-limited.

**This is a disguise, not real security.** Anyone who finds the URL can try the letters, and your progress photos
live on this server. For a public server, also set `FITNESS_PASSWORD` in `.env`: after the e-then-F taps the app
then asks for that password. Putting Caddy basic auth or Tailscale in front is stronger still.

## Features (stage 1)
- **Presets**: reusable workouts (e.g. "Core Basics") with exercises, sets, reps, seconds.
- **Log**: pick a preset or go custom; distance/duration for cardio; notes; photos.
- **Plan**: schedule a preset on chosen weekdays for N weeks; tick items off as a checklist (Home + Day pages).
- **Calendar**: Strava-style month view with an icon per workout type (dashed = planned), photo dots.
- **Goals**: weekly/monthly targets by count, km or minutes, per activity type.
- **Photos**: progress / workout tags (selfies are workout photos), gallery by month, first-vs-latest progress comparison. HEIC (iPhone) supported.
- **Best efforts**: fastest 1 km / 5 km / 10 km / half marathon (est. from average pace until Garmin sync), longest run,
  longest session per sport, best plank hold and most reps. Under More → Best efforts.
- **Records**: per-exercise bests, streaks, totals.
- **Guided workouts & timer**: ▶ on a planned workout (or 🎧 Guided on a preset) walks you through every set with a
  countdown. In the last 3 seconds it beeps and announces the next exercise out loud; rep exercises wait for Done.
  Plus a countdown timer, interval timer (work/rest/rounds) and stopwatch under More → Timer. Uses the browser's
  built-in speech, nothing to install. iPhone: silent switch off, volume up.

Coming next: Telegram reminder / quick-log bot (stage 3).

## Garmin sync
Imports your Garmin Connect activities as done workouts (Run, Pickleball, Badminton, Strength, Surf; anything else becomes Other).
A planned workout of the same type on that day is completed by the Garmin activity, and a matching hand-logged one is
linked, so nothing is duplicated. Runs also get **exact** fastest 1 km / 5 km / 10 km / half-marathon times from Garmin's
per-sample data (shown in Best efforts).

```
python garmin_sync.py login               # once, in your terminal: email, password (not stored), 2FA code
python garmin_sync.py sync --days 365     # first import of your history
python garmin_sync.py sync                # afterwards: last 14 days (safe to repeat)
python garmin_sync.py sync --backfill     # recompute exact best efforts for all synced runs
python garmin_sync.py status
```
More → Garmin sync in the app shows the status and has a "Sync now" button.

**On the server:** log in on your PC first (Garmin is more likely to block a login from a datacenter IP), then copy the
token folder across and schedule the sync:
```
scp -r garmin_tokens user@server:/opt/fitness_tracker/ && ssh user@server chmod -R go-rwx /opt/fitness_tracker/garmin_tokens
crontab -e   ->   0 */3 * * * cd /opt/fitness_tracker && .venv/bin/python garmin_sync.py sync >> data/garmin_sync.log 2>&1
```
The tokens last a long time and refresh themselves; if Garmin ever rejects them, run `login` on your PC and copy the folder again.
Never commit `garmin_tokens/` (it is gitignored). Uses the unofficial `garminconnect` library, so Garmin changes can break it;
`pip install -U garminconnect` is the usual fix.

## Run locally
```
pip install -r requirements.txt
copy .env.example .env
uvicorn app:app --reload
```
Open http://127.0.0.1:8000. Tests: `python smoke_test.py`, `python garmin_test.py` and `node guide_test.js`.

## Deploy (Linux server)
```
cd /opt && git clone <repo> fitness_tracker && cd fitness_tracker
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env        # set FITNESS_HTTPS_ONLY=true (and FITNESS_PASSWORD, recommended)
cp deploy/fitness.service /etc/systemd/system/ && systemctl enable --now fitness
# Caddy: put deploy/Caddyfile (with your domain) into /etc/caddy/Caddyfile, then
systemctl reload caddy
```
Update: `cd /opt/fitness_tracker && git pull && systemctl restart fitness`

## iPhone: add to Home Screen
Open the site in **Safari** → Share → **Add to Home Screen**. It then opens full-screen like an app.
The site must be on HTTPS (the Caddy setup above handles that).

## Backups and disk use
Everything lives in `data/` (`fitness.db` + `photos/`). The app itself uses roughly 60 MB of RAM and ~100 MB of disk
(code + Python packages). Each uploaded photo is shrunk to 1600 px, about 0.3-0.8 MB, so 26 GB holds tens of thousands.

`deploy/backup.sh` (installed as a 3am cron job) snapshots only the database (tiny) and keeps 14 days in `/root/backups`.
Photos are not duplicated on the server; copy them to your PC now and then:
`scp -r root@<server>:/opt/fitness_tracker/data/photos .`
