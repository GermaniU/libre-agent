"""Profiles with hot swap: one process, N agent profiles, chosen per request.

A profile is a folder ``$LOCALAGENT_HOME/profiles/<name>/`` (SOUL.md, AGENTS.md,
profile.yaml, mcp.json, memories/, sessions.db, trace.jsonl, workspace/…). The active
profile lives in a ``ContextVar`` — never in mutated globals — so two concurrent requests
for different profiles don't share SOUL, memory, tools, sessions, trace or MCP processes.

``config`` resolves ``config.X`` through :func:`overrides` while a profile is active; with
no profile at all (no header, no LOCALAGENT_DEFAULT_PROFILE) everything is legacy: the
env-driven globals, exactly as before.
"""
import contextlib
import contextvars
import datetime
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time

import yaml

log = logging.getLogger("localagent.profiles")

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
TRASH = ".trash"
# Files copied when cloning. Never sessions, memories, DBs, trace or workspace.
CLONE_FILES = ("SOUL.md", "AGENTS.md", "profile.yaml", "mcp.json")

_current = contextvars.ContextVar("localagent_profile", default=None)


class ProfileError(Exception):
    """Base error; ``status`` is the HTTP code the API should answer with."""
    status = 400


class InvalidName(ProfileError):
    status = 400


class NotFound(ProfileError):
    status = 404


class Conflict(ProfileError):
    status = 409


# ---------------------------------------------------------------- locations
def home():
    return os.path.expanduser(os.getenv("LOCALAGENT_HOME", "").strip() or "~/.localagent")


def profiles_dir():
    return os.path.join(home(), "profiles")


def validate_name(name):
    """Return the name if valid (anti path traversal: no '..', '/', uppercase, dots)."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise InvalidName(f"Nombre de perfil inválido: {name!r} "
                          "(usa a-z, 0-9, '-' o '_', máx. 32, empieza con letra o número)")
    return name


def path_of(name):
    return os.path.join(profiles_dir(), validate_name(name))


def exists(name):
    try:
        return os.path.isdir(path_of(name))
    except InvalidName:
        return False


def default_name():
    """LOCALAGENT_DEFAULT_PROFILE (read live, so tests and launchers can set it)."""
    return os.getenv("LOCALAGENT_DEFAULT_PROFILE", "").strip() or None


# ---------------------------------------------------------------- profile.yaml
def load_yaml(pdir):
    """profile.yaml as a dict ({} if missing). Raises ProfileError if it isn't a mapping."""
    path = os.path.join(pdir, "profile.yaml")
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except FileNotFoundError:
        return {}
    except yaml.YAMLError as e:
        raise ProfileError(f"profile.yaml inválido: {e}") from e
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ProfileError("profile.yaml debe ser un mapeo clave: valor")
    return data


def save_yaml(pdir, data):
    """Atomic write of profile.yaml (key order and unknown keys preserved)."""
    os.makedirs(pdir, exist_ok=True)
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    fd, tmp = tempfile.mkstemp(dir=pdir, prefix=".tmp-", suffix=".yaml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, os.path.join(pdir, "profile.yaml"))
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


_STR = ("display_name", "memory_mcp_server", "vault_dir", "vault_daily_dir", "workspace_dir")
_BOOL = ("memory_auto_extract", "source_verify")
_INT = ("default_ctx", "max_tool_rounds", "memory_char_limit", "user_char_limit")
_LIST = ("mcp_default", "vault_allow", "verify_authors")


def validate_config(data):
    """Type-check the known keys of a profile.yaml dict; unknown keys pass untouched.

    Raises ProfileError (400) with a readable message on the first invalid key.
    """
    if not isinstance(data, dict):
        raise ProfileError("La configuración debe ser un objeto JSON")

    def bad(k, what):
        raise ProfileError(f"'{k}' debe ser {what}")

    for k, v in data.items():
        if k in _STR and not isinstance(v, str):
            bad(k, "texto")
        elif k in _BOOL and not isinstance(v, bool):
            bad(k, "true/false")
        elif k in _INT and (isinstance(v, bool) or not isinstance(v, int) or v <= 0):
            bad(k, "un entero positivo")
        elif k in _LIST and (not isinstance(v, list) or not all(isinstance(x, str) for x in v)):
            bad(k, "una lista de textos")
        elif k == "tools_allowed" and v is not None and (
                not isinstance(v, list) or not all(isinstance(x, str) for x in v)):
            bad(k, "una lista de textos o null (sin restricción)")
        elif k == "memory_backend" and v not in ("file", "mcp"):
            bad(k, "'file' o 'mcp'")
    return data


# ---------------------------------------------------------------- the Profile object
class Profile:
    """A profile folder + a snapshot of its profile.yaml (frozen for the request)."""

    def __init__(self, name):
        self.name = validate_name(name)
        self.dir = path_of(name)
        if not os.path.isdir(self.dir):
            raise NotFound(f"No existe el perfil '{name}'")
        self.reload()

    def reload(self):
        self.cfg = load_yaml(self.dir)
        self._ov = None
        return self

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def resolve(self, p):
        """'~' expanded; relative paths are relative to the profile folder."""
        p = os.path.expanduser(str(p).strip())
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(self.dir, p))

    @property
    def overrides(self):
        if self._ov is None:
            self._ov = _compute_overrides(self)
        return self._ov

    def __repr__(self):
        return f"Profile({self.name!r})"


def _env_set(key):
    return os.getenv(key) is not None


def _compute_overrides(p):
    """config.X values for profile ``p``: profile.yaml > env (if set) > profile defaults.

    Keys that are process-wide by nature (model endpoints, OLLAMA_URL…) are not here: one
    server shares one model backend across profiles.
    """
    import config
    legacy = config.__dict__  # raw module globals (no recursion into the profile lookup)
    c = p.cfg
    ov = {
        "PROFILE_DIR": p.dir,
        "SOUL_PATH": p.path("SOUL.md"),
        "AGENTS_PATH": p.path("AGENTS.md"),
        "MEMORY_DIR": p.path("memories"),
        "WORKSPACE_DIR": p.resolve(c["workspace_dir"]) if c.get("workspace_dir")
        else p.path("workspace"),
    }
    if "memory_backend" in c:
        backend = c["memory_backend"]
    elif _env_set("MEMORY_BACKEND"):
        backend = legacy["MEMORY_BACKEND"]
    else:
        backend = "file"  # a profile has its own memories/ folder
    ov["MEMORY_BACKEND"] = backend
    if "memory_auto_extract" in c:
        ov["MEMORY_AUTO_EXTRACT"] = bool(c["memory_auto_extract"])
    elif _env_set("MEMORY_AUTO_EXTRACT"):
        ov["MEMORY_AUTO_EXTRACT"] = legacy["MEMORY_AUTO_EXTRACT"]
    else:
        ov["MEMORY_AUTO_EXTRACT"] = backend != "file"
    if "memory_mcp_server" in c:
        ov["MEMORY_MCP_SERVER"] = c["memory_mcp_server"] or ""
    if "tools_allowed" in c:
        allowed = None if c["tools_allowed"] is None else {
            s.strip() for s in c["tools_allowed"] if str(s).strip()}
        cap = legacy.get("TOOLS_ALLOWED")  # process-wide hard cap (env); a profile can't widen it
        if cap is not None:
            allowed = set(cap) if allowed is None else allowed & set(cap)
        ov["TOOLS_ALLOWED"] = allowed
    if "mcp_default" in c:
        ov["MCP_DEFAULT"] = [s.strip() for s in c["mcp_default"] if s.strip()]
    if c.get("vault_dir"):
        ov["VAULT_DIR"] = p.resolve(c["vault_dir"])
    if "vault_allow" in c:
        ov["VAULT_ALLOW"] = [s.strip().strip("/") for s in c["vault_allow"] if s.strip()]
    if "vault_daily_dir" in c:
        ov["VAULT_DAILY_DIR"] = c["vault_daily_dir"] or ""
    if "source_verify" in c:
        ov["SOURCE_VERIFY"] = bool(c["source_verify"])
    if "verify_authors" in c:
        va = c["verify_authors"]
        ov["VERIFY_AUTHORS"] = ",".join(va) if isinstance(va, list) else str(va or "")
    for key, name in (("default_ctx", "DEFAULT_CTX"), ("memory_char_limit", "MEMORY_CHAR_LIMIT"),
                      ("user_char_limit", "USER_CHAR_LIMIT")):
        if key in c:
            ov[name] = int(c[key])
    if "max_tool_rounds" in c:
        ov["MAX_TOOL_ROUNDS"] = max(1, int(c["max_tool_rounds"]))
    return ov


# ---------------------------------------------------------------- active profile
_default_cache = {"name": None, "at": 0.0, "profile": None}
_DEFAULT_TTL = 2.0


def current():
    """Active Profile: the request's ContextVar, else LOCALAGENT_DEFAULT_PROFILE, else None.

    The default fallback covers gateways that never set the ContextVar (Telegram bot,
    Streamlit, MCP loop threads). None = legacy mode (env-only config).
    """
    p = _current.get()
    if p is not None:
        return p
    name = default_name()
    if not name:
        return None
    now = time.monotonic()
    c = _default_cache
    if c["name"] == name and now - c["at"] < _DEFAULT_TTL:
        return c["profile"]
    try:
        prof = Profile(name)
    except ProfileError:
        log.warning("LOCALAGENT_DEFAULT_PROFILE=%r no es un perfil válido; modo legacy", name)
        prof = None
    c.update(name=name, at=now, profile=prof)
    return prof


def current_name():
    p = current()
    return p.name if p else None


@contextlib.contextmanager
def use(profile):
    """Activate a profile (name or Profile) for the enclosed block; None = no override."""
    if isinstance(profile, str):
        profile = Profile(profile)
    token = _current.set(profile)
    try:
        yield profile
    finally:
        _current.reset(token)


def activate(profile):
    """Set the ContextVar without a block (returns the token for ``_current.reset``)."""
    if isinstance(profile, str):
        profile = Profile(profile)
    return _current.set(profile)


def bind_iter(gen):
    """Run every step of a (sync) generator inside the CURRENT context — including close().

    Starlette pulls a sync StreamingResponse generator from a threadpool, one ``next()``
    per worker call, and a client disconnect closes it from wherever it gets collected.
    Capturing the context here keeps the active profile for the WHOLE stream, so the
    generator's ``finally`` (persisting the turn) still writes to the right profile.
    """
    ctx = contextvars.copy_context()

    def _bound():
        try:
            while True:
                try:
                    item = ctx.run(next, gen)
                except StopIteration:
                    return
                yield item
        finally:
            ctx.run(gen.close)

    return _bound()


# ---------------------------------------------------------------- CRUD
def list_profiles():
    """Summaries of every profile (sorted). Reads, never creates, files."""
    root = profiles_dir()
    try:
        names = sorted(n for n in os.listdir(root)
                       if NAME_RE.match(n) and os.path.isdir(os.path.join(root, n)))
    except FileNotFoundError:
        return []
    return [summary(n) for n in names]


def _count_sessions(db):
    if not os.path.exists(db):
        return 0
    try:
        with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)) as c:
            return c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    except sqlite3.Error:
        return 0


def _mcp_names(pdir):
    try:
        with open(os.path.join(pdir, "mcp.json"), encoding="utf-8") as f:
            return sorted((json.load(f).get("mcpServers") or {}).keys())
    except Exception:
        return []


def summary(name):
    pdir = path_of(name)
    try:
        cfg = load_yaml(pdir)
    except ProfileError:
        cfg = {}
    return {
        "name": name,
        "display_name": cfg.get("display_name") or name,
        "sessions": _count_sessions(os.path.join(pdir, "sessions.db")),
        "has_soul": os.path.isfile(os.path.join(pdir, "SOUL.md")),
        "mcps": _mcp_names(pdir),
    }


def _rewrite_paths(obj, old_dir, new_dir):
    """Recursively rewrite strings that point inside ``old_dir`` to ``new_dir``."""
    if isinstance(obj, dict):
        return {k: _rewrite_paths(v, old_dir, new_dir) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_rewrite_paths(v, old_dir, new_dir) for v in obj]
    if isinstance(obj, str):
        for od in {old_dir, os.path.realpath(old_dir)}:
            if obj == od or obj.startswith(od + os.sep):
                return new_dir + obj[len(od):]
    return obj


def _rewrite_mcp_json(pdir, old_dir):
    """Point mcp.json paths (e.g. env DB_PATH of a diary MCP) from old_dir to pdir.

    Without this a cloned profile would open the SAME diary DB as its origin (a privacy
    leak) and a renamed one would point at a folder that no longer exists.
    """
    path = os.path.join(pdir, "mcp.json")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    new = _rewrite_paths(cfg, old_dir, pdir)
    if new != cfg:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=False, indent=2)


def _rewrite_yaml_paths(pdir, old_dir):
    cfg = load_yaml(pdir)
    new = _rewrite_paths(cfg, old_dir, pdir)
    if new != cfg:
        save_yaml(pdir, new)


def create(name, clone_from=None):
    """Create an empty profile, or clone SOUL/AGENTS/profile.yaml/mcp.json from another."""
    pdir = path_of(name)
    if os.path.exists(pdir):
        raise Conflict(f"Ya existe el perfil '{name}'")
    src = None
    if clone_from:
        src = path_of(clone_from)
        if not os.path.isdir(src):
            raise NotFound(f"No existe el perfil '{clone_from}' para clonar")
    os.makedirs(profiles_dir(), exist_ok=True)
    os.makedirs(pdir)
    if src:
        for fname in CLONE_FILES:
            s = os.path.join(src, fname)
            if os.path.isfile(s):
                shutil.copy2(s, os.path.join(pdir, fname))
        _rewrite_mcp_json(pdir, src)
        _rewrite_yaml_paths(pdir, src)
        cfg = load_yaml(pdir)
        if cfg.get("display_name"):
            cfg["display_name"] = name
            save_yaml(pdir, cfg)
    else:
        save_yaml(pdir, {"display_name": name})
        with open(os.path.join(pdir, "mcp.json"), "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {}}, f, indent=2)
    return summary(name)


def _guard_default(name, action):
    if name == default_name():
        raise Conflict(f"'{name}' es el perfil por defecto del servidor "
                       f"(LOCALAGENT_DEFAULT_PROFILE); no se puede {action}")


def rename(old, new):
    src, dst = path_of(old), path_of(new)
    if not os.path.isdir(src):
        raise NotFound(f"No existe el perfil '{old}'")
    if os.path.exists(dst):
        raise Conflict(f"Ya existe el perfil '{new}'")
    _guard_default(old, "renombrar")
    _drop_mcp(old)
    os.rename(src, dst)
    _rewrite_mcp_json(dst, src)
    _rewrite_yaml_paths(dst, src)
    _follow_display_name(dst, old, new)
    return summary(new)


def _follow_display_name(pdir, old, new):
    """display_name follows the rename only if it was the default (missing/empty/== old name).

    A custom display_name (e.g. "Estudio de filosofía") is the user's choice and is kept.
    """
    cfg = load_yaml(pdir)
    dn = cfg.get("display_name")
    if not dn or str(dn).strip() == old:
        cfg["display_name"] = new
        save_yaml(pdir, cfg)


def trash(name):
    """'Delete' = move to profiles/.trash/<name>-<ts>. Never rm."""
    src = path_of(name)
    if not os.path.isdir(src):
        raise NotFound(f"No existe el perfil '{name}'")
    _guard_default(name, "borrar")
    _drop_mcp(name)
    tdir = os.path.join(profiles_dir(), TRASH)
    os.makedirs(tdir, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
    dst = os.path.join(tdir, f"{name}-{ts}")
    n = 1
    while os.path.exists(dst):
        n += 1
        dst = os.path.join(tdir, f"{name}-{ts}-{n}")
    shutil.move(src, dst)
    return dst


def _drop_mcp(name):
    """Close the profile's pooled MCP processes (they hold its DB files open)."""
    try:
        import mcp_bridge
        mcp_bridge.reset_profile(name)
    except Exception:
        log.debug("could not reset MCP pool for profile %r", name, exc_info=True)
    try:
        import memory
        memory.reset_profile(name)
    except Exception:
        log.debug("could not reset memory bridges for profile %r", name, exc_info=True)
