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
