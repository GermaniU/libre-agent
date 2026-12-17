"""Local tools that the model can execute via ollama's tool calling.

Each tool ALWAYS returns a string (what the model sees as the result).
"""
import json
import logging
import os
import re

import requests

import clients
import config
import prompts

log = logging.getLogger("localagent.tools")

UA = {"User-Agent": "Mozilla/5.0 (LocalAgent; +local)"}


# ---------------------------------------------------------------- impls
def web_search(query, max_results=5):
    """Search DuckDuckGo and return title, URL and snippet of each hit.

    DuckDuckGo usually rate-limits scraping, so we retry with backoff
    and return a clear message if it fails (instead of breaking the chat).
    """
    import time

    from ddgs import DDGS
    last_err = None
    for attempt in range(3):
        try:
            rows = list(DDGS().text(query, max_results=int(max_results)))
            if not rows:
                return "Sin resultados."
            out = []
            for r in rows:
                out.append(f"- {r.get('title', '?')}\n  {r.get('href', '')}\n  {r.get('body', '')}")
            return "\n".join(out)
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    return (f"web_search no disponible ahora (DuckDuckGo rate-limita el scraping): {last_err}. "
            "Responde con tu conocimiento o prueba de nuevo en un momento.")


def web_fetch(url, max_chars=5000):
    """Download a page and return its plain text (without HTML)."""
    from bs4 import BeautifulSoup
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for t in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        t.decompose()
    text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n")).strip()
    return text[: int(max_chars)] or "(página vacía)"


NO_VAULT = "Error: este perfil no tiene vault configurado (vault_dir / VAULT_DIR vacío)."


def _vault_root():
    """Configured vault dir, or None when there is none (empty VAULT_DIR = no vault).

    Never fall back to '' — os.path.realpath('') is the process cwd, which would silently
    expose the server's own folder as if it were the vault.
    """
    root = (config.VAULT_DIR or "").strip()
    return root or None


def vault_pull():
    """git pull of the physical vault (from WSL, which is the side that merges well)."""
    import subprocess
    if not _vault_root():
        return NO_VAULT
    if config.VAULT_ALLOW:
        return "Error: vault_pull no está disponible con VAULT_ALLOW."
    r = subprocess.run(["git", "-C", config.VAULT_DIR, "pull", "--no-rebase"],
                       capture_output=True, text=True, timeout=120)
    out = (r.stdout + r.stderr).strip()
    return out[:1500] or "pull sin salida"


def _allow_norm(allow):
    return [str(a).strip().strip("/").replace("\\", "/") for a in (allow or [])]


def _allow_matches(path, allow_norm):
    """True si un path vault-relativo cae dentro de VAULT_ALLOW.

    Entrada de archivo: coincidencia exacta. Entrada de carpeta: prefijo con
    frontera en '/', así 'Notas' NO habilita 'Notas Privadas/x.md'.
    """
    p = str(path).strip().strip("/").replace("\\", "/")
    for a in allow_norm:
        if p == a:
            return True
        if p.startswith(a.rstrip("/") + "/"):
            return True
    return False


def vault_recent(days=7):
    """What was worked on recently: vault notes modified in the last N days.

    Uses git (log + status) instead of os.walk over /mnt/c: the Windows FS from WSL
    is extremely slow with 1000+ files; git resolves the same thing instantly and captures both
    recent commits and uncommitted changes. Con VAULT_ALLOW el resultado se FILTRA al
    ámbito (nada fuera del allowlist se lista) en vez de rechazarse.
    """
    import datetime
    import os
    import subprocess
    if not _vault_root():
        return NO_VAULT
    allow_norm = _allow_norm(config.VAULT_ALLOW)
    days = int(days)
    root = config.VAULT_DIR
    recent = set()
    try:
        log = subprocess.run(
            ["git", "-C", root, "-c", "core.quotepath=false", "log",
             f"--since={days} days ago", "--name-only", "--pretty=format:", "--", "*.md"],
            capture_output=True, text=True, timeout=30).stdout
        for line in log.splitlines():
            line = line.strip().strip('"')
            if line.endswith(".md"):
                recent.add(line)
        status = subprocess.run(
            ["git", "-C", root, "-c", "core.quotepath=false", "status", "--porcelain"],
            capture_output=True, text=True, timeout=30).stdout
        for line in status.splitlines():
            p = line[3:].strip().strip('"')
            if p.endswith(".md"):
                recent.add(p)
    except Exception as e:
        return f"vault_recent: no pude consultar git ({e}). ¿El vault es un repo git en {root}?"
    # Con VAULT_ALLOW: filtrar al ámbito; nada fuera del allowlist se lista.
    hidden = 0
    if allow_norm:
        before = len(recent)
        recent = {p for p in recent if _allow_matches(p, allow_norm)}
        hidden = before - len(recent)
    # daily notes go by filename (date), which is more reliable than mtime
    dailies = []
    daily_ok = config.VAULT_DAILY_DIR and (
        not allow_norm or _allow_matches(config.VAULT_DAILY_DIR, allow_norm))
    if daily_ok:
        today = datetime.date.today()
        for i in range(days):
            d = today - datetime.timedelta(days=i)
            p = os.path.join(root, config.VAULT_DAILY_DIR, f"{d.isoformat()}.md")
            if os.path.exists(p):
                with open(p, encoding="utf-8", errors="replace") as f:
                    dailies.append(f"### Daily {d.isoformat()}\n{f.read()[:2500]}")
    scope = " en tu ámbito" + (f" ({hidden} fuera)" if hidden else "") if allow_norm else ""
    out = f"Notas modificadas en los últimos {days} días ({len(recent)}{scope}):\n"
    out += "\n".join(f"- {p}" for p in sorted(recent)[:40]) or "(ninguna — quizás falte vault_pull)"
    if dailies:
        out += "\n\n" + "\n\n".join(dailies)
    return out[:12000]


def _in_vault(path):
    """Resolve `path` inside VAULT_DIR and validate that it does not escape (anti traversal).

    Returns (absolute_path, None) if valid, or (None, error_message) if not.
    """
    import os
    base = _vault_root()
    if not base:
        return None, NO_VAULT
    root = os.path.realpath(base)
    full = os.path.realpath(os.path.join(root, path or ""))
    if full != root and not full.startswith(root + os.sep):
        return None, "Error: ruta fuera del vault."
    if config.VAULT_ALLOW:
        allowed = [os.path.realpath(os.path.join(root, a)) for a in config.VAULT_ALLOW]
        if not any(full == a or full.startswith(a + os.sep) for a in allowed):
            return None, ("Error: carpeta no permitida. Solo puedes leer: "
                          + ", ".join(config.VAULT_ALLOW))
    return full, None


def memory_add(content, target="memory"):
    """Save one entry in the Hermes-style profile memory (MEMORY.md or USER.md)."""
    import memory
    import profile_files
    if not memory.is_file_backend():
        return "Error: memory_add solo funciona con MEMORY_BACKEND=file."
    ok, msg = profile_files.add_entry(content, target or "memory")
    return msg if ok else f"No guardado: {msg}"


def vault_read(path, offset=0, max_chars=7000):
    """Read a note from the physical vault by relative path (e.g.: 'Daily Notes/2026-07-10.md').

    Long notes are paged: returns ``max_chars`` starting at ``offset`` plus a footer telling the
    model how to continue, so books are fully reachable instead of silently truncated.
    """
    import os
    p, err = _in_vault(path)
    if err:
        return err
    if not os.path.exists(p):
        return f"No existe: {path}"
    if os.path.isdir(p):
        return f"Es una carpeta, usa vault_list_dir: {path}"
    with open(p, encoding="utf-8", errors="replace") as f:
        text = f.read()
    offset = max(0, int(offset or 0))
    max_chars = max(500, min(int(max_chars or 7000), 7000))
    if offset == 0 and len(text) <= max_chars:
        return text
    chunk = text[offset:offset + max_chars]
    end = offset + len(chunk)
    footer = f"\n\n[vault_read: caracteres {offset}-{end} de {len(text)}"
    if end < len(text):
        footer += f"; continúa con offset={end}, o usa vault_find para ir directo a un pasaje"
    return chunk + footer + "]"


def _fold(s):
    """Lowercase + strip accents, for accent-insensitive matching."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s.lower())
                   if unicodedata.category(c) != "Mn")


def vault_find(path, query, max_hits=4):
    """Find passages inside ONE vault note: a numbered chapter ('cap 33', 'capítulo 33',
    'chapter 3', '33') or the paragraphs that best match the query words."""
    import os
    import re as _re
    p, err = _in_vault(path)
    if err:
        return err
    if not os.path.isfile(p):
        return f"No existe: {path}"
    with open(p, encoding="utf-8", errors="replace") as f:
        text = f.read()
    paras = [x.strip() for x in _re.split(r"\n\s*\n", text) if x.strip()]
    q = (query or "").strip()
    fq = _fold(q)
    m = (_re.fullmatch(r"\s*(\d{1,3})\s*", fq)
         or _re.search(r"\b(?:cap(?:itulo)?\.?|chapter|ch\.)\s*(\d{1,3})\b", fq))
    if m:
        n = m.group(1)
        start = next((i for i, x in enumerate(paras) if _re.match(rf"{n}\.\s", x)), None)
        if start is None:
            start = next((i for i, x in enumerate(paras)
                          if _re.match(rf"#*\s*(chapter|cap[ií]tulo)\s+{n}\b", _fold(x))), None)
        if start is None:
            return f"No encontré el capítulo {n} en {path}."
        out = [paras[start]]
        for x in paras[start + 1:]:
            if _re.match(r"\d{1,3}\.\s", x) or _re.match(r"#", x):
                break
            out.append(x)
        body = "\n\n".join(out)
        return f"[{path} · capítulo {n}]\n{body[:7000]}"
    words = [w for w in _re.findall(r"\w+", _fold(q)) if len(w) > 2]
    if not words:
        return "Error: la búsqueda necesita al menos una palabra de 3 letras o un número de capítulo."
    scored = []
    for i, x in enumerate(paras):
        fx = _fold(x)
        score = sum(fx.count(w) for w in words) + (3 if _fold(q) in fx else 0)
        if score:
            scored.append((score, i))
    if not scored:
        return f"Sin coincidencias para «{q}» en {path}."
    hits = sorted(scored, key=lambda t: (-t[0], t[1]))[:max(1, min(int(max_hits or 4), 8))]
    parts = [f"[{path} · párrafo {i + 1}/{len(paras)}]\n{paras[i][:1800]}"
             for _, i in sorted(hits, key=lambda t: t[1])]
    return "\n\n---\n\n".join(parts)


def vault_list_dir(path=""):
    """List the contents of a vault folder (to browse its structure by name, e.g.
    when a semantic vault_search is unavailable or comes up empty)."""
    import os
    full, err = _in_vault(path)
    if err:
        return err
    if not os.path.isdir(full):
        return f"No es una carpeta del vault: {path or '(raíz)'}"
    entries = sorted(os.listdir(full))
    if not entries:
        return "(carpeta vacía)"
    return "\n".join(f"{'📁' if os.path.isdir(os.path.join(full, e)) else '📄'} {e}"
                     for e in entries)


# Directorio de las páginas generadas por write_html; se crea on demand: un checkout/worktree
# fresco no trae static/ (su contenido está gitignored) y open(path,'w') fallaba con Errno 2.
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def write_html(filename, content, title=""):
    """Save an HTML page in static/ and return the URLs to open it."""
    import socket
    name = re.sub(r"[^a-zA-Z0-9_-]", "-", os.path.splitext(filename)[0]).strip("-") or "pagina"
    os.makedirs(STATIC_DIR, exist_ok=True)
    path = os.path.join(STATIC_DIR, f"{name}.html")
    html = content
    if "<html" not in html.lower():
        html = (
            "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{title or name}</title></head><body>\n{content}\n</body></html>"
        )
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        log.debug("could not resolve LAN IP for write_html", exc_info=True)
        ip = "localhost"
    # The SPA (api.py) serves static/ at the root path; PORT is the SPA port (default 8585).
    port = os.getenv("PORT", "8585")
    return (f"Página guardada en static/{name}.html. "
            f"Ábrela en http://localhost:{port}/{name}.html "
            f"(desde otra máquina de la LAN: http://{ip}:{port}/{name}.html)")


def vault_search(query, limit=6):
    """Search passages in the vault (corpus/Qdrant) and return them cited."""
    if config.VAULT_ALLOW:
        return ("Error: vault_search no está disponible con VAULT_ALLOW (el corpus no filtra por "
                "carpeta). Usa vault_list_dir y vault_read.")
    try:
        hits = clients.corpus_search(query, limit=int(limit))
    except requests.exceptions.RequestException:
        return (f"vault_search no disponible (CORPUS_URL {config.CORPUS_URL} no responde o "
                "devolvió error). Prueba vault_list_dir para explorar carpetas o vault_recent "
                "para lo reciente.")
    if not hits:
        return "Sin pasajes relevantes en el vault."
    return clients.build_rag_context(hits)


def use_skill(name):
    """Load a skill's procedure (by name) to follow it step by step."""
    import skills
    body = skills.load_skill(name)
    if not body:
        avail = ", ".join(n for n, _ in skills.list_skills()) or "(ninguna)"
        return f"No existe la skill '{name}'. Disponibles: {avail}"
    return f"PROCEDIMIENTO de la skill '{name}' — síguelo paso a paso con las tools:\n\n{body}"


# ---------------------------------------------------------------- filesystem (workspace)
def _in_workspace(path):
    """Resolve `path` inside WORKSPACE_DIR and validate that it does not escape (anti traversal).

    Returns (absolute_path, None) if valid, or (None, error_message) if not.
    """
    import os
    root = os.path.realpath(config.WORKSPACE_DIR)
    full = os.path.realpath(os.path.join(root, path))
    if full != root and not full.startswith(root + os.sep):
        return None, f"Error: ruta fuera del workspace ({config.WORKSPACE_DIR})."
    return full, None


def ensure_workspace():
    """Ensure WORKSPACE_DIR exists on disk; returns (realpath, None) or (None, error)."""
    import os
    root = os.path.realpath(config.WORKSPACE_DIR)
    try:
        os.makedirs(root, exist_ok=True)
        return root, None
    except OSError as e:
        return None, f"Error: no se pudo preparar el workspace ({config.WORKSPACE_DIR}): {e}"


def make_dir(path):
    """Create a folder (and its parents) inside WORKSPACE_DIR."""
    import os
    full, err = _in_workspace(path)
    if err:
        return err
    try:
        os.makedirs(full, exist_ok=True)
    except OSError as e:
        return f"Error creando carpeta {path}: {e}"
    return f"Carpeta lista: {full}"


def write_file(path, content):
    """Write a text file inside WORKSPACE_DIR, creating parent folders if missing."""
    import os
    full, err = _in_workspace(path)
    if err:
        return err
    try:
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(content)
    except OSError as e:
        return f"Error escribiendo {path}: {e}"
    return f"Archivo escrito ({len(content)} chars): {full}"


def list_dir(path="."):
    """List the contents of a workspace folder (to see what's there before writing)."""
    import os
    full, err = _in_workspace(path)
    if err:
        return err
    if (path or ".") in ("", ".") and not os.path.exists(full):
        _, werr = ensure_workspace()
        if werr:
            return werr
    if not os.path.isdir(full):
        return f"No es una carpeta: {full}"
    entries = sorted(os.listdir(full))
    if not entries:
        return "(carpeta vacía)"
    return "\n".join(f"{'📁' if os.path.isdir(os.path.join(full, e)) else '📄'} {e}"
                     for e in entries)


def read_file(path, max_chars=10000):
    """Read a text file inside the workspace and return its content (truncated).

    The read-only counterpart of write_file: lets the model inspect what it (or the
    user) wrote before overwriting or modifying it. Confined to WORKSPACE_DIR via
    _in_workspace (same anti-traversal guard as the other filesystem tools).
    """
    import os
    full, err = _in_workspace(path)
    if err:
        return err
    if not os.path.exists(full):
        return f"No existe: {path}"
    if os.path.isdir(full):
        return f"Es una carpeta, no un archivo: {path}"
    try:
        with open(full, encoding="utf-8", errors="replace") as f:
            content = f.read()
    except Exception as e:
        return f"Error leyendo {path}: {e}"
    return content[: int(max_chars)] or "(archivo vacío)"


def edit_file(path, old, new, replace_all=False):
    """Replace an exact snippet of a workspace file (instead of rewriting it whole).

    ``old`` must appear exactly once unless ``replace_all`` is set: an ambiguous match
    is refused rather than guessed, so the model widens the snippet and retries.
    Confined to WORKSPACE_DIR via _in_workspace, like the other filesystem tools.
    """
    import os
    full, err = _in_workspace(path)
    if err:
        return err
    if not os.path.isfile(full):
        return f"No existe el archivo: {path}"
    if not old:
        return "Error: `old` vacío. Para crear o reescribir un archivo entero usa write_file."
    # models sometimes send booleans as strings; bool("false") would be True
    replace_all = str(replace_all).strip().lower() in ("true", "1", "yes", "si", "sí")
    # strict decode: errors="replace" would silently corrupt non-UTF-8 bytes on write-back
    try:
        with open(full, encoding="utf-8") as f:
            content = f.read()
    except UnicodeDecodeError:
        return f"Error: {path} no es texto UTF-8; edit_file no lo modifica."
    count = content.count(old)
    if count == 0:
        return (f"Error: el fragmento `old` no aparece en {path}. Léelo con read_file y "
                "copia el texto exacto (espacios e indentación incluidos).")
    if count > 1 and not replace_all:
        return (f"Error: el fragmento `old` aparece {count} veces en {path}. Incluye más "
                "contexto para que sea único, o usa replace_all=true.")
    with open(full, "w", encoding="utf-8") as f:
        f.write(content.replace(old, new))
    return f"Archivo editado ({count} reemplazo{'s' if count > 1 else ''}): {full}"


# clearly destructive patterns → always blocked (defense, not exhaustive)
_BLOCKED_CMD = re.compile(
    r"\brm\s+-rf?\s+(/|~|\$HOME|\*)"          # rm -rf of root/home/everything
    r"|\bmkfs|\bdd\s+if=|\bshred\b"            # disk formatting / wiping
    r"|>\s*/dev/(sd|nvme|null/)"               # writing to devices
    r"|:\(\)\s*\{.*\};:"                       # fork bomb
    r"|\b(shutdown|reboot|halt|poweroff)\b"    # power off the machine
    r"|\bchmod\s+-R\s+777\s+/"                 # open root permissions
    r"|\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(sh|bash|zsh)\b"  # pipe to shell
    r"|\bsudo\s+rm\b",
    re.I,
)


def run_cmd(command, timeout=60):
    """Execute a shell command inside the workspace (C:\\Sites) and return its output.

    Safeguards: blocks clearly destructive patterns, runs confined to WORKSPACE_DIR,
    and cuts off after `timeout` seconds. Intended for dev tasks (pip, python, git, ls…).
    """
    import subprocess
    cmd = (command or "").strip()
    if not cmd:
        return "Error: comando vacío."
    if _BLOCKED_CMD.search(cmd):
        return ("BLOQUEADO: el comando coincide con un patrón destructivo y no se ejecuta. "
                "Si es legítimo, reformúlalo o córrelo tú a mano.")
    _, err = ensure_workspace()
    if err:
        return err
    try:
        r = subprocess.run(cmd, shell=True, cwd=config.WORKSPACE_DIR,
                           capture_output=True, text=True, timeout=int(timeout))
    except subprocess.TimeoutExpired:
        return f"Timeout: el comando superó {timeout}s y se cortó."
    except Exception as e:
        return f"Error ejecutando: {e}"
    out = (r.stdout or "")
    if r.stderr:
        out += ("\n[stderr]\n" + r.stderr)
    out = out.strip() or "(sin salida)"
    return f"[exit {r.returncode}] (cwd={config.WORKSPACE_DIR})\n{out[:4000]}"


def get_current_datetime():
    """Return the current local date, time, and timezone."""
    from datetime import datetime

    now = datetime.now().astimezone()
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
             "septiembre", "octubre", "noviembre", "diciembre"]
    # Spell out weekday and month: small models miscompute the weekday from bare ISO.
    return (f"{now.isoformat(timespec='seconds')} — {dias[now.weekday()]} {now.day} de "
            f"{meses[now.month - 1]} de {now.year}, {now:%H:%M} (UTC{now:%z})")


# ---------------------------------------------------------------- specs
# Tool schemas: shapes live here (code), human descriptions live in prompts/tools.es.json.
# Each entry: (name, {param: type}, [required params]).
_TOOL_SCHEMAS = [
    ("get_current_datetime", {}, []),
    ("web_search", {"query": "string", "max_results": "integer"}, ["query"]),
    ("web_fetch", {"url": "string", "max_chars": "integer"}, ["url"]),
    ("vault_pull", {}, []),
    ("vault_recent", {"days": "integer"}, []),
    ("vault_read", {"path": "string", "offset": "integer", "max_chars": "integer"}, ["path"]),
    ("vault_find", {"path": "string", "query": "string", "max_hits": "integer"}, ["path", "query"]),
    ("vault_list_dir", {"path": "string"}, []),
    ("write_html", {"filename": "string", "content": "string", "title": "string"},
     ["filename", "content"]),
    ("vault_search", {"query": "string", "limit": "integer"}, ["query"]),
    ("make_dir", {"path": "string"}, ["path"]),
    ("write_file", {"path": "string", "content": "string"}, ["path", "content"]),
    ("read_file", {"path": "string", "max_chars": "integer"}, ["path"]),
    ("edit_file", {"path": "string", "old": "string", "new": "string", "replace_all": "boolean"},
     ["path", "old", "new"]),
    ("list_dir", {"path": "string"}, []),
    ("run_cmd", {"command": "string", "timeout": "integer"}, ["command"]),
    ("use_skill", {"name": "string"}, ["name"]),
    ("memory_add", {"content": "string", "target": "string"}, ["content"]),
]

# Descriptions are externalized (kept in Spanish, the product language) so the code
# stays language-agnostic. If the file is missing, tools still work (empty descriptions).
_DESCRIPTIONS = json.loads(prompts.load("tools.es.json", "{}"))


def _build_specs():
    specs = []
    for name, params, required in _TOOL_SCHEMAS:
        if name == "memory_add" and config.MEMORY_BACKEND != "file":
            continue  # only meaningful with the Hermes-style file memory
        info = _DESCRIPTIONS.get(name, {})
        param_desc = info.get("params", {})
        props = {p: {"type": t, "description": param_desc.get(p, "")} for p, t in params.items()}
        parameters = {"type": "object", "properties": props}
        if required:
            parameters["required"] = required
        specs.append({"type": "function", "function": {
            "name": name,
            "description": info.get("description", ""),
            "parameters": parameters,
        }})
    return specs


SPECS = _build_specs()

TOOL_GROUPS = {
    "web": {"web_search", "web_fetch", "get_current_datetime"},
    "vault": {"vault_pull", "vault_recent", "vault_read", "vault_list_dir", "vault_search",
              "vault_find"},
    "html": {"write_html"},
    "workspace": {"make_dir", "write_file", "read_file", "edit_file", "list_dir", "run_cmd"},
    "skills": {"use_skill"},
    "memory": {"memory_add"},
}


def _hard_allowed(name):
    """Server-side allowlist (config.TOOLS_ALLOWED); the request can only narrow it."""
    return config.TOOLS_ALLOWED is None or name in config.TOOLS_ALLOWED


def _current_specs():
    """SPECS for the active profile: rebuilt when a profile is active (memory_add depends on
    its memory backend), the import-time SPECS otherwise (legacy)."""
    import profiles
    return _build_specs() if profiles.current() else SPECS


def specs_for(groups=None):
    """Return tool specs filtered by group names, or all ``SPECS`` when ``groups`` is None."""
    specs = _current_specs()
    if groups is None:
        return [s for s in specs if _hard_allowed(s["function"]["name"])]
    allowed = set()
    for g in groups:
        allowed.update(TOOL_GROUPS.get(g, ()))
    if not allowed:
        return []
    return [s for s in specs if s["function"]["name"] in allowed
            and _hard_allowed(s["function"]["name"])]


def catalog():
    """Every local tool (ignoring TOOLS_ALLOWED) as {name, description, group}, for the UI."""
    group_of = {n: g for g, names in TOOL_GROUPS.items() for n in names}
    return [{"name": s["function"]["name"], "description": s["function"]["description"],
             "group": group_of.get(s["function"]["name"], "")} for s in _current_specs()]

_IMPLS = {"web_search": web_search, "web_fetch": web_fetch,
          "get_current_datetime": get_current_datetime,
          "vault_search": vault_search, "write_html": write_html,
          "vault_pull": vault_pull, "vault_recent": vault_recent, "vault_read": vault_read, "vault_find": vault_find,
          "vault_list_dir": vault_list_dir,
          "make_dir": make_dir, "write_file": write_file, "read_file": read_file,
          "edit_file": edit_file, "list_dir": list_dir, "run_cmd": run_cmd,
          "use_skill": use_skill, "memory_add": memory_add}


def execute(name, args):
    """Execute a tool by name; the error goes as text so the model can recover."""
    fn = _IMPLS.get(name)
    if not fn:
        return f"Error: tool desconocida '{name}'."
    if not _hard_allowed(name):
        return f"Error: la tool '{name}' no está permitida en esta instancia."
    try:
        if isinstance(args, str):
            args = json.loads(args or "{}")
        return str(fn(**args))
    except Exception as e:
        return f"Error ejecutando {name}: {e}"
