"""Central LocalAgent configuration. Everything overridable via environment variable."""
import logging
import os
import sys
import types

log = logging.getLogger("localagent.config")


def _int_env(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning("invalid %s=%r, using default %s", name, raw, default)
        return default


def _float_env(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        log.warning("invalid %s=%r, using default %s", name, raw, default)
        return default


def _load_dotenv():
    """Load .env (never committed) so local config/secrets reach the app. Minimal loader,
    no dependency: KEY=VALUE lines, '#' comments ignored, real env vars win."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()

# --- Endpoints (all on your LAN, zero cloud) ---
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
CORPUS_URL = os.getenv("CORPUS_URL", "http://localhost:5099/api")  # optional: your own corpus/RAG server
CORPUS_KEY = os.getenv("CORPUS_KEY", "dev-only-key-cambiar-en-prod")
COMFYUI_URL = os.getenv("COMFYUI_URL", "http://localhost:8188")
# Name of the MCP server (defined in mcp.json) that provides the memory_* tools. When
# 💾 Memoria persistente is on, that server's tools are also exposed to the model so it can
# actively search/save memory, not just receive passive recall. Point it at your own memory
# MCP (e.g. mcp-memory). Must match a server name in mcp.json. Empty string = disabled.
MEMORY_MCP_SERVER = os.getenv("MEMORY_MCP_SERVER", "mcp-memory")
# Optional extra OpenAI-compatible backend (e.g. llama.cpp's llama-server). Its models are
# listed alongside ollama's and chatted with via /v1/chat/completions. Empty = disabled.
LLAMACPP_URL = os.getenv("LLAMACPP_URL", "").strip()
# Human label for that backend in the UI ("MLX", "llama.cpp", …). Empty = inferred per model
# (ids containing "mlx" -> "MLX", otherwise "OpenAI-compat").
BACKEND_LABEL = os.getenv("BACKEND_LABEL", "").strip()
# Physical vault (git repo; Obsidian or other). Empty = no vault: the vault_* tools answer a
# clear "no vault configured" error instead of resolving paths against the process cwd.
VAULT_DIR = os.path.expanduser(os.getenv("VAULT_DIR", "").strip())
# Subfolder with one note per day (Obsidian's "Daily Notes" convention by default).
# Set to "" to disable the daily-notes section in vault_recent for vaults that don't use one.
VAULT_DAILY_DIR = os.getenv("VAULT_DAILY_DIR", "Daily Notes")
# Root where the model can create projects/scripts. Falls back to /mnt/c/Sites on WSL,
# or ./workspace inside the project on macOS/Linux when WORKSPACE_DIR is unset.
_DEFAULT_WS = "/mnt/c/Sites" if os.path.isdir("/mnt/c/Sites") else os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "workspace"
)
WORKSPACE_DIR = os.getenv("WORKSPACE_DIR", _DEFAULT_WS)

# --- VRAM limit (set VRAM_GB to your GPU). Models > this threshold spill to CPU. ---
VRAM_BYTES = int(_float_env("VRAM_GB", 12.0) * 1024**3)
# margin: leave ~1 GB for the runtime; only show models that fit comfortably
FIT_BYTES = int(VRAM_BYTES * 0.92)

# Models that are NOT chat models (embeddings/vision are listed separately)
EMBED_HINT = ("embed", "nomic")
VISION_HINT = ("vl", "llava", "vision")

DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "llama3.2")  # the UI auto-picks the first available if you don't have it
# Fallback context window when the backend can't report one (e.g. llama.cpp models,
# unknown to ollama). The A3B server runs at 32k, so that's a sane default.
DEFAULT_CTX = _int_env("DEFAULT_CTX", 32768)
DEFAULT_TOPK = _int_env("RAG_TOPK", 6)
# Max model<->tool rounds per turn. The last round never offers tools, so the model always
# closes with an answer; raise it for long multi-step tasks (each round = one model call).
MAX_TOOL_ROUNDS = max(1, _int_env("MAX_TOOL_ROUNDS", 6))

# Max chars per MCP tool description sent to the model. Lower it (e.g. 250) to shrink the
# prompt when large MCPs (many tools) are active — faster prompt eval, slightly less guidance.
MCP_TOOL_DESC_MAX = _int_env("MCP_TOOL_DESC_MAX", 400)
# Max chars returned by a single tool execution before truncating to protect small-model context.
MAX_TOOL_RESULT_CHARS = _int_env("MAX_TOOL_RESULT_CHARS", 8000)
# --- Hermes-style profile files (optional; everything off when unset) ---
# Point LOCALAGENT_PROFILE_DIR at a folder with the same layout as a Hermes Agent profile:
#   <dir>/SOUL.md, <dir>/memories/MEMORY.md, <dir>/memories/USER.md
# so the same persona/memory can move between LocalAgent and Hermes without migration.
PROFILE_DIR = os.path.expanduser(os.getenv("LOCALAGENT_PROFILE_DIR", "").strip())
# Explicit soul file; defaults to <PROFILE_DIR>/SOUL.md when a profile is set.
SOUL_PATH = os.path.expanduser(os.getenv(
    "SOUL_PATH", os.path.join(PROFILE_DIR, "SOUL.md") if PROFILE_DIR else "").strip())
# "mcp" (default, mcp-memory over MCP) or "file" (Hermes MEMORY.md/USER.md, fully local).
MEMORY_BACKEND = (os.getenv("MEMORY_BACKEND", "file" if PROFILE_DIR else "mcp").strip().lower()
                  or "mcp")
MEMORY_DIR = os.path.expanduser(os.getenv(
    "MEMORY_DIR", os.path.join(PROFILE_DIR, "memories") if PROFILE_DIR else "").strip())
# Max response tokens the Telegram bot requests (translated to options.num_predict).
TELEGRAM_MAX_TOKENS = _int_env("TELEGRAM_MAX_TOKENS", 8192)
# Char budgets per file (Hermes defaults). Writes that would exceed them are refused.
MEMORY_CHAR_LIMIT = _int_env("MEMORY_CHAR_LIMIT", 2200)
USER_CHAR_LIMIT = _int_env("USER_CHAR_LIMIT", 1375)
# Post-turn automatic fact extraction. Default ON for mcp, OFF for file: small local models
# fill a tiny curated file with noise; with the file backend memory is written on request.
MEMORY_AUTO_EXTRACT = os.getenv(
    "MEMORY_AUTO_EXTRACT", "0" if MEMORY_BACKEND == "file" else "1").strip().lower() in (
    "1", "true", "yes", "si", "sí")

# Post-check of quotes / chapter refs / author attributions against texts read this turn
# (see verify.py). Off by default. VERIFY_AUTHORS: comma list of authors to police.
SOURCE_VERIFY = os.getenv("SOURCE_VERIFY", "0").strip().lower() in ("1", "true", "yes", "si", "sí")
VERIFY_AUTHORS = os.getenv("VERIFY_AUTHORS", "")

# --- Hard tool/vault limits (server-side, the UI cannot widen them) ---
# Comma-separated tool names (local AND MCP) the model may ever see/execute.
# Unset = no restriction (None). Set but empty = deny every tool.
TOOLS_ALLOWED = (None if os.getenv("TOOLS_ALLOWED") is None else
                 {s.strip() for s in os.getenv("TOOLS_ALLOWED", "").split(",") if s.strip()})

# MCP servers (names from mcp.json) active by default when the client selects none:
# the web chat with no MCP ticked and the Telegram bot at startup. Unset/empty = none.
MCP_DEFAULT = [s.strip() for s in os.getenv("MCP_DEFAULT", "").split(",") if s.strip()]
# Comma-separated vault-relative folders the vault tools may read. Empty = whole vault.
VAULT_ALLOW = [s.strip().strip("/") for s in os.getenv("VAULT_ALLOW", "").split(",") if s.strip()]

# Tools MCP que NO se ofrecen al modelo (siguen invocables por código). Ops de mantenimiento
# o bulk que pueden volcar payloads gigantes y reventar el contexto (p.ej. exportar TODA la
# memoria de una). Coma-separado, override por env.
MCP_TOOLS_HIDDEN = {s.strip() for s in os.getenv(
    "MCP_TOOLS_HIDDEN", "memory_export,memory_import").split(",") if s.strip()}

# --- AGENTS.md (optional): how the agent works (procedures/flows), injected right after the
# SOUL. Absent = zero cost. Over the limit it's truncated when injected.
AGENTS_PATH = os.path.expanduser(os.getenv(
    "AGENTS_PATH", os.path.join(PROFILE_DIR, "AGENTS.md") if PROFILE_DIR else "").strip())
AGENTS_CHAR_LIMIT = _int_env("AGENTS_CHAR_LIMIT", 8000)

# --- Composer attachments (see uploads.py) ---
# Where uploads go when no profile is active (legacy). With a profile: <profile>/uploads/.
UPLOADS_DIR = os.path.expanduser(os.getenv(
    "UPLOADS_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")))
UPLOAD_MAX_BYTES = int(_float_env("UPLOAD_MAX_MB", 20.0) * 1024 * 1024)
UPLOAD_MAX_FILES = _int_env("UPLOAD_MAX_FILES", 5)  # per message
# Text extracted from a file attachment is cut here before reaching the model.
UPLOAD_TEXT_LIMIT = _int_env("UPLOAD_TEXT_LIMIT", 40000)
UPLOAD_IMAGE_MAX_SIDE = _int_env("UPLOAD_IMAGE_MAX_SIDE", 1600)

# --- Speech-to-text for the 🎙 button: any OpenAI-compatible /audio/transcriptions ---
# (e.g. a local Whisper server). Unreachable = the mic button disables itself, no error.
STT_URL = os.getenv("STT_URL", "http://127.0.0.1:8765/v1/audio/transcriptions")
STT_MODEL = os.getenv("STT_MODEL", "whisper-1")
STT_LANGUAGE = os.getenv("STT_LANGUAGE", "es")
STT_TIMEOUT = _int_env("STT_TIMEOUT", 120)


# --- Per-request profiles (see profiles.py) ---
# The globals above are the legacy/env defaults. While a profile is active (ContextVar set
# per request, or LOCALAGENT_DEFAULT_PROFILE), reading `config.X` returns that profile's
# value instead — nothing here is ever mutated, so concurrent requests can't race.
_PROFILE_KEYS = frozenset({
    "PROFILE_DIR", "SOUL_PATH", "AGENTS_PATH", "MEMORY_DIR", "MEMORY_BACKEND",
    "MEMORY_AUTO_EXTRACT", "MEMORY_MCP_SERVER", "MEMORY_CHAR_LIMIT", "USER_CHAR_LIMIT",
    "TOOLS_ALLOWED", "MCP_DEFAULT", "VAULT_DIR", "VAULT_ALLOW", "VAULT_DAILY_DIR",
    "WORKSPACE_DIR", "SOURCE_VERIFY", "VERIFY_AUTHORS", "DEFAULT_CTX", "MAX_TOOL_ROUNDS",
})


def _profile_override(name):
    import profiles  # lazy: profiles imports config
    p = profiles.current()
    if p is None:
        raise KeyError(name)
    return p.overrides[name]


class _ProfileAwareModule(types.ModuleType):
    def __getattribute__(self, name):
        if name in _PROFILE_KEYS:
            try:
                return _profile_override(name)
            except KeyError:
                pass
        return super().__getattribute__(name)


sys.modules[__name__].__class__ = _ProfileAwareModule
