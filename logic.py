"""Business logic: types, dates, streaks, goals, records, presets."""
from datetime import date, datetime, timedelta

import config
from db import one, q

TYPES = {
    "abs": {"icon": "🔥", "label": "Abs", "color": "#e8590c"},
    "run": {"icon": "🏃", "label": "Run", "color": "#fc4c02"},
    "pickleball": {"icon": "🏓", "label": "Pickleball", "color": "#1c7ed6"},
    "badminton": {"icon": "🏸", "label": "Badminton", "color": "#0ca678"},
    "strength": {"icon": "🏋️", "label": "Strength", "color": "#7048e8"},
    "surf": {"icon": "🏄", "label": "Surf", "color": "#15aabf"},
    "cardio": {"icon": "💦", "label": "Cardio", "color": "#e64980"},
    # Fallback only (e.g. Garmin activities that don't map to the five above); not offered on Home.
    "other": {"icon": "⭐", "label": "Other", "color": "#868e96"},
}
HOME_TYPES = ["abs", "run", "pickleball", "badminton", "strength", "surf"]
PHOTO_TAGS = ["progress", "workout"]   # selfies count as workout photos


def today() -> date:
    return datetime.now(config.TZ).date()


def now_iso() -> str:
    return datetime.now(config.TZ).isoformat(timespec="seconds")


def parse_date(s, default=None):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return default


def num(v, cast=float):
    try:
        s = str(v).strip()
        return cast(s) if s else None
    except (TypeError, ValueError):
        return None


def period_bounds(period: str, d: date):
    if period == "month":
        start = d.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    else:  # week, Monday-Sunday
        start = d - timedelta(days=d.weekday())
        end = start + timedelta(days=6)
    return start, end


def streaks(d: date):
    """(current, longest) consecutive days with at least one completed workout.
    The current streak stays alive if today has no workout yet but yesterday did."""
    days = sorted({date.fromisoformat(r["date"]) for r in q("SELECT DISTINCT date FROM workouts WHERE status='done'")})
    if not days:
        return 0, 0
    longest = run = 1
    for a, b in zip(days, days[1:]):
        run = run + 1 if (b - a).days == 1 else 1
        longest = max(longest, run)
    s = set(days)
    cursor = d if d in s else d - timedelta(days=1)
    cur = 0
    while cursor in s:
        cur += 1
        cursor -= timedelta(days=1)
    return cur, longest


def week_streaks(d: date):
    """(current, longest) consecutive Monday-Sunday weeks with at least one completed workout.
    Like the day streak, the current week doesn't break the streak just because you haven't trained yet:
    if this week has nothing so far, the count carries on from last week."""
    mondays = sorted({(date.fromisoformat(r["date"]) - timedelta(days=date.fromisoformat(r["date"]).weekday()))
                      for r in q("SELECT DISTINCT date FROM workouts WHERE status='done'")})
    if not mondays:
        return 0, 0
    longest = run = 1
    for a, b in zip(mondays, mondays[1:]):
        run = run + 1 if (b - a).days == 7 else 1
        longest = max(longest, run)
    s = set(mondays)
    this_week = d - timedelta(days=d.weekday())
    cursor = this_week if this_week in s else this_week - timedelta(days=7)
    cur = 0
    while cursor in s:
        cur += 1
        cursor -= timedelta(days=7)
    return cur, longest


def goals_progress(d: date):
    out = []
    for g in q("SELECT * FROM goals WHERE active=1 ORDER BY id"):
        start, end = period_bounds(g["period"], d)
        sql = ("SELECT COUNT(*) c, COALESCE(SUM(distance_km),0) km, COALESCE(SUM(duration_min),0) mins "
               "FROM workouts WHERE status='done' AND date BETWEEN ? AND ?")
        args = [start.isoformat(), end.isoformat()]
        if g["type"] != "any":
            sql += " AND type=?"
            args.append(g["type"])
        r = one(sql, args)
        value = {"count": r["c"], "km": r["km"], "min": r["mins"]}[g["metric"]]
        out.append({**dict(g), "value": value, "start": start, "end": end,
                    "pct": min(100, round(value / g["target"] * 100)) if g["target"] else 0,
                    "done": g["target"] and value >= g["target"]})
    return out


def goal_title(type_, metric, period, target):
    unit = {"count": "workout(s)", "km": "km", "min": "min"}[metric]
    what = "" if type_ == "any" else f"{TYPES[type_]['label'].lower()} "
    t = int(target) if float(target).is_integer() else target
    return f"{t} {what}{unit} / {period}" if metric == "count" else f"{t} {unit} {what}/ {period}".replace("  ", " ")


def records():
    rec = {"exercises": [], "runs": [], "totals": {}}
    # per-exercise bests (completed workouts only)
    best = {}
    for r in q("""SELECT e.name, e.sets, e.reps, e.secs, w.date FROM workout_exercises e
                  JOIN workouts w ON w.id=e.workout_id WHERE w.status='done'"""):
        b = best.setdefault(r["name"].strip().lower(), {"name": r["name"].strip(), "reps": None, "secs": None, "volume": None})
        if r["reps"]:
            if not b["reps"] or r["reps"] > b["reps"][0]:
                b["reps"] = (r["reps"], r["date"])
            vol = r["reps"] * (r["sets"] or 1)
            if not b["volume"] or vol > b["volume"][0]:
                b["volume"] = (vol, r["date"])
        if r["secs"] and (not b["secs"] or r["secs"] > b["secs"][0]):
            b["secs"] = (r["secs"], r["date"])
    rec["exercises"] = sorted(best.values(), key=lambda b: b["name"].lower())


    t = one("""SELECT COUNT(*) n, COUNT(DISTINCT date) days, COALESCE(SUM(distance_km),0) km,
                      COALESCE(SUM(duration_min),0) mins FROM workouts WHERE status='done'""")
    cur, longest = streaks(today())
    wcur, wlongest = week_streaks(today())
    rec["totals"] = {"workouts": t["n"], "days": t["days"], "km": t["km"], "mins": t["mins"],
                     "streak": cur, "longest": longest, "wstreak": wcur, "wlongest": wlongest}
    return rec


EFFORT_DISTANCES = (("1 km", 1.0), ("5 km", 5.0), ("10 km", 10.0), ("Half marathon", 21.0975))


def best_efforts():
    """Strava-style best efforts.

    Running: for each distance, the run with the fastest average pace among runs at least that long
    (2% tolerance, so a 4.99 km 'parkrun' still counts as a 5K). The time is pace x distance. That is exact
    when the run is about that distance and an estimate when it is a longer run, because it assumes an even
    pace. True fastest-segment efforts need Garmin split data (stage 2).
    """
    cutoff = (today() - timedelta(days=30)).isoformat()
    out = {"run": [], "longest_run": None, "sports": [], "abs": []}
    for label, km in EFFORT_DISTANCES:
        cands = []
        # exact: fastest continuous segment found in Garmin per-sample data
        r = one("""SELECT w.*, e.seconds AS eff_s FROM efforts e JOIN workouts w ON w.id=e.workout_id
                   WHERE w.status='done' AND w.type='run' AND ABS(e.km-?)<0.001
                   ORDER BY e.seconds ASC, w.date DESC LIMIT 1""", (km,))
        if r:
            cands.append((r["eff_s"] / 60, r, True))
        # estimate: average pace of a run at least that long (skips runs that already have exact data)
        r = one("""SELECT w.*, w.duration_min/w.distance_km AS pace FROM workouts w
                   WHERE w.status='done' AND w.type='run' AND w.distance_km>=? AND w.duration_min>0
                     AND NOT EXISTS (SELECT 1 FROM efforts e WHERE e.workout_id=w.id)
                   ORDER BY pace ASC, w.date DESC LIMIT 1""", (km * 0.98,))
        if r:
            cands.append((r["pace"] * km, r, r["distance_km"] <= km * 1.05))
        if cands:
            minutes, w, exact = min(cands, key=lambda c: c[0])
            out["run"].append({"label": label, "km": km, "w": w, "pace": minutes / km, "minutes": minutes,
                               "exact": exact, "new": w["date"] >= cutoff})
    r = one("SELECT * FROM workouts WHERE status='done' AND type='run' AND distance_km IS NOT NULL "
            "ORDER BY distance_km DESC, date DESC LIMIT 1")
    if r:
        out["longest_run"] = {"w": r, "new": r["date"] >= cutoff}
    for key, t in TYPES.items():  # longest session per sport (by duration, else distance for runs)
        if key in ("run", "abs"):
            continue
        r = one("SELECT * FROM workouts WHERE status='done' AND type=? AND duration_min IS NOT NULL "
                "ORDER BY duration_min DESC, date DESC LIMIT 1", (key,))
        if r:
            out["sports"].append({"type": key, "w": r, "new": r["date"] >= cutoff})
    # abs highlights: longest hold and most reps in a single set
    r = one("""SELECT e.name, e.secs AS v, w.date, w.id FROM workout_exercises e JOIN workouts w ON w.id=e.workout_id
               WHERE w.status='done' AND e.secs IS NOT NULL ORDER BY e.secs DESC, w.date DESC LIMIT 1""")
    if r:
        out["abs"].append({"label": f"Longest hold · {r['name']}", "value": fmt_secs(r["v"]), "w": r, "new": r["date"] >= cutoff})
    r = one("""SELECT e.name, e.reps AS v, w.date, w.id FROM workout_exercises e JOIN workouts w ON w.id=e.workout_id
               WHERE w.status='done' AND e.reps IS NOT NULL ORDER BY e.reps DESC, w.date DESC LIMIT 1""")
    if r:
        out["abs"].append({"label": f"Most reps in a set · {r['name']}", "value": f"{r['v']} reps", "w": r,
                           "new": r["date"] >= cutoff})
    return out


def create_from_preset(c, preset_id: int, d: date, status: str):
    """Insert a workout (with copied exercises) from a preset using connection `c`. Returns id or None."""
    p = c.execute("SELECT * FROM presets WHERE id=?", (preset_id,)).fetchone()
    if not p:
        return None
    dup = c.execute("SELECT id FROM workouts WHERE date=? AND preset_id=?", (d.isoformat(), preset_id)).fetchone()
    if dup:
        return None
    wid = c.execute(
        "INSERT INTO workouts(date,type,title,status,preset_id,notes,done_at) VALUES(?,?,?,?,?,?,?)",
        (d.isoformat(), p["type"], p["name"], status, preset_id, "", now_iso() if status == "done" else None)).lastrowid
    for e in c.execute("SELECT * FROM preset_exercises WHERE preset_id=? ORDER BY position", (preset_id,)):
        c.execute("INSERT INTO workout_exercises(workout_id,position,name,sets,reps,secs) VALUES(?,?,?,?,?,?)",
                  (wid, e["position"], e["name"], e["sets"], e["reps"], e["secs"]))
    return wid


# ---- display helpers (registered as Jinja filters) ----
def dlabel(s):
    d = parse_date(s) if isinstance(s, str) else s
    return f"{d:%a} {d.day} {d:%b}" if d else ""


def fmt_pace(mpk):
    if not mpk:
        return "–"
    m, s = divmod(round(mpk * 60), 60)
    return f"{m}:{s:02d}/km"


def fmt_time(mins):
    """Race-style time: 27:24 or 1:52:10."""
    if not mins:
        return "–"
    s = round(mins * 60)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_dur(mins):
    if not mins:
        return "–"
    mins = round(mins)
    h, m = divmod(mins, 60)
    return f"{h}h {m:02d}m" if h else f"{m} min"


def fmt_secs(s):
    return f"{s // 60}:{s % 60:02d}" if s and s >= 60 else f"{s}s"


def ex_summary(e):
    parts = []
    if e["sets"] and (e["reps"] or e["secs"]):
        parts.append(f"{e['sets']}×")
    if e["reps"]:
        parts.append(f"{e['reps']}")
    if e["secs"]:
        parts.append(fmt_secs(e["secs"]))
    return " ".join(parts) if parts else ""
