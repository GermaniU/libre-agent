"""La UI nombra el backend OpenAI-compatible por motor (MLX), no por protocolo."""
import clients
import config


def test_backend_label_infers_mlx_from_model_id(monkeypatch):
    monkeypatch.setattr(config, "BACKEND_LABEL", "")
    assert clients.backend_label("/models/Qwen3.5-4B-Uncensored-MLX-8bit") == "MLX"
    assert clients.backend_label("mlx-community/gemma") == "MLX"
    assert clients.backend_label("qwen2.5-7b-instruct-q4_k_m.gguf") == "OpenAI-compat"


def test_backend_label_env_override_wins(monkeypatch):
    monkeypatch.setattr(config, "BACKEND_LABEL", "llama.cpp")
    assert clients.backend_label("algo-MLX") == "llama.cpp"


def test_openai_models_carry_label(monkeypatch):
    monkeypatch.setattr(config, "BACKEND_LABEL", "")
    monkeypatch.setattr(config, "LLAMACPP_URL", "http://x/v1")

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [{"id": "Qwen-MLX-8bit"}, {"id": "llama.gguf"}]}

    monkeypatch.setattr(clients.requests, "get", lambda *a, **k: R())
    got = {m["name"]: m["backend"] for m in clients._list_openai_models()}
    assert got == {"Qwen-MLX-8bit": "MLX", "llama.gguf": "OpenAI-compat"}
