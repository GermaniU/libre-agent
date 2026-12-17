"""A sleeping on-demand llama-server must not send DEFAULT_MODEL to ollama (404).

/models times out (3 s) while the server wakes (~40 s); the configured default model is
then trusted as served by LLAMACPP_URL. Other unknown models still are not.
"""
import os
import subprocess
import sys

import pytest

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


def test_entorno_por_defecto_sin_llamacpp_url_va_a_ollama():
    """Clon solo-Ollama: sin LLAMACPP_URL en el entorno, DEFAULT_MODEL no se rutea a llama.cpp."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.exists(os.path.join(root, ".env")):
        pytest.skip(".env local presente: podría fijar LLAMACPP_URL")
    env = {k: v for k, v in os.environ.items() if k not in ("LLAMACPP_URL",)}
    env["DEFAULT_MODEL"] = "llama3.2"
    code = """
import config, clients
assert config.LLAMACPP_URL == "", repr(config.LLAMACPP_URL)
assert clients._is_openai("llama3.2") is False
seen = []
class Resp:
    status_code = 200
    def raise_for_status(self):
        pass
    def json(self):
        return {"message": {"content": "ok"}, "prompt_eval_count": 3, "eval_count": 2}
def fake_post(url, **kw):
    seen.append(url)
    return Resp()
clients.requests.post = fake_post
reply, calls, usage = clients.chat_with_tools(
    "llama3.2", [{"role": "user", "content": "hola"}], use_tools=False)
assert reply == "ok", reply
assert seen == [config.OLLAMA_URL + "/api/chat"], seen
print("OK")
"""
    out = subprocess.run([sys.executable, "-c", code], cwd=root, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == "OK", out.stderr
