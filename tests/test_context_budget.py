"""OpenAI-compatible backends get the context budget enforced by LocalAgent.

`num_ctx` is not forwarded to MLX/llama.cpp, so before each call clients trims the oldest
history until system + history + tool schemas + max_tokens fit. Ollama is untouched.
"""
import json

import clients
import config

_dumps = json.dumps


class _Resp:
    def __init__(self, body=None, lines=None):
        self.status_code = 200
        self._body = body
        self._lines = lines or []

    def json(self):
        return self._body

    def iter_lines(self):
        yield from self._lines

    def raise_for_status(self):
        pass


def _sse_reply(text):
    lines = [
        "data: " + _dumps({"choices": [{"delta": {"content": text}}]}),
        "data: " + _dumps({"choices": [], "usage": {"total_tokens": 10, "completion_tokens": 2}}),
        "data: [DONE]",
    ]
    return _Resp(lines=lines)


def _long_history():
    history = [
        {"role": "user", "content": "pregunta vieja " + "a" * 3000},
        {"role": "assistant", "content": "respuesta vieja " + "b" * 3000},
        {"role": "user", "content": "consulta tools"},
        {"role": "assistant", "content": "", "tool_calls": [{
            "id": "call_0", "type": "function",
            "function": {"name": "list_dir", "arguments": "{}"},
        }]},
        {"role": "tool", "tool_call_id": "call_0", "content": "resultado " + "c" * 2000},
    ]
    for i in range(6):
        history.append({"role": "user", "content": f"u{i} " + "d" * 3000})
        history.append({"role": "assistant", "content": f"a{i} " + "e" * 3000})
    history.append({"role": "user", "content": "último mensaje del usuario"})
    return [{"role": "system", "content": "sistema corto"}] + history


def _assert_no_orphan_tools(msgs):
    for i, m in enumerate(msgs):
        if m.get("role") != "tool":
            continue
        j = i - 1
        while j >= 0 and msgs[j].get("role") == "tool":
            j -= 1
        assert j >= 0 and msgs[j].get("role") == "assistant" and msgs[j].get("tool_calls")


def test_stream_recorta_historial_largo_para_caber_en_4k(monkeypatch):
    monkeypatch.setattr(clients, "_openai_models", {"mlx-test": "http://x/v1"})
    payloads = []

    def fake_post(url, json=None, **kw):
        payloads.append(json)
        return _sse_reply("ok")

    monkeypatch.setattr(clients.requests, "post", fake_post)
    events = list(clients.chat_stream_with_tools(
        "mlx-test", _long_history(), use_tools=False,
        options={"num_ctx": 4096, "num_predict": 512}))
    assert events[-1][0] == "done" and events[-1][1]["reply"] == "ok"
    warnings = [pl for kind, pl in events if kind == "warning"]
    assert len(warnings) == 1
    assert "Recorté" in warnings[0] and "4k" in warnings[0]

    sent = payloads[0]["messages"]
    assert sent[0] == {"role": "system", "content": "sistema corto"}
    assert sent[-1] == {"role": "user", "content": "último mensaje del usuario"}
    assert clients._messages_tokens(sent) + 512 <= 4096
    assert len(sent) < len(_long_history())
    _assert_no_orphan_tools(sent)


def test_stream_presupuesto_amplio_payload_identico_sin_warning(monkeypatch):
    monkeypatch.setattr(clients, "_openai_models", {"mlx-test": "http://x/v1"})
    payloads = []

    def fake_post(url, json=None, **kw):
        payloads.append(json)
        return _sse_reply("ok")

    monkeypatch.setattr(clients.requests, "post", fake_post)
    messages = [
        {"role": "system", "content": "sistema"},
        {"role": "user", "content": "hola"},
    ]
    events = list(clients.chat_stream_with_tools(
        "mlx-test", messages, use_tools=False,
        options={"num_ctx": 32768, "num_predict": 512}))
    assert not [pl for kind, pl in events if kind == "warning"]
    assert payloads[0]["messages"] == messages
    assert "num_ctx" not in payloads[0]


def test_fit_messages_conserva_par_assistant_tool_junto(monkeypatch):
    monkeypatch.setattr(clients, "context_limit", lambda model: 4096)
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "viejo " + "x" * 24000},
        {"role": "assistant", "content": "vieja " + "y" * 24000},
        {"role": "user", "content": "actual"},
        {"role": "assistant", "content": "", "tool_calls": [{
            "id": "call_0", "type": "function",
            "function": {"name": "list_dir", "arguments": "{}"},
        }]},
        {"role": "tool", "tool_call_id": "call_0", "content": "resultado " + "z" * 1000},
    ]
    fitted, dropped, budget = clients._fit_messages(
        "mlx", messages, specs=None, options={"num_ctx": 4096, "num_predict": 512})
    assert budget == 4096
    assert dropped == 2
    assert [m["role"] for m in fitted] == [
        "system", "user", "assistant", "tool"]
    _assert_no_orphan_tools(fitted)


def test_ollama_num_ctx_sin_cambios(monkeypatch):
    monkeypatch.setattr(config, "LLAMACPP_URL", "")
    monkeypatch.setattr(clients, "_openai_models", {})
    payloads = []

    def fake_post(url, json=None, **kw):
        payloads.append(json)
        return _Resp({"message": {"role": "assistant", "content": "ok"}})

    monkeypatch.setattr(clients.requests, "post", fake_post)
    messages = [{"role": "user", "content": "hi"}]
    clients.chat_with_tools("m", messages, use_tools=False,
                            options={"num_ctx": 4096})
    assert payloads[0]["options"]["num_ctx"] == 4096
    assert payloads[0]["messages"] == messages


def _short_history():
    return [
        {"role": "system", "content": "sistema corto"},
        {"role": "user", "content": "hola"},
        {"role": "assistant", "content": "respuesta breve"},
        {"role": "user", "content": "último mensaje del usuario"},
    ]


def test_num_predict_alto_no_vacia_historial_ni_excede_max_tokens(monkeypatch):
    """num_ctx=4096 with the UI default num_predict=8192 must not trim a short history."""
    monkeypatch.setattr(clients, "_openai_models", {"mlx-test": "http://x/v1"})
    payloads = []

    def fake_post(url, json=None, **kw):
        payloads.append(json)
        return _sse_reply("ok")

    monkeypatch.setattr(clients.requests, "post", fake_post)
    messages = _short_history()
    events = list(clients.chat_stream_with_tools(
        "mlx-test", messages, use_tools=False,
        options={"num_ctx": 4096, "num_predict": 8192}))
    assert events[-1][0] == "done"
    assert not [pl for kind, pl in events if kind == "warning"]
    assert payloads[0]["messages"] == messages
    assert payloads[0]["max_tokens"] <= 4096


def test_num_predict_alto_con_historial_largo_recorta_solo_lo_necesario(monkeypatch):
    monkeypatch.setattr(clients, "_openai_models", {"mlx-test": "http://x/v1"})
    payloads = []

    def fake_post(url, json=None, **kw):
        payloads.append(json)
        return _sse_reply("ok")

    monkeypatch.setattr(clients.requests, "post", fake_post)
    messages = _long_history()
    events = list(clients.chat_stream_with_tools(
        "mlx-test", messages, use_tools=False,
        options={"num_ctx": 4096, "num_predict": 8192}))
    warnings = [pl for kind, pl in events if kind == "warning"]
    assert len(warnings) == 1 and "Recorté" in warnings[0]
    sent = payloads[0]["messages"]
    assert len(sent) > 2
    assert sent[0] == {"role": "system", "content": "sistema corto"}
    assert sent[-1]["content"] == "último mensaje del usuario"
    assert any("u5" in (m.get("content") or "") for m in sent)
    assert clients._prompt_tokens(sent, None) + clients._reserve_output_tokens(
        {"num_ctx": 4096, "num_predict": 8192}, 4096) <= 4096
    assert payloads[0]["max_tokens"] <= 4096
    _assert_no_orphan_tools(sent)


def test_turno_que_no_cabe_avisa_distinto_y_envia_igual(monkeypatch):
    monkeypatch.setattr(clients, "_openai_models", {"mlx-test": "http://x/v1"})
    payloads = []

    def fake_post(url, json=None, **kw):
        payloads.append(json)
        return _sse_reply("ok")

    monkeypatch.setattr(clients.requests, "post", fake_post)
    messages = [
        {"role": "system", "content": "sistema"},
        {"role": "user", "content": "enorme " + "x" * 40000},
    ]
    events = list(clients.chat_stream_with_tools(
        "mlx-test", messages, use_tools=False,
        options={"num_ctx": 4096, "num_predict": 8192}))
    warnings = [pl for kind, pl in events if kind == "warning"]
    assert len(warnings) == 1
    assert "no cabe" in warnings[0] and "4k" in warnings[0]
    assert events[-1][0] == "done" and events[-1][1]["reply"] == "ok"
    assert payloads and payloads[0]["max_tokens"] <= 4096


def _sse_tool_call(name, args_json="{}"):
    return _Resp(lines=[
        "data: " + _dumps({"choices": [{"delta": {"tool_calls": [{
            "index": 0, "id": "call_0", "type": "function",
            "function": {"name": name, "arguments": args_json}}]}}]}),
        "data: [DONE]",
    ])


_TOOL_SPEC = [{"type": "function", "function": {
    "name": "list_dir", "parameters": {"type": "object", "properties": {}}}}]


def test_stream_emite_un_solo_warning_por_turno(monkeypatch):
    monkeypatch.setattr(clients, "_openai_models", {"mlx-test": "http://x/v1"})
    responses = [_sse_tool_call("list_dir"), _sse_reply("listo")]
    monkeypatch.setattr(clients, "_run_tool", lambda *a, **k: "r" * 3000)

    def fake_post(url, json=None, **kw):
        return responses.pop(0)

    monkeypatch.setattr(clients.requests, "post", fake_post)
    events = list(clients._openai_stream(
        "http://x/v1", "mlx-test", _long_history(), options={
            "num_ctx": 4096, "num_predict": 512},
        specs=_TOOL_SPEC, max_rounds=3))
    warnings = [pl for kind, pl in events if kind == "warning"]
    assert len(warnings) == 1
    assert events[-1][0] == "done"


def test_call_no_streaming_emite_un_solo_warning_por_turno(monkeypatch):
    monkeypatch.setattr(clients, "_openai_models", {"mlx-test": "http://x/v1"})
    first = _Resp(body={"choices": [{"message": {
        "content": "", "tool_calls": [{"id": "call_0", "type": "function",
                                       "function": {"name": "list_dir", "arguments": "{}"}}]}}]})
    second = _Resp(body={"choices": [{"message": {"content": "listo"}}]})
    responses = [first, second]
    monkeypatch.setattr(clients, "_run_tool", lambda *a, **k: "r" * 3000)

    def fake_post(url, json=None, **kw):
        return responses.pop(0)

    monkeypatch.setattr(clients.requests, "post", fake_post)
    got = []
    reply, _, _ = clients._openai_call(
        "http://x/v1", "mlx-test", _long_history(), options={
            "num_ctx": 4096, "num_predict": 512},
        specs=_TOOL_SPEC, max_rounds=3, on_warning=got.append)
    assert reply == "listo"
    assert len(got) == 1 and "Recorté" in got[0]
