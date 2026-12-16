"""Public repo: no real profile, session, DB, trace or personal profile path may be tracked.

Checks tracked files AND untracked-but-not-ignored ones (what a `git add -A` would pick up),
so a leak fails here before it is ever committed.
"""
import os
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_PROFILES = {"estudio", "libre"}  # real profile names of the maintainer's setup


def _files():
    if not shutil.which("git") or not os.path.isdir(os.path.join(ROOT, ".git")) and not \
            os.path.isfile(os.path.join(ROOT, ".git")):
        pytest.skip("no es un checkout de git")
    out = subprocess.run(["git", "-C", ROOT, "ls-files", "--cached", "--others",
                          "--exclude-standard"], capture_output=True, text=True, check=True)
    return [f for f in out.stdout.splitlines() if f and os.path.exists(os.path.join(ROOT, f))]


def test_sin_datos_privados_en_el_repo():
    bad = []
    for f in _files():
        base = os.path.basename(f).lower()
        parts = f.lower().split("/")
        if (base.endswith((".db", ".db-wal", ".db-shm", ".sqlite")) or base.startswith("sessions")
                or base.startswith("diario") or base == "trace.jsonl"
                or ".localagent" in parts
                or any(p in REAL_PROFILES for p in parts)):
            bad.append(f)
    assert not bad, f"archivos privados en el repo: {bad}"


# "<home>/.localagent/profiles/<real profile>" written literally inside any tracked file
_REAL_PATH = re.compile(r"\.localagent/profiles/(" + "|".join(sorted(REAL_PROFILES)) + r")\b")


def test_sin_rutas_a_perfiles_reales_en_el_contenido():
    bad = []
    for f in _files():
        p = os.path.join(ROOT, f)
        try:
            with open(p, encoding="utf-8") as fh:
                text = fh.read()
        except (UnicodeDecodeError, OSError):
            continue
        if _REAL_PATH.search(text):
            bad.append(f)
    assert not bad, f"rutas a perfiles reales en: {bad}"


def test_uploads_nunca_entran_al_repo():
    """Composer attachments (legacy ./uploads and any <profile>/uploads) are git-ignored."""
    _files()  # skips outside a git checkout
    paths = ["uploads/Chat_1/abc-notas.md", "examples/profiles/demo/uploads/x/a.png"]
    out = subprocess.run(["git", "-C", ROOT, "check-ignore", *paths],
                         capture_output=True, text=True)
    assert sorted(out.stdout.split()) == sorted(paths)
    assert not [f for f in _files() if "uploads" in f.lower().split("/")[:-1]]


def test_perfil_demo_es_neutro_y_valido():
    import profiles
    d = os.path.join(ROOT, "examples", "profiles", "demo")
    assert sorted(os.listdir(d)) == ["SOUL.md", "mcp.json", "profile.yaml"]
    with open(os.path.join(d, "profile.yaml"), encoding="utf-8") as f:
        profiles.validate_config(yaml.safe_load(f))
    assert "examples/profiles/demo/mcp.json" in _files()  # not swallowed by .gitignore
