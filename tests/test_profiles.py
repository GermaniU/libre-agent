"""Profiles with hot swap (spec perfiles-fase1): per-request resolution, isolation between
concurrent profiles, MCP pool per (profile, server), CRUD with trash, anti traversal,
AGENTS.md injection and the agent-panel endpoints. Everything under tmp_path; no network,
no real MCP processes (MCPBridge is faked where needed).
"""
import json
import os
import threading
import trace

import pytest
import yaml
from fastapi.testclient import TestClient

import agent
import api
import config
import mcp_bridge
import memory
import profiles
import store


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)



# ---------------------------------------------------------------- helpers
def mk(name, soul=None, cfg=None, mcp=None, agents=None):
    d = os.path.join(profiles.profiles_dir(), name)
    os.makedirs(d, exist_ok=True)
    if soul is not None:
        with open(os.path.join(d, "SOUL.md"), "w", encoding="utf-8") as f:
            f.write(soul)
    if cfg is not None:
        profiles.save_yaml(d, cfg)
    if mcp is not None:
        with open(os.path.join(d, "mcp.json"), "w", encoding="utf-8") as f:
            json.dump({"mcpServers": mcp}, f)
    if agents is not None:
        with open(os.path.join(d, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write(agents)
    return d


@pytest.fixture
def client():
    return TestClient(api.app)


def H(name):
    return {"X-LocalAgent-Profile": name}


# ---------------------------------------------------------------- RF1 resolution
def test_resolucion_header_query_default_y_legacy(client, monkeypatch):
    mk("uno")
    mk("dos")
    assert client.get("/api/env", headers=H("uno")).json()["profile"] == "uno"
    assert client.get("/api/env?profile=dos").json()["profile"] == "dos"
    # header wins over query
    assert client.get("/api/env?profile=dos", headers=H("uno")).json()["profile"] == "uno"
    assert client.get("/api/env").json()["profile"] is None  # legacy
    monkeypatch.setenv("LOCALAGENT_DEFAULT_PROFILE", "dos")
    assert client.get("/api/env").json()["profile"] == "dos"


def test_legacy_sin_perfil_usa_globals(monkeypatch):
    assert profiles.current() is None
    monkeypatch.setattr(config, "TOOLS_ALLOWED", {"x"})
    assert {"x"} == config.TOOLS_ALLOWED  # monkeypatched global still wins (no profile)
    assert store.db_path() == store.DB
    assert trace.path() == trace.LOG
    assert mcp_bridge.config_path() == mcp_bridge.CONFIG_PATH


def test_perfil_inexistente_404_e_invalido_400(client):
    assert client.get("/api/env", headers=H("nope")).status_code == 404
    r = client.get("/api/env", headers=H("../../etc"))
    assert r.status_code == 400 and "inválido" in r.json()["detail"]
    # profile CRUD stays reachable with a stale header (UI remembering a deleted profile)
    assert client.get("/api/profiles", headers=H("nope")).status_code == 200


def test_overrides_desde_profile_yaml():
    d = mk("est", cfg={"tools_allowed": ["vault_read"], "mcp_default": ["diario"],
                       "vault_dir": "~/vault", "vault_allow": ["Libros/"],
                       "source_verify": True, "verify_authors": ["Séneca", "Platón"],
                       "default_ctx": 4096, "max_tool_rounds": 3, "workspace_dir": "ws"})
    with profiles.use("est"):
        assert {"vault_read"} == config.TOOLS_ALLOWED
        assert config.MCP_DEFAULT == ["diario"]
        assert os.path.expanduser("~/vault") == config.VAULT_DIR
        assert config.VAULT_ALLOW == ["Libros"]
        assert config.SOURCE_VERIFY is True
        assert config.VERIFY_AUTHORS == "Séneca,Platón"
        assert config.DEFAULT_CTX == 4096 and config.MAX_TOOL_ROUNDS == 3
        assert os.path.join(d, "ws") == config.WORKSPACE_DIR  # relative = inside the profile
        assert os.path.join(d, "SOUL.md") == config.SOUL_PATH
        assert config.MEMORY_BACKEND == "file" and config.MEMORY_AUTO_EXTRACT is False
        assert store.db_path() == os.path.join(d, "sessions.db")
        assert mcp_bridge.config_path() == os.path.join(d, "mcp.json")
    assert profiles.current() is None


def test_tools_allowed_null_y_vacio():
    mk("a", cfg={"tools_allowed": None})
    mk("b", cfg={"tools_allowed": []})
    with profiles.use("a"):
        assert config.TOOLS_ALLOWED is None
    with profiles.use("b"):
        assert set() == config.TOOLS_ALLOWED


# ---------------------------------------------------------------- RF2 concurrency
def test_aislamiento_concurrente_dos_hilos():
    mk("alfa", soul="Soy ALFA", cfg={"tools_allowed": ["web_search"]})
    mk("beta", soul="Soy BETA", cfg={"tools_allowed": ["vault_read"]})
    barrier = threading.Barrier(2)
    errors = []

    def worker(name, soul, tool):
        try:
            with profiles.use(name):
                for i in range(25):
                    barrier.wait()
                    assert agent.load_soul() == soul
                    assert {tool} == config.TOOLS_ALLOWED
                    store.save_session("s", {"owner": name, "i": i})
                    trace.log("turn", owner=name)
                    barrier.wait()
                    assert store.load_session("s") == {"owner": name, "i": i}
                    assert trace.recent(1)[0]["owner"] == name
        except Exception as e:  # surface assertion errors from the thread
            errors.append(repr(e))
            barrier.abort()

    ts = [threading.Thread(target=worker, args=("alfa", "Soy ALFA", "web_search")),
          threading.Thread(target=worker, args=("beta", "Soy BETA", "vault_read"))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert not errors, errors
    for name in ("alfa", "beta"):
        with profiles.use(name):
            assert list(store.load_sessions()) == ["s"]
            assert len(trace.recent(100)) == 25


def test_chat_stream_mantiene_el_perfil_todo_el_stream(client, monkeypatch):
    d = mk("alfa", soul="Soy ALFA")
    seen = []

    def fake_turn(model, history, prompt, soul, **kw):
        seen.append((profiles.current_name(), soul))
        for tok in ("a", "b", "c"):
            seen.append((profiles.current_name(), config.SOUL_PATH))
            yield {"type": "token", "token": tok}
        yield {"type": "done", "reply": "abc", "calls": [], "usage": {"total": 3},
               "meta": {}, "saved_facts": [], "error": None}

    monkeypatch.setattr(agent, "run_turn", fake_turn)
    r = client.post("/api/chat", headers=H("alfa"),
                    json={"session": "s1", "message": "hola", "model": "m"})
    events = [json.loads(x) for x in r.text.splitlines()]
    assert events[-1]["reply"] == "abc"
    assert seen[0] == ("alfa", "Soy ALFA")
    assert all(s == ("alfa", os.path.join(d, "SOUL.md")) for s in seen[1:])
    with profiles.use("alfa"):
        assert store.load_session("s1")["messages"][-1]["content"] == "abc"


def test_bind_iter_cierre_fuera_de_contexto_persiste_en_el_perfil():
    mk("alfa")
    log = []

    def gen():
        try:
            yield 1
            yield 2
        finally:
            log.append(profiles.current_name())

    with profiles.use("alfa"):
        it = profiles.bind_iter(gen())
    assert profiles.current() is None
    assert next(it) == 1  # pulled outside the profile context (like a threadpool worker)
    it.close()  # client disconnect
    assert log == ["alfa"]


# ---------------------------------------------------------------- RF3 MCP pool
class FakeBridge:
    created = []

    def __init__(self, servers, connect_timeout=45, config_file=None):
        (name,) = servers
        self.config_file = config_file or mcp_bridge.config_path()
        with open(self.config_file) as f:
            self.db = json.load(f)["mcpServers"][name]["env"]["DB_PATH"]
        self.errors = {}
        self.tools = {f"{name}__memory_search": (None, "memory_search")}
        self.specs = [{"type": "function", "function": {"name": f"{name}__memory_search",
                                                         "description": "buscar"}}]
        self.closed = False
        FakeBridge.created.append(self)

    def call(self, qname, args, timeout=300):
        return self.db

    def close(self):
        self.closed = True


@pytest.fixture
def fake_mcp(monkeypatch):
    FakeBridge.created = []
    monkeypatch.setattr(mcp_bridge, "MCPBridge", FakeBridge)
    monkeypatch.setattr(mcp_bridge, "_pool", {})
    return FakeBridge


def _diario(d):
    return {"diario": {"command": "mcp-memory", "args": ["--stdio"],
                       "env": {"DB_PATH": os.path.join(d, "diario.db")}}}


def test_pool_por_perfil_y_servidor(fake_mcp):
    da = mk("estu", mcp={})
    db = mk("libr", mcp={})
    mk("estu", mcp=_diario(da))
    mk("libr", mcp=_diario(db))
    with profiles.use("estu"):
        ba = mcp_bridge.pooled(["diario"])
        mcp_bridge.pooled(["diario"])  # reused
    with profiles.use("libr"):
        bb = mcp_bridge.pooled(["diario"])
    assert len(fake_mcp.created) == 2
    assert set(mcp_bridge._pool) == {("estu", "diario"), ("libr", "diario")}
    # each profile's "diario" answers from its OWN database, even called outside the context
    assert ba.call("diario__memory_search", {}) == os.path.join(da, "diario.db")
    assert bb.call("diario__memory_search", {}) == os.path.join(db, "diario.db")
    with profiles.use("estu"):
        mcp_bridge.reset_pool("diario")
    assert set(mcp_bridge._pool) == {("libr", "diario")}
    mcp_bridge.reset_profile("libr")
    assert mcp_bridge._pool == {}
    assert all(b.closed for b in fake_mcp.created)


def test_bridge_de_memoria_se_invalida_al_borrar_y_recrear_perfil(fake_mcp, monkeypatch):
    class MemFakeBridge(FakeBridge):
        def call(self, qname, args, timeout=300):
            return json.dumps([{"content": f"from {self.db}", "score": 1.0}])

    monkeypatch.setattr(mcp_bridge, "MCPBridge", MemFakeBridge)
    monkeypatch.setattr(memory, "_bridges", {})
    cfg = {"memory_backend": "mcp", "memory_mcp_server": "diario"}
    da = mk("mem", cfg=cfg, mcp={})
    first = os.path.join(da, "first.db")
    mk("mem", cfg=cfg, mcp={"diario": {"command": "mcp-memory", "args": ["--stdio"],
                                       "env": {"DB_PATH": first}}})
    with profiles.use("mem"):
        assert memory.recall("q") == [f"from {first}"]
        old = memory._bridges[("mem", "diario")]
    assert old is not None and not old.closed

    profiles.trash("mem")
    assert old.closed
    assert ("mem", "diario") not in memory._bridges

    mk("mem", cfg=cfg, mcp={})
    second = os.path.join(da, "second.db")
    mk("mem", cfg=cfg, mcp={"diario": {"command": "mcp-memory", "args": ["--stdio"],
                                       "env": {"DB_PATH": second}}})
    with profiles.use("mem"):
        assert memory.recall("q") == [f"from {second}"]
        new = memory._bridges[("mem", "diario")]
    assert new is not old and not new.closed


def test_endpoints_mcps_operan_sobre_el_mcp_json_del_perfil(client):
    da, db = mk("a", mcp={}), mk("b", mcp={})
    r = client.post("/api/mcps", headers=H("a"), json={"name": "x", "target": "http://h/mcp"})
    assert r.status_code == 200
    assert "x" in json.loads(_read(os.path.join(da, "mcp.json")))["mcpServers"]
    assert json.loads(_read(os.path.join(db, "mcp.json")))["mcpServers"] == {}
    assert client.get("/api/mcps", headers=H("b")).json()["servers"] == []


def test_mcp_test_endpoint(client, fake_mcp):
    d = mk("a", mcp={})
    mk("a", mcp=_diario(d))
    r = client.post("/api/mcps/diario/test", headers=H("a")).json()
    assert r == {"ok": True, "tools": ["memory_search"], "error": None}
    assert fake_mcp.created[-1].closed
    assert client.post("/api/mcps/nope/test", headers=H("a")).status_code == 404


def test_memory_store_404_sin_mcp_de_memoria(client):
    mk("a", mcp={})
    assert client.get("/api/memory/store", headers=H("a")).status_code == 404


def test_memory_store_detecta_mcp_memory(client, fake_mcp, monkeypatch):
    d = mk("a", mcp={})
    mk("a", mcp=_diario(d))
    calls = []

    class MemBridge(FakeBridge):
        def __init__(self, servers, **kw):
            super().__init__(servers, **kw)
            for t in ("memory_recent", "memory_delete", "memory_export"):
                self.tools[f"diario__{t}"] = (None, t)

        def call(self, qname, args, timeout=300):
            calls.append((qname, args))
            if qname.endswith("memory_export"):
                return json.dumps({"jsonl": '{"id":"1"}\n', "count": 1})
            return json.dumps([{"id": "1", "content": "x"}])

    monkeypatch.setattr(mcp_bridge, "MCPBridge", MemBridge)
    r = client.get("/api/memory/store?limit=5", headers=H("a"))
    assert r.status_code == 200
    assert r.json() == {"server": "diario", "entries": [{"id": "1", "content": "x"}]}
    client.get("/api/memory/store?q=hola", headers=H("a"))
    assert client.delete("/api/memory/store/1", headers=H("a")).json() == {"ok": True}
    exp = client.get("/api/memory/store/export", headers=H("a"))
    assert exp.text == '{"id":"1"}\n' and "attachment" in exp.headers["content-disposition"]
    assert [c[0] for c in calls] == ["diario__memory_recent", "diario__memory_search",
                                     "diario__memory_delete", "diario__memory_export"]
    assert calls[1][1] == {"limit": 20, "query": "hola"}


# ---------------------------------------------------------------- RF5 CRUD
def test_crud_crear_clonar_renombrar_borrar(client, fake_mcp):
    src = mk("estudio-x", soul="SOUL origen", agents="Cómo trabajo",
             cfg={"display_name": "Origen", "tools_allowed": ["vault_read"], "extra": {"k": 1},
                  "workspace_dir": os.path.join(profiles.profiles_dir(), "estudio-x", "ws")})
    outside = "/opt/compartido/otro.db"
    with open(os.path.join(src, "mcp.json"), "w") as f:
        json.dump({"mcpServers": {"diario": {"command": "mcp-memory", "env": {
            "DB_PATH": os.path.join(src, "diario.db"), "OTRO": outside}}}}, f)
    for private in ("sessions.db", "diario.db", "trace.jsonl"):
        _write(os.path.join(src, private), "privado")
    os.makedirs(os.path.join(src, "memories"))
    _write(os.path.join(src, "memories", "MEMORY.md"), "secreto")

    r = client.post("/api/profiles", json={"name": "vacio"})
    assert r.status_code == 201 and r.json()["name"] == "vacio"
    assert client.post("/api/profiles", json={"name": "vacio"}).status_code == 409

    r = client.post("/api/profiles", json={"name": "clon", "clone_from": "estudio-x"})
    assert r.status_code == 201
    dst = os.path.join(profiles.profiles_dir(), "clon")
    assert sorted(os.listdir(dst)) == ["AGENTS.md", "SOUL.md", "mcp.json", "profile.yaml"]
    env = json.loads(_read(os.path.join(dst, "mcp.json")))["mcpServers"]["diario"]["env"]
    assert env["DB_PATH"] == os.path.join(dst, "diario.db")  # NOT the origin's diary
    assert env["OTRO"] == outside
    cfg = yaml.safe_load(_read(os.path.join(dst, "profile.yaml")))
    assert cfg["extra"] == {"k": 1} and cfg["display_name"] == "clon"
    assert cfg["workspace_dir"] == os.path.join(dst, "ws")

    names = [p["name"] for p in client.get("/api/profiles").json()["profiles"]]
    assert names == ["clon", "estudio-x", "vacio"]

    r = client.post("/api/profiles/clon/rename", json={"new_name": "clon2"})
    assert r.status_code == 200
    d2 = os.path.join(profiles.profiles_dir(), "clon2")
    assert not os.path.exists(dst)
    env = json.loads(_read(os.path.join(d2, "mcp.json")))["mcpServers"]["diario"]["env"]
    assert env["DB_PATH"] == os.path.join(d2, "diario.db")
    assert client.post("/api/profiles/clon2/rename",
                       json={"new_name": "vacio"}).status_code == 409

    r = client.delete("/api/profiles/clon2")
    assert r.status_code == 200
    trashed = r.json()["trashed_to"]
    assert os.path.isdir(trashed) and not os.path.exists(d2)
    assert os.path.dirname(trashed) == os.path.join(profiles.profiles_dir(), ".trash")
    assert ".trash" not in [p["name"] for p in client.get("/api/profiles").json()["profiles"]]
    assert client.delete("/api/profiles/clon2").status_code == 404


def test_no_borra_ni_renombra_el_perfil_por_defecto(client, monkeypatch):
    mk("base")
    monkeypatch.setenv("LOCALAGENT_DEFAULT_PROFILE", "base")
    assert client.delete("/api/profiles/base").status_code == 409
    assert client.post("/api/profiles/base/rename", json={"new_name": "x"}).status_code == 409


@pytest.mark.parametrize("bad", ["../evil", "a/b", "Mayus", ".trash", "-x", "", "a" * 33,
                                 "..", "x\x00y"])
def test_path_traversal_rechazado(client, bad):
    mk("ok")
    assert client.post("/api/profiles", json={"name": bad}).status_code == 400
    if bad:  # "" as clone_from just means "don't clone"
        assert client.post("/api/profiles",
                           json={"name": "n", "clone_from": bad}).status_code == 400
    assert client.post("/api/profiles/ok/rename", json={"new_name": bad}).status_code == 400
    with pytest.raises(profiles.InvalidName):
        profiles.path_of(bad)
    assert sorted(os.listdir(profiles.profiles_dir())) == ["ok"]


def test_delete_con_traversal_codificado_no_toca_nada(client):
    mk("ok")
    r = client.delete("/api/profiles/..%2F..%2Fetc")
    assert r.status_code in (400, 404, 405)  # 405: normalized away from the delete route
    assert os.listdir(profiles.profiles_dir()) == ["ok"]
    assert not os.path.exists(os.path.join(profiles.profiles_dir(), ".trash"))


# ---------------------------------------------------------------- RF6b AGENTS.md
def _profile_with_memory(name, agents=None):
    d = mk(name, soul="SOUL-TEXT", agents=agents)
    os.makedirs(os.path.join(d, "memories"))
    with open(os.path.join(d, "memories", "MEMORY.md"), "w") as f:
        f.write("MEMORIA-ENTRADA larga\n")
    return d


def test_agents_md_va_despues_del_soul_y_antes_de_la_memoria():
    _profile_with_memory("a", agents="AGENTS-TEXT")
    with profiles.use("a"):
        system, _ = agent.build_system(agent.load_soul(), "hola", use_memory=True)
    i_soul, i_agents, i_mem = (system.index(x) for x in
                               ("SOUL-TEXT", "AGENTS-TEXT", "MEMORIA-ENTRADA"))
    assert i_soul < i_agents < i_mem


def test_agents_md_ausente_no_agrega_nada():
    _profile_with_memory("a")
    with profiles.use("a"):
        system, _ = agent.build_system("SOUL-TEXT", "hola", use_memory=False)
    assert "AGENTS" not in system and system.startswith("SOUL-TEXT")


def test_agents_md_sobre_el_limite_se_trunca_y_se_reporta(client, monkeypatch):
    monkeypatch.setattr(config, "AGENTS_CHAR_LIMIT", 10)
    mk("a", soul="S", agents="0123456789ABCDEF")
    with profiles.use("a"):
        system, _ = agent.build_system("S", "x", use_memory=False)
    assert "0123456789" in system and "ABCDEF" not in system
    r = client.get("/api/agents-md", headers=H("a")).json()
    assert r["over_limit"] is True and r["chars"] == 16 and r["limit"] == 10


def test_agents_md_put_y_borrado(client):
    d = mk("a")
    r = client.put("/api/agents-md", headers=H("a"), json={"content": "Procedimiento"})
    assert r.status_code == 200 and r.json()["over_limit"] is False
    assert _read(os.path.join(d, "AGENTS.md")) == "Procedimiento"
    client.put("/api/agents-md", headers=H("a"), json={"content": ""})
    assert not os.path.exists(os.path.join(d, "AGENTS.md"))


# ---------------------------------------------------------------- RF6 memory files
def test_put_memory_files_limite_400_y_ok(client):
    d = mk("a", cfg={"memory_char_limit": 40})
    r = client.put("/api/memory/files/memory", headers=H("a"),
                   json={"entries": ["x" * 30, "y" * 30]})
    assert r.status_code == 400 and "límite" in r.json()["detail"]
    assert not os.path.exists(os.path.join(d, "memories", "MEMORY.md"))
    r = client.put("/api/memory/files/memory", headers=H("a"), json={"entries": ["uno", "dos"]})
    assert r.status_code == 200
    assert _read(os.path.join(d, "memories", "MEMORY.md")) == "uno\n§\ndos\n"
    got = client.get("/api/memory/files", headers=H("a")).json()
    assert got["memory"] == {"entries": ["uno", "dos"], "chars": 10, "limit": 40}
    assert got["user"]["entries"] == []
    bad = client.put("/api/memory/files/user", headers=H("a"), json={"entries": ["a § b"]})
    assert bad.status_code == 400
    assert client.put("/api/memory/files/otro", headers=H("a"),
                      json={"entries": []}).status_code == 404


# ---------------------------------------------------------------- RF7 tools
def test_api_tools_lee_y_escribe_tools_allowed(client):
    d = mk("a", cfg={"display_name": "A", "tools_allowed": ["web_search"]}, mcp={})
    tl = client.get("/api/tools?mcp=false", headers=H("a")).json()
    by = {t["name"]: t for t in tl["tools"]}
    assert by["web_search"]["enabled"] is True and by["vault_read"]["enabled"] is False
    assert by["web_search"]["source"] == "local" and tl["restricted"] is True

    r = client.put("/api/tools", headers=H("a"), json={"enabled": ["vault_read", "x__y"]})
    assert r.status_code == 200
    cfg = yaml.safe_load(_read(os.path.join(d, "profile.yaml")))
    assert cfg["tools_allowed"] == ["vault_read", "x__y"] and cfg["display_name"] == "A"
    by = {t["name"]: t for t in client.get("/api/tools?mcp=false", headers=H("a")).json()["tools"]}
    assert by["vault_read"]["enabled"] and not by["web_search"]["enabled"]
    assert by["x__y"]["available"] is False and by["x__y"]["source"] == "mcp:x"
    with profiles.use("a"):
        assert {"vault_read", "x__y"} == config.TOOLS_ALLOWED


def test_api_tools_put_sin_perfil_400_y_no_amplia_el_tope(client, monkeypatch):
    assert client.put("/api/tools", json={"enabled": []}).status_code == 400
    mk("a")
    monkeypatch.setattr(config, "TOOLS_ALLOWED", {"web_search"})  # process-wide cap (env)
    r = client.put("/api/tools", headers=H("a"), json={"enabled": ["run_cmd"]})
    assert r.status_code == 400


def test_api_tools_incluye_tools_mcp_del_perfil(client, fake_mcp):
    d = mk("a", cfg={"tools_allowed": ["diario__memory_search"]}, mcp={})
    mk("a", mcp=_diario(d))
    tl = client.get("/api/tools", headers=H("a")).json()["tools"]
    mcp_t = [t for t in tl if t["source"] == "mcp:diario"]
    assert mcp_t == [{"name": "diario__memory_search", "source": "mcp:diario",
                      "description": "buscar", "enabled": True}]


# ---------------------------------------------------------------- profile.yaml endpoint
def test_profile_config_put_valida_y_conserva_claves(client):
    d = mk("a", cfg={"desconocida": [1, 2], "display_name": "A"})
    assert client.put("/api/profile/config", headers=H("a"),
                      json={"default_ctx": "mucho"}).status_code == 400
    assert client.put("/api/profile/config", headers=H("a"),
                      json={"memory_backend": "nube"}).status_code == 400
    r = client.put("/api/profile/config", headers=H("a"),
                   json={"memory_backend": "mcp", "memory_auto_extract": True})
    assert r.status_code == 200
    cfg = yaml.safe_load(_read(os.path.join(d, "profile.yaml")))
    assert cfg == {"desconocida": [1, 2], "display_name": "A", "memory_backend": "mcp",
                   "memory_auto_extract": True}
    assert client.get("/api/profile/config", headers=H("a")).json() == cfg
    assert client.get("/api/profile/config").status_code == 400  # legacy: no profile


def test_soul_por_perfil(client):
    da, db = mk("a", soul="A"), mk("b", soul="B")
    assert client.get("/api/soul", headers=H("a")).json()["content"] == "A"
    client.post("/api/soul", headers=H("b"), json={"content": "B2"})
    assert _read(os.path.join(db, "SOUL.md")) == "B2"
    assert _read(os.path.join(da, "SOUL.md")) == "A"


def test_listado_de_perfiles_con_resumen(client):
    mk("a", soul="x", cfg={"display_name": "Alfa"}, mcp=_diario("/tmp/no"))
    with profiles.use("a"):
        store.save_session("s1", {})
        store.save_session("s2", {})
    mk("b")
    got = client.get("/api/profiles").json()
    assert got["default"] is None
    assert got["profiles"][0] == {"name": "a", "display_name": "Alfa", "sessions": 2,
                                  "has_soul": True, "mcps": ["diario"]}
    assert got["profiles"][1]["sessions"] == 0
    assert not os.path.exists(os.path.join(profiles.profiles_dir(), "b", "sessions.db"))


# ---------------------------------------------------------------- fixes post-validación
@pytest.mark.parametrize("before, after", [
    ("viejo", "nuevo"),            # display_name == nombre viejo -> sigue al nombre nuevo
    (None, "nuevo"),               # sin display_name -> toma el nombre nuevo
    ("", "nuevo"),                 # vacío cuenta como "sin personalizar"
    ("Mi estudio", "Mi estudio"),  # personalizado -> se conserva
])
def test_rename_actualiza_display_name_solo_si_no_era_personalizado(client, before, after):
    cfg = {"memory_backend": "file", "extra": [1, 2]}
    if before is not None:
        cfg["display_name"] = before
    mk("viejo", cfg=cfg)
    r = client.post("/api/profiles/viejo/rename", json={"new_name": "nuevo"})
    assert r.status_code == 200 and r.json()["profile"]["display_name"] == after
    data = yaml.safe_load(_read(os.path.join(profiles.profiles_dir(), "nuevo", "profile.yaml")))
    assert data["display_name"] == after
    assert data["memory_backend"] == "file" and data["extra"] == [1, 2]  # resto intacto


def test_chat_sin_system_usa_el_soul_fresco_del_perfil_entre_turnos(client, monkeypatch):
    d = mk("beta", soul="SOUL v1")
    seen = []

    def fake_turn(model, history, prompt, soul, **kw):
        seen.append(soul)
        yield {"type": "done", "reply": "ok", "calls": [], "usage": {}, "meta": {},
               "saved_facts": [], "error": None}

    monkeypatch.setattr(agent, "run_turn", fake_turn)
    body = {"session": "s", "message": "hola", "model": "m"}
    client.post("/api/chat", headers=H("beta"), json=body)  # sin clave system
    with open(os.path.join(d, "SOUL.md"), "w", encoding="utf-8") as f:
        f.write("SOUL v2 editado fuera de la UI")
    client.post("/api/chat", headers=H("beta"), json=dict(body, system=None))
    # un override explícito del chat sí gana sobre SOUL.md
    client.post("/api/chat", headers=H("beta"), json=dict(body, system="override del chat"))
    assert seen == ["SOUL v1", "SOUL v2 editado fuera de la UI", "override del chat"]


def test_default_global_de_vault_dir_es_vacio_sin_env():
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.exists(os.path.join(root, ".env")):
        pytest.skip(".env local presente: podría fijar VAULT_DIR")
    env = {k: v for k, v in os.environ.items() if k != "VAULT_DIR"}
    out = subprocess.run([sys.executable, "-c", "import config; print(repr(config.VAULT_DIR))"],
                         cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "''", out.stderr


def test_perfil_sin_vault_responde_error_claro_y_env_lo_refleja(client, monkeypatch):
    import tools
    monkeypatch.setattr(config, "VAULT_DIR", "")  # el default global sin env VAULT_DIR
    mk("sinvault", cfg={"display_name": "sinvault"})
    env = client.get("/api/env", headers=H("sinvault")).json()
    assert env["vault_dir"] == "" and env["vault_configured"] is False
    with profiles.use("sinvault"):
        for out in (tools.vault_read("x.md"), tools.vault_list_dir(""),
                    tools.vault_find("x.md", "cap 1"), tools.vault_recent(3), tools.vault_pull()):
            assert "no tiene vault configurado" in out, out


def test_perfil_con_vault_dir_propio_lo_reporta(client, tmp_path):
    mk("convault", cfg={"vault_dir": str(tmp_path)})
    env = client.get("/api/env", headers=H("convault")).json()
    assert env["vault_dir"] == str(tmp_path) and env["vault_configured"] is True
