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
- **Presets**: reusable workout names + category (e.g. "Core Basics", Abs) to plan with.
- **Log**: pick a category, an optional title and a duration (blank = 1 hour). That's all; distance comes from Garmin.
- **Plan**: schedule a preset on chosen weekdays for N weeks; tick items off as a checklist (Home + Day pages).
- **Calendar**: Strava-style month view with an icon per workout type (dashed = planned). A day with a photo shows the
  photo as its background, with the day's activities as small dots on top.
- **Photos**: progress / workout tags (selfies are workout photos), gallery by month, first-vs-latest progress comparison. Default tag is workout; no captions. HEIC (iPhone) supported.
- **Best efforts**: fastest 1 km / 5 km / 10 km / half marathon (est. from average pace until Garmin sync), longest run,
  longest session per sport. Under More → Best efforts.
- **Records** (on Home): totals plus day and week streaks.

Coming next: Telegram reminder / quick-log bot (stage 3).

## App icon and colours
Colours: SpongeBob yellow and Patrick salmon pink on white (black in dark mode); see the top of `static/style.css`.

Your own home-screen icon: `python make_icons.py path	o\picture.png` writes `static/appicon-*.png`. They are git-ignored
(so a copyrighted picture never lands in the public repo); the app uses them automatically when present. Copy them to the server:
`scp static/appicon-*.png root@<server>:/opt/fitness_tracker/static/`. iPhone caches the icon when you add the app to the
Home Screen, so delete the old one and Add to Home Screen again. Without them the app uses the plain yellow `icon-*.png`.

## Garmin sync
Imports your Garmin Connect activities as done workouts (Run, Pickleball, Badminton, Strength, Surf, Paddleboard, Cardio; anything else becomes Other). Stand-up paddling
that Strava/Garmin files under Surf is recognised by its name (SUP / stand up / paddleboard / paddling).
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
Open http://127.0.0.1:8000. Tests: `python smoke_test.py` and `python garmin_test.py`.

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
