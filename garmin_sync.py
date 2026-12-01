"""Garmin Connect -> fitness tracker sync.

  python garmin_sync.py login               one-time and interactive (handles 2FA); saves tokens, not your password
  python garmin_sync.py sync [--days N]     import recent activities (default 14); use --days 365 for history
  python garmin_sync.py sync --backfill     also (re)compute exact best efforts for every synced run
  python garmin_sync.py status

What it does with each Garmin activity:
  * new activity            -> added as a done workout (type mapped to Abs/Run/Pickleball/Badminton/Strength/Other)
  * a planned workout of the same type that day   -> completed with the Garmin data
  * a manual workout of the same type that day with a similar distance -> linked, not duplicated
  * runs                    -> exact fastest 1 km / 5 km / 10 km / half-marathon segments from per-sample data
Re-running is safe: activities are matched by their Garmin id.
"""
import argparse
import bisect
import getpass
import re
import sys
import threading
from datetime import timedelta

import config
import db
import logic

EFFORT_METERS = (1000.0, 5000.0, 10000.0, 21097.5)
_sync_lock = threading.Lock()


# ------------------------------------------------------------------ mapping & maths (pure, unit-tested)
_SUP_NAME = re.compile(r"\bsup\b|stand[ -]?up|paddle ?board|paddling", re.I)


def map_type(type_key, name=None):
    k = (type_key or "").lower()
    if "run" in k:                 # running, treadmill_running, trail_running, virtual_run, track_running
        return "run"
    if "pickleball" in k:
        return "pickleball"
    if "badminton" in k:
        return "badminton"
    if "strength" in k:
        return "strength"
    if "stand_up" in k or "paddl" in k:    # stand_up_paddleboarding_v2
        return "sup"
    base = "surf" if "surf" in k else "cardio" if "cardio" in k else "other"
    # Strava/Garmin often file stand-up paddling under surfing (or a generic type); the name tells them apart
    if base in ("surf", "other") and _SUP_NAME.search(name or ""):
        return "sup"
    if base == "other" and "cardio" in (name or "").lower():
        return "cardio"
    return base


def fastest_window(points, target_m):
    """Fastest time (s) to cover `target_m` metres continuously. `points` = [(distance_m, time_s)], both
    non-decreasing. Interpolates between samples so the window is exact rather than sample-aligned."""
    ds = [p[0] for p in points]
    ts = [p[1] for p in points]
    best = None
    for j in range(len(ds)):
        start_d = ds[j] - target_m
        if start_d < ds[0]:
            continue
        k = bisect.bisect_right(ds, start_d) - 1
        if k + 1 < len(ds) and ds[k + 1] > ds[k]:
            t0 = ts[k] + (start_d - ds[k]) / (ds[k + 1] - ds[k]) * (ts[k + 1] - ts[k])
        else:
            t0 = ts[k]
        w = ts[j] - t0
        if w > 0 and (best is None or w < best):
            best = w
    return best


def points_from_details(details, total_m, total_s):
    """Turn Garmin's activity-details response into [(distance_m, time_s)], or None if it can't be trusted.

    Prefers moving time (so a stop at a traffic light doesn't ruin a 1 km effort). Because unit and channel
    names vary by device, the result is sanity-checked against the activity's total distance and duration."""
    from garminconnect.activity_details import parse_activity_detail_metrics
    rows = parse_activity_detail_metrics(details or {})
    for key in ("sumMovingDuration", "sumElapsedDuration", "sumDuration"):
        raw = [(r["sumDistance"], r[key]) for r in rows
               if isinstance(r.get("sumDistance"), (int, float)) and isinstance(r.get(key), (int, float))]
        if len(raw) >= 10:
            break
    else:
        return None
    pts, pd, pt = [], -1.0, -1.0
    for d, t in raw:                       # keep it monotonic
        if d >= pd and t >= pt:
            pts.append((float(d), float(t)))
            pd, pt = d, t
    if len(pts) < 10:
        return None
    d_last, t_last = pts[-1]
    if total_m and not 0.8 <= d_last / total_m <= 1.2:
        return None
    if total_s:
        if 500 <= t_last / total_s <= 2000:    # milliseconds
            pts = [(d, t / 1000) for d, t in pts]
            t_last /= 1000
        if not 0.3 <= t_last / total_s <= 1.3:
            return None
    return pts


def compute_efforts(details, total_m, total_s):
    pts = points_from_details(details, total_m, total_s)
    if not pts:
        return {}
    out = {}
    for m in EFFORT_METERS:
        if pts[-1][0] - pts[0][0] >= m:
            secs = fastest_window(pts, m)
            if secs:
                out[m / 1000] = secs
    return out


# ------------------------------------------------------------------ importing
def import_activity(c, a):
    """Insert/update one Garmin activity using connection `c`. Returns (outcome, workout_id, is_run_with_distance)."""
    ext = str(a.get("activityId") or "")
    start = str(a.get("startTimeLocal") or "")
    if not ext or len(start) < 10:
        return "skipped", None, False
    date = start[:10]
    typ = map_type((a.get("activityType") or {}).get("typeKey"), a.get("activityName"))
    km = (a.get("distance") or 0) / 1000 or None
    mins = (a.get("duration") or 0) / 60 or None
    title = (a.get("activityName") or "").strip() or logic.TYPES[typ]["label"]
    is_run = typ == "run" and bool(km and km >= 1)

    row = c.execute("SELECT id, type FROM workouts WHERE external_id=?", (ext,)).fetchone()
    if row:
        c.execute("UPDATE workouts SET distance_km=?, duration_min=? WHERE id=?", (km, mins, row["id"]))
        # Re-sync upgrades activities that were previously filed under Other (e.g. before Cardio existed);
        # a type you chose yourself is never changed.
        if (row["type"] == "other" and typ != "other") or (row["type"] == "surf" and typ == "sup"):
            c.execute("UPDATE workouts SET type=? WHERE id=?", (typ, row["id"]))
        return "updated", row["id"], is_run

    now = logic.now_iso()
    # 1. complete a workout you had planned for that day
    row = c.execute("SELECT id FROM workouts WHERE date=? AND type=? AND status='planned' AND external_id IS NULL "
                    "ORDER BY id LIMIT 1", (date, typ)).fetchone()
    # 2. or link a manual entry you already logged for it (same type/day, similar distance)
    if not row:
        for w in c.execute("SELECT id, distance_km FROM workouts WHERE date=? AND type=? AND status='done' "
                           "AND external_id IS NULL ORDER BY id", (date, typ)):
            if (not km and not w["distance_km"]) or (km and w["distance_km"] and abs(w["distance_km"] - km) / km <= 0.15):
                row = w
                break
    if row:
        c.execute("UPDATE workouts SET status='done', distance_km=?, duration_min=?, external_id=?, source='garmin', "
                  "done_at=COALESCE(done_at, ?) WHERE id=?", (km, mins, ext, now, row["id"]))
        return "linked", row["id"], is_run
    wid = c.execute("INSERT INTO workouts(date,type,title,status,distance_km,duration_min,source,external_id,done_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)", (date, typ, title, "done", km, mins, "garmin", ext, now)).lastrowid
    return "new", wid, is_run


def sync(client, days=14, backfill=False, log=lambda *_: None):
    """Import the last `days` of activities from an authenticated Garmin client. Returns a stats dict."""
    end = logic.today()
    acts = client.get_activities_by_date((end - timedelta(days=days)).isoformat(), end.isoformat()) or []
    stats = {"new": 0, "updated": 0, "linked": 0, "skipped": 0, "efforts": 0, "errors": 0, "seen": len(acts)}
    for a in acts:
        with db.tx() as c:
            outcome, wid, is_run = import_activity(c, a)
        stats[outcome] += 1
        if not (wid and is_run):
            continue
        have = db.one("SELECT 1 FROM efforts WHERE workout_id=?", (wid,))
        if outcome in ("new", "linked") or (backfill and not have):
            try:
                details = client.get_activity_details(str(a["activityId"]))
                found = compute_efforts(details, a.get("distance"), a.get("duration"))
                with db.tx() as c:
                    c.execute("DELETE FROM efforts WHERE workout_id=?", (wid,))
                    for km, secs in found.items():
                        c.execute("INSERT INTO efforts(workout_id,km,seconds) VALUES(?,?,?)", (wid, km, secs))
                stats["efforts"] += len(found)
                if not found:
                    log(f"  no usable per-sample data for activity {a['activityId']} (kept average-pace estimates)")
            except Exception as e:  # one bad activity must not stop the sync
                stats["errors"] += 1
                log(f"  could not fetch details for activity {a.get('activityId')}: {e}")
    return stats


# ------------------------------------------------------------------ Garmin login & orchestration
def tokens_present():
    p = config.GARMIN_TOKENS
    return p.is_file() or (p.is_dir() and any(p.iterdir()))


def interactive_login():
    from garminconnect import Garmin
    email = input("Garmin email: ").strip()
    password = getpass.getpass("Garmin password (not stored): ")
    g = Garmin(email, password, prompt_mfa=lambda: input("2FA code from Garmin: ").strip())
    g.login(str(config.GARMIN_TOKENS))
    print(f"Logged in. Tokens saved to {config.GARMIN_TOKENS}")
    print("Keep that folder private (it is gitignored). Copy it to the server to sync there.")


def make_client():
    from garminconnect import Garmin
    g = Garmin()
    g.login(str(config.GARMIN_TOKENS))
    return g


def summary(stats):
    parts = [f"{stats['new']} new", f"{stats['linked']} linked", f"{stats['updated']} updated"]
    if stats["efforts"]:
        parts.append(f"{stats['efforts']} exact best efforts")
    if stats["errors"]:
        parts.append(f"{stats['errors']} errors")
    return f"{stats['seen']} activities: " + ", ".join(parts)


def run_sync(days=14, backfill=False, log=lambda *_: None, client=None):
    """Full sync with error handling. Returns {'ok': True, 'summary': ..., 'stats': ...} or {'ok': False, 'error': ...}."""
    if not _sync_lock.acquire(blocking=False):
        return {"ok": False, "error": "A sync is already running."}
    try:
        if client is None:
            if not tokens_present():
                return {"ok": False, "error": "Not connected to Garmin yet. Run: python garmin_sync.py login"}
            client = make_client()
        stats = sync(client, days=days, backfill=backfill, log=log)
        text = summary(stats)
        db.set_meta("garmin_last_sync", logic.now_iso())
        db.set_meta("garmin_last_result", text)
        return {"ok": True, "summary": text, "stats": stats}
    except Exception as e:
        name = type(e).__name__
        hint = {"GarminConnectTooManyRequestsError": "Garmin is rate-limiting; wait a few minutes.",
                "GarminConnectAuthenticationError": "Login expired or was rejected; run `python garmin_sync.py login` again."
                }.get(name, "")
        msg = f"{name}: {e}"[:300] + (f" {hint}" if hint else "")
        db.set_meta("garmin_last_result", "Failed: " + msg)
        return {"ok": False, "error": msg}
    finally:
        _sync_lock.release()


def main(argv=None):
    p = argparse.ArgumentParser(description="Sync Garmin Connect activities into the fitness tracker.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="one-time interactive login (supports 2FA)")
    s = sub.add_parser("sync", help="import recent activities")
    s.add_argument("--days", type=int, default=14)
    s.add_argument("--backfill", action="store_true", help="recompute exact best efforts for all synced runs")
    sub.add_parser("status", help="show connection and last sync")
    args = p.parse_args(argv)
    db.init()
    if args.cmd == "login":
        interactive_login()
        return 0
    if args.cmd == "status":
        print("Tokens:", "found" if tokens_present() else f"missing ({config.GARMIN_TOKENS})")
        print("Last sync:", db.get_meta("garmin_last_sync", "never"))
        print("Result:", db.get_meta("garmin_last_result", "-"))
        return 0
    res = run_sync(days=args.days, backfill=args.backfill, log=print)
    print(res["summary"] if res["ok"] else "ERROR: " + res["error"])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
