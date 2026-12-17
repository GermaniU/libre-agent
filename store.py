"""Conversation persistence in SQLite (survives app restarts).

Each 'space' (chat session) is stored as a JSON blob keyed by name.
Deliberately lightweight: open/close connection per call + lock for Streamlit reruns.
"""
import json
import logging
import os
import sqlite3
import threading
import time

log = logging.getLogger("localagent.store")

# LOCALAGENT_DB lets each profile keep its own sessions (e.g. inside the profile folder).
DB = os.path.expanduser(os.getenv("LOCALAGENT_DB", "").strip()) or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "localagent.db")
_lock = threading.Lock()


def db_path():
    """sessions.db of the active profile, else DB (legacy / LOCALAGENT_DB)."""
    import profiles
    p = profiles.current()
    return p.path("sessions.db") if p else DB


def _conn():
    c = sqlite3.connect(db_path(), check_same_thread=False, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS sessions "
              "(name TEXT PRIMARY KEY, data TEXT, updated REAL)")
    return c


def load_sessions():
    """Returns {name: session_dict} for all saved sessions (oldest first)."""
    try:
        with _lock, _conn() as c:
            rows = c.execute("SELECT name, data FROM sessions ORDER BY updated").fetchall()
    except Exception:
        log.warning("could not load sessions from %s", db_path(), exc_info=True)
        return {}
    out = {}
    for name, data in rows:
        try:
            out[name] = json.loads(data)
        except Exception:
            log.warning("skipping corrupt session %r", name, exc_info=True)
    return out


def load_session(name):
    """Returns one session dict by name, or None if missing/corrupt (reads a single row)."""
    try:
        with _lock, _conn() as c:
            row = c.execute("SELECT data FROM sessions WHERE name=?", (name,)).fetchone()
    except Exception:
        log.warning("could not load session %r from %s", name, db_path(), exc_info=True)
        return None
    if not row:
        return None
    try:
        return json.loads(row[0])
    except Exception:
        log.warning("session %r is corrupt", name, exc_info=True)
        return None


def save_session(name, session):
    """Persists (or updates) a session. Best-effort: won't break the chat if it fails."""
    try:
        with _lock, _conn() as c:
            c.execute("INSERT OR REPLACE INTO sessions (name, data, updated) VALUES (?,?,?)",
                      (name, json.dumps(session, ensure_ascii=False), time.time()))
            c.commit()
    except Exception:
        log.warning("could not save session %r — changes may be lost", name, exc_info=True)


def delete_session(name):
    try:
        with _lock, _conn() as c:
            c.execute("DELETE FROM sessions WHERE name=?", (name,))
            c.commit()
    except Exception:
        log.warning("could not delete session %r", name, exc_info=True)


def normalize_channel(channel=None):
    """Missing/empty channel = 'web'; only 'all' means every channel. Unknown raises ValueError."""
    ch = str(channel or "").strip().lower() or "web"
    if ch not in ("web", "telegram", "all"):
        raise ValueError(f"Canal desconocido: {channel!r}")
    return ch


def _session_channel(raw):
    try:
        ch = json.loads(raw).get("channel")
    except Exception:
        ch = None
    return "telegram" if ch == "telegram" else "web"


def session_names(channel=None):
    """Names of the sessions a delete_all_sessions(channel) would remove."""
    ch = normalize_channel(channel)
    try:
        with _lock, _conn() as c:
            rows = c.execute("SELECT name, data FROM sessions").fetchall()
    except Exception:
        log.warning("could not list sessions (channel=%r)", channel, exc_info=True)
        return []
    return [name for name, raw in rows if ch == "all" or _session_channel(raw) == ch]


def delete_sessions_by_channel(channel=None):
    """Deletes all saved sessions ('all'), or only those of ``channel`` ('web' / 'telegram').

    Returns the names actually deleted (empty list on failure, so callers never purge anything
    for sessions that still exist). Missing/empty channel means 'web', matching the SPA's
    grouping rule; an unknown channel raises ValueError.
    """
    ch = normalize_channel(channel)
    try:
        with _lock, _conn() as c:
            if ch == "all":
                targets = [name for (name,) in c.execute("SELECT name FROM sessions").fetchall()]
                c.execute("DELETE FROM sessions")
                c.commit()
                return targets
            rows = c.execute("SELECT name, data FROM sessions").fetchall()
            targets = [name for name, raw in rows if _session_channel(raw) == ch]
            if targets:
                placeholders = ",".join("?" for _ in targets)
                c.execute(f"DELETE FROM sessions WHERE name IN ({placeholders})", targets)
                c.commit()
            return targets
    except Exception:
        log.warning("could not delete sessions (channel=%r)", channel, exc_info=True)
        return []


def delete_all_sessions(channel=None):
    """Deletes sessions by channel and returns how many were deleted (see delete_sessions_by_channel)."""
    return len(delete_sessions_by_channel(channel))


def rename_session(old, new):
    """Returns False if the target name already exists or the update fails (won't overwrite sessions)."""
    try:
        with _lock, _conn() as c:
            if c.execute("SELECT 1 FROM sessions WHERE name=?", (new,)).fetchone():
                return False
            c.execute("UPDATE sessions SET name=? WHERE name=?", (new, old))
            c.commit()
            return True
    except Exception:
        log.warning("could not rename session %r -> %r", old, new, exc_info=True)
        return False
