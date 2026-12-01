"""End-to-end smoke test using a throwaway data dir.  Run: python smoke_test.py"""
import io
import os
import re
import tempfile
from datetime import timedelta

os.environ["FITNESS_DATA"] = tempfile.mkdtemp()
os.environ["GARMIN_TOKENS"] = os.path.join(tempfile.mkdtemp(), "none")
os.environ["FITNESS_PASSWORD"] = ""   # no password: the gate is tapping "e" then "F"

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

import app as appmod  # noqa: E402
from logic import today  # noqa: E402

db = appmod.db
c = TestClient(appmod.app, follow_redirects=False)


def ok(r, code=200):
    assert r.status_code == code, (r.request.url, r.status_code, r.text[:300])
    return r


def knock(client, k):
    return client.post("/knock", data={"k": k}, headers={"x-knock": "1"}).json()


def jpeg(size=(800, 1000), color="tomato"):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


# ---------------------------------------------------------------- gate
front = ok(c.get("/")).text
assert 'action="/knock"' in front and "Log a workout" not in front
assert c.get("/workout/new").status_code == 303 and c.get("/workout/new").headers["location"] == "/"
assert c.post("/api/workout/1/toggle").status_code == 401
assert c.get("/login").headers["location"] == "/"   # no password configured
# letters of "Fitness": F0 i1 t2 n3 e4 s5 s6.  The secret is e (4) then F (0).
assert knock(c, 0)["entered"] is False   # F alone
assert knock(c, 4)["entered"] is False   # e ...
assert knock(c, 1)["entered"] is False   # ... then a wrong letter resets
assert knock(c, 0)["entered"] is False   # F with no e before it
assert c.get("/workout/new").status_code == 303
assert knock(c, 4)["entered"] is False
assert knock(c, 0)["entered"] is True    # e then F
assert "Log a workout" in ok(c.get("/")).text

# ---------------------------------------------------------------- pages render
for p in ("/", "/calendar", f"/day/{today()}", "/workout/new", "/presets", "/preset/new", "/preset/1", "/plan",
          "/photos", "/best-efforts", "/more", "/garmin", "/workout/new?preset=1"):
    ok(c.get(p))

# ---------------------------------------------------------------- the timer / guided player is gone
for p in ("/timer", "/workout/1/play", "/static/guide.js"):
    assert c.get(p).status_code == 404, p
assert c.post("/preset/1/play").status_code in (404, 405)
assert c.post("/api/workout/1/complete", json={}).status_code == 404
for p in ("/more", "/presets", "/"):
    t = ok(c.get(p)).text
    assert "Timer" not in t and "Guided" not in t and "guided" not in t, p

# ---------------------------------------------------------------- planning checklist (presets are name + category)
ok(c.post("/plan", data={"preset_id": 1, "start": str(today()), "weeks": 2, "wd": list("0123456")}), 303)
assert len(db.q("SELECT * FROM workouts WHERE status='planned'")) == 14
ok(c.post("/plan", data={"preset_id": 1, "start": str(today()), "weeks": 2, "wd": list("0123456")}), 303)
assert len(db.q("SELECT * FROM workouts")) == 14                     # no duplicates
wid = db.one("SELECT id FROM workouts WHERE date=?", (str(today()),))["id"]
assert ok(c.post(f"/api/workout/{wid}/toggle")).json()["status"] == "done"
assert db.one("SELECT duration_min FROM workouts WHERE id=?", (wid,))["duration_min"] == 60   # ticked, no duration: 1 hour
assert ok(c.post(f"/api/workout/{wid}/toggle")).json()["status"] == "planned"
c.post(f"/api/workout/{wid}/toggle")

# ---------------------------------------------------------------- logging: category, title, duration only
form = ok(c.get("/workout/new?type=run&date=" + str(today()))).text
for gone in ("Exercises", 'name="ex_name"', "Notes", "Distance", "Add photos", 'type="file"', "guided"):
    assert gone not in form, gone
for needed in ('name="type"', 'name="title"', 'name="duration_min"', 'name="date"'):
    assert needed in form, needed
ok(c.post("/workout/save", data={"date": str(today()), "type": "run", "title": "Morning run", "status": "done",
                                  "duration_min": "28.5"}), 303)
w = db.one("SELECT * FROM workouts WHERE title='Morning run'")
assert w["duration_min"] == 28.5 and w["status"] == "done" and w["type"] == "run"
ok(c.post("/workout/save", data={"date": str(today()), "type": "badminton", "title": "", "status": "done"}), 303)
w = db.one("SELECT * FROM workouts WHERE title='Badminton'")          # blank title -> category, blank duration -> 1 hour
assert w and w["duration_min"] == 60, dict(w)
ok(c.post("/workout/save", data={"date": str(today()), "type": "surf", "title": "Dawn", "duration_min": "0"}), 303)
assert db.one("SELECT duration_min FROM workouts WHERE title='Dawn'")["duration_min"] == 60       # 0 also means default
ok(c.post("/workout/save", data={"date": str(today() + timedelta(days=3)), "type": "strength", "title": "Later",
                                  "status": "planned"}), 303)
assert db.one("SELECT status FROM workouts WHERE title='Later'")["status"] == "planned"

# editing keeps what the form doesn't show (Garmin distance, notes)
gid = db.x("INSERT INTO workouts(date,type,title,status,distance_km,duration_min,notes,source,external_id) "
           "VALUES(?,?,?,?,?,?,?,?,?)", (str(today()), "run", "Garmin run", "done", 5.2, 28.5, "felt good", "garmin", "g1"))
assert "Garmin run" in ok(c.get(f"/workout/{gid}")).text
ok(c.post("/workout/save", data={"id": gid, "date": str(today()), "type": "run", "title": "Renamed", "status": "done",
                                  "duration_min": "30"}), 303)
w = db.one("SELECT * FROM workouts WHERE id=?", (gid,))
assert (w["title"], w["duration_min"], w["distance_km"], w["notes"], w["source"]) == ("Renamed", 30.0, 5.2, "felt good", "garmin")

# ---------------------------------------------------------------- photos: default tag workout, no captions
assert appmod.PHOTO_TAGS == ["workout", "progress"]
pg = ok(c.get("/photos")).text
assert "aption" not in pg
assert re.search(r'<option value="workout" selected>', pg) and "?tag=workout" in pg and "?tag=progress" in pg
assert "?tag=selfie" not in pg and "?tag=other" not in pg
assert "aption" not in ok(c.get(f"/day/{today()}")).text
buf = jpeg()
ok(c.post("/photos/upload", data={"date": str(today())}, files=[("photos", ("a.jpg", buf, "image/jpeg"))]), 303)
p1 = db.one("SELECT * FROM photos ORDER BY id DESC LIMIT 1")
assert p1["tag"] == "workout"                                               # no tag given -> workout
ok(c.post("/photos/upload", data={"date": str(today()), "tag": "workout", "caption": "ignored"},
          files=[("photos", ("b.jpg", buf, "image/jpeg"))]), 303)
assert db.one("SELECT caption FROM photos ORDER BY id DESC LIMIT 1")["caption"] == ""     # captions are not stored
ok(c.post("/photos/upload", data={"date": "2026-01-01", "tag": "progress"}, files=[("photos", ("c.jpg", buf, "image/jpeg"))]), 303)
ok(c.post("/photos/upload", data={"date": "2026-02-01", "tag": "progress"}, files=[("photos", ("d.jpg", buf, "image/jpeg"))]), 303)
assert "Progress" in ok(c.get("/photos")).text                              # before/after comparison appears
assert ok(c.get(f"/photo/{p1['id']}/thumb")).headers["content-type"] == "image/jpeg"
ok(c.get(f"/photo/{p1['id']}/full"))
ok(c.post("/photos/upload", data={"date": "2020-02-02", "tag": "workout", "workout_id": gid},
          files=[("photos", ("e.jpg", buf, "image/jpeg"))]), 303)
assert db.one("SELECT date FROM photos WHERE workout_id=?", (gid,))["date"] == str(today())   # takes the activity's day
gallery = ok(c.get("/photos")).text
head = gallery.split(f'href="/day/{today()}"')[1].split("</span>\n  </div>")[0]
assert "Renamed" in head and "Morning run" in head, head                    # several activities that day, all shown
ok(c.post("/photos/upload", data={"date": str(today())}, files=[("photos", ("x.jpg", b"not an image", "image/jpeg"))]), 303)

# only two tags; older selfie/other photos are folded into workout
db.x("INSERT INTO photos(file,date,tag) VALUES('x1',?,'selfie')", (str(today()),))
db.x("INSERT INTO photos(file,date,tag) VALUES('x2',?,'other')", (str(today()),))
appmod.fold_photo_tags()
assert not db.q("SELECT 1 FROM photos WHERE tag NOT IN ('progress','workout')")
db.x("DELETE FROM photos WHERE file IN ('x1','x2')")

# ---------------------------------------------------------------- calendar: photo background with small dots
cal = ok(c.get("/calendar")).text
today_cell = cal.split(f'href="/day/{today()}"')[1].split("</a>")[0]
assert "has-photo" in cal.split(f'href="/day/{today()}"')[0].rsplit("<a", 1)[1]
assert f"/photo/{db.one('SELECT MAX(id) id FROM photos WHERE date=?', (str(today()),))['id']}/thumb" in today_cell
assert today_cell.count('class="dot t-') >= 3 and 'class="ic t-' not in today_cell     # dots, not big icons
plain = cal.split(f'href="/day/{today() + timedelta(days=1)}"')
tomorrow_cell = plain[1].split("</a>")[0]
assert "has-photo" not in plain[0].rsplit("<a", 1)[1] and 'class="ic t-' in tomorrow_cell   # no photo: normal icons
assert "pdot" not in cal

# ---------------------------------------------------------------- narrow screens: calendar columns can't be stretched by busy days
busy = today() - timedelta(days=9)
for t in ("abs", "run", "pickleball", "badminton", "strength", "surf"):
    db.x("INSERT INTO workouts(date,type,title,status,duration_min) VALUES(?,?,?,?,?)", (str(busy), t, t, "done", 60))
cal_html = ok(c.get(f"/calendar?m={busy.strftime('%Y-%m')}")).text
cell = cal_html.split(f'href="/day/{busy}"')[1].split("</a>")[0]
assert cell.count('class="ic t-') == 3 and 'class="more">+3</i>' in cell, cell          # 3 icons + "+3", never overflowing
css0 = ok(c.get("/static/style.css")).text
assert "repeat(7,minmax(0,1fr))" in css0 and ".day{position:relative;min-width:0;min-height:0;overflow:hidden" in css0

# ---------------------------------------------------------------- cardio: old "Other" workouts get the cardio icon
db.x("INSERT INTO workouts(date,type,title,status) VALUES(?,?,?,?)", (str(today() - timedelta(days=2)), "other", "Morning Cardio", "done"))
db.x("INSERT INTO workouts(date,type,title,status) VALUES(?,?,?,?)", (str(today() - timedelta(days=2)), "other", "Gym session", "done"))
appmod.restore_cardio()
assert db.one("SELECT type FROM workouts WHERE title='Morning Cardio'")["type"] == "cardio"
assert db.one("SELECT type FROM workouts WHERE title='Gym session'")["type"] == "other"    # only cardio titles change
assert "💦" in ok(c.get("/calendar")).text
assert 'value="cardio">💦 Cardio' in ok(c.get("/")).text

# ---------------------------------------------------------------- goals removed; records live on Home
for p in ("/goals", "/records"):
    assert c.get(p).status_code == 404, p
assert c.post("/goals/save", data={"target": "3"}).status_code in (404, 405)
more = ok(c.get("/more")).text
assert "Goals" not in more and "Records" not in more and "/best-efforts" in more
h = ok(c.get("/")).text
assert "<h2>Records</h2>" in h and "active days" in h and "best day streak" in h and "best week streak" in h
assert "Goals" not in h
be = ok(c.get("/best-efforts")).text
assert "5.20 km" in be and "5:46/km" in be and "28:51" in be and "est." in be and "Half marathon" not in be   # 5.2 km in 30 min
assert "Abs" not in be.split("Longest sessions")[0]                          # no exercise-based highlights any more
db.x("INSERT INTO workouts(date,type,title,status,duration_min) VALUES(?,?,?,?,?)", (str(today()), "pickleball", "Pickle", "done", 90))
be = ok(c.get("/best-efforts")).text
assert "Longest sessions" in be and "1h 30m" in be
home = ok(c.get("/")).text
assert "Best efforts" not in home and "28:51" not in home and "Or start a preset" not in home
for k in ("Abs", "Run", "Pickleball", "Badminton", "Strength", "Surf"):
    assert f"<span>{k}</span>" in home, k
assert 'class="other-btn"' in home and 'value="other">⭐ Other' in home
head = home.split("</header>")[0]
assert 'class="streak-box"' in head and "<span>D</span><span>W</span>" in head      # one box: D and W over the numbers
assert head.count("🔥") == 1 and "📆" not in head                                   # a single emoji
assert re.search(r'<b>\d+</b><b>\d+</b>', head)
assert appmod.logic.streaks(today())[0] >= 1

# ---------------------------------------------------------------- presets are just name + category now
ok(c.post("/preset/save", data={"name": "My Abs", "type": "abs"}), 303)
pid = db.one("SELECT id FROM presets WHERE name='My Abs'")["id"]
ok(c.post(f"/preset/{pid}/delete"), 303)
ok(c.post(f"/workout/{wid}/delete"), 303)
assert not db.one("SELECT 1 FROM workouts WHERE id=?", (wid,))

# ---------------------------------------------------------------- garmin page: not connected yet
g = ok(c.get("/garmin")).text
assert "Not connected" in g and "python garmin_sync.py login" in g
loc = ok(c.post("/garmin/sync"), 303).headers["location"]
assert loc.startswith("/garmin?ok=0") and "Not%20connected" in loc
assert "Not connected to Garmin yet" in ok(c.get(loc)).text

# ---------------------------------------------------------------- sign out, password mode, succession, rate limit
assert ok(c.post("/logout"), 303).headers["location"] == "/"
assert c.get("/workout/new").status_code == 303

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

appmod._knock_fails.clear()
c4 = TestClient(appmod.app, follow_redirects=False)
appmod.KNOCK_WINDOW = -1
knock(c4, 4)
assert knock(c4, 0)["entered"] is False                                       # the taps must be in succession
appmod.KNOCK_WINDOW = 10

appmod._knock_fails.clear()
c5 = TestClient(appmod.app, follow_redirects=False)
for _ in range(12):
    knock(c5, 1)
knock(c5, 4)
assert knock(c5, 0)["entered"] is False                                       # guessing is rate-limited
assert c5.get("/workout/new").status_code == 303

# ---------------------------------------------------------------- week streaks
db.x("DELETE FROM workouts")


def wk(n_weeks_ago, status="done"):
    db.x("INSERT INTO workouts(date,type,title,status) VALUES(?,?,?,?)",
         (str(today() - timedelta(days=7 * n_weeks_ago)), "abs", "x", status))


for n in (0, 1, 2, 4, 5):            # this week, last, 2 ago, [gap], 4 ago, 5 ago
    wk(n)
assert appmod.logic.week_streaks(today()) == (3, 3)
db.x("DELETE FROM workouts WHERE date=?", (str(today()),))      # nothing yet this week: streak carries on
assert appmod.logic.week_streaks(today()) == (2, 2)
db.x("DELETE FROM workouts")
wk(3)
wk(0, "planned")                                                # only planned this week, last done 3 weeks ago
assert appmod.logic.week_streaks(today()) == (0, 1)
db.x("DELETE FROM workouts")
wk(0)
wk(1)
assert appmod.logic.records()["totals"]["wstreak"] == 2

# ---------------------------------------------------------------- performance: gzip, caching, photo handling
appmod._knock_fails.clear()
c6 = TestClient(appmod.app, follow_redirects=False)
knock(c6, 4)
assert knock(c6, 0)["entered"] is True
assert ok(c6.get("/photos")).headers.get("content-encoding") == "gzip"
assert ok(c6.get("/static/style.css")).headers.get("content-encoding") == "gzip"
v = re.search(r'/static/style\.css\?v=(\d+)', ok(c6.get("/")).text)
assert v, "assets are versioned"
assert "immutable" in ok(c6.get(f"/static/style.css?v={v.group(1)}")).headers.get("cache-control", "")
assert "immutable" not in ok(c6.get("/static/app.js")).headers.get("cache-control", "")   # unversioned: revalidate

ex = Image.Exif()
ex[0x0112] = 6                                                   # big phone JPEG, EXIF "rotate 90"
bj = io.BytesIO()
Image.new("RGB", (4032, 3024), "tomato").save(bj, "JPEG", exif=ex)
n0 = db.one("SELECT COUNT(*) n FROM photos")["n"]
ok(c6.post("/photos/upload", data={"date": str(today())}, files=[("photos", ("big.jpg", bj.getvalue(), "image/jpeg"))]), 303)
row = db.one("SELECT * FROM photos ORDER BY id DESC LIMIT 1")
assert db.one("SELECT COUNT(*) n FROM photos")["n"] == n0 + 1
assert Image.open(db.PHOTO_DIR / f"{row['file']}.jpg").size == (1200, 1600)
assert max(Image.open(db.PHOTO_DIR / f"{row['file']}_t.jpg").size) <= 420
thumb = ok(c6.get(f"/photo/{row['id']}/thumb"))
assert thumb.headers.get("content-encoding") is None and thumb.headers["content-type"] == "image/jpeg"

import pillow_heif  # noqa: E402
pillow_heif.register_heif_opener()
bh = io.BytesIO()
Image.new("RGB", (800, 1000), "teal").save(bh, "HEIF")
ok(c6.post("/photos/upload", data={"date": str(today())}, files=[("photos", ("IMG_1.HEIC", bh.getvalue(), "image/heic"))]), 303)
assert db.one("SELECT COUNT(*) n FROM photos")["n"] == n0 + 2     # iPhone HEIC still works

# ---------------------------------------------------------------- stand up paddling is tracked as Surf
assert "sup" not in appmod.TYPES and "Paddleboard" not in ok(c6.get("/")).text
for title, typ in (("Afternoon Stand Up Paddling", "other"), ("Morning SUP", "other"), ("Paddleboard trip", "other"),
                   ("Old paddle entry", "sup"), ("Insult session", "other"), ("Dawn surf", "surf")):
    db.x("INSERT INTO workouts(date,type,title,status,duration_min) VALUES(?,?,?,?,?)", (str(today()), typ, title, "done", 60))
db.x("INSERT INTO presets(name,type) VALUES('SUP preset','sup')")
appmod.fold_sup()          # startup runs this before turning unknown types into "other"
appmod.db.x("UPDATE workouts SET type='other' WHERE type NOT IN (%s)" % ",".join("?" * len(appmod.TYPES)), tuple(appmod.TYPES))
types = {r["title"]: r["type"] for r in db.q("SELECT title, type FROM workouts WHERE title IN "
         "('Afternoon Stand Up Paddling','Morning SUP','Paddleboard trip','Old paddle entry','Insult session','Dawn surf')")}
assert types == {"Afternoon Stand Up Paddling": "surf", "Morning SUP": "surf", "Paddleboard trip": "surf",
                 "Old paddle entry": "surf", "Insult session": "other", "Dawn surf": "surf"}, types   # not "other"
assert db.one("SELECT type FROM presets WHERE name='SUP preset'")["type"] == "surf"
assert "🏄" in ok(c6.get("/calendar")).text

# ---------------------------------------------------------------- palette, manifest, icon
css = ok(c6.get("/static/style.css")).text
assert "--accent:#ffd60a" in css and "--pink:#ff8a80" in css and "#fc4c02" not in css
assert 'content="#ffd60a"' in ok(c6.get("/")).text
man = TestClient(appmod.app).get("/manifest.webmanifest")                    # no login needed: the browser fetches it
assert man.status_code == 200 and man.headers["content-type"].startswith("application/manifest+json")
mj = man.json()
assert mj["theme_color"] == "#ffd60a" and [i["sizes"] for i in mj["icons"]] == ["192x192", "512x512"]
assert ("appicon-192.png" in mj["icons"][0]["src"]) == os.path.exists(appmod.config.BASE / "static" / "appicon-192.png")
assert ok(c6.get(mj["icons"][1]["src"])).headers["content-type"] == "image/png"
assert f"/static/{appmod.ICON}-180.png" in ok(c6.get("/")).text               # apple-touch-icon follows the same choice
print("ALL OK")
