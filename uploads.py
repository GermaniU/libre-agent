"""Composer attachments: save, classify and turn uploaded files into model input.

An upload is either *text* (text/code/MD/CSV/JSON/PDF → its extracted text is prepended to
the user's message for that one turn) or an *image* (sent to the model as OpenAI-style
multimodal content). Files live under the active profile — ``<profile>/uploads/<session>/``
(legacy: ``config.UPLOADS_DIR``) — or under the system temp dir for incognito chats, so an
ephemeral chat never leaves anything inside the profile.

Layout per upload (``<id>`` = 32 hex chars, the only handle the client ever sees):
    <root>/<session>/<id>-<safe name>   the stored file (images possibly downscaled)
    <root>/<session>/<id>.txt           extracted text (kind "text" only)
    <root>/<session>/<id>.json          metadata

Nothing here executes or interprets the files beyond text extraction / image resizing.
Optional deps degrade: no ``pypdf`` → PDFs are refused with a clear message; no ``Pillow``
→ images are kept at their original size.
"""
import base64
import glob
import io
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid

import config
import profiles

log = logging.getLogger("localagent.uploads")

ID_RE = re.compile(r"^[0-9a-f]{32}$")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
INCOGNITO_MAX_AGE = 24 * 3600  # stale incognito upload dirs are swept after this


class UploadError(Exception):
    """``status`` is the HTTP code the API answers with."""

    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


# ---------------------------------------------------------------- locations / names
def root(incognito=False):
    """Uploads root of the active profile (or legacy dir); incognito → system temp dir."""
    if incognito:
        who = profiles.current_name() or "_legacy"
        return os.path.join(tempfile.gettempdir(), "localagent-uploads", who)
    p = profiles.current()
    return p.path("uploads") if p else config.UPLOADS_DIR


def session_dirname(session):
    """Session name → one safe path component (no separators, no dots)."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(session or ""))[:60].strip("_") or "_"


def safe_name(name):
    """Basename only, no control chars / separators / leading dots; keeps the extension."""
    base = os.path.basename(str(name or "").replace("\\", "/")).strip()
    base = re.sub(r"[\x00-\x1f\x7f]", "", base)
    base = re.sub(r"[^\w.\- ()\[\]+,]", "_", base).lstrip(". ")
    if not base:
        return "archivo"
    stem, ext = os.path.splitext(base)
    return stem[:100 - len(ext[:12])] + ext[:12]


def _inside(base, path):
    base = os.path.realpath(base)
    p = os.path.realpath(path)
    return p == base or p.startswith(base + os.sep)


# ---------------------------------------------------------------- classification
def detect_image(head):
    """(mime, ext) from magic bytes, or None. The extension/content-type is never trusted."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", ".gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


def _shrink_image(data, mime):
    """Downscale to UPLOAD_IMAGE_MAX_SIDE when Pillow is available. Returns (data, mime)."""
    try:
        from PIL import Image
    except ImportError:
        return data, mime
    side = config.UPLOAD_IMAGE_MAX_SIDE
    try:
        with Image.open(io.BytesIO(data)) as im:
            if max(im.size) <= side:
                return data, mime
            im.thumbnail((side, side))
            fmt = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}.get(mime)
            if fmt is None:  # GIF (maybe animated): first frame as PNG
                fmt, mime = "PNG", "image/png"
            if fmt == "JPEG" and im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            buf = io.BytesIO()
            im.save(buf, fmt)
            return buf.getvalue(), mime
    except Exception as e:
        raise UploadError(f"La imagen no se pudo leer: {e}", 415) from e


def _pdf_text(data):
    try:
        import pypdf
    except ImportError as e:
        raise UploadError("Para adjuntar PDF instala 'pypdf' en el servidor "
                          "(pip install pypdf)", 415) from e
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        pages = [(pg.extract_text() or "").strip() for pg in reader.pages]
    except Exception as e:
        raise UploadError(f"No se pudo leer el PDF: {e}", 415) from e
    text = "\n\n".join(p for p in pages if p)
    if not text.strip():
        raise UploadError("El PDF no tiene texto extraíble (¿es un escaneo?)", 415)
    return text


def _plain_text(data):
    if b"\x00" in data[:8192]:
        raise UploadError("Tipo de archivo no soportado: solo texto, código, PDF o imágenes "
                          "(png, jpg, webp, gif)", 415)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise UploadError("Tipo de archivo no soportado: no es texto UTF-8 ni una imagen o PDF",
                          415) from e


# ---------------------------------------------------------------- save / find
def save(data, filename, session, incognito=False):
    """Validate + store one upload. Returns the public metadata dict (no server paths)."""
    if len(data) > config.UPLOAD_MAX_BYTES:
        raise UploadError(f"El archivo supera el límite de "
                          f"{config.UPLOAD_MAX_BYTES // (1024 * 1024)} MB", 413)
    if not data:
        raise UploadError("El archivo está vacío")
    name = safe_name(filename)
    ext = os.path.splitext(name)[1].lower()
    meta = {"id": uuid.uuid4().hex, "name": name, "size": len(data)}
    text = None
    img = detect_image(data[:16])
    if img:
        mime = img[0]
        data, mime = _shrink_image(data, mime)
        meta.update(kind="image", mime=mime)
    elif ext in IMAGE_EXT:
        raise UploadError(f"'{name}' no es una imagen válida (el contenido no coincide)", 415)
    elif data[:5] == b"%PDF-":
        text = _pdf_text(data)
        meta.update(kind="text", mime="application/pdf")
    elif ext == ".pdf":
        raise UploadError(f"'{name}' no es un PDF válido", 415)
    else:
        text = _plain_text(data)
        meta.update(kind="text", mime="text/plain")
    if text is not None:
        limit = config.UPLOAD_TEXT_LIMIT
        meta["chars"] = len(text)
        meta["truncated"] = len(text) > limit
        text = text[:limit]

    base = root(incognito)
    sdir = os.path.join(base, session_dirname(session))
    if not _inside(base, sdir):  # defensive: session_dirname already strips separators
        raise UploadError("Sesión inválida")
    os.makedirs(sdir, exist_ok=True)
    if incognito:
        sweep_incognito()
    stored = os.path.join(sdir, f"{meta['id']}-{name}")
    if not _inside(sdir, stored):
        raise UploadError("Nombre de archivo inválido")
    with open(stored, "wb") as f:
        f.write(data)
    if text is not None:
        with open(os.path.join(sdir, meta["id"] + ".txt"), "w", encoding="utf-8") as f:
            f.write(text)
    full = {**meta, "file": os.path.basename(stored), "incognito": bool(incognito),
            "created": time.time()}
    with open(os.path.join(sdir, meta["id"] + ".json"), "w", encoding="utf-8") as f:
        json.dump(full, f, ensure_ascii=False)
    return meta


def find(upload_id):
    """Metadata (+ internal ``path``/``dir``) of an upload of the active profile, or None."""
    if not isinstance(upload_id, str) or not ID_RE.match(upload_id):
        return None
    for base in (root(False), root(True)):
        for mpath in glob.glob(os.path.join(glob.escape(base), "*", upload_id + ".json")):
            try:
                with open(mpath, encoding="utf-8") as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                continue
            sdir = os.path.dirname(mpath)
            path = os.path.join(sdir, os.path.basename(meta.get("file", "")))
            if _inside(base, path) and os.path.isfile(path):
                return {**meta, "path": path, "dir": sdir}
    return None


def _text_of(meta):
    try:
        with open(os.path.join(meta["dir"], meta["id"] + ".txt"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _data_url(meta):
    with open(meta["path"], "rb") as f:
        return f"data:{meta['mime']};base64," + base64.b64encode(f.read()).decode("ascii")


def build_user_content(message, ids):
    """(model content, refs) for a user message with attachments.

    Text attachments become ``📎 <name>:\\n<text>`` blocks before the message; images make the
    content an OpenAI multimodal list. ``refs`` ([{id, name, kind}]) is what gets persisted
    in the session instead of the full text. Raises UploadError(404) on an unknown id.
    """
    if len(ids) > config.UPLOAD_MAX_FILES:
        raise UploadError(f"Máximo {config.UPLOAD_MAX_FILES} adjuntos por mensaje")
    blocks, images, refs = [], [], []
    for i in dict.fromkeys(ids):
        meta = find(i)
        if meta is None:
            raise UploadError(f"Adjunto no encontrado: {i}", 404)
        refs.append({"id": meta["id"], "name": meta["name"], "kind": meta["kind"]})
        if meta["kind"] == "image":
            images.append(_data_url(meta))
        else:
            body = _text_of(meta)
            if meta.get("truncated"):
                body += f"\n[… truncado: {meta.get('chars', 0) - len(body)} caracteres omitidos]"
            blocks.append(f"📎 {meta['name']}:\n{body}")
    text = "\n\n".join(blocks + [message]) if blocks else message
    if not images:
        return text, refs
    content = [{"type": "text", "text": text}]
    content += [{"type": "image_url", "image_url": {"url": u}} for u in images]
    return content, refs


# ---------------------------------------------------------------- cleanup
def purge_session(session, incognito=True):
    """Delete every upload of one session (incognito chats when they end)."""
    base = root(incognito)
    sdir = os.path.join(base, session_dirname(session))
    if _inside(base, sdir) and sdir != base and os.path.isdir(sdir):
        shutil.rmtree(sdir, ignore_errors=True)
        return True
    return False


def sweep_incognito(max_age=INCOGNITO_MAX_AGE):
    """Best-effort: drop incognito upload dirs untouched for ``max_age`` seconds."""
    base = root(True)
    now = time.time()
    try:
        entries = os.listdir(base)
    except OSError:
        return
    for n in entries:
        d = os.path.join(base, n)
        try:
            if os.path.isdir(d) and now - os.path.getmtime(d) > max_age:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            log.debug("could not sweep %s", d, exc_info=True)
