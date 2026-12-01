"""Garmin sync tests with a fake Garmin client.  Run: python garmin_test.py"""
import os
import tempfile
from datetime import timedelta

os.environ["FITNESS_DATA"] = tempfile.mkdtemp()
os.environ["GARMIN_TOKENS"] = os.path.join(tempfile.mkdtemp(), "none")   # not logged in

import db  # noqa: E402
import garmin_sync as gs  # noqa: E402
import logic  # noqa: E402

db.init()
T = logic.today()
Y = T - timedelta(days=1)


def approx(a, b, tol):
    assert abs(a - b) <= tol, (a, b)


# ---------------------------------------------------------------- type mapping
for key, want in [("running", "run"), ("treadmill_running", "run"), ("trail_running", "run"),
                  ("pickleball", "pickleball"), ("badminton", "badminton"), ("strength_training", "strength"),
                  ("surfing_v2", "surf"), ("stand_up_paddleboarding_v2", "surf"), ("paddling", "surf"), ("cardio", "cardio"), ("indoor_cardio", "cardio"), ("fitness_equipment", "other"), ("cycling", "other"), (None, "other")]:
    assert gs.map_type(key) == want, key

# ---------------------------------------------------------------- fastest window maths
def track(total_m, total_s, fast_from=1370.0, fast_len=1000.0, fast_pace=0.24, step=25.0):
    """Even pace except one 1 km stretch at 4:00/km that starts between samples."""
    slow = (total_s - fast_pace * fast_len) / (total_m - fast_len)
    pts, d, t = [(0.0, 0.0)], 0.0, 0.0
    while d < total_m - 1e-9:
        nd = min(d + step, total_m)
        seg_fast = max(0.0, min(nd, fast_from + fast_len) - max(d, fast_from))
        t += seg_fast * fast_pace + ((nd - d) - seg_fast) * slow
        d = nd
        pts.append((d, t))
    return pts


pts = track(5020, 1700)
approx(gs.fastest_window(pts, 1000), 240, 1.0)                 # finds the fast km although it isn't sample-aligned
approx(gs.fastest_window(pts, 5000), 1700 - 20 * ((1700 - 240) / 4020), 1.5)
assert gs.fastest_window(pts, 6000) is None                     # run too short for that distance
flat = [(i * 10.0, i * 3.0) for i in range(1001)]               # perfectly even 5:00/km for 10 km
approx(gs.fastest_window(flat, 1000), 300, 0.01)
approx(gs.fastest_window(flat, 10000), 3000, 0.01)


def details(pts, scale=1.0, dist_scale=1.0, key="sumMovingDuration"):
    return {"metricDescriptors": [{"metricsIndex": 0, "key": "sumDistance"}, {"metricsIndex": 1, "key": key},
                                  {"metricsIndex": 2, "key": "directHeartRate"}],
            "activityDetailMetrics": [{"metrics": [d * dist_scale, t * scale, 150]} for d, t in pts]}


good = gs.compute_efforts(details(pts), 5020, 1700)
assert set(good) == {1.0, 5.0}, good                            # 10 km and half marathon not reached
approx(good[1.0], 240, 1.0)
assert gs.compute_efforts(details(pts, scale=1000), 5020, 1700).keys() == good.keys()   # milliseconds are detected
approx(gs.compute_efforts(details(pts, scale=1000), 5020, 1700)[1.0], 240, 1.0)
assert gs.compute_efforts(details(pts, key="sumElapsedDuration"), 5020, 1700)            # falls back to other channels
assert gs.compute_efforts(details(pts, dist_scale=100), 5020, 1700) == {}                # unit mismatch: refuse, don't guess
assert gs.compute_efforts(details(pts[:5]), 5020, 1700) == {}                            # too few samples
assert gs.compute_efforts({}, 5020, 1700) == {}


# ---------------------------------------------------------------- importing / matching / dedupe
def act(i, name, typ, km, mins, day=T):
    return {"activityId": i, "activityName": name, "startTimeLocal": f"{day} 07:00:00",
            "distance": km * 1000 if km else 0, "duration": mins * 60, "activityType": {"typeKey": typ}}


class Fake:
    def __init__(self, acts, det=None, fail=()):
        self.acts, self.det, self.fail, self.calls = acts, det or {}, set(fail), []

    def get_activities_by_date(self, a, b):
        return self.acts

    def get_activity_details(self, i):
        self.calls.append(i)
        if i in self.fail:
            raise RuntimeError("boom")
        return self.det[i]


# existing manual data
plan = db.x("INSERT INTO workouts(date,type,title,status) VALUES(?,?,?,?)", (str(T), "run", "Easy Run", "planned"))
manual_pb = db.x("INSERT INTO workouts(date,type,title,status,notes) VALUES(?,?,?,?,?)",
                 (str(T), "pickleball", "Pickleball with friends", "done", "fun"))
manual_run = db.x("INSERT INTO workouts(date,type,title,status,distance_km) VALUES(?,?,?,?,?)",
                  (str(Y), "run", "Long run", "done", 10.0))

acts = [
    act(111, "Morning Run", "running", 5.02, 28.33),            # completes the planned Easy Run
    act(222, "Pickleball", "pickleball", None, 90),             # links to the manual pickleball entry
    act(333, "Gym", "strength_training", None, 45),             # new
    act(444, "Dawn patrol", "surfing_v2", None, 120),           # new surf
    act(555, "Ride", "cycling", 30.0, 60),                      # new, Other
    act(666, "Short jog", "running", 5.0, 25, day=Y),           # 5 km vs manual 10 km: too different -> new
    act(777, "Broken run", "running", 3.0, 18),                 # details will fail
    {"activityId": None, "startTimeLocal": "bad"},              # junk is skipped
]
fc = Fake(acts, det={"111": details(pts), "666": details(track(5000, 1500))}, fail={"777"})
st = gs.sync(fc, days=14)
assert (st["new"], st["linked"], st["updated"], st["skipped"], st["errors"]) == (5, 2, 0, 1, 1), st

w = db.one("SELECT * FROM workouts WHERE id=?", (plan,))
assert w["status"] == "done" and w["external_id"] == "111" and w["source"] == "garmin" and w["title"] == "Easy Run"
approx(w["distance_km"], 5.02, 0.001)
w = db.one("SELECT * FROM workouts WHERE id=?", (manual_pb,))
assert w["external_id"] == "222" and w["notes"] == "fun" and w["title"] == "Pickleball with friends"   # keeps your edits
assert db.one("SELECT external_id FROM workouts WHERE id=?", (manual_run,))["external_id"] is None
assert db.one("SELECT type FROM workouts WHERE external_id='444'")["type"] == "surf"
assert db.one("SELECT type FROM workouts WHERE external_id='555'")["type"] == "other"
assert db.one("SELECT COUNT(*) n FROM workouts")["n"] == 3 + 5   # 3 pre-existing + 5 new (no duplicates)
assert sorted(fc.calls) == ["111", "666", "777"]                  # details fetched only for runs >= 1 km

# exact efforts stored; the failed activity didn't stop the rest
e = {r["km"]: r["seconds"] for r in db.q("SELECT * FROM efforts WHERE workout_id=?", (plan,))}
assert set(e) == {1.0, 5.0}
approx(e[1.0], 240, 1.0)

# re-running is idempotent and doesn't refetch details
fc2 = Fake(acts, det={})
st = gs.sync(fc2, days=14)
assert (st["new"], st["linked"], st["updated"]) == (0, 0, 7) and fc2.calls == [], st
assert db.one("SELECT COUNT(*) n FROM workouts")["n"] == 8
# --backfill fills in runs that have no efforts yet (777 failed earlier)
fc3 = Fake(acts, det={"777": details(track(3000, 1080))})
gs.sync(fc3, days=14, backfill=True)
assert fc3.calls == ["777"] and db.one("SELECT COUNT(*) n FROM efforts WHERE workout_id=(SELECT id FROM workouts WHERE external_id='777')")["n"] == 1

# ---------------------------------------------------------------- best efforts use exact data, estimates fill gaps
ef = {x["label"]: x for x in logic.best_efforts()["run"]}
assert ef["1 km"]["exact"] is True
approx(ef["1 km"]["minutes"] * 60, 240, 1.0)                    # the 4:00 km found inside run 111 / 666
assert ef["5 km"]["exact"] is True and ef["5 km"]["w"]["external_id"] == "666", ef["5 km"]
approx(ef["5 km"]["minutes"] * 60, 1500, 1.5)                   # 666 (25:00 for exactly 5 km) beats 111 (~28:12)
assert "10 km" not in ef and "Half marathon" not in ef          # manual 10 km run has no time, so no estimate
# a hand-logged 10 km run with a time gives an estimate for 10 km; it can't beat the exact 5K
db.x("UPDATE workouts SET duration_min=55 WHERE id=?", (manual_run,))
ef = {x["label"]: x for x in logic.best_efforts()["run"]}
assert ef["10 km"]["exact"] is True and ef["10 km"]["w"]["id"] == manual_run   # 10.0 km run: effectively exact
approx(ef["10 km"]["minutes"], 55, 0.01)
assert ef["5 km"]["w"]["external_id"] == "666"                  # estimate 27:30 loses to the exact 25:00
db.x("UPDATE workouts SET distance_km=12, duration_min=66 WHERE id=?", (manual_run,))
ef = {x["label"]: x for x in logic.best_efforts()["run"]}
assert ef["10 km"]["exact"] is False                            # 12 km run -> 10K time is an estimate

# ---------------------------------------------------------------- cardio gets its own type; re-sync re-files old "Other"s
assert logic.TYPES["cardio"]["icon"] == "💦"
db.x("INSERT INTO workouts(date,type,title,status,source,external_id) VALUES(?,?,?,?,?,?)", (str(T), "other", "Cardio", "done", "garmin", "888"))
db.x("INSERT INTO workouts(date,type,title,status,source,external_id) VALUES(?,?,?,?,?,?)", (str(T), "strength", "Edited by me", "done", "garmin", "889"))
st = gs.sync(Fake([act(888, "Cardio", "cardio", None, 30), act(889, "Edited by me", "cardio", None, 20),
                   act(890, "Fresh cardio", "indoor_cardio", None, 25)]), days=14)
assert db.one("SELECT type FROM workouts WHERE external_id='888'")["type"] == "cardio"      # upgraded from Other
assert db.one("SELECT type FROM workouts WHERE external_id='889'")["type"] == "strength"    # your own choice is kept
assert db.one("SELECT type FROM workouts WHERE external_id='890'")["type"] == "cardio"      # new activity

# Garmin sometimes files a cardio session under a generic type: its name decides
assert gs.map_type("other", "Singapore Cardio") == "cardio" and gs.map_type("other", "Lunch walk") == "other"
st = gs.sync(Fake([act(901, "Morning Cardio", "other", None, 40), act(902, "Lunch walk", "other", None, 20)]), days=14)
assert db.one("SELECT type FROM workouts WHERE external_id='901'")["type"] == "cardio"
assert db.one("SELECT type FROM workouts WHERE external_id='902'")["type"] == "other"

# All stand-up paddling is Surf, whichever way Garmin/Strava files it
for key, name in (("surfing_v2", "Dawn surf"), ("stand_up_paddleboarding_v2", "Morning"), ("paddling", None),
                  ("other", "Paddleboard with Sam"), ("other", "Afternoon Stand Up Paddling"), ("surfing_v2", "Morning SUP")):
    assert gs.map_type(key, name) == "surf", (key, name)
assert gs.map_type("pickleball", "Paddle practice") == "pickleball"          # explicit sports are never overridden
assert gs.map_type("other", "Insult") == "other" and gs.map_type("cardio", "SUP warmup") == "cardio"
db.x("INSERT INTO workouts(date,type,title,status,source,external_id) VALUES(?,?,?,?,?,?)", (str(T), "other", "Evening paddle", "done", "garmin", "950"))
db.x("INSERT INTO workouts(date,type,title,status,source,external_id) VALUES(?,?,?,?,?,?)", (str(T), "sup", "Old sup row", "done", "garmin", "951"))
gs.sync(Fake([act(950, "Evening paddle", "stand_up_paddleboarding_v2", None, 70), act(951, "Old sup row", "surfing_v2", None, 70)]), days=14)
assert db.one("SELECT type FROM workouts WHERE external_id='950'")["type"] == "surf"      # re-sync moves it out of Other
assert db.one("SELECT type FROM workouts WHERE external_id='951'")["type"] == "surf"      # and out of the removed type

# ---------------------------------------------------------------- run_sync wrapper
r = gs.run_sync()
assert r["ok"] is False and "Not connected" in r["error"] and "garmin_sync.py login" in r["error"]
r = gs.run_sync(client=Fake(acts))
assert r["ok"] is True and "activities" in r["summary"] and db.get_meta("garmin_last_sync")
assert db.get_meta("garmin_last_result") == r["summary"]


class Boom:
    def get_activities_by_date(self, a, b):
        raise PermissionError("nope")


r = gs.run_sync(client=Boom())
assert r["ok"] is False and "PermissionError" in r["error"] and db.get_meta("garmin_last_result").startswith("Failed")
assert gs._sync_lock.acquire(blocking=False)                      # lock was released after the failure
gs._sync_lock.release()
print("GARMIN OK")
