"""/api/chat persistence — the turn is saved even if the client disconnects mid-stream.

When the browser goes away, the NDJSON generator is closed at a pending yield. Before,
persisting happened after the loop, so the user's message and the partial reply were
lost. StreamingResponse is patched to hand back the raw generator so the test can drive
(and close) it directly; run_turn is faked, and the store points to a temp DB.
"""
import json

import agent
import api
import store


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(api, "StreamingResponse", lambda gen, media_type=None: gen)
    monkeypatch.setattr(agent, "load_soul", lambda: "soul")

    def fake_turn(*a, **k):
        yield {"type": "recall", "count": 0, "facts": []}
        yield {"type": "token", "token": "hola "}
        yield {"type": "token", "token": "mundo"}
        yield {"type": "done", "reply": "hola mundo", "calls": [], "usage": {"total": 7},
               "meta": {}, "saved_facts": [], "error": None}

    monkeypatch.setattr(agent, "run_turn", fake_turn)
    return api.chat(api.ChatRequest(session="s", message="hi", model="m"))


def test_turno_completo_se_persiste(tmp_path, monkeypatch):
    events = [json.loads(line) for line in _setup(tmp_path, monkeypatch)]
    assert events[-1]["type"] == "done"
    sess = store.load_session("s")
    assert sess["messages"] == [{"role": "user", "content": "hi"},
                                {"role": "assistant", "content": "hola mundo"}]
    assert sess["tokens"] == 7


def test_desconexion_a_mitad_persiste_lo_parcial(tmp_path, monkeypatch):
    gen = _setup(tmp_path, monkeypatch)
    next(gen)  # recall
    next(gen)  # first token, then the client goes away
    gen.close()
    sess = store.load_session("s")
    assert sess["messages"][0] == {"role": "user", "content": "hi"}
    assert sess["messages"][1]["content"].startswith("hola")
    assert "interrumpida" in sess["messages"][1]["content"]


def test_desconexion_antes_de_tokens(tmp_path, monkeypatch):
    gen = _setup(tmp_path, monkeypatch)
    next(gen)  # recall only
    gen.close()
    msgs = store.load_session("s")["messages"]
    assert msgs[0]["content"] == "hi"
    assert msgs[1]["content"] == "⚠️ Respuesta interrumpida."


def test_incognito_no_persiste_y_pasa_history(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(api, "StreamingResponse", lambda gen, media_type=None: gen)
    monkeypatch.setattr(agent, "load_soul", lambda: "soul")
    captured = {}

    def fake_turn(model, history, prompt, soul, **kw):
        captured["history"] = list(history)
        captured["incognito"] = kw.get("incognito")
        yield {"type": "recall", "count": 0, "facts": []}
        yield {"type": "token", "token": "secreto"}
        yield {"type": "done", "reply": "secreto", "calls": [], "usage": {"total": 3},
               "meta": {}, "saved_facts": [], "error": None}

    monkeypatch.setattr(agent, "run_turn", fake_turn)
    events = [json.loads(line) for line in api.chat(api.ChatRequest(
        session="Incógnito",
        message="pregunta 2",
        model="m",
        incognito=True,
        history=[{"role": "user", "content": "pregunta 1"}, {"role": "assistant", "content": "resp 1"}],
    ))]
    assert events[-1]["reply"] == "secreto"
    assert captured["incognito"] is True
    assert len(captured["history"]) == 3
    assert captured["history"][-1]["content"] == "pregunta 2"
    assert store.load_session("Incógnito") is None


def test_delete_all_sessions_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB", str(tmp_path / "t.db"))
    store.save_session("Chat 1", {"messages": [], "channel": "web"})
    store.save_session("Telegram", {"messages": [], "channel": "telegram"})
    res = api.delete_all_sessions("web")
    assert res == {"ok": True, "deleted": 1}
    assert list(store.load_sessions().keys()) == ["Telegram"]


def test_warning_del_turno_llega_al_navegador(tmp_path, monkeypatch):
    """run_turn's warning events (e.g. history trimmed to fit the context) reach the NDJSON."""
    monkeypatch.setattr(store, "DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(api, "StreamingResponse", lambda gen, media_type=None: gen)
    monkeypatch.setattr(agent, "load_soul", lambda: "soul")

    def fake_turn(*a, **k):
        yield {"type": "warning", "text": "Recorté 4 mensajes antiguos para caber en 4k de contexto"}
        yield {"type": "done", "reply": "ok", "calls": [], "usage": {}, "meta": {},
               "saved_facts": [], "error": None}

    monkeypatch.setattr(agent, "run_turn", fake_turn)
    events = [json.loads(line) for line in api.chat(api.ChatRequest(session="s", message="hi",
                                                                    model="m"))]
    assert {"type": "warning",
            "text": "Recorté 4 mensajes antiguos para caber en 4k de contexto"} in events
