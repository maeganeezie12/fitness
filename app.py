import calendar
import hmac
import io
import math
import time
import uuid
from collections import defaultdict
from datetime import timedelta
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageOps
from starlette.datastructures import UploadFile
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

import config
import db
import logic
from logic import PHOTO_TAGS, TYPES, num, parse_date, today

_heif_ready = False


def _register_heif():
    """iPhone photos are often HEIC. Registered on first upload, not at startup, to save idle memory."""
    global _heif_ready
    if _heif_ready:
        return
    _heif_ready = True
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:  # pragma: no cover
        pass


Image.MAX_IMAGE_PIXELS = 60_000_000
MAX_UPLOAD = 30 * 1024 * 1024

class CachedStatic(StaticFiles):
    """Static files referenced as ?v=<version> never change for that version, so browsers can keep them forever."""

    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        if r.status_code == 200 and b"v=" in scope.get("query_string", b""):
            r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return r


class SmartGZip:
    """gzip HTML/CSS/JS/JSON (the photos page alone is ~280 KB of HTML) but never re-compress photos or icons."""

    def __init__(self, app):
        self.app = app
        self.gz = GZipMiddleware(app, minimum_size=600, compresslevel=5)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not scope["path"].startswith(("/photo/", "/static/icon")):
            return await self.gz(scope, receive, send)
        return await self.app(scope, receive, send)


db.init()
# Older rows may use activity types that no longer exist (cardio, yoga, walk): fold them into "other".
_marks = ",".join("?" * len(TYPES))
for _tbl in ("workouts", "presets"):
    db.x(f"UPDATE {_tbl} SET type='other' WHERE type NOT IN ({_marks})", tuple(TYPES))
db.x(f"UPDATE goals SET type='any' WHERE type!='any' AND type NOT IN ({_marks})", tuple(TYPES))


def fold_photo_tags():
    """Photos only have two tags now (progress, workout). Old selfie/other photos become workout photos."""
    db.x(f"UPDATE photos SET tag='workout' WHERE tag NOT IN ({','.join('?' * len(PHOTO_TAGS))})", tuple(PHOTO_TAGS))


fold_photo_tags()
app = FastAPI(title="Fitness Tracker", docs_url=None, redoc_url=None, openapi_url=None)
templates = Jinja2Templates(directory=str(config.BASE / "templates"))
ASSET_V = int(max(f.stat().st_mtime for f in (config.BASE / "static").iterdir()))  # changes whenever a static file does
templates.env.globals.update(ASSET_V=ASSET_V, TYPES=TYPES, PHOTO_TAGS=PHOTO_TAGS, HOME_TYPES=logic.HOME_TYPES)
templates.env.filters.update(dlabel=logic.dlabel, pace=logic.fmt_pace, dur=logic.fmt_dur, exsum=logic.ex_summary,
                             ftime=logic.fmt_time)

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_fails: dict[str, list[float]] = defaultdict(list)


def render(request, name, **ctx):
    return templates.TemplateResponse(request, name, {"today": today(), **ctx})


def safe_next(p):
    return p if p and p.startswith("/") and not p.startswith("//") else "/"


# ------------------------------------------------------------------ auth
@app.middleware("http")
async def auth_mw(request: Request, call_next):
    p = request.url.path
    # "/" decides for itself: the front page (gate) when signed out, the dashboard when in.
    if p == "/" or p.startswith("/static") or p in ("/knock", "/login") or request.session.get("auth"):
        return await call_next(request)
    if p.startswith("/api/"):
        return JSONResponse({"error": "auth"}, status_code=401)
    return RedirectResponse("/", status_code=303)


app.add_middleware(SessionMiddleware, secret_key=config.SECRET, max_age=60 * 60 * 24 * 30,
                   same_site="lax", https_only=config.HTTPS_ONLY)
app.add_middleware(SmartGZip)
app.mount("/static", CachedStatic(directory=str(config.BASE / "static")), name="static")


def client_ip(request):
    return (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else "?"))


GATE_WORD = "Fitness"
KNOCK = [GATE_WORD.index("e"), 0]   # tap the "e", then the "F" (letter positions in the word)
KNOCK_WINDOW = 10                   # seconds allowed between the taps
_knock_fails: dict[str, list[float]] = defaultdict(list)


@app.get("/knock")
async def knock_get():
    return RedirectResponse("/", status_code=303)


@app.post("/knock")
async def knock(request: Request):
    """Every letter on the front page posts its position here. Progress lives in the signed session cookie,
    so the secret sequence is never sent to the browser. Wrong taps reset progress and are rate-limited."""
    f = await request.form()
    k, now, ip = num(f.get("k"), int), time.time(), client_ip(request)
    _knock_fails[ip] = [t for t in _knock_fails[ip] if now - t < 600]
    sess, entered, nxt = request.session, False, "/"
    if len(_knock_fails[ip]) < 12:
        prog = sess.get("kp", 0) if now - sess.get("kt", 0) <= KNOCK_WINDOW else 0
        if k == KNOCK[prog]:
            prog += 1
        elif k == KNOCK[0]:
            prog = 1
        else:
            prog = 0
            _knock_fails[ip].append(now)
        sess["kp"], sess["kt"] = prog, now
        if prog == len(KNOCK):
            sess["kp"] = 0
            if config.PASSWORD:  # optional extra lock
                nxt = "/login"
            else:
                sess["auth"], entered = True, True
    if request.headers.get("x-knock"):  # sent by the page's script
        return {"entered": entered, "next": nxt}
    return RedirectResponse(nxt, status_code=303)


@app.get("/login")
async def login_page(request: Request, next: str = "/"):
    if not config.PASSWORD:
        return RedirectResponse("/", status_code=303)
    return render(request, "login.html", next=safe_next(next), error=None)


@app.post("/login")
async def login(request: Request):
    if not config.PASSWORD:
        return RedirectResponse("/", status_code=303)
    f = await request.form()
    ip, now = client_ip(request), time.time()
    _fails[ip] = [t for t in _fails[ip] if now - t < 600]
    nxt = safe_next(f.get("next"))
    if len(_fails[ip]) >= 5:
        return render(request, "login.html", next=nxt, error="Too many attempts. Try again in 10 minutes.")
    if hmac.compare_digest(str(f.get("password", "")).encode(), config.PASSWORD.encode()):
        request.session["auth"] = True
        return RedirectResponse(nxt, status_code=303)
    _fails[ip].append(now)
    return render(request, "login.html", next=nxt, error="Wrong password.")


@app.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------------------ dashboard
WORKOUT_SQL = ("SELECT w.*, (SELECT COUNT(*) FROM workout_exercises e WHERE e.workout_id=w.id) AS n_ex "
               "FROM workouts w ")


@app.get("/")
async def dashboard(request: Request):
    if not request.session.get("auth"):
        return render(request, "gate.html")
    t = today()
    ws, we = logic.period_bounds("week", t)
    rows = db.q(WORKOUT_SQL + "WHERE date BETWEEN ? AND ? ORDER BY date, id", (ws.isoformat(), we.isoformat()))
    days = []
    for i in range(7):
        d = ws + timedelta(days=i)
        days.append({"date": d, "items": [r for r in rows if r["date"] == d.isoformat()]})
    cur, longest = logic.streaks(t)
    wcur, wlongest = logic.week_streaks(t)
    return render(request, "dashboard.html", days=days, goals=logic.goals_progress(t), streak=cur, longest=longest, wstreak=wcur, wlongest=wlongest,
                  week_done=sum(r["status"] == "done" for r in rows), week_total=len(rows))


# ------------------------------------------------------------------ calendar & day
@app.get("/calendar")
async def calendar_page(request: Request, m: str = ""):
    t = today()
    try:
        y, mo = (int(p) for p in m.split("-"))
        first = t.replace(year=y, month=mo, day=1)
    except ValueError:
        first = t.replace(day=1)
    weeks = calendar.Calendar(0).monthdatescalendar(first.year, first.month)
    start, end = weeks[0][0], weeks[-1][-1]
    by_day = defaultdict(list)
    for w in db.q("SELECT * FROM workouts WHERE date BETWEEN ? AND ? ORDER BY status DESC, id",
                  (start.isoformat(), end.isoformat())):
        by_day[w["date"]].append(w)
    photo_days = {r["date"] for r in db.q("SELECT DISTINCT date FROM photos WHERE date BETWEEN ? AND ?",
                                          (start.isoformat(), end.isoformat()))}
    ms, me = first.isoformat(), logic.period_bounds("month", first)[1].isoformat()
    s = db.one("""SELECT COUNT(*) n, COUNT(DISTINCT date) days, COALESCE(SUM(distance_km),0) km
                  FROM workouts WHERE status='done' AND date BETWEEN ? AND ?""", (ms, me))
    prev = (first - timedelta(days=1)).strftime("%Y-%m")
    nxt = (first + timedelta(days=32)).strftime("%Y-%m")
    return render(request, "calendar.html", weeks=weeks, month=first.month, label=first.strftime("%B %Y"),
                  by_day=by_day, photo_days=photo_days, prev=prev, next=nxt, stats=s)


@app.get("/day/{d}")
async def day_page(request: Request, d: str):
    dt = parse_date(d)
    if not dt:
        return RedirectResponse("/calendar", status_code=303)
    return render(request, "day.html", d=dt,
                  items=db.q(WORKOUT_SQL + "WHERE date=? ORDER BY id", (d,)),
                  photos=db.q("SELECT p.*, w.title AS w_title, w.type AS w_type FROM photos p "
                              "LEFT JOIN workouts w ON w.id=p.workout_id WHERE p.date=? ORDER BY p.id", (d,)),
                  presets=db.q("SELECT * FROM presets ORDER BY name"),
                  prev=(dt - timedelta(days=1)).isoformat(), next=(dt + timedelta(days=1)).isoformat())


# ------------------------------------------------------------------ workouts
def parse_exercises(form):
    names = form.getlist("ex_name")
    cols = {k: form.getlist(f"ex_{k}") for k in ("sets", "reps", "secs")}
    rows = []
    for i, n in enumerate(names):
        n = str(n).strip()
        if n:
            g = lambda k: num(cols[k][i], int) if i < len(cols[k]) else None  # noqa: E731
            rows.append((n, g("sets"), g("reps"), g("secs")))
    return rows


def save_photos(files, d, tag, caption="", workout_id=None):
    n = 0
    tag = tag if tag in PHOTO_TAGS else "workout"
    for up in files:
        if not isinstance(up, UploadFile) or not up.filename:
            continue
        data = up.file.read(MAX_UPLOAD + 1)
        if not data or len(data) > MAX_UPLOAD:
            continue
        _register_heif()
        try:
            im = Image.open(io.BytesIO(data))
            if im.format == "JPEG" and max(im.size) > 1600:
                s = 1600 / max(im.size)        # ask for the exact size we will keep, so JPEG decoding can scale
                im.draft("RGB", (math.ceil(im.width * s), math.ceil(im.height * s)))  # 4032x3024 decodes at half size
            im = ImageOps.exif_transpose(im).convert("RGB")
        except Exception:
            continue
        del data
        name = uuid.uuid4().hex
        im.thumbnail((1600, 1600))              # shrink in place (no extra full-size copy)
        im.save(db.PHOTO_DIR / f"{name}.jpg", quality=85)
        im.thumbnail((420, 420))                # the thumbnail comes from the already-small image
        im.save(db.PHOTO_DIR / f"{name}_t.jpg", quality=80)
        im.close()
        db.x("INSERT INTO photos(file,date,tag,caption,workout_id) VALUES(?,?,?,?,?)",
             (name, d.isoformat(), tag, caption, workout_id))
        n += 1
    return n


@app.get("/workout/new")
async def workout_new(request: Request, date: str = "", preset: int = 0, type: str = "abs", status: str = ""):
    d = parse_date(date, today())
    w = {"id": None, "date": d.isoformat(), "type": type if type in TYPES else "other", "title": "", "notes": "",
         "status": status or ("planned" if d > today() else "done"), "distance_km": None, "duration_min": None}
    exercises = []
    p = db.one("SELECT * FROM presets WHERE id=?", (preset,)) if preset else None
    if p:
        w.update(type=p["type"], title=p["name"], preset_id=p["id"])
        exercises = db.q("SELECT * FROM preset_exercises WHERE preset_id=? ORDER BY position", (preset,))
    return render(request, "workout_form.html", w=w, exercises=exercises, photos=[])


@app.get("/workout/{wid}")
async def workout_edit(request: Request, wid: int):
    w = db.one("SELECT * FROM workouts WHERE id=?", (wid,))
    if not w:
        return RedirectResponse("/", status_code=303)
    return render(request, "workout_form.html", w=w, photos=db.q("SELECT * FROM photos WHERE workout_id=?", (wid,)),
                  exercises=db.q("SELECT * FROM workout_exercises WHERE workout_id=? ORDER BY position", (wid,)))


@app.post("/workout/save")
async def workout_save(request: Request):
    f = await request.form()
    wid = num(f.get("id"), int)
    d = parse_date(f.get("date"), today())
    typ = f.get("type") if f.get("type") in TYPES else "other"
    title = str(f.get("title") or "").strip() or TYPES[typ]["label"]
    status = "planned" if f.get("status") == "planned" else "done"
    vals = (d.isoformat(), typ, title, status, num(f.get("distance_km")), num(f.get("duration_min")),
            str(f.get("notes") or "").strip())
    with db.tx() as c:
        if wid and c.execute("SELECT 1 FROM workouts WHERE id=?", (wid,)).fetchone():
            c.execute("""UPDATE workouts SET date=?,type=?,title=?,status=?,distance_km=?,duration_min=?,notes=?,
                         done_at=CASE WHEN ?='done' THEN COALESCE(done_at,?) ELSE NULL END WHERE id=?""",
                      (*vals, status, logic.now_iso(), wid))
        else:
            wid = c.execute("""INSERT INTO workouts(date,type,title,status,distance_km,duration_min,notes,preset_id,done_at)
                               VALUES(?,?,?,?,?,?,?,?,?)""",
                            (*vals, num(f.get("preset_id"), int), logic.now_iso() if status == "done" else None)).lastrowid
        c.execute("DELETE FROM workout_exercises WHERE workout_id=?", (wid,))
        for i, (n, s, r, sec) in enumerate(parse_exercises(f)):
            c.execute("INSERT INTO workout_exercises(workout_id,position,name,sets,reps,secs) VALUES(?,?,?,?,?,?)",
                      (wid, i, n, s, r, sec))
    save_photos(f.getlist("photos"), d, "workout", workout_id=wid)
    return RedirectResponse(f"/day/{d.isoformat()}", status_code=303)


@app.get("/timer")
async def timer_page(request: Request):
    return render(request, "timer.html")


@app.get("/workout/{wid}/play")
async def workout_play(request: Request, wid: int):
    w = db.one("SELECT * FROM workouts WHERE id=?", (wid,))
    if not w:
        return RedirectResponse("/", status_code=303)
    exs = db.q("SELECT name, sets, reps, secs FROM workout_exercises WHERE workout_id=? ORDER BY position", (wid,))
    data = {"id": wid, "title": w["title"], "exercises": [dict(e) for e in exs]}
    return render(request, "play.html", w=w, data=data)


@app.post("/preset/{pid}/play")
async def preset_play(pid: int):
    """Start a preset right now: reuse today's entry for it if there is one, otherwise add one for today."""
    t = today().isoformat()
    w = db.one("SELECT id FROM workouts WHERE date=? AND preset_id=? ORDER BY (status='planned') DESC, id LIMIT 1",
               (t, pid))
    wid = w["id"] if w else None
    if not wid:
        with db.tx() as c:
            wid = logic.create_from_preset(c, pid, today(), "planned")
    return RedirectResponse(f"/workout/{wid}/play" if wid else "/presets", status_code=303)


@app.post("/api/workout/{wid}/complete")
async def workout_complete(wid: int, request: Request):
    """Called when a guided session finishes: mark done and store the elapsed time."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    mins = num(body.get("duration_min")) if isinstance(body, dict) else None
    w = db.one("SELECT status, date FROM workouts WHERE id=?", (wid,))
    if not w:
        return JSONResponse({"error": "not found"}, status_code=404)
    # Doing a planned workout now means it happened today.
    day = today().isoformat() if w["status"] == "planned" else w["date"]
    db.x("UPDATE workouts SET status='done', date=?, done_at=COALESCE(done_at, ?), "
         "duration_min=COALESCE(duration_min, ?) WHERE id=?",
         (day, logic.now_iso(), mins if mins and mins > 0 else None, wid))
    return {"ok": True}


@app.post("/workout/{wid}/delete")
async def workout_delete(wid: int):
    w = db.one("SELECT date FROM workouts WHERE id=?", (wid,))
    db.x("DELETE FROM workouts WHERE id=?", (wid,))
    return RedirectResponse(f"/day/{w['date']}" if w else "/", status_code=303)


@app.post("/api/workout/{wid}/toggle")
async def workout_toggle(wid: int):
    w = db.one("SELECT status FROM workouts WHERE id=?", (wid,))
    if not w:
        return JSONResponse({"error": "not found"}, status_code=404)
    new = "planned" if w["status"] == "done" else "done"
    db.x("UPDATE workouts SET status=?, done_at=? WHERE id=?", (new, logic.now_iso() if new == "done" else None, wid))
    return {"status": new}


# ------------------------------------------------------------------ presets
@app.get("/presets")
async def presets_page(request: Request):
    ps = db.q("""SELECT p.*, (SELECT COUNT(*) FROM preset_exercises e WHERE e.preset_id=p.id) AS n_ex
                 FROM presets p ORDER BY p.name""")
    return render(request, "presets.html", presets=ps)


@app.get("/preset/new")
async def preset_new(request: Request):
    return render(request, "preset_form.html", p={"id": None, "name": "", "type": "abs", "notes": ""}, exercises=[])


@app.get("/preset/{pid}")
async def preset_edit(request: Request, pid: int):
    p = db.one("SELECT * FROM presets WHERE id=?", (pid,))
    if not p:
        return RedirectResponse("/presets", status_code=303)
    return render(request, "preset_form.html", p=p,
                  exercises=db.q("SELECT * FROM preset_exercises WHERE preset_id=? ORDER BY position", (pid,)))


@app.post("/preset/save")
async def preset_save(request: Request):
    f = await request.form()
    pid = num(f.get("id"), int)
    typ = f.get("type") if f.get("type") in TYPES else "other"
    name = str(f.get("name") or "").strip() or "Untitled workout"
    with db.tx() as c:
        if pid and c.execute("SELECT 1 FROM presets WHERE id=?", (pid,)).fetchone():
            c.execute("UPDATE presets SET name=?,type=?,notes=? WHERE id=?", (name, typ, str(f.get("notes") or ""), pid))
        else:
            pid = c.execute("INSERT INTO presets(name,type,notes) VALUES(?,?,?)",
                            (name, typ, str(f.get("notes") or ""))).lastrowid
        c.execute("DELETE FROM preset_exercises WHERE preset_id=?", (pid,))
        for i, (n, s, r, sec) in enumerate(parse_exercises(f)):
            c.execute("INSERT INTO preset_exercises(preset_id,position,name,sets,reps,secs) VALUES(?,?,?,?,?,?)",
                      (pid, i, n, s, r, sec))
    return RedirectResponse("/presets", status_code=303)


@app.post("/preset/{pid}/delete")
async def preset_delete(pid: int):
    db.x("DELETE FROM presets WHERE id=?", (pid,))
    return RedirectResponse("/presets", status_code=303)


# ------------------------------------------------------------------ plan
@app.get("/plan")
async def plan_page(request: Request, preset: int = 0):
    return render(request, "plan.html", presets=db.q("SELECT * FROM presets ORDER BY name"), sel=preset,
                  weekdays=WEEKDAYS, start=today().isoformat())


@app.post("/plan")
async def plan_save(request: Request):
    f = await request.form()
    start = parse_date(f.get("start"), today())
    weeks = max(1, min(num(f.get("weeks"), int) or 1, 26))
    days = {int(x) for x in f.getlist("wd") if str(x).isdigit() and 0 <= int(x) <= 6}
    pid = num(f.get("preset_id"), int)
    created = 0
    if pid and days:
        with db.tx() as c:
            for i in range(weeks * 7):
                d = start + timedelta(days=i)
                if d.weekday() in days and logic.create_from_preset(c, pid, d, "planned"):
                    created += 1
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------------------ goals
@app.get("/goals")
async def goals_page(request: Request):
    return render(request, "goals.html", goals=logic.goals_progress(today()),
                  inactive=db.q("SELECT * FROM goals WHERE active=0 ORDER BY id"))


@app.post("/goals/save")
async def goals_save(request: Request):
    f = await request.form()
    typ = f.get("type") if f.get("type") in TYPES else "any"
    metric = f.get("metric") if f.get("metric") in ("count", "km", "min") else "count"
    period = "month" if f.get("period") == "month" else "week"
    target = num(f.get("target"))
    if target and target > 0:
        title = str(f.get("title") or "").strip() or logic.goal_title(typ, metric, period, target)
        db.x("INSERT INTO goals(title,type,metric,period,target) VALUES(?,?,?,?,?)", (title, typ, metric, period, target))
    return RedirectResponse("/goals", status_code=303)


@app.post("/goals/{gid}/delete")
async def goals_delete(gid: int):
    db.x("DELETE FROM goals WHERE id=?", (gid,))
    return RedirectResponse("/goals", status_code=303)


# ------------------------------------------------------------------ photos
@app.get("/photos")
async def photos_page(request: Request, tag: str = ""):
    sql, args = ("SELECT p.*, w.title AS w_title, w.type AS w_type, w.status AS w_status "
                 "FROM photos p LEFT JOIN workouts w ON w.id=p.workout_id"), []
    if tag in PHOTO_TAGS:
        sql += " WHERE p.tag=?"
        args.append(tag)
    rows = db.q(sql + " ORDER BY p.date DESC, p.id DESC", args)
    groups = defaultdict(lambda: defaultdict(list))  # month -> date -> photos (newest first)
    for r in rows:
        groups[r["date"][:7]][r["date"]].append(r)
    by_day = defaultdict(list)  # every activity on a day that has photos, even if the photo isn't linked to it
    if rows:
        lo, hi = rows[-1]["date"], rows[0]["date"]
        for w in db.q("SELECT id,date,type,title,status FROM workouts WHERE date BETWEEN ? AND ? ORDER BY id", (lo, hi)):
            by_day[w["date"]].append(w)
    prog = db.q("SELECT * FROM photos WHERE tag='progress' ORDER BY date, id")
    compare = (prog[0], prog[-1]) if len(prog) >= 2 else None
    recent = db.q("SELECT id,date,type,title FROM workouts ORDER BY date DESC, id DESC LIMIT 40")
    return render(request, "photos.html", groups=groups, by_day=by_day, tag=tag, compare=compare,
                  total=len(rows), recent=recent)


@app.post("/photos/upload")
async def photos_upload(request: Request):
    f = await request.form()
    d = parse_date(f.get("date"), today())
    wid = num(f.get("workout_id"), int)
    w = db.one("SELECT id, date FROM workouts WHERE id=?", (wid,)) if wid else None
    if w:  # a photo tied to an activity always sits on that activity's day
        d, wid = parse_date(w["date"], d), w["id"]
    else:
        wid = None
    save_photos(f.getlist("photos"), d, f.get("tag"), str(f.get("caption") or "").strip(), workout_id=wid)
    back = f.get("back")
    return RedirectResponse(safe_next(back) if back else "/photos", status_code=303)


@app.post("/photo/{pid}/delete")
async def photo_delete(request: Request, pid: int):
    p = db.one("SELECT * FROM photos WHERE id=?", (pid,))
    if p:
        for suffix in (".jpg", "_t.jpg"):
            (db.PHOTO_DIR / f"{p['file']}{suffix}").unlink(missing_ok=True)
        db.x("DELETE FROM photos WHERE id=?", (pid,))
    f = await request.form()
    return RedirectResponse(safe_next(f.get("back")), status_code=303)


@app.get("/photo/{pid}/{size}")
async def photo_file(pid: int, size: str):
    p = db.one("SELECT file FROM photos WHERE id=?", (pid,))
    if not p or size not in ("full", "thumb"):
        return JSONResponse({"error": "not found"}, status_code=404)
    path = db.PHOTO_DIR / (f"{p['file']}.jpg" if size == "full" else f"{p['file']}_t.jpg")
    if not path.exists():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/garmin")
def garmin_page(request: Request, msg: str = "", ok: int = 1):
    import garmin_sync
    return render(request, "garmin.html", connected=garmin_sync.tokens_present(), msg=msg[:300], ok=bool(ok),
                  last=db.get_meta("garmin_last_sync"), result=db.get_meta("garmin_last_result"),
                  n=db.one("SELECT COUNT(*) n FROM workouts WHERE source='garmin'")["n"])


@app.post("/garmin/sync")
def garmin_do_sync():
    """Runs the sync as a separate process: the Garmin libraries need ~50-80 MB, which the web app shouldn't keep."""
    import subprocess
    import sys
    try:
        p = subprocess.run([sys.executable, str(config.BASE / "garmin_sync.py"), "sync"], capture_output=True,
                           text=True, timeout=300, cwd=str(config.BASE))
        lines = (p.stdout or "").strip().splitlines()
        ok = p.returncode == 0
        text = (lines[-1] if lines else "") or (p.stderr or "").strip()[-200:] or "Sync failed."
        text = text.removeprefix("ERROR: ")
    except subprocess.TimeoutExpired:
        ok, text = False, "The sync took longer than 5 minutes and was stopped. Try again."
    return RedirectResponse(f"/garmin?ok={int(ok)}&msg={quote(text)}", status_code=303)


@app.get("/best-efforts")
async def best_efforts_page(request: Request):
    return render(request, "best_efforts.html", efforts=logic.best_efforts())


@app.get("/more")
async def more_page(request: Request):
    return render(request, "more.html")


# ------------------------------------------------------------------ records
@app.get("/records")
async def records_page(request: Request):
    return render(request, "records.html", r=logic.records())
