"""SQLite-backed user + per-user settings storage for the web app."""
import json
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DB = DATA / "app.db"

SETTING_KEYS = ("apify_token", "tiktok_ms_token", "anthropic_api_key")
AUTH_COOKIES = ("sessionid", "sessionid_ss")


def _conn() -> sqlite3.Connection:
    DATA.mkdir(exist_ok=True)
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    with _conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            google_sub TEXT UNIQUE,
            email TEXT UNIQUE,
            name TEXT DEFAULT '',
            picture TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
        c.execute("""CREATE TABLE IF NOT EXISTS settings(
            user_id INTEGER PRIMARY KEY,
            apify_token TEXT DEFAULT '',
            tiktok_ms_token TEXT DEFAULT '',
            anthropic_api_key TEXT DEFAULT '')""")


def secret_key() -> str:
    """Stable Flask session secret, persisted across restarts."""
    DATA.mkdir(exist_ok=True)
    f = DATA / "secret.key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip()


def user_count() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def upsert_user(google_sub: str, email: str, name: str = "",
                picture: str = "") -> dict:
    with _conn() as c:
        c.execute("""INSERT INTO users(google_sub, email, name, picture)
                     VALUES(?,?,?,?)
                     ON CONFLICT(google_sub) DO UPDATE
                     SET email=excluded.email, name=excluded.name,
                         picture=excluded.picture""",
                  (google_sub, email, name, picture))
        row = c.execute("SELECT * FROM users WHERE google_sub=?",
                        (google_sub,)).fetchone()
        c.execute("INSERT OR IGNORE INTO settings(user_id) VALUES(?)",
                  (row["id"],))
        return dict(row)


def get_user(uid: int) -> Optional[dict]:
    with _conn() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return dict(row) if row else None


def get_settings(uid: int) -> dict:
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO settings(user_id) VALUES(?)", (uid,))
        row = c.execute("SELECT * FROM settings WHERE user_id=?",
                        (uid,)).fetchone()
        return {k: row[k] or "" for k in SETTING_KEYS}


def session_path(uid: int) -> Path:
    """Where this user's captured TikTok login session lives."""
    d = DATA / f"u{uid}"
    d.mkdir(parents=True, exist_ok=True)
    return d / "tiktok_session.json"


def session_connected(uid: int) -> bool:
    """True if a saved session has a live auth cookie (not expired)."""
    f = session_path(uid)
    if not f.exists():
        return False
    try:
        state = json.loads(f.read_text())
    except (ValueError, OSError):
        return False
    now = time.time()
    for c in state.get("cookies", []):
        if c.get("name") in AUTH_COOKIES and c.get("value"):
            exp = c.get("expires", -1)
            if exp in (-1, 0) or exp > now:
                return True
    return False


def clear_session(uid: int) -> None:
    f = session_path(uid)
    if f.exists():
        f.unlink()


def save_settings(uid: int, updates: dict) -> None:
    """Set provided keys; value None clears, empty string is ignored."""
    fields, vals = [], []
    for k in SETTING_KEYS:
        if k not in updates:
            continue
        v = updates[k]
        if v is None:
            fields.append(f"{k}=''")
        elif isinstance(v, str) and v.strip():
            fields.append(f"{k}=?")
            vals.append(v.strip())
    if not fields:
        return
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO settings(user_id) VALUES(?)", (uid,))
        c.execute(f"UPDATE settings SET {', '.join(fields)} WHERE user_id=?",
                  (*vals, uid))
