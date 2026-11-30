import sqlite3
from contextlib import closing, contextmanager

from config import DATA_DIR

DB_PATH = DATA_DIR / "fitness.db"
PHOTO_DIR = DATA_DIR / "photos"

SCHEMA = """
CREATE TABLE IF NOT EXISTS presets(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT 'abs',
  notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS preset_exercises(
  id INTEGER PRIMARY KEY,
  preset_id INTEGER NOT NULL REFERENCES presets(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  name TEXT NOT NULL,
  sets INTEGER, reps INTEGER, secs INTEGER
);
CREATE TABLE IF NOT EXISTS workouts(
  id INTEGER PRIMARY KEY,
  date TEXT NOT NULL,
  type TEXT NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'done',          -- 'planned' | 'done'
  preset_id INTEGER REFERENCES presets(id) ON DELETE SET NULL,
  distance_km REAL,
  duration_min REAL,
  notes TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'manual',        -- 'manual' | 'garmin' (stage 2)
  external_id TEXT UNIQUE,
  done_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_workouts_date ON workouts(date);
CREATE TABLE IF NOT EXISTS workout_exercises(
  id INTEGER PRIMARY KEY,
  workout_id INTEGER NOT NULL REFERENCES workouts(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  name TEXT NOT NULL,
  sets INTEGER, reps INTEGER, secs INTEGER
);
CREATE TABLE IF NOT EXISTS goals(
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  type TEXT NOT NULL DEFAULT 'any',             -- workout type or 'any'
  metric TEXT NOT NULL DEFAULT 'count',         -- 'count' | 'km' | 'min'
  period TEXT NOT NULL DEFAULT 'week',          -- 'week' | 'month'
  target REAL NOT NULL,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY,
  file TEXT NOT NULL,
  date TEXT NOT NULL,
  tag TEXT NOT NULL DEFAULT 'progress',
  caption TEXT NOT NULL DEFAULT '',
  workout_id INTEGER REFERENCES workouts(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_photos_date ON photos(date);
-- Fastest continuous segment of a run (from Garmin per-sample data): exact best efforts.
CREATE TABLE IF NOT EXISTS efforts(
  id INTEGER PRIMARY KEY,
  workout_id INTEGER NOT NULL REFERENCES workouts(id) ON DELETE CASCADE,
  km REAL NOT NULL,
  seconds REAL NOT NULL,
  UNIQUE(workout_id, km)
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

SEED_PRESETS = [
    ("Core Basics", "abs", "Solid all-round ab session.", [
        ("Crunches", 3, 20, None), ("Plank", 3, None, 45), ("Leg raises", 3, 15, None),
        ("Bicycle crunches", 3, 20, None), ("Russian twists", 3, 20, None)]),
    ("Quick Abs (10 min)", "abs", "When time is short.", [
        ("Plank", 2, None, 30), ("Mountain climbers", 2, None, 30),
        ("Dead bug", 2, 12, None), ("Crunches", 2, 15, None)]),
    ("Easy Run", "run", "Conversational pace.", []),
]


def connect():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def q(sql, args=()):
    with closing(connect()) as c:
        return c.execute(sql, args).fetchall()


def one(sql, args=()):
    with closing(connect()) as c:
        return c.execute(sql, args).fetchone()


def x(sql, args=()):
    with closing(connect()) as c:
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid


def get_meta(key, default=None):
    r = one("SELECT value FROM meta WHERE key=?", (key,))
    return r["value"] if r else default


def set_meta(key, value):
    x("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


@contextmanager
def tx():
    c = connect()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        if c.execute("SELECT COUNT(*) FROM presets").fetchone()[0] == 0:
            for name, typ, notes, exs in SEED_PRESETS:
                pid = c.execute("INSERT INTO presets(name,type,notes) VALUES(?,?,?)", (name, typ, notes)).lastrowid
                for i, (n, s, r, sec) in enumerate(exs):
                    c.execute(
                        "INSERT INTO preset_exercises(preset_id,position,name,sets,reps,secs) VALUES(?,?,?,?,?,?)",
                        (pid, i, n, s, r, sec))
            c.commit()
