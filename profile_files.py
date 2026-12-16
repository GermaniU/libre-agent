"""Hermes Agent-compatible profile files: SOUL.md + memories/MEMORY.md + memories/USER.md.

Format (same as Hermes): each file is a list of entries separated by a line with ``§``.
Files are read fresh every turn (a frozen snapshot per turn) and written atomically under an
advisory lock, so the folder can be copied into a Hermes profile (or back) unchanged.

Pure stdlib, no network: this backend keeps memory 100% on the local disk.
"""
import fcntl
import os
import tempfile
from contextlib import contextmanager

import config

SEP = "\n§\n"
TARGETS = {"memory": "MEMORY.md", "user": "USER.md"}


def _limit(target):
    return config.USER_CHAR_LIMIT if target == "user" else config.MEMORY_CHAR_LIMIT


def path_for(target):
    if target not in TARGETS:
        raise ValueError(f"target inválido: {target!r} (usa 'memory' o 'user')")
    if not config.MEMORY_DIR:
        raise RuntimeError("MEMORY_DIR / LOCALAGENT_PROFILE_DIR no configurado")
    return os.path.join(config.MEMORY_DIR, TARGETS[target])


def read_soul():
    """Contents of SOUL_PATH, or '' if unset/unreadable."""
    if not config.SOUL_PATH:
        return ""
    try:
        with open(config.SOUL_PATH, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def read_agents():
    """AGENTS.md (how the agent works) -> (text, over_limit). ('', False) if absent.

    Read fresh every turn like the SOUL. Over AGENTS_CHAR_LIMIT it is truncated here (at
    injection time) and ``over_limit`` lets the API report it; the file itself is untouched.
    """
    if not config.AGENTS_PATH:
        return "", False
    try:
        with open(config.AGENTS_PATH, encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return "", False
    limit = config.AGENTS_CHAR_LIMIT
    if len(text) > limit:
        return text[:limit], True
    return text, False


def limit_for(target):
    if target not in TARGETS:
        raise ValueError(f"target inválido: {target!r} (usa 'memory' o 'user')")
    return _limit(target)


def chars(entries):
    """Size of a list of entries once rendered (what the char budget measures)."""
    return len(_render(entries))


def write_entries(target, entries):
    """Replace a whole file with ``entries`` (UI editing). Returns (ok, message).

    Same rules as add_entry: no '§' inside an entry, and the rendered file must fit the
    char budget — over budget is refused, never truncated.
    """
    clean = []
    for e in entries:
        if not isinstance(e, str):
            return False, "Cada entrada debe ser texto."
        e = e.strip()
        if not e:
            continue
        if "§" in e:
            return False, "La entrada no puede contener el separador §."
        clean.append(e)
    size, limit = chars(clean), limit_for(target)
    if size > limit:
        return False, (f"Excede el límite de {TARGETS[target]}: {size}/{limit} caracteres.")
    path = path_for(target)
    with _locked(path):
        _atomic_write(path, _render(clean))
    return True, f"Guardado en {TARGETS[target]} ({size}/{limit} caracteres)."


def read_entries(target):
    """List of entries in the file ([] if missing)."""
    try:
        with open(path_for(target), encoding="utf-8") as f:
            raw = f.read()
    except (OSError, RuntimeError):
        return []
    return [e.strip() for e in raw.replace("\r\n", "\n").split("\n§\n") if e.strip()]


def _render(entries):
    return SEP.join(entries) + ("\n" if entries else "")


@contextmanager
def _locked(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _atomic_write(path, text):
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def add_entry(content, target="memory"):
    """Append one entry. Returns (ok, message). Refuses duplicates and budget overflow."""
    content = " ".join((content or "").split())
    if len(content) < 8:
        return False, "Entrada demasiado corta."
    if "§" in content:
        return False, "La entrada no puede contener el separador §."
    path = path_for(target)
    with _locked(path):
        entries = read_entries(target)
        if any(content.lower() == e.lower() for e in entries):
            return False, "Ya existe esa entrada."
        new = entries + [content]
        size = len(_render(new))
        if size > _limit(target):
            return False, (f"Sin espacio en {TARGETS[target]}: {size}/{_limit(target)} caracteres. "
                           "Pide al usuario que consolide o borre entradas.")
        _atomic_write(path, _render(new))
    return True, f"Guardado en {TARGETS[target]} ({size}/{_limit(target)} caracteres)."


def snapshot_block():
    """System-prompt block with both files (empty string if there's nothing)."""
    parts = []
    for target, title in (("user", "USUARIO (quién es y qué estudia)"),
                          ("memory", "MEMORIA (tus notas sobre el proceso)")):
        entries = read_entries(target)
        if entries:
            used = len(_render(entries))
            parts.append(f"## {title} [{used}/{_limit(target)} caracteres]\n"
                         + "\n§\n".join(entries))
    return ("\n\n" + "\n\n".join(parts)) if parts else ""
