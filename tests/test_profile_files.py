"""Hermes-style profile files: SOUL.md + memories/MEMORY.md + USER.md, tool/vault allowlists."""
import importlib

import pytest

import agent
import config
import memory
import profile_files
import tools


@pytest.fixture
def profile(tmp_path, monkeypatch):
    pdir = tmp_path / "estudio"
    (pdir / "memories").mkdir(parents=True)
    (pdir / "SOUL.md").write_text("Eres un tutor socrático.\n", encoding="utf-8")
    monkeypatch.setattr(config, "PROFILE_DIR", str(pdir))
    monkeypatch.setattr(config, "SOUL_PATH", str(pdir / "SOUL.md"))
    monkeypatch.setattr(config, "MEMORY_DIR", str(pdir / "memories"))
    monkeypatch.setattr(config, "MEMORY_BACKEND", "file")
    monkeypatch.setattr(config, "MEMORY_AUTO_EXTRACT", False)
    monkeypatch.setattr(config, "MEMORY_CHAR_LIMIT", 120)
    monkeypatch.setattr(config, "USER_CHAR_LIMIT", 80)
    return pdir


def test_soul_from_profile(profile):
    assert agent.load_soul() == "Eres un tutor socrático."


def test_soul_falls_back_when_unset(monkeypatch):
    monkeypatch.setattr(config, "SOUL_PATH", "")
    assert agent.load_soul()  # prompts/soul.md or soul_fallback.md, as before


def test_add_entry_hermes_format(profile):
    ok, _ = profile_files.add_entry("Etapa actual: capítulo 3", "user")
    ok2, _ = profile_files.add_entry("Foco: constancia y repaso", "user")
    assert ok and ok2
    raw = (profile / "memories" / "USER.md").read_text(encoding="utf-8")
    assert raw == "Etapa actual: capítulo 3\n§\nFoco: constancia y repaso\n"
    assert profile_files.read_entries("user") == ["Etapa actual: capítulo 3",
                                                  "Foco: constancia y repaso"]


def test_add_entry_rejects_duplicate_and_overflow(profile):
    assert profile_files.add_entry("Nota número uno", "memory")[0]
    ok, msg = profile_files.add_entry("nota número UNO", "memory")
    assert not ok and "existe" in msg
    ok, msg = profile_files.add_entry("x" * 200, "memory")
    assert not ok and "Sin espacio" in msg
    assert profile_files.read_entries("memory") == ["Nota número uno"]


def test_add_entry_rejects_separator(profile):
    ok, _ = profile_files.add_entry("con § adentro del texto", "memory")
    assert not ok


def test_build_system_injects_snapshot(profile):
    profile_files.add_entry("Foco: constancia", "user")
    profile_files.add_entry("Le cuesta el cap. 5", "memory")
    system, recalled = agent.build_system(agent.load_soul(), "hola", use_memory=True)
    assert "Eres un tutor socrático." in system
    assert "Foco: constancia" in system and "Le cuesta el cap. 5" in system
    assert recalled == []
    system_off, _ = agent.build_system("soul", "hola", use_memory=False)
    assert "Foco: constancia" not in system_off


def test_file_backend_never_touches_mcp(profile, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("MCP bridge must not be used with MEMORY_BACKEND=file")
    monkeypatch.setattr(memory, "_bridge", boom)
    assert memory.available()
    assert memory.recall("algo") == []
    assert memory.remember("Una nota local suficiente")
    assert memory.remember_from_exchange("u", "a", "model") == []  # auto-extract off


def test_memory_add_tool(profile):
    out = tools.execute("memory_add", {"content": "Prefiere ejemplos de negocio", "target": "user"})
    assert out.startswith("Guardado")
    assert "Prefiere ejemplos de negocio" in profile_files.read_entries("user")


def test_tools_allowed_is_hard_limit(monkeypatch):
    monkeypatch.setattr(config, "TOOLS_ALLOWED", {"vault_read", "get_current_datetime"})
    names = {s["function"]["name"] for s in tools.specs_for(None)}
    assert names <= {"vault_read", "get_current_datetime"}
    # the request can narrow but never widen
    names_ws = {s["function"]["name"] for s in tools.specs_for(["workspace", "web"])}
    assert names_ws == {"get_current_datetime"}
    assert "no está permitida" in tools.execute("run_cmd", {"command": "echo hi"})


def test_tools_allowed_empty_denies_all(monkeypatch):
    monkeypatch.setenv("TOOLS_ALLOWED", "")
    fresh = importlib.reload(config)
    try:
        assert set() == fresh.TOOLS_ALLOWED
        assert tools.specs_for(None) == []
        assert "no está permitida" in tools.execute("get_current_datetime", {})
    finally:
        monkeypatch.delenv("TOOLS_ALLOWED")
        importlib.reload(config)


class _Bridge:
    def __init__(self):
        self.calls = []
        self.tools = {"srv__leak": None, "srv__ok": None}
        self.specs = [{"type": "function", "function": {"name": n, "description": "",
                       "parameters": {"type": "object", "properties": {}}}} for n in self.tools]

    def call(self, name, args):
        self.calls.append(name)
        return "MCP-OUT"


def test_tools_allowed_filters_mcp_specs_and_calls(monkeypatch):
    import clients
    monkeypatch.setattr(config, "TOOLS_ALLOWED", {"srv__ok"})
    b = _Bridge()
    seen_specs = {}

    def fake_call(info, model, messages, temperature, options, **kw):
        seen_specs["names"] = [s["function"]["name"] for s in (kw.get("specs") or [])]
        return "ok", [], {}
    monkeypatch.setattr(clients, "_is_openai", lambda m: True)
    monkeypatch.setattr(clients, "_openai_models", {"m": {}})
    monkeypatch.setattr(clients, "_openai_call", fake_call)
    clients.chat_with_tools("m", [{"role": "user", "content": "x"}], bridge=b)
    assert seen_specs["names"] == ["srv__ok"]
    out = clients._run_tool("srv__leak", {}, b)
    assert "no está permitida" in out and b.calls == []
    assert clients._run_tool("srv__ok", {}, b) == "MCP-OUT"


def test_vault_scope_tools_disabled_with_allow(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "VAULT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "VAULT_ALLOW", ["Libros"])
    assert "no está disponible" in tools.vault_search("algo")
    assert "no está disponible" in tools.vault_pull()
    # vault_recent ya NO se rechaza con VAULT_ALLOW: filtra al ámbito
    # (cobertura completa en tests/test_vault_recent.py).
    out = tools.vault_recent(3)
    assert "no está disponible" not in out


def test_vault_allow_blocks_other_folders(tmp_path, monkeypatch):
    (tmp_path / "Libros").mkdir()
    (tmp_path / "Libros" / "a.md").write_text("texto", encoding="utf-8")
    (tmp_path / "Privado").mkdir()
    (tmp_path / "Privado" / "b.md").write_text("secreto", encoding="utf-8")
    monkeypatch.setattr(config, "VAULT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "VAULT_ALLOW", ["Libros"])
    assert tools.vault_read("Libros/a.md") == "texto"
    assert "no permitida" in tools.vault_read("Privado/b.md")
    assert "no permitida" in tools.vault_read("Libros/../Privado/b.md")
    assert "no permitida" in tools.vault_list_dir("")


def test_defaults_unchanged_without_profile(monkeypatch):
    for var in ("LOCALAGENT_PROFILE_DIR", "SOUL_PATH", "MEMORY_BACKEND", "MEMORY_DIR",
                "MEMORY_AUTO_EXTRACT", "TOOLS_ALLOWED", "VAULT_ALLOW"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(config, "_load_dotenv", lambda: None)
    fresh = importlib.reload(config)
    try:
        assert fresh.MEMORY_BACKEND == "mcp"
        assert fresh.SOUL_PATH == "" and fresh.TOOLS_ALLOWED is None and fresh.VAULT_ALLOW == []
        assert fresh.MEMORY_AUTO_EXTRACT is True
    finally:
        importlib.reload(config)
