"""Servidores OpenAI-compatibles (p.ej. mlx_vlm) también listan modelos de voz/embeddings:
no deben aparecer como modelos de chat en /api/models."""
import clients


class _Resp:
    def raise_for_status(self):
        pass

    def json(self):
        return {"data": [
            {"id": "/models/Qwen3.5-4B-MLX-8bit"},
            {"id": "mlx-community/whisper-large-v3-turbo"},
            {"id": "nomic-embed-text"},
        ]}


def test_openai_backend_clasifica_voz_y_embeddings(monkeypatch):
    monkeypatch.setattr(clients.config, "LLAMACPP_URL", "http://x/v1")
    monkeypatch.setattr(clients.requests, "get", lambda *a, **k: _Resp())
    kinds = {m["name"]: m["kind"] for m in clients._list_openai_models()}
    assert kinds == {
        "/models/Qwen3.5-4B-MLX-8bit": "chat",
        "mlx-community/whisper-large-v3-turbo": "audio",
        "nomic-embed-text": "embed",
    }
