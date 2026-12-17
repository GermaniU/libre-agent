"""vault_recent tool — git recency scoped by VAULT_ALLOW.

Regression: the tool used to REFUSE when VAULT_ALLOW was set (it could not
filter); now it filters: nothing outside the allowlist is ever listed, while
allowed files and folders still show. Boundary rule: an allow entry 'Notas'
must not unlock 'Notas Privadas/x.md'. Daily notes only render when their
VAULT_DAILY_DIR falls inside the allowlist.
"""
import datetime
import subprocess

import config
import tools


def _git_vault(tmp_path, monkeypatch, allow,
              commit=("02 - Estudio/a.md", "Finanzas/privado.md"),
              untracked=("02 - Estudio/b.md",)):
    monkeypatch.setattr(config, "VAULT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "VAULT_ALLOW", list(allow))
    monkeypatch.setattr(config, "VAULT_DAILY_DIR", "")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for rel in commit:
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"contenido {rel}", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "init"], cwd=tmp_path, check=True)
    for rel in untracked:
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"nuevo {rel}", encoding="utf-8")
    return tmp_path


# ---------------------------------------------------------------- _allow_matches

def test_allow_matches_frontera_de_carpeta():
    allow = tools._allow_norm(["Notas"])
    assert tools._allow_matches("Notas", allow)
    assert tools._allow_matches("Notas/a.md", allow)
    assert not tools._allow_matches("Notas Privadas/a.md", allow)


def test_allow_matches_archivo_exacto():
    allow = tools._allow_norm(["Epicteto — Enquiridión (extracción MinerU).md"])
    assert tools._allow_matches("Epicteto — Enquiridión (extracción MinerU).md", allow)
    assert not tools._allow_matches("Epicteto — otro.md", allow)


def test_allow_matches_tolerante_a_barras():
    allow = tools._allow_norm(["/02 - Estudio/"])
    assert tools._allow_matches("02 - Estudio/sub/x.md", allow)


# ---------------------------------------------------------------- vault_recent

def test_vault_recent_con_allow_filtra(tmp_path, monkeypatch):
    _git_vault(tmp_path, monkeypatch, allow=["02 - Estudio"])
    out = tools.vault_recent(7)
    assert "02 - Estudio/a.md" in out            # commited, dentro del ámbito
    assert "02 - Estudio/b.md" in out            # untracked, dentro del ámbito
    assert "Finanzas/privado.md" not in out      # FUERA: nunca se lista
    assert "en tu ámbito" in out


def test_vault_recent_con_allow_archivo_exacto(tmp_path, monkeypatch):
    _git_vault(tmp_path, monkeypatch, allow=["02 - Estudio/a.md"])
    out = tools.vault_recent(7)
    assert "02 - Estudio/a.md" in out
    assert "02 - Estudio/b.md" not in out        # hermano no habilitado
    assert "Finanzas/privado.md" not in out


def test_vault_recent_sin_allow_lista_todo(tmp_path, monkeypatch):
    _git_vault(tmp_path, monkeypatch, allow=[])
    out = tools.vault_recent(7)
    assert "02 - Estudio/a.md" in out
    assert "02 - Estudio/b.md" in out
    assert "Finanzas/privado.md" in out
    assert "en tu ámbito" not in out


def test_vault_recent_daily_fuera_de_allow_no_se_muestra(tmp_path, monkeypatch):
    _git_vault(tmp_path, monkeypatch, allow=["02 - Estudio"])
    monkeypatch.setattr(config, "VAULT_DAILY_DIR", "Diario Privado")
    d = datetime.date.today().isoformat()
    f = tmp_path / "Diario Privado" / f"{d}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("secreto", encoding="utf-8")
    out = tools.vault_recent(7)
    assert "secreto" not in out
    assert f"### Daily {d}" not in out


def test_vault_recent_daily_en_allow_se_muestra(tmp_path, monkeypatch):
    _git_vault(tmp_path, monkeypatch, allow=["Diario"])
    monkeypatch.setattr(config, "VAULT_DAILY_DIR", "Diario")
    d = datetime.date.today().isoformat()
    f = tmp_path / "Diario" / f"{d}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("hoy hice X", encoding="utf-8")
    out = tools.vault_recent(7)
    assert f"### Daily {d}" in out
    assert "hoy hice X" in out


def test_vault_recent_sin_git_devuelve_vacio(tmp_path, monkeypatch):
    # git en un directorio sin repo devuelve exit 128 sin excepción: la función
    # procede con la lista vacía (comportamiento preexistente, no parte del cambio).
    monkeypatch.setattr(config, "VAULT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "VAULT_ALLOW", [])
    monkeypatch.setattr(config, "VAULT_DAILY_DIR", "")
    out = tools.vault_recent(7)
    assert "(ninguna" in out
