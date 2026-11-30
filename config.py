"""Settings, read from environment variables (optionally from a .env file next to this file)."""
import os
import secrets
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).parent


def _load_dotenv():
    env = BASE / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

DATA_DIR = Path(os.environ.get("FITNESS_DATA", BASE / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Optional. By default there is NO password: you get in by tapping the "e" on the front page.
# If you set FITNESS_PASSWORD, tapping the "e" leads to a password prompt as well.
PASSWORD = os.environ.get("FITNESS_PASSWORD", "")

# Session signing key: use FITNESS_SECRET if given, else generate once and persist it.
SECRET = os.environ.get("FITNESS_SECRET", "")
if not SECRET:
    key_file = DATA_DIR / "secret.key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
    SECRET = key_file.read_text().strip()

# Where `python garmin_sync.py login` stores the Garmin session tokens (keep private, never commit).
GARMIN_TOKENS = Path(os.environ.get("GARMIN_TOKENS", BASE / "garmin_tokens"))

# Set to true once the app is served over HTTPS (production).
HTTPS_ONLY = os.environ.get("FITNESS_HTTPS_ONLY", "false").lower() in ("1", "true", "yes")

TZ = ZoneInfo(os.environ.get("APP_TZ", "Asia/Singapore"))
