"""MCP_DEFAULT — MCP servers active by default when the client picks none.

The web chat falls back to them when no MCP is ticked; the Telegram bot opens them at
startup. Bridges are faked (no network); only the wiring is under test.
"""
import importlib
import json
import sys

import agent
import api
import config
import mcp_bridge
import store


def test_config_parsea_lista_y_vacio(monkeypatch):
    monkeypatch.setenv("MCP_DEFAULT", " taskflow-mcp, ,deepwiki ")
    try:
        assert importlib.reload(config).MCP_DEFAULT == ["taskflow-mcp", "deepwiki"]
        monkeypatch.delenv("MCP_DEFAULT")
        assert importlib.reload(config).MCP_DEFAULT == []
    finally:
        importlib.reload(config)


def _chat(tmp_path, monkeypatch, mcp_servers, default):
    monkeypatch.setattr(store, "DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(api, "StreamingResponse", lambda gen, media_type=None: gen)
    monkeypatch.setattr(agent, "load_soul", lambda: "soul")
    monkeypatch.setattr(config, "MCP_DEFAULT", default)
    seen = {}

    class B:
        errors = {}

    def fake_pooled(servers):
        seen["servers"] = list(servers)
        return B()

    def fake_turn(*a, **kw):
        seen["bridge"] = kw.get("bridge")
        yield {"type": "done", "reply": "ok", "calls": [], "usage": {}, "meta": {},
               "saved_facts": [], "error": None}

    monkeypatch.setattr(mcp_bridge, "pooled", fake_pooled)
    monkeypatch.setattr(agent, "run_turn", fake_turn)
    req = api.ChatRequest(session="s", message="hi", model="m", mcp_servers=mcp_servers)
    [json.loads(line) for line in api.chat(req)]
    return seen


def test_web_sin_seleccion_usa_default(tmp_path, monkeypatch):
    seen = _chat(tmp_path, monkeypatch, [], ["taskflow-mcp"])
    assert seen["servers"] == ["taskflow-mcp"]
    assert seen["bridge"] is not None


def test_web_con_seleccion_ignora_default(tmp_path, monkeypatch):
    seen = _chat(tmp_path, monkeypatch, ["deepwiki"], ["taskflow-mcp"])
    assert seen["servers"] == ["deepwiki"]


def test_web_sin_default_ni_seleccion_no_abre_bridge(tmp_path, monkeypatch):
    seen = _chat(tmp_path, monkeypatch, [], [])
    assert "servers" not in seen
    assert seen["bridge"] is None


def _bot(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER", "1")
    sys.modules.pop("telegram_bot", None)
    import telegram_bot
    return telegram_bot


def test_bot_conecta_default_al_arrancar(monkeypatch):
    bot = _bot(monkeypatch)

    class FakeBridge:
        def __init__(self, servers):
            self.servers, self.connected, self.specs, self.errors = servers, servers, [1], {}

    monkeypatch.setattr(mcp_bridge, "MCPBridge", FakeBridge)
    monkeypatch.setitem(bot.state, "mcps", {"b", "a"})
    monkeypatch.setitem(bot.state, "bridge", None)
    bot._connect_default_mcps()
    assert bot.state["bridge"].servers == ["a", "b"]


def test_bot_fallo_de_conexion_no_tumba_el_arranque(monkeypatch):
    bot = _bot(monkeypatch)

    def boom(servers):
        raise RuntimeError("down")

    monkeypatch.setattr(mcp_bridge, "MCPBridge", boom)
    monkeypatch.setitem(bot.state, "mcps", {"a"})
    monkeypatch.setitem(bot.state, "bridge", None)
    bot._connect_default_mcps()
    assert bot.state["bridge"] is None
