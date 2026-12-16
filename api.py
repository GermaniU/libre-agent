"""Bridge backend for LocalAgent: exposes the agent loop over HTTP.

Does not replace the agent logic: it delegates everything to agent.py, clients.py,
store.py, memory.py, trace.py, etc. It only adds an HTTP layer + a static frontend.
"""
import contextlib
import json
import logging
import os
import re
import trace

import requests
from fastapi import Body, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import agent
import clients
import config
import mcp_bridge
import profile_files
import profiles
import prompts
import store
import tools
import uploads

# Entry point: configure logging once (LOG_LEVEL env overrides; default INFO).
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("localagent.api")

_DIR = os.path.dirname(os.path.abspath(__file__))
_WEB_DIR = os.path.join(_DIR, "web")
_STATIC_DIR = os.path.join(_DIR, "static")

@contextlib.asynccontextmanager
async def _lifespan(_app):
    _, err = tools.ensure_workspace()
    if err:
        log.warning("%s", err)
    yield


app = FastAPI(title="LocalAgent API", version="0.1.0", lifespan=_lifespan)

# The frontend is served from the same origin; CORS only for local origins
# (with "*" any page open in the browser could read /api/sessions).
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------- per-request profile
PROFILE_HEADER = "x-localagent-profile"


def _profile_exempt(path):
    """Paths that never need a valid active profile (profile CRUD itself, health, static):
    a UI remembering a deleted profile must still be able to list/pick another one."""
    return (not path.startswith("/api/") or path == "/api/health"
            or path == "/api/profiles" or path.startswith("/api/profiles/"))


class ProfileMiddleware:
    """Pure ASGI: picks the request's profile (header X-LocalAgent-Profile, ?profile=,
    else LOCALAGENT_DEFAULT_PROFILE, else legacy) and sets the profile ContextVar around
    the WHOLE request — endpoint, threadpool hops and the streamed response body."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from urllib.parse import parse_qs
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers", [])}
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        name = ((headers.get(PROFILE_HEADER) or "").strip()
                or (query.get("profile", [""])[0]).strip()
                or profiles.default_name())
        prof = None
        if name:
            try:
                prof = profiles.Profile(name)
            except profiles.ProfileError as e:
                if not _profile_exempt(scope.get("path", "")):
                    resp = JSONResponse({"detail": str(e)}, status_code=e.status)
                    return await resp(scope, receive, send)
        token = profiles._current.set(prof)
        try:
            await self.app(scope, receive, send)
        finally:
            profiles._current.reset(token)


app.add_middleware(ProfileMiddleware)


def _soul_path():
    """Soul file the UI edits: the active profile's SOUL.md / SOUL_PATH, else prompts/soul.md
    (the single source of truth loaded via agent.load_soul)."""
    return config.SOUL_PATH or os.path.join(_DIR, "prompts", "soul.md")


def _perr(e):
    return HTTPException(status_code=getattr(e, "status", 400), detail=str(e))


def _need_profile():
    p = profiles.current()
    if p is None:
        raise HTTPException(status_code=400, detail="No hay perfil activo (modo legacy): "
                            "envía X-LocalAgent-Profile o define LOCALAGENT_DEFAULT_PROFILE")
    return p


# ---------------------------------------------------------------- models
class ChatRequest(BaseModel):
    session: str
    message: str
    model: str
    temperature: float = 0.4
    top_p: float | None = None
    max_tokens: int | None = None
    num_ctx: int | None = None
    system: str | None = None  # override of soul.md for this session
    use_tools: bool = True
    tool_groups: list[str] | None = None
    think: bool | None = None
    use_memory: bool = True
    incognito: bool = False
    history: list[dict] = Field(default_factory=list)
    mcp_servers: list[str] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list)  # ids from POST /api/upload


class SaveSessionRequest(BaseModel):
    data: dict


class RenameRequest(BaseModel):
    new: str


class SoulUpdate(BaseModel):
    content: str


class CompactRequest(BaseModel):
    session: str
    model: str
    keep: int = 4


# ---------------------------------------------------------------- API
@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/models")
def list_models():
    """Chat/vision models available from local Ollama or OpenAI-compatible backends."""
    try:
        models = clients.list_local_models()
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Ollama no responde: {e}") from e
    chat_models = [m for m in models if m["kind"] in ("chat", "vision")]
    # backend of the default even when it isn't listed (e.g. an on-demand llama-server asleep:
    # chat still routes there), so the UI can label it by engine instead of showing "…"
    listed = next((m for m in chat_models if m["name"] == config.DEFAULT_MODEL), None)
    default_backend = listed["backend"] if listed else (
        clients.backend_label(config.DEFAULT_MODEL) if config.LLAMACPP_URL else "Ollama")
    return {"models": chat_models, "default": config.DEFAULT_MODEL,
            "default_backend": default_backend}


@app.get("/api/sessions")
def load_sessions():
    return store.load_sessions()


@app.post("/api/sessions/{name}")
def save_session(name: str, req: SaveSessionRequest):
    store.save_session(name, req.data)
    return {"ok": True}


@app.delete("/api/sessions")
def delete_all_sessions(channel: str | None = None):
    try:
        names = store.session_names(channel)
        deleted = store.delete_all_sessions(channel)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    for name in names:
        uploads.purge_session(name, incognito=False)
    return {"ok": True, "deleted": deleted}


@app.delete("/api/sessions/{name}")
def delete_session(name: str):
    store.delete_session(name)
    uploads.purge_session(name, incognito=False)
    return {"ok": True}


@app.post("/api/sessions/{old}/rename")
def rename_session(old: str, req: RenameRequest):
    new = req.new.strip()
    if not new:
        raise HTTPException(status_code=400, detail="new name required")
    if not store.rename_session(old, new):
        raise HTTPException(status_code=409, detail=f"Ya existe una sesión llamada '{new}'")
    return {"ok": True, "name": new}


class McpAdd(BaseModel):
    name: str
    target: str | None = None  # http(s) URL -> http server; anything else -> stdio command
    token: str | None = None   # optional: bearer auth for remote (http) servers, else stdio env
    config: dict | None = None  # full server config dict (from the structured form); wins over target


class McpEdit(BaseModel):
    target: str | None = None
    config: dict | None = None


class McpImport(BaseModel):
    text: str


def _mcp_cfg():
    path = mcp_bridge.config_path()  # the active profile's mcp.json (or legacy MCP_CONFIG)
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        log.debug("no readable mcp.json at %s", path, exc_info=True)
        cfg = {}
    cfg.setdefault("mcpServers", {})
    return cfg


def _mcp_save(cfg):
    with open(mcp_bridge.config_path(), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def _mcp_server_from_target(target):
    """Translates a 'target' (http URL or 'command args…') into an MCP config dict."""
    if re.match(r"^https?://", target):
        return {"type": "http", "url": target}
    parts = target.split()
    return {"command": parts[0], "args": parts[1:]}


def _mcp_target_of(s):
    """Derives the readable 'target' from a config dict (for display/editing)."""
    if s.get("type") == "http" or "url" in s:
        return s.get("url", "")
    return " ".join([s.get("command", "")] + s.get("args", [])).strip()


def _mcp_view(cfg):
    """Public list of servers: name + type + target + env (without env values) + raw config.

    This app is local single-user (CORS restricted to localhost), so it's fine to
    also expose "raw" (the full config dict, including env values) to let the
    frontend edit arbitrary/unforeseen server configs as JSON.
    """
    out = []
    for name, s in cfg["mcpServers"].items():
        is_http = s.get("type") == "http" or "url" in s
        out.append({
            "name": name,
            "type": "http" if is_http else "stdio",
            "target": _mcp_target_of(s),
            "env_keys": sorted((s.get("env") or {}).keys()),  # keys only, never values
            "raw": s,
        })
    return out


@app.get("/api/mcps")
def list_mcps():
    cfg = _mcp_cfg()
    return {"servers": list(cfg["mcpServers"].keys()), "configs": _mcp_view(cfg)}


@app.post("/api/mcps")
def add_mcp(req: McpAdd):
    name = req.name.strip()
    if not re.match(r"^[a-zA-Z0-9_-]{1,60}$", name):
        raise HTTPException(status_code=400, detail="Nombre inválido: usa letras, números, - o _")
    cfg = _mcp_cfg()
    if name in cfg["mcpServers"]:
        raise HTTPException(status_code=409, detail=f"Ya existe un MCP llamado '{name}'")
    if req.config is not None:
        # structured form: full config dict, stored verbatim
        if not isinstance(req.config, dict) or not req.config:
            raise HTTPException(status_code=400, detail="La config debe ser un objeto JSON no vacío")
        server = req.config
    else:
        target = (req.target or "").strip()
        if not target:
            raise HTTPException(status_code=400, detail="Falta la URL o el comando")
        server = _mcp_server_from_target(target)
        token = (req.token or "").strip()
        if token:
            # remote (http): bearer header; local (stdio): env var. Optional/nullable.
            if server.get("type") == "http" or "url" in server:
                server["headers"] = {"Authorization": f"Bearer {token}"}
            else:
                server.setdefault("env", {})["API_TOKEN"] = token
    cfg["mcpServers"][name] = server
    _mcp_save(cfg)
    return {"ok": True, "servers": list(cfg["mcpServers"].keys()), "configs": _mcp_view(cfg)}


@app.put("/api/mcps/{name}")
def edit_mcp(name: str, req: McpEdit):
    cfg = _mcp_cfg()
    if name not in cfg["mcpServers"]:
        raise HTTPException(status_code=404, detail="No existe ese MCP")

    if req.config is not None:
        # raw JSON edit: writes the server config verbatim (env values included)
        if not isinstance(req.config, dict) or not req.config:
            raise HTTPException(status_code=400, detail="La config debe ser un objeto JSON no vacío")
        cfg["mcpServers"][name] = req.config
    else:
        target = (req.target or "").strip()
        if not target:
            raise HTTPException(status_code=400, detail="Falta la URL o el comando")
        # preserve existing env (e.g. tokens) when changing only the URL/command
        prev_env = cfg["mcpServers"][name].get("env")
        new = _mcp_server_from_target(target)
        if prev_env:
            new["env"] = prev_env
        cfg["mcpServers"][name] = new

    _mcp_save(cfg)
    mcp_bridge.reset_pool(name)  # reconnect with the new config on the next turn
    return {"ok": True, "servers": list(cfg["mcpServers"].keys()), "configs": _mcp_view(cfg)}


@app.post("/api/mcps/import")
def import_mcps(req: McpImport):
    try:
        parsed = json.loads(req.text)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"JSON inválido: {e}") from e

    if isinstance(parsed, dict) and isinstance(parsed.get("mcpServers"), dict):
        servers = parsed["mcpServers"]
    elif isinstance(parsed, dict):
        servers = parsed
    else:
        raise HTTPException(status_code=400, detail="JSON inválido: se esperaba un objeto")

    if not servers:
        raise HTTPException(status_code=400, detail="No hay servidores para importar")

    for sname, sconf in servers.items():
        if not re.match(r"^[a-zA-Z0-9_-]{1,60}$", sname):
            raise HTTPException(status_code=400, detail=f"Nombre inválido: '{sname}'")
        if not isinstance(sconf, dict) or not ("command" in sconf or "url" in sconf or "type" in sconf):
            raise HTTPException(status_code=400, detail=f"Config inválida para '{sname}'")

    cfg = _mcp_cfg()
    for sname, sconf in servers.items():
        cfg["mcpServers"][sname] = sconf
    _mcp_save(cfg)
    for sname in servers:
        mcp_bridge.reset_pool(sname)
    return {
        "ok": True,
        "added": list(servers.keys()),
        "servers": list(cfg["mcpServers"].keys()),
        "configs": _mcp_view(cfg),
    }


@app.delete("/api/mcps/{name}")
def delete_mcp(name: str):
    cfg = _mcp_cfg()
    if name not in cfg["mcpServers"]:
        raise HTTPException(status_code=404, detail="No existe ese MCP")
    del cfg["mcpServers"][name]
    _mcp_save(cfg)
    mcp_bridge.reset_pool(name)
    return {"ok": True, "servers": list(cfg["mcpServers"].keys()), "configs": _mcp_view(cfg)}


@app.get("/api/env")
def env_status():
    """Local paths/endpoints for the config panel. No network checks (non-blocking)."""
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    return {
        "profile": profiles.current_name(),
        "vault_dir": config.VAULT_DIR or "",  # "" = this profile has no vault
        "vault_configured": bool(config.VAULT_DIR),
        "workspace_dir": config.WORKSPACE_DIR,
        "ollama_url": config.OLLAMA_URL,
        # Telegram: read-only and masked token — never leaves whole to the front
        "tg_token": (tg_token[:6] + "…" + tg_token[-4:]) if len(tg_token) > 12 else ("configurado" if tg_token else ""),
        "tg_chats": os.getenv("TELEGRAM_ALLOWED_USER", ""),
    }


@app.get("/api/soul")
def get_soul():
    return {"content": agent.load_soul()}


@app.post("/api/soul")
def set_soul(req: SoulUpdate):
    try:
        path = _soul_path()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(req.content)
        return {"ok": True}
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"No se pudo guardar el soul: {e}") from e


@app.get("/api/context-limit")
def context_limit(model: str):
    return {"limit": clients.context_limit(model)}


@app.get("/api/traces")
def list_traces(limit: int = 30):
    return {"traces": trace.recent(max(1, min(limit, 200)))}


@app.post("/api/compact")
def compact(req: CompactRequest):
    """Summarizes the old part of a session and collapses it into one message.

    Frees up context (like Claude Code's /compact): the oldest messages are
    replaced by a single assistant message with their summary, keeping the last
    ``req.keep`` messages verbatim.
    """
    try:
        sess = store.load_session(req.session)
        if not sess:
            raise HTTPException(status_code=404, detail="No existe esa sesión")
        messages = sess.get("messages", [])
        if len(messages) <= req.keep:
            return {"ok": True, "compacted": False}

        old = messages[:-req.keep]
        lines = []
        for m in old:
            who = "Usuario" if m.get("role") == "user" else "Asistente"
            lines.append(f"{who}: {m.get('content', '')}")
        conversation = "\n".join(lines)
        prompt = prompts.load("compact.txt").format(conversation=conversation)

        summary, _calls, _usage = clients.chat_with_tools(
            req.model, [{"role": "user", "content": prompt}],
            temperature=0.3, use_tools=False, think=False)

        sess["messages"] = agent.compact_messages(messages, summary, req.keep)
        # metadata (tool calls / saved memories) is keyed by old message index — stale now
        sess["tools"] = {}
        sess["mem"] = {}
        sess["ctx"] = 0
        store.save_session(req.session, sess)
        return {"ok": True, "compacted": True, "removed": len(old), "session": sess}
    except HTTPException:
        raise
    except Exception as e:
        log.warning("could not compact session %r", req.session, exc_info=True)
        raise HTTPException(status_code=500, detail=f"No se pudo compactar la conversación: {e}") from e


# ---------------------------------------------------------------- profiles (CRUD)
class ProfileCreate(BaseModel):
    name: str
    clone_from: str | None = None


class ProfileRename(BaseModel):
    new_name: str


@app.get("/api/profiles")
def list_profiles():
    return {"profiles": profiles.list_profiles(), "default": profiles.default_name(),
            "current": profiles.current_name()}


@app.post("/api/profiles", status_code=201)
def create_profile(req: ProfileCreate):
    try:
        return profiles.create(req.name.strip(), (req.clone_from or "").strip() or None)
    except profiles.ProfileError as e:
        raise _perr(e) from e


@app.post("/api/profiles/{name}/rename")
def rename_profile(name: str, req: ProfileRename):
    try:
        return {"ok": True, "profile": profiles.rename(name, req.new_name.strip())}
    except profiles.ProfileError as e:
        raise _perr(e) from e


@app.delete("/api/profiles/{name}")
def delete_profile(name: str):
    try:
        return {"ok": True, "trashed_to": profiles.trash(name)}
    except profiles.ProfileError as e:
        raise _perr(e) from e


# ---------------------------------------------------------------- profile.yaml
@app.get("/api/profile/config")
def get_profile_config():
    p = _need_profile()
    try:
        return profiles.load_yaml(p.dir)
    except profiles.ProfileError as e:
        raise _perr(e) from e


@app.put("/api/profile/config")
def put_profile_config(payload: dict = Body(...)):
    """Merge the given keys into profile.yaml (unknown keys are kept). 400 on bad types."""
    p = _need_profile()
    try:
        profiles.validate_config(payload)
        cfg = profiles.load_yaml(p.dir)
    except profiles.ProfileError as e:
        raise _perr(e) from e
    cfg.update(payload)
    profiles.save_yaml(p.dir, cfg)
    p.reload()
    return cfg


# ---------------------------------------------------------------- AGENTS.md
class AgentsUpdate(BaseModel):
    content: str


def _agents_view():
    path = config.AGENTS_PATH
    content = ""
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                content = f.read()
        except OSError:
            content = ""
    limit = config.AGENTS_CHAR_LIMIT
    n = len(content.strip())
    return {"content": content, "chars": n, "limit": limit, "over_limit": n > limit}


@app.get("/api/agents-md")
def get_agents_md():
    return _agents_view()


@app.put("/api/agents-md")
def put_agents_md(req: AgentsUpdate):
    """Write AGENTS.md; empty content deletes the file (absent = zero prompt cost)."""
    path = config.AGENTS_PATH
    if not path:
        raise HTTPException(status_code=400, detail="No hay perfil activo ni AGENTS_PATH")
    try:
        if req.content.strip():
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(req.content)
        elif os.path.exists(path):
            os.remove(path)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"No se pudo guardar AGENTS.md: {e}") from e
    return _agents_view()


# ---------------------------------------------------------------- memory files (MEMORY/USER.md)
class EntriesUpdate(BaseModel):
    entries: list[str]


def _memfile_view(target):
    entries = profile_files.read_entries(target)
    return {"entries": entries, "chars": profile_files.chars(entries) if entries else 0,
            "limit": profile_files.limit_for(target)}


@app.get("/api/memory/files")
def get_memory_files():
    return {"memory": _memfile_view("memory"), "user": _memfile_view("user")}


@app.put("/api/memory/files/{target}")
def put_memory_file(target: str, req: EntriesUpdate):
    if target not in profile_files.TARGETS:
        raise HTTPException(status_code=404, detail="target inválido: usa 'memory' o 'user'")
    try:
        ok, msg = profile_files.write_entries(target, req.entries)
    except RuntimeError as e:  # no MEMORY_DIR (legacy without a profile)
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg, **_memfile_view(target)}


# ---------------------------------------------------------------- memory store (mcp-memory)
def _memory_server(explicit=None):
    """The profile's mcp-memory server: ?server=, else MEMORY_MCP_SERVER if configured, else
    the first mcp.json server whose name/command mentions mcp-memory. None if it has none."""
    servers = _mcp_cfg()["mcpServers"]
    if explicit:
        return explicit if explicit in servers else None
    if config.MEMORY_MCP_SERVER and config.MEMORY_MCP_SERVER in servers:
        return config.MEMORY_MCP_SERVER
    for name, s in servers.items():
        blob = " ".join([name, str(s.get("command", ""))] + [str(a) for a in s.get("args", [])])
        if "mcp-memory" in blob or "mcp_memory" in blob:
            return name
    return None


def _memory_call(tool, args, server=None):
    srv = _memory_server(server)
    if not srv:
        raise HTTPException(status_code=404, detail="Este perfil no tiene un MCP de memoria")
    b = mcp_bridge.pooled([srv])
    if srv in b.errors:
        raise HTTPException(status_code=502, detail=f"MCP {srv}: {b.errors[srv]}")
    qname = f"{mcp_bridge._safe(srv)}__{tool}"
    if qname not in b.tools:
        raise HTTPException(status_code=502, detail=f"MCP {srv} no expone {tool}")
    try:
        out = b.call(qname, args, timeout=30)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"MCP {srv}: {e}") from e
    if str(out).startswith("Error del tool"):
        raise HTTPException(status_code=400, detail=str(out))
    return srv, out


def _as_items(raw):
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if isinstance(data, dict):
        for k in ("result", "items", "memories", "results"):
            if isinstance(data.get(k), list):
                return data[k]
        return [data]
    return data if isinstance(data, list) else []


@app.get("/api/memory/store")
def memory_store(q: str = "", limit: int = 20, namespace: str | None = None,
                 server: str | None = None):
    limit = max(1, min(limit, 200))
    args = {"limit": limit}
    if namespace:
        args["namespace"] = namespace
    if q.strip():
        srv, raw = _memory_call("memory_search", {**args, "query": q.strip()}, server)
    else:
        srv, raw = _memory_call("memory_recent", args, server)
    return {"server": srv, "entries": _as_items(raw)}


@app.get("/api/memory/store/export")
def memory_store_export(namespace: str | None = None, server: str | None = None):
    srv, raw = _memory_call("memory_export", {"namespace": namespace} if namespace else {},
                            server)
    text = raw
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("jsonl"), str):
            text = data["jsonl"]
        elif isinstance(data, str):
            text = data
    except (TypeError, ValueError):
        pass
    fname = f"memoria-{profiles.current_name() or 'localagent'}-{srv}.jsonl"
    return Response(content=text, media_type="application/x-ndjson",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@app.delete("/api/memory/store/{mem_id}")
def memory_store_delete(mem_id: str, server: str | None = None):
    _memory_call("memory_delete", {"id": mem_id}, server)
    return {"ok": True}


# ---------------------------------------------------------------- tools catalog / allowlist
class ToolsUpdate(BaseModel):
    enabled: list[str]


_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")


def _profile_cap():
    """Process-wide TOOLS_ALLOWED from the env (raw global): a profile can't widen it."""
    return config.__dict__.get("TOOLS_ALLOWED")


@app.get("/api/tools")
def list_tools(mcp: bool = True):
    """Local tools + the profile's MCP tools, each with enabled = allowed by TOOLS_ALLOWED."""
    allowed = config.TOOLS_ALLOWED
    out, errors = [], {}
    for t in tools.catalog():
        out.append({"name": t["name"], "source": "local", "description": t["description"],
                    "group": t["group"], "enabled": allowed is None or t["name"] in allowed})
    servers = list(_mcp_cfg()["mcpServers"]) if mcp else []
    owner = {mcp_bridge._safe(s): s for s in servers}
    if servers:
        try:
            b = mcp_bridge.pooled(servers)
            errors.update(b.errors)
            for spec in b.specs:
                fn = spec["function"]
                srv = owner.get(fn["name"].split("__", 1)[0], fn["name"].split("__", 1)[0])
                out.append({"name": fn["name"], "source": f"mcp:{srv}",
                            "description": fn.get("description", ""),
                            "enabled": allowed is None or fn["name"] in allowed})
        except Exception as e:
            errors["*"] = str(e)
    # allowed tools that can't be listed right now (server down): keep them visible so a
    # save from the UI doesn't silently drop them.
    known = {t["name"] for t in out}
    for name in sorted((allowed or set()) - known):
        prefix = name.split("__", 1)[0] if "__" in name else ""
        out.append({"name": name, "source": f"mcp:{owner.get(prefix, prefix)}" if prefix
                    else "local", "description": "", "enabled": True, "available": False})
    return {"tools": out, "restricted": allowed is not None, "errors": errors}


@app.put("/api/tools")
def put_tools(req: ToolsUpdate):
    """Write tools_allowed in profile.yaml. The server stays the authority: names outside
    a process-wide TOOLS_ALLOWED (env) are rejected, and execution re-checks the list."""
    p = _need_profile()
    names = list(dict.fromkeys(n.strip() for n in req.enabled if n.strip()))
    bad = [n for n in names if not _TOOL_NAME_RE.match(n)]
    if bad:
        raise HTTPException(status_code=400, detail=f"Nombres de tool inválidos: {bad}")
    cap = _profile_cap()
    if cap is not None and (outside := [n for n in names if n not in cap]):
        raise HTTPException(status_code=400,
                            detail=f"No permitidas por el servidor (TOOLS_ALLOWED): {outside}")
    try:
        cfg = profiles.load_yaml(p.dir)
    except profiles.ProfileError as e:
        raise _perr(e) from e
    cfg["tools_allowed"] = names
    profiles.save_yaml(p.dir, cfg)
    p.reload()
    return {"ok": True, "tools_allowed": names}


# ---------------------------------------------------------------- MCP connection test
MCP_TEST_TIMEOUT = 30


@app.post("/api/mcps/{name}/test")
def test_mcp(name: str):
    """Fresh connection to one server of the active profile's mcp.json → {ok, tools, error}."""
    if name not in _mcp_cfg()["mcpServers"]:
        raise HTTPException(status_code=404, detail="No existe ese MCP")
    try:
        b = mcp_bridge.MCPBridge([name], connect_timeout=MCP_TEST_TIMEOUT,
                                 config_file=mcp_bridge.config_path())
    except Exception as e:
        msg = "timeout (30 s)" if isinstance(e, TimeoutError) else f"{type(e).__name__}: {e}"
        return {"ok": False, "tools": [], "error": msg}
    try:
        err = b.errors.get(name)
        names = sorted(real for _sess, real in b.tools.values())
        return {"ok": err is None, "tools": [] if err else names, "error": err}
    finally:
        b.close()


# ---------------------------------------------------------------- attachments (composer +)
def _uerr(e):
    return HTTPException(status_code=e.status, detail=str(e))


def _read_limited(file, limit):
    """Read an UploadFile without ever holding more than ``limit + 1`` bytes."""
    return file.file.read(limit + 1)


@app.post("/api/upload")
def upload_file(file: UploadFile = File(...), session: str = Form(""),
                incognito: bool = Form(False)):
    """Store one attachment for the active profile → {id, name, kind, size, chars?, truncated?}."""
    data = _read_limited(file, config.UPLOAD_MAX_BYTES)
    try:
        return uploads.save(data, file.filename or "archivo", session, incognito=incognito)
    except uploads.UploadError as e:
        raise _uerr(e) from e


@app.get("/api/upload/{upload_id}")
def get_upload(upload_id: str):
    """Serve an attachment (thumbnails). Images as themselves; anything else as inert
    text/plain — never as HTML/JS from this origin."""
    meta = uploads.find(upload_id)
    if meta is None:
        raise HTTPException(status_code=404, detail="Adjunto no encontrado")
    if meta.get("kind") == "image":
        media = meta.get("mime") or "application/octet-stream"
    elif meta.get("mime") == "application/pdf":
        media = "application/pdf"
    else:
        media = "text/plain; charset=utf-8"
    return FileResponse(meta["path"], media_type=media, headers={
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; sandbox",
        "Cache-Control": "private, max-age=3600",
    })


@app.delete("/api/uploads/{session}")
def delete_session_uploads(session: str, incognito: bool = True):
    """Drop a session's attachments (the SPA calls it when an incognito chat ends)."""
    return {"ok": True, "deleted": uploads.purge_session(session, incognito=incognito)}


STT_MAX_BYTES = 25 * 1024 * 1024


@app.post("/api/transcribe")
def transcribe(file: UploadFile = File(...)):
    """Proxy to the local OpenAI-compatible STT (Whisper) → {text}. 503 if it's down."""
    data = _read_limited(file, STT_MAX_BYTES)
    if len(data) > STT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="El audio supera 25 MB")
    if not data:
        raise HTTPException(status_code=400, detail="Audio vacío")
    if not config.STT_URL:
        raise HTTPException(status_code=503, detail="Dictado por voz no configurado (STT_URL)")
    form = {"language": config.STT_LANGUAGE, "response_format": "json"}
    if config.STT_MODEL:
        form["model"] = config.STT_MODEL
    try:
        r = requests.post(config.STT_URL, data=form, timeout=config.STT_TIMEOUT, files={
            "file": (file.filename or "audio.webm", data,
                     file.content_type or "application/octet-stream")})
    except requests.RequestException as e:
        log.warning("STT unreachable at %s: %s", config.STT_URL, e)
        raise HTTPException(status_code=503, detail=f"El servicio de voz (STT) no responde "
                            f"en {config.STT_URL}") from e
    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"STT respondió HTTP {r.status_code}: "
                            f"{r.text[:200]}")
    try:
        text = r.json().get("text", "")
    except ValueError:
        text = r.text
    return {"text": (text or "").strip()}


# ---------------------------------------------------------------- chat streaming
@app.post("/api/chat")
def chat(req: ChatRequest):
    """Orchestrates a full agent turn in streaming (NDJSON).

    Emitted events:
      {"type":"recall","count":N}
      {"type":"token","token":"..."}
      {"type":"tool","name":"...","args":{...}}
      {"type":"done","reply":"...","calls":[...],"usage":{...},"meta":{...},
              "saved_facts":[...],"error":...}

    With ``attachments`` the model gets the expanded content (text blocks / images) for this
    turn only; the session keeps the plain message + ``attachments`` refs.
    """
    user_content, att_refs = None, []
    if req.attachments:
        try:
            user_content, att_refs = uploads.build_user_content(req.message, req.attachments)
        except uploads.UploadError as e:
            raise _uerr(e) from e

    def event_stream():
        sess_name = req.session
        if req.incognito:
            sess = {
                "messages": [
                    {"role": m.get("role", "user"), "content": m.get("content", "")}
                    for m in req.history
                ],
                "tools": {},
                "mem": {},
                "tokens": 0,
                "ctx": 0,
            }
        else:
            sess = store.load_session(sess_name) or {"messages": [], "tools": {}, "mem": {},
                                                      "tokens": 0, "ctx": 0}
        sess.setdefault("messages", [])
        sess.setdefault("tools", {})
        sess.setdefault("mem", {})
        sess.setdefault("tokens", 0)
        sess.setdefault("ctx", 0)

        # add the user message
        user_msg = {"role": "user", "content": req.message}
        if att_refs:
            user_msg["attachments"] = att_refs
        sess["messages"].append(user_msg)

        # the front can override the soul for this session
        soul = req.system.strip() if req.system and req.system.strip() else agent.load_soul()

        # the selected MCPs, from the process-wide pool (connections outlive the turn)
        bridge = None
        servers = req.mcp_servers or config.MCP_DEFAULT
        if servers:
            try:
                bridge = mcp_bridge.pooled(servers)
            except Exception as e:
                yield _event("warning", {"text": f"MCP: {e}"})
            else:
                for srv, err in bridge.errors.items():
                    yield _event("warning", {"text": f"MCP {srv}: {err}"})

        opts = {}
        if req.top_p is not None:
            opts["top_p"] = req.top_p
        if req.max_tokens:
            opts["num_predict"] = req.max_tokens
        if req.num_ctx:
            opts["num_ctx"] = req.num_ctx

        first_turn = sum(1 for m in sess["messages"] if m.get("role") == "user") == 1

        # the shared turn loop; this gateway only translates events to NDJSON + persists
        reply, calls_log, usage, meta, saved_facts, err_msg = "", [], {}, None, [], None
        partial, finished = [], False
        try:
            for ev in agent.run_turn(
                req.model, sess["messages"], req.message, soul,
                channel="web", temperature=req.temperature, options=opts,
                use_tools=req.use_tools, tool_groups=req.tool_groups,
                think=req.think, use_memory=req.use_memory,
                bridge=bridge, stream=True, incognito=req.incognito,
                **({"user_content": user_content} if user_content is not None else {}),
            ):
                t = ev["type"]
                if t == "recall":
                    yield _event("recall", {"count": ev["count"], "facts": ev["facts"]})
                elif t == "token":
                    partial.append(ev["token"])
                    yield _event("token", {"token": ev["token"]})
                elif t == "think":
                    yield _event("think", {"token": ev["token"]})
                elif t == "tool":
                    yield _event("tool", {"name": ev["name"], "args": ev["args"]})
                elif t == "tool_result":
                    yield _event("tool_result", {"name": ev["name"], "result": ev["result"]})
                elif t == "error":
                    yield _event("error", {"text": ev["text"]})
                elif t == "warning":
                    yield _event("warning", {"text": ev["text"]})
                elif t == "done":
                    reply, calls_log, usage = ev["reply"], ev["calls"], ev["usage"]
                    meta, saved_facts, err_msg = ev["meta"], ev["saved_facts"], ev["error"]
                    finished = True
        finally:
            # persist even if the client disconnected mid-stream (the generator gets closed
            # at a yield): otherwise the user's message and the partial reply are lost.
            # In incognito mode we never persist to SQLite. The interruption is stored as a
            # flag on the message (not glued into the reply text); a trivial partial reply
            # (< 3 chars) is not kept as an answer.
            interrupted = not finished
            auto_title = None
            if interrupted:
                partial_text = "".join(partial).strip()
                reply = partial_text if len(partial_text) >= 3 else ""
            if not req.incognito:
                _persist_turn(sess_name, sess, reply, calls_log, usage, saved_facts,
                              interrupted=interrupted)
                if first_turn:
                    title = store.derive_title(req.message)
                    if title and store.set_session_title(sess_name, title):
                        auto_title = title

        yield _event("done", {
            "reply": reply,
            "calls": calls_log,
            "usage": usage,
            "meta": meta,
            "saved_facts": saved_facts,
            "error": err_msg,
            "interrupted": interrupted,
            "title": auto_title,
        })

    # bind_iter: every next() and the final close() of the generator run in THIS request's
    # context, so the profile survives threadpool hops and a client disconnect (the
    # generator's finally persists the turn into the right profile's sessions.db).
    return StreamingResponse(profiles.bind_iter(event_stream()),
                             media_type="application/x-ndjson")


def _persist_turn(name, sess, reply, calls_log, usage, saved_facts, interrupted=False):
    """Append the assistant reply (+ its tool calls / saved memories) and save the session."""
    sess["tokens"] = sess.get("tokens", 0) + usage.get("total", 0)
    sess["ctx"] = usage.get("ctx", sess.get("ctx", 0))
    idx = len(sess["messages"])
    msg = {"role": "assistant", "content": reply}
    if interrupted:
        msg["interrupted"] = True
    sess["messages"].append(msg)
    if calls_log:
        sess.setdefault("tools", {})[str(idx)] = calls_log
    if saved_facts:
        sess.setdefault("mem", {})[str(idx)] = saved_facts
    store.save_session(name, sess)


# ---------------------------------------------------------------- static files (must go last so they don't shadow /api/*)
def _static_file(path: str):
    """FileResponse with cache headers: the app shell (html/js/css) must revalidate so
    edits show up on a normal reload (no more stale app.js); vendored libs are immutable."""
    norm = path.replace("\\", "/")
    if "/vendor/" in norm:
        headers = {"Cache-Control": "public, max-age=31536000, immutable"}
    elif norm.endswith((".html", ".js", ".css")):
        headers = {"Cache-Control": "no-cache"}
    else:
        headers = {}
    return FileResponse(path, headers=headers)


@app.get("/", include_in_schema=False)
def root():
    return _static_file(os.path.join(_WEB_DIR, "index.html"))


def _safe_file(base: str, path: str):
    """Resolves path within base; None if it escapes the directory (../ etc.)."""
    base = os.path.realpath(base)
    p = os.path.realpath(os.path.join(base, path))
    if p != base and not p.startswith(base + os.sep):
        return None
    return p if os.path.isfile(p) else None


@app.get("/{path:path}", include_in_schema=False)
def static_files(path: str):
    """Serves the SPA and the static/ folder from write_html."""
    for base in (_WEB_DIR, _STATIC_DIR):
        p = _safe_file(base, path)
        if p:
            return _static_file(p)
    # Fallback to index.html for SPA routes
    if os.path.isfile(os.path.join(_WEB_DIR, "index.html")):
        return _static_file(os.path.join(_WEB_DIR, "index.html"))
    raise HTTPException(status_code=404, detail="Not found")


def _event(kind, payload):
    return json.dumps({"type": kind, **payload}, ensure_ascii=False) + "\n"
