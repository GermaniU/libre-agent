"""Composer attachments + dictation (spec compositor-openwebui §4, §5, §7.1).

Upload text/image, rejection by type and size, path traversal in the file name, text
attachment injected only in that turn, image → OpenAI multimodal content (and ollama's
``images``), the "model doesn't accept images" error and the /api/transcribe proxy with a
simulated STT and with the STT down (503). Everything under tmp_path; no network.
"""
import io
import json
import os
import tempfile

import pytest
import requests
from fastapi.testclient import TestClient

import agent
import api
import clients
import config
import profiles
import store
import uploads

PNG_1PX = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00"
           b"\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05"
           b"\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))  # incognito root
    os.makedirs(tmp_path / "tmp", exist_ok=True)
    os.makedirs(os.path.join(profiles.profiles_dir(), "alfa"), exist_ok=True)
    return TestClient(api.app, headers={"X-LocalAgent-Profile": "alfa"})


def _up(client, name, data, session="Chat 1", **form):
    return client.post("/api/upload", files={"file": (name, io.BytesIO(data))},
                       data={"session": session, **form})


def _udir():
    return os.path.join(profiles.profiles_dir(), "alfa", "uploads")


# ---------------------------------------------------------------- upload: text / image
def test_upload_texto_md(client):
    r = _up(client, "notas.md", "# Título\nEl código secreto es ÑANDÚ-42.".encode())
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["kind"] == "text" and meta["name"] == "notas.md"
    assert meta["chars"] == len("# Título\nEl código secreto es ÑANDÚ-42.")
    assert meta["truncated"] is False
    # stored inside <profile>/uploads/<session>/ (find() resolves in the profile context)
    with profiles.use("alfa"):
        found = uploads.find(meta["id"])
    assert found and found["path"].startswith(os.path.join(_udir(), "Chat_1") + os.sep)
    g = client.get(f"/api/upload/{meta['id']}")
    assert g.status_code == 200 and "ÑANDÚ-42" in g.text
    assert g.headers["content-type"].startswith("text/plain")  # never served as HTML/JS
    assert g.headers["x-content-type-options"] == "nosniff"


def test_upload_texto_trunca(client, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_TEXT_LIMIT", 10)
    meta = _up(client, "largo.txt", b"x" * 50).json()
    assert meta["chars"] == 50 and meta["truncated"] is True


def test_upload_imagen_png(client):
    r = _up(client, "punto.png", PNG_1PX)
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["kind"] == "image"
    g = client.get(f"/api/upload/{meta['id']}")
    assert g.status_code == 200 and g.headers["content-type"] == "image/png"
    assert g.content == PNG_1PX


def test_upload_imagen_grande_se_reescala(client, monkeypatch):
    PIL = pytest.importorskip("PIL.Image")
    monkeypatch.setattr(config, "UPLOAD_IMAGE_MAX_SIDE", 64)
    buf = io.BytesIO()
    PIL.new("RGB", (300, 120), (200, 30, 30)).save(buf, "JPEG")
    meta = _up(client, "foto.jpg", buf.getvalue()).json()
    assert meta["kind"] == "image"
    g = client.get(f"/api/upload/{meta['id']}")
    assert max(PIL.open(io.BytesIO(g.content)).size) == 64


# ---------------------------------------------------------------- rejections
def test_rechazo_por_tipo_binario(client):
    r = _up(client, "programa.bin", b"\x00\x01\x02\xff\xfe" * 100)
    assert r.status_code == 415 and "no soportado" in r.json()["detail"]


def test_rechazo_extension_de_imagen_con_contenido_falso(client):
    r = _up(client, "falsa.png", b"<script>alert(1)</script>")
    assert r.status_code == 415 and "no es una imagen" in r.json()["detail"]


def test_rechazo_pdf_falso(client):
    assert _up(client, "doc.pdf", b"hola, no soy un pdf").status_code == 415


def test_rechazo_por_tamano(client, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_MAX_BYTES", 100)
    r = _up(client, "grande.txt", b"a" * 101)
    assert r.status_code == 413 and "límite" in r.json()["detail"]
    assert _up(client, "justo.txt", b"a" * 100).status_code == 200


def test_rechazo_vacio(client):
    assert _up(client, "vacio.txt", b"").status_code == 400


# ---------------------------------------------------------------- path traversal
@pytest.mark.parametrize("evil", ["../../../etc/passwd.md", "..\\..\\x.md", "/etc/hosts.md",
                                  "....//....//a.md", ".htaccess"])
def test_path_traversal_en_nombre(client, evil):
    r = _up(client, evil, b"contenido", session="../../fuera")
    assert r.status_code == 200, r.text
    meta = r.json()
    assert "/" not in meta["name"] and "\\" not in meta["name"]
    assert not meta["name"].startswith(".")
    with profiles.use("alfa"):
        found = uploads.find(meta["id"])
    real = os.path.realpath(found["path"])
    assert real.startswith(os.path.realpath(_udir()) + os.sep)


def test_id_invalido_o_traversal_en_get(client):
    assert client.get("/api/upload/..secreto").status_code == 404
    assert client.get("/api/upload/" + "0" * 32).status_code == 404
    with profiles.use("alfa"):
        for bad in ("../../etc/passwd", "*", "../" + "0" * 32, "0" * 31 + "/"):
            assert uploads.find(bad) is None


def test_adjuntos_aislados_por_perfil(client):
    os.makedirs(os.path.join(profiles.profiles_dir(), "beta"), exist_ok=True)
    meta = _up(client, "a.txt", b"privado de alfa").json()
    r = client.get(f"/api/upload/{meta['id']}", headers={"X-LocalAgent-Profile": "beta"})
    assert r.status_code == 404
    # the SPA's <img> can't send headers: ?profile= works too
    assert client.get(f"/api/upload/{meta['id']}?profile=alfa",
                      headers={"X-LocalAgent-Profile": ""}).status_code == 200


def test_borrar_sesion_purga_sus_adjuntos(client):
    _up(client, "a.txt", b"privado", session="Chat 1")
    sdir = os.path.join(_udir(), "Chat_1")
    assert os.path.isdir(sdir)
    assert client.delete("/api/sessions/Chat 1").status_code == 200
    assert not os.path.exists(sdir)


def test_borrar_todas_purga_adjuntos_de_las_sesiones_borradas(client):
    _up(client, "a.txt", b"uno", session="S1")
    _up(client, "b.txt", b"dos", session="S2")
    _up(client, "t.txt", b"tres", session="TG")
    with profiles.use("alfa"):
        store.save_session("S1", {"messages": [], "channel": "web"})
        store.save_session("S2", {"messages": [], "channel": "web"})
        store.save_session("TG", {"messages": [], "channel": "telegram"})
    r = client.delete("/api/sessions", params={"channel": "web"})
    assert r.status_code == 200 and r.json()["deleted"] == 2
    assert not os.path.exists(os.path.join(_udir(), "S1"))
    assert not os.path.exists(os.path.join(_udir(), "S2"))
    assert os.path.isdir(os.path.join(_udir(), "TG"))


def test_incognito_va_a_tmp_y_se_purga(client, tmp_path):
    meta = _up(client, "x.txt", b"efimero", session="Incógnito 1", incognito="true").json()
    with profiles.use("alfa"):
        found = uploads.find(meta["id"])
    assert found["path"].startswith(str(tmp_path / "tmp"))
    assert not os.path.isdir(_udir())  # nothing inside the profile
    assert client.delete("/api/uploads/Incógnito 1").json()["deleted"] is True
    assert client.get(f"/api/upload/{meta['id']}").status_code == 404


# ---------------------------------------------------------------- chat integration
def _chat_capture(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "StreamingResponse", lambda gen, media_type=None: gen)
    monkeypatch.setattr(agent, "load_soul", lambda: "soul")
    captured = []

    def fake_stream(model, messages, **kw):
        captured.append([dict(m) for m in messages])
        yield ("token", "ok")
        yield ("done", {"reply": "ok", "calls": [], "usage": {"total": 1}})

    monkeypatch.setattr(agent.clients, "chat_stream_with_tools", fake_stream)
    monkeypatch.setattr(agent.memory, "recall", lambda *a, **k: [])
    monkeypatch.setattr(agent, "finalize", lambda *a, **k: ([], {}))
    return captured


def _run_chat(**kw):
    with profiles.use("alfa"):
        return [json.loads(line) for line in api.chat(api.ChatRequest(model="m", **kw))]


def test_adjunto_texto_solo_en_ese_turno(client, monkeypatch, tmp_path):
    captured = _chat_capture(monkeypatch, tmp_path)
    meta = _up(client, "notas.md", b"El codigo secreto es ZETA-9.").json()

    ev = _run_chat(session="s", message="¿Cuál es el código?", attachments=[meta["id"]])
    assert ev[-1]["type"] == "done"
    user = captured[0][-1]
    assert user["role"] == "user"
    assert user["content"].startswith("📎 notas.md:\nEl codigo secreto es ZETA-9.")
    assert user["content"].endswith("¿Cuál es el código?")

    with profiles.use("alfa"):
        sess = store.load_session("s")
    # the session keeps the reference, not the text
    assert sess["messages"][0] == {"role": "user", "content": "¿Cuál es el código?",
                                   "attachments": [{"id": meta["id"], "name": "notas.md",
                                                    "kind": "text"}]}

    _run_chat(session="s", message="¿y ahora?")
    second = captured[1]
    assert all("ZETA-9" not in str(m["content"]) for m in second)  # not re-injected
    assert second[-1]["content"] == "¿y ahora?"


def test_request_con_imagen_arma_content_multimodal(client, monkeypatch, tmp_path):
    captured = _chat_capture(monkeypatch, tmp_path)
    img = _up(client, "punto.png", PNG_1PX).json()
    txt = _up(client, "ctx.txt", b"contexto extra").json()
    _run_chat(session="s", message="Describe la imagen", attachments=[img["id"], txt["id"]])
    content = captured[0][-1]["content"]
    assert isinstance(content, list)
    assert content[0]["type"] == "text"
    assert "📎 ctx.txt:\ncontexto extra" in content[0]["text"]
    assert content[0]["text"].endswith("Describe la imagen")
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,iVBOR")


def test_sin_adjuntos_el_turno_es_identico(client, monkeypatch, tmp_path):
    captured = _chat_capture(monkeypatch, tmp_path)
    _run_chat(session="s", message="hola")
    assert captured[0][-1] == {"role": "user", "content": "hola"}
    with profiles.use("alfa"):
        assert store.load_session("s")["messages"][0] == {"role": "user", "content": "hola"}


def test_adjunto_desconocido_o_demasiados(client, monkeypatch, tmp_path):
    _chat_capture(monkeypatch, tmp_path)
    with pytest.raises(api.HTTPException) as e:
        _run_chat(session="s", message="x", attachments=["f" * 32])
    assert e.value.status_code == 404
    ids = [_up(client, f"{i}.txt", b"a").json()["id"] for i in range(config.UPLOAD_MAX_FILES + 1)]
    with pytest.raises(api.HTTPException) as e:
        _run_chat(session="s", message="x", attachments=ids)
    assert e.value.status_code == 400


# ---------------------------------------------------------------- clients: backends
def test_ollama_recibe_images_nativas():
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": [
                {"type": "text", "text": "describe"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]}]
    out = clients._ollama_messages(msgs)
    assert out[0] is msgs[0]  # plain messages untouched
    assert out[1] == {"role": "user", "content": "describe", "images": ["QUJD"]}


def test_openai_pasa_el_content_multimodal_tal_cual():
    content = [{"type": "text", "text": "t"},
               {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]
    p = clients._openai_payload("m", [{"role": "user", "content": content}], 0.4, None)
    assert p["messages"][0]["content"] == content


class _Resp:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def iter_lines(self):
        return iter(())


def test_modelo_sin_vision_da_error_claro(monkeypatch):
    monkeypatch.setattr(clients.requests, "post", lambda *a, **k: _Resp(400, "bad input"))
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "t"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]}]
    with pytest.raises(RuntimeError, match="no acepta imágenes"):
        list(clients._openai_stream("http://x", "m", msgs))
    # without images the original HTTP error is untouched
    with pytest.raises(requests.HTTPError):
        list(clients._openai_stream("http://x", "m", [{"role": "user", "content": "t"}]))


class _SSE(_Resp):
    def __init__(self, lines):
        super().__init__(200)
        self._lines = lines

    def iter_lines(self):
        return iter(self._lines)


def test_error_dentro_del_stream_200_no_queda_en_respuesta_vacia(monkeypatch):
    """mlx_vlm with a text-only checkpoint answers 200 + an error event: it must surface."""
    img = [{"role": "user", "content": [
        {"type": "text", "text": "t"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}]}]
    err = b'data: {"error": {"message": "\'NoneType\' object has no attribute \'patch_embed\'"}}'
    monkeypatch.setattr(clients.requests, "post", lambda *a, **k: _SSE([err]))
    with pytest.raises(RuntimeError, match="no acepta imágenes.*patch_embed"):
        list(clients._openai_stream("http://x", "m", img))
    # plain JSON error body (no SSE at all), text-only request
    monkeypatch.setattr(clients.requests, "post",
                        lambda *a, **k: _SSE([b'{"error": "boom"}']))
    with pytest.raises(RuntimeError, match="Backend OpenAI-compatible: boom"):
        list(clients._openai_stream("http://x", "m", [{"role": "user", "content": "t"}]))


def test_ctx_estimate_no_cuenta_el_base64():
    big = "data:image/png;base64," + "A" * 400_000
    msgs = [{"role": "user", "content": [{"type": "text", "text": "hola"},
                                         {"type": "image_url", "image_url": {"url": big}}]}]
    assert clients._ctx_estimate(msgs, 0) < 2000


# ---------------------------------------------------------------- /api/transcribe
def test_transcribe_proxy_con_stt_simulado(client, monkeypatch):
    seen = {}

    class R:
        status_code = 200
        text = ""

        @staticmethod
        def json():
            return {"text": " hola esto es una prueba "}

    def fake_post(url, data=None, files=None, timeout=None):
        seen.update(url=url, data=data, file=files["file"])
        return R()

    monkeypatch.setattr(api.requests, "post", fake_post)
    monkeypatch.setattr(config, "STT_URL", "http://stt.local/v1/audio/transcriptions")
    r = client.post("/api/transcribe", files={"file": ("voz.webm", io.BytesIO(b"OGGdata"),
                                                      "audio/webm")})
    assert r.status_code == 200 and r.json() == {"text": "hola esto es una prueba"}
    assert seen["url"] == "http://stt.local/v1/audio/transcriptions"
    assert seen["data"]["language"] == config.STT_LANGUAGE
    assert seen["file"][0] == "voz.webm" and seen["file"][1] == b"OGGdata"


def test_transcribe_stt_caido_503(client, monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(api.requests, "post", down)
    r = client.post("/api/transcribe", files={"file": ("v.webm", io.BytesIO(b"x"))})
    assert r.status_code == 503 and "no responde" in r.json()["detail"]


def test_transcribe_stt_sin_configurar_503(client, monkeypatch):
    monkeypatch.setattr(config, "STT_URL", "")
    r = client.post("/api/transcribe", files={"file": ("v.webm", io.BytesIO(b"x"))})
    assert r.status_code == 503
