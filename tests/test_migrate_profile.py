"""scripts/migrate_profile.py: run.sh exports -> profile.yaml (synthetic sample run.sh)."""
import io
import os
import sys

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts"))
import migrate_profile  # noqa: E402

SAMPLE = """#!/usr/bin/env bash
set -euo pipefail
PROFILE="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:-auto}"
export LOCALAGENT_PROFILE_DIR="$PROFILE"
export MEMORY_BACKEND=file
export LOCALAGENT_DB="$PROFILE/sessions.db"
export MCP_CONFIG="$PROFILE/mcp.json"
export MEMORY_MCP_SERVER=""
export VAULT_DIR="$HOME/Notas"
export VAULT_ALLOW="Libros,Clases/Uno"
export TOOLS_ALLOWED="vault_read,get_current_datetime,diario__memory_search"
export MCP_DEFAULT="diario"
export SOURCE_VERIFY=1
export VERIFY_AUTHORS="Séneca,Platón"
export WORKSPACE_DIR="$PROFILE/workspace"
export DEFAULT_CTX="${MODEL_CTX:-32768}"
export OLLAMA_URL="http://127.0.0.1:9"   # sin ollama

start_pop() {
  export LLAMACPP_URL="http://x/v1" DEFAULT_MODEL="grande"
  export DEFAULT_CTX="${MODEL_CTX:-65536}"
}
"""


def _setup(tmp_path, existing=None):
    d = tmp_path / "demo"
    d.mkdir()
    (d / "run.sh").write_text(SAMPLE, encoding="utf-8")
    (d / "SOUL.md").write_text("alma", encoding="utf-8")
    (d / "sessions.db").write_bytes(b"db")
    if existing is not None:
        (d / "profile.yaml").write_text(yaml.safe_dump(existing), encoding="utf-8")
    return d


def test_dry_run_imprime_y_no_escribe(tmp_path):
    d = _setup(tmp_path)
    out, err = io.StringIO(), io.StringIO()
    cfg = migrate_profile.migrate(str(d), dry_run=True, home=str(tmp_path), out=out, err=err)
    assert not (d / "profile.yaml").exists()
    assert yaml.safe_load(out.getvalue()) == cfg
    assert cfg == {
        "display_name": "demo",
        "memory_backend": "file",
        "memory_mcp_server": "",
        "vault_dir": "~/Notas",
        "vault_allow": ["Libros", "Clases/Uno"],
        "tools_allowed": ["vault_read", "get_current_datetime", "diario__memory_search"],
        "mcp_default": ["diario"],
        "source_verify": True,
        "verify_authors": ["Séneca", "Platón"],
        "workspace_dir": "workspace",  # inside the profile -> relative (rename-safe)
        "default_ctx": 32768,          # top-level default, not the start_pop() branch
    }
    assert "OLLAMA_URL" in err.getvalue()


def test_escribe_conserva_claves_y_no_toca_nada_mas(tmp_path):
    d = _setup(tmp_path, existing={"display_name": "Mi demo", "propia": 1, "mcp_default": []})
    before = {p: (d / p).read_bytes() for p in ("run.sh", "SOUL.md", "sessions.db")}
    migrate_profile.migrate(str(d), home=str(tmp_path), err=io.StringIO())
    cfg = yaml.safe_load((d / "profile.yaml").read_text(encoding="utf-8"))
    assert cfg["display_name"] == "Mi demo" and cfg["propia"] == 1
    assert cfg["mcp_default"] == ["diario"]
    assert {p: (d / p).read_bytes() for p in before} == before
    assert any(n.startswith("profile.yaml.bak-") for n in os.listdir(d))


def test_el_yaml_migrado_es_valido_para_profiles(tmp_path):
    import profiles
    d = _setup(tmp_path)
    cfg = migrate_profile.migrate(str(d), dry_run=True, home=str(tmp_path), out=io.StringIO(),
                                  err=io.StringIO())
    assert profiles.validate_config(cfg) is cfg
