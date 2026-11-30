"""End-to-end smoke test using a throwaway data dir.  Run: python smoke_test.py"""
import io
import os
import tempfile
from datetime import timedelta

os.environ["FITNESS_DATA"] = tempfile.mkdtemp()
os.environ["GARMIN_TOKENS"] = os.path.join(tempfile.mkdtemp(), "none")
os.environ["FITNESS_PASSWORD"] = ""   # no password: the gate is tapping "e" then "F"

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

import app as appmod  # noqa: E402
from logic import today  # noqa: E402

c = TestClient(appmod.app, follow_redirects=False)


def ok(r, code=200):
    assert r.status_code == code, (r.request.url, r.status_code, r.text[:300])
    return r


# gate: front page when signed out, everything else bounces back to it
front = ok(c.get("/")).text
assert 'action="/knock"' in front and "Log a workout" not in front
assert c.get("/workout/new").status_code == 303 and c.get("/workout/new").headers["location"] == "/"
assert c.post("/api/workout/1/toggle").status_code == 401
assert c.get("/login").headers["location"] == "/"   # no password configured


def knock(client, k):
    return client.post("/knock", data={"k": k}, headers={"x-knock": "1"}).json()


# letters of "Fitness": F0 i1 t2 n3 e4 s5 s6.  The secret is e (4) then F (0).
assert knock(c, 0)["entered"] is False   # F alone
assert knock(c, 4)["entered"] is False   # e ...
assert knock(c, 1)["entered"] is False   # ... then a wrong letter resets
assert knock(c, 0)["entered"] is False   # F with no e before it
assert c.get("/workout/new").status_code == 303
assert knock(c, 4)["entered"] is False
assert knock(c, 0)["entered"] is True    # e then F
assert "Log a workout" in ok(c.get("/")).text

# pages render
for p in ("/", "/calendar", f"/day/{today()}", "/workout/new", "/presets", "/preset/new", "/plan", "/goals",
          "/photos", "/records", "/best-efforts", "/more", "/garmin", "/preset/1", "/workout/new?preset=1"):
    ok(c.get(p))

# plan a preset on every weekday for 2 weeks, then tick one off
ok(c.post("/plan", data={"preset_id": 1, "start": str(today()), "weeks": 2, "wd": list("0123456")}), 303)
rows = appmod.db.q("SELECT * FROM workouts WHERE status='planned'")
assert len(rows) == 14, len(rows)
assert appmod.db.one("SELECT COUNT(*) n FROM workout_exercises")["n"] == 14 * 5
# planning the same preset again must not duplicate
ok(c.post("/plan", data={"preset_id": 1, "start": str(today()), "weeks": 2, "wd": list("0123456")}), 303)
assert len(appmod.db.q("SELECT * FROM workouts")) == 14
wid = appmod.db.one("SELECT id FROM workouts WHERE date=?", (str(today()),))["id"]
assert ok(c.post(f"/api/workout/{wid}/toggle")).json()["status"] == "done"
assert ok(c.post(f"/api/workout/{wid}/toggle")).json()["status"] == "planned"
c.post(f"/api/workout/{wid}/toggle")

# log a run + a custom ab session with a photo
ok(c.post("/workout/save", data={"date": str(today()), "type": "run", "title": "5K", "status": "done",
                                  "distance_km": "5.2", "duration_min": "28.5"}), 303)
buf = io.BytesIO()
Image.new("RGB", (800, 1000), "tomato").save(buf, "JPEG")
ok(c.post("/workout/save", data={"date": str(today()), "type": "abs", "title": "Custom", "status": "done",
                                  "ex_name": ["Plank", "Crunches"], "ex_sets": ["3", "3"], "ex_reps": ["", "30"],
                                  "ex_secs": ["75", ""]},
          files=[("photos", ("a.jpg", buf.getvalue(), "image/jpeg"))]), 303)
assert appmod.db.one("SELECT COUNT(*) n FROM photos")["n"] == 1
ok(c.post("/photos/upload", data={"date": str(today()), "tag": "progress"},
          files=[("photos", ("b.jpg", buf.getvalue(), "image/jpeg"))]), 303)
ok(c.post("/photos/upload", data={"date": "2026-01-01", "tag": "progress"},
          files=[("photos", ("c.jpg", buf.getvalue(), "image/jpeg"))]), 303)
pid = appmod.db.one("SELECT id FROM photos LIMIT 1")["id"]
assert ok(c.get(f"/photo/{pid}/thumb")).headers["content-type"] == "image/jpeg"
ok(c.get(f"/photo/{pid}/full"))
assert "Progress" in ok(c.get("/photos")).text  # before/after compare section

# several activities on one day: photo linked to one of them, gallery shows all of that day's activities
run_id = appmod.db.one("SELECT id FROM workouts WHERE title='5K'")["id"]
ok(c.post("/photos/upload", data={"date": "2020-02-02", "tag": "workout", "workout_id": run_id},
          files=[("photos", ("d.jpg", buf.getvalue(), "image/jpeg"))]), 303)
linked = appmod.db.one("SELECT * FROM photos WHERE workout_id=?", (run_id,))
assert linked["date"] == str(today()), "linked photo must take the activity's date"
gallery = ok(c.get("/photos")).text
day_head = gallery.split(f'href="/day/{today()}"')[1].split("</span>\n  </div>")[0]
assert "5K" in day_head and "Custom" in day_head, day_head
assert "5K" in ok(c.get(f"/day/{today()}")).text

# only two photo tags: progress and workout; older selfie/other photos are folded into workout
assert appmod.PHOTO_TAGS == ["progress", "workout"]
pg = ok(c.get("/photos")).text
assert "?tag=progress" in pg and "?tag=workout" in pg and "?tag=selfie" not in pg and "?tag=other" not in pg
assert "<option>selfie</option>" not in pg and "<option>other</option>" not in pg
ok(c.post("/photos/upload", data={"date": str(today()), "tag": "selfie"}, files=[("photos", ("s.jpg", buf.getvalue(), "image/jpeg"))]), 303)
assert appmod.db.one("SELECT tag FROM photos ORDER BY id DESC LIMIT 1")["tag"] == "workout"      # unknown tag -> workout
appmod.db.x("UPDATE photos SET tag='selfie' WHERE id=(SELECT MAX(id) FROM photos)")
appmod.db.x("INSERT INTO photos(file,date,tag) VALUES('x',?,'other')", (str(today()),))
appmod.fold_photo_tags()
assert not appmod.db.q("SELECT 1 FROM photos WHERE tag NOT IN ('progress','workout')")
appmod.db.x("DELETE FROM photos WHERE file='x'")
appmod.db.x("DELETE FROM photos WHERE id=(SELECT MAX(id) FROM photos)")   # remove the extra selfie row so counts below hold

# a non-image upload is ignored, not a crash
ok(c.post("/photos/upload", data={"date": str(today())}, files=[("photos", ("x.jpg", b"not an image", "image/jpeg"))]), 303)
assert appmod.db.one("SELECT COUNT(*) n FROM photos")["n"] == 4

# goals + records + streak
ok(c.post("/goals/save", data={"target": "3", "metric": "count", "type": "abs", "period": "week"}), 303)
ok(c.post("/goals/save", data={"target": "50", "metric": "km", "type": "run", "period": "month"}), 303)
g = appmod.logic.goals_progress(today())
assert len(g) == 2 and g[0]["value"] >= 2 and g[1]["value"] == 5.2, g
rec = ok(c.get("/records")).text
assert "Plank" in rec and "Exercise bests" in rec and "Best efforts" not in rec   # moved out of Records
be = ok(c.get("/best-efforts")).text
assert "5.20 km" in be and "5:29/km" in be, be[:2000]
# best efforts: 5.2 km run in 28.5 min -> 5K is an estimate (27:24), 1K at 5:29, 10K/half not reached
assert "Best efforts" in be and "27:24" in be and "est." in be and "Half marathon" not in be
assert "Longest hold" in be and "1:15" in be  # 75 s plank
ok(c.post("/workout/save", data={"date": str(today()), "type": "pickleball", "title": "Pickleball", "status": "done",
                                  "duration_min": "90"}), 303)
be = ok(c.get("/best-efforts")).text
assert "Longest sessions" in be and "1h 30m" in be
home = ok(c.get("/")).text
assert "Best efforts" not in home and "27:24" not in home          # not on Home any more
assert "/best-efforts" in ok(c.get("/more")).text
for k in ("Abs", "Run", "Pickleball", "Badminton", "Strength", "Surf"):
    assert f"<span>{k}</span>" in home, k
assert "Yoga" not in home and "Or start a preset" not in home   # preset chips are gone from Home
assert 'class="other-btn"' in home and 'action="/workout/new"' in home
assert 'value="cardio">💦 Cardio' in home and 'value="other">⭐ Other' in home                # the long Other picker
assert 'value="abs">' not in home.split('class="other-btn"')[1]                                # six tiles stay out of the picker
# picking an option opens the log form with that type preselected
form = ok(c.get("/workout/new?date=2026-01-01&status=done&type=cardio")).text
assert '<option value="cardio" selected>' in form
assert appmod.logic.streaks(today())[0] >= 1
html = ok(c.get("/calendar")).text
assert "🔥" in html and "🏃" in html

# edit, delete, preset CRUD
ok(c.post("/preset/save", data={"name": "My Abs", "type": "abs", "ex_name": ["Plank"], "ex_sets": ["2"],
                                  "ex_reps": [""], "ex_secs": ["60"]}), 303)
ok(c.post("/preset/4/delete"), 303)
ok(c.post(f"/workout/{wid}/delete"), 303)
assert not appmod.db.one("SELECT 1 FROM workouts WHERE id=?", (wid,))

# garmin page: not connected yet, and syncing explains how to connect instead of crashing
g = ok(c.get("/garmin")).text
assert "Not connected" in g and "python garmin_sync.py login" in g
loc = ok(c.post("/garmin/sync"), 303).headers["location"]
assert loc.startswith("/garmin?ok=0") and "Not%20connected" in loc
assert "Not connected to Garmin yet" in ok(c.get(loc)).text
ok(c.post("/workout/save", data={"date": str(today()), "type": "surf", "title": "Surf", "status": "done", "duration_min": "60"}), 303)
assert "🏄" in ok(c.get("/calendar")).text
ok(c.post("/workout/save", data={"date": str(today()), "type": "cardio", "title": "Cardio", "status": "done", "duration_min": "30"}), 303)
assert "💦" in ok(c.get("/calendar")).text and "💦 Cardio" in ok(c.get("/workout/new")).text

# guided player + timer
ok(c.get("/timer"))
tom = appmod.db.one("SELECT id FROM workouts WHERE date=?", (str(today() + timedelta(days=1)),))["id"]
page = ok(c.get(f"/workout/{tom}/play")).text
assert 'id="wdata"' in page and "Crunches" in page and "Start" in page
ok(c.post(f"/api/workout/{tom}/complete", json={"duration_min": 12.5}))
w = appmod.db.one("SELECT * FROM workouts WHERE id=?", (tom,))
assert w["status"] == "done" and w["date"] == str(today()) and w["duration_min"] == 12.5, dict(w)
assert ok(c.post("/preset/1/play"), 303).headers["location"].endswith("/play")
loc = ok(c.post("/preset/3/play"), 303).headers["location"]   # Easy Run has no exercises
assert "no exercises" in ok(c.get(loc)).text
assert c.post("/api/workout/99999/complete", json={}).status_code == 404

# sign out returns to the front page
assert ok(c.post("/logout"), 303).headers["location"] == "/"
assert c.get("/workout/new").status_code == 303

# optional password mode: e then F leads to a password prompt
appmod._knock_fails.clear()
appmod.config.PASSWORD = "pw"
c3 = TestClient(appmod.app, follow_redirects=False)
knock(c3, 4)
r = knock(c3, 0)
assert r["entered"] is False and r["next"] == "/login", r
assert c3.get("/workout/new").status_code == 303
assert "Wrong password" in c3.post("/login", data={"password": "nope"}).text
assert c3.post("/login", data={"password": "pw", "next": "//evil.com"}).headers["location"] == "/"  # no open redirect
ok(c3.get("/workout/new"))
appmod.config.PASSWORD = ""

# the taps must come in succession
appmod._knock_fails.clear()
c4 = TestClient(appmod.app, follow_redirects=False)
appmod.KNOCK_WINDOW = -1
knock(c4, 4)
assert knock(c4, 0)["entered"] is False
appmod.KNOCK_WINDOW = 10

# guessing is rate-limited: after 12 wrong taps even the right sequence is ignored
appmod._knock_fails.clear()
c5 = TestClient(appmod.app, follow_redirects=False)
for _ in range(12):
    knock(c5, 1)
knock(c5, 4)
assert knock(c5, 0)["entered"] is False
assert c5.get("/workout/new").status_code == 303
# week streaks: consecutive Mon-Sun weeks with at least one completed workout
appmod.db.x("DELETE FROM workouts")
def wk(n_weeks_ago, status="done"):
    appmod.db.x("INSERT INTO workouts(date,type,title,status) VALUES(?,?,?,?)",
                (str(today() - timedelta(days=7 * n_weeks_ago)), "abs", "x", status))
for n in (0, 1, 2, 4, 5):            # this week, last, 2 ago, [gap], 4 ago, 5 ago
    wk(n)
assert appmod.logic.week_streaks(today()) == (3, 3)
appmod.db.x("DELETE FROM workouts WHERE date=?", (str(today()),))      # nothing yet this week: streak carries on
assert appmod.logic.week_streaks(today()) == (2, 2)
appmod.db.x("DELETE FROM workouts")
wk(3); wk(0, "planned")                                               # only planned this week, last done 3 weeks ago
assert appmod.logic.week_streaks(today()) == (0, 1)
assert appmod.logic.week_streaks.__doc__ and appmod.logic.streaks(today())[1] >= 0
appmod.db.x("DELETE FROM workouts"); wk(0); wk(1)
home = ok(c5.get("/")).text if False else None
assert appmod.logic.records()["totals"]["wstreak"] == 2
# ---- performance: compression, caching, versioned assets, low-memory photo handling
appmod._knock_fails.clear()
c6 = TestClient(appmod.app, follow_redirects=False)
knock(c6, 4)
assert knock(c6, 0)["entered"] is True
r = ok(c6.get("/photos"))
assert r.headers.get("content-encoding") == "gzip"
assert ok(c6.get("/static/style.css")).headers.get("content-encoding") == "gzip"
home = ok(c6.get("/")).text
import re  # noqa: E402
v = re.search(r'/static/style\.css\?v=(\d+)', home)
assert v, "assets are versioned"
assert "immutable" in ok(c6.get(f"/static/style.css?v={v.group(1)}")).headers.get("cache-control", "")
assert "immutable" not in ok(c6.get("/static/manifest.json")).headers.get("cache-control", "")   # unversioned: revalidate

# big phone-style JPEG with EXIF "rotate 90" -> stored portrait, <=1600 px, thumbnail made
ex = Image.Exif(); ex[0x0112] = 6
bj = io.BytesIO(); Image.new("RGB", (4032, 3024), "tomato").save(bj, "JPEG", exif=ex)
n0 = appmod.db.one("SELECT COUNT(*) n FROM photos")["n"]
ok(c6.post("/photos/upload", data={"date": str(today()), "tag": "workout"}, files=[("photos", ("big.jpg", bj.getvalue(), "image/jpeg"))]), 303)
row = appmod.db.one("SELECT * FROM photos ORDER BY id DESC LIMIT 1")
assert appmod.db.one("SELECT COUNT(*) n FROM photos")["n"] == n0 + 1
assert Image.open(appmod.db.PHOTO_DIR / f"{row['file']}.jpg").size == (1200, 1600)
assert max(Image.open(appmod.db.PHOTO_DIR / f"{row['file']}_t.jpg").size) <= 420
thumb = ok(c6.get(f"/photo/{row['id']}/thumb"))
assert thumb.headers.get("content-encoding") is None and thumb.headers["content-type"] == "image/jpeg"   # photos aren't re-gzipped

# iPhone HEIC upload still works with the lazily registered decoder
import pillow_heif  # noqa: E402
pillow_heif.register_heif_opener()
bh = io.BytesIO(); Image.new("RGB", (800, 1000), "teal").save(bh, "HEIF")
ok(c6.post("/photos/upload", data={"date": str(today()), "tag": "progress"}, files=[("photos", ("IMG_1.HEIC", bh.getvalue(), "image/heic"))]), 303)
assert appmod.db.one("SELECT COUNT(*) n FROM photos")["n"] == n0 + 2
print("ALL OK")
