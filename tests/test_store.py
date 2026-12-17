"""Round-trip de persistencia de sesiones (store.py) contra una DB temporal."""
import pytest
from fastapi.testclient import TestClient

import api
import store


def _tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", str(tmp_path / "test.db"))


def test_save_load_roundtrip(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    sess = {"messages": [{"role": "user", "content": "hola"}], "tokens": 10}
    store.save_session("chat-1", sess)
    loaded = store.load_sessions()
    assert loaded["chat-1"]["messages"][0]["content"] == "hola"
    assert loaded["chat-1"]["tokens"] == 10


def test_delete(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    store.save_session("a", {"messages": []})
    store.delete_session("a")
    assert "a" not in store.load_sessions()


def test_rename_ok(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    store.save_session("viejo", {"messages": []})
    assert store.rename_session("viejo", "nuevo") is True
    sesiones = store.load_sessions()
    assert "nuevo" in sesiones and "viejo" not in sesiones


def test_rename_a_nombre_existente_falla(tmp_path, monkeypatch):
    # no debe pisar la sesión destino: devuelve False y deja ambas intactas
    _tmp_db(tmp_path, monkeypatch)
    store.save_session("a", {"messages": [{"role": "user", "content": "A"}]})
    store.save_session("b", {"messages": [{"role": "user", "content": "B"}]})
    assert store.rename_session("a", "b") is False
    sesiones = store.load_sessions()
    assert sesiones["b"]["messages"][0]["content"] == "B"  # intacta
    assert "a" in sesiones


def test_load_session_una_sola(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    store.save_session("a", {"messages": [{"role": "user", "content": "A"}]})
    store.save_session("b", {"messages": []})
    assert store.load_session("a")["messages"][0]["content"] == "A"


def test_load_session_inexistente_es_none(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    assert store.load_session("nada") is None


def test_load_session_corrupta_es_none(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    with store._conn() as c:
        c.execute("INSERT INTO sessions (name, data, updated) VALUES ('rota', '{no json', 0)")
    assert store.load_session("rota") is None


def test_delete_all_sessions_por_canal(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    store.save_session("Chat 1", {"messages": [], "channel": "web"})
    store.save_session("Viejo", {"messages": []})  # sin channel -> web
    store.save_session("Telegram", {"messages": [], "channel": "telegram"})
    deleted = store.delete_all_sessions("web")
    assert deleted == 2
    rem = store.load_sessions()
    assert list(rem.keys()) == ["Telegram"]


def test_delete_all_sessions_todos(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    store.save_session("Chat 1", {"messages": [], "channel": "web"})
    store.save_session("Telegram", {"messages": [], "channel": "telegram"})
    deleted = store.delete_all_sessions("all")
    assert deleted == 2
    assert store.load_sessions() == {}


def _three_sessions(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    store.save_session("Chat 1", {"messages": [], "channel": "web"})
    store.save_session("Viejo", {"messages": []})  # sin channel -> web
    store.save_session("Telegram", {"messages": [], "channel": "telegram"})


def test_delete_all_sessions_canal_ausente_o_vacio_es_web(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    assert store.delete_all_sessions(None) == 2
    assert list(store.load_sessions()) == ["Telegram"]
    _three_sessions(tmp_path, monkeypatch)
    assert store.delete_all_sessions("") == 2
    assert list(store.load_sessions()) == ["Telegram"]


def test_delete_all_sessions_canal_desconocido_es_error(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        store.delete_all_sessions("foo")
    assert len(store.load_sessions()) == 3


def test_api_delete_sessions_sin_canal_borra_solo_web(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    client = TestClient(api.app)
    r = client.delete("/api/sessions")
    assert r.status_code == 200 and r.json()["deleted"] == 2
    assert list(store.load_sessions()) == ["Telegram"]


def test_api_delete_sessions_canal_vacio_es_web(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    client = TestClient(api.app)
    r = client.delete("/api/sessions", params={"channel": ""})
    assert r.status_code == 200 and r.json()["deleted"] == 2
    assert list(store.load_sessions()) == ["Telegram"]


def test_api_delete_sessions_all_borra_todo(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    client = TestClient(api.app)
    r = client.delete("/api/sessions", params={"channel": "all"})
    assert r.status_code == 200 and r.json()["deleted"] == 3
    assert store.load_sessions() == {}


def test_api_delete_sessions_canal_desconocido_400(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    client = TestClient(api.app)
    r = client.delete("/api/sessions", params={"channel": "foo"})
    assert r.status_code == 400
    assert len(store.load_sessions()) == 3


def test_delete_sessions_by_channel_devuelve_nombres(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    assert sorted(store.delete_sessions_by_channel("web")) == ["Chat 1", "Viejo"]
    assert list(store.load_sessions()) == ["Telegram"]
    assert sorted(store.delete_sessions_by_channel("all")) == ["Telegram"]


class _FailingDeleteConn:
    def __init__(self, real):
        self._real = real

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=()):
        if sql.strip().upper().startswith("DELETE"):
            raise RuntimeError("database is locked")
        return self._real.execute(sql, params)

    def commit(self):
        self._real.commit()


def test_api_delete_no_purga_adjuntos_si_falla_el_delete(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    real_conn = store._conn
    monkeypatch.setattr(store, "_conn", lambda: _FailingDeleteConn(real_conn()))
    purged = []
    monkeypatch.setattr(api.uploads, "purge_session",
                        lambda name, incognito=True: purged.append(name) or True)
    client = TestClient(api.app)
    r = client.delete("/api/sessions")
    assert r.status_code == 200 and r.json()["deleted"] == 0
    assert purged == []
    assert len(store.load_sessions()) == 3


def test_api_delete_purga_solo_sesiones_borradas(tmp_path, monkeypatch):
    _three_sessions(tmp_path, monkeypatch)
    purged = []
    monkeypatch.setattr(api.uploads, "purge_session",
                        lambda name, incognito=True: purged.append(name) or True)
    client = TestClient(api.app)
    r = client.delete("/api/sessions", params={"channel": "web"})
    assert r.status_code == 200 and r.json()["deleted"] == 2
    assert sorted(purged) == ["Chat 1", "Viejo"]
