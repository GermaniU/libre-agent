"""A sleeping on-demand llama-server must not send DEFAULT_MODEL to ollama (404).

/models times out (3 s) while the server wakes (~40 s); the configured default model is
then trusted as served by LLAMACPP_URL. Other unknown models still are not.
"""
import clients
import config


def _setup(monkeypatch):
    monkeypatch.setattr(config, "LLAMACPP_URL", "http://llama:8095/v1")
    monkeypatch.setattr(config, "DEFAULT_MODEL", "qwen-default")
    monkeypatch.setattr(clients, "_openai_models", {})
    monkeypatch.setattr(clients, "_openai_refreshed_at", 0)
    monkeypatch.setattr(clients, "_list_openai_models", lambda: [])  # backend asleep


def test_default_con_backend_dormido_va_a_llamacpp(monkeypatch):
    _setup(monkeypatch)
    assert clients._is_openai("qwen-default") is True
    assert clients._openai_models["qwen-default"] == "http://llama:8095/v1"


def test_modelo_desconocido_no_se_asume(monkeypatch):
    _setup(monkeypatch)
    assert clients._is_openai("otro-modelo") is False


def test_sin_llamacpp_url_no_se_asume(monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setattr(config, "LLAMACPP_URL", "")
    assert clients._is_openai("qwen-default") is False
