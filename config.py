"""Central LocalAgent configuration. Everything overridable via environment variable."""
import os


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
LLAMACPP_URL = os.getenv("LLAMACPP_URL", "http://localhost:8080/v1")
VAULT_DIR = os.getenv("VAULT_DIR", "/mnt/c/Sites/Data")  # physical vault (git repo; Obsidian or other)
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
VRAM_BYTES = int(float(os.getenv("VRAM_GB", "12")) * 1024**3)
# margin: leave ~1 GB for the runtime; only show models that fit comfortably
FIT_BYTES = int(VRAM_BYTES * 0.92)

# Models that are NOT chat models (embeddings/vision are listed separately)
EMBED_HINT = ("embed", "nomic")
VISION_HINT = ("vl", "llava", "vision")

DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "llama3.2")  # the UI auto-picks the first available if you don't have it
# Fallback context window when the backend can't report one (e.g. llama.cpp models,
# unknown to ollama). The A3B server runs at 32k, so that's a sane default.
DEFAULT_CTX = int(os.getenv("DEFAULT_CTX", "32768"))
DEFAULT_TOPK = int(os.getenv("RAG_TOPK", "6"))
# Max model<->tool rounds per turn. The last round never offers tools, so the model always
# closes with an answer; raise it for long multi-step tasks (each round = one model call).
MAX_TOOL_ROUNDS = max(1, int(os.getenv("MAX_TOOL_ROUNDS", "6")))

# Max chars per MCP tool description sent to the model. Lower it (e.g. 250) to shrink the
# prompt when large MCPs (many tools) are active — faster prompt eval, slightly less guidance.
MCP_TOOL_DESC_MAX = int(os.getenv("MCP_TOOL_DESC_MAX", "400"))
# Max chars returned by a single tool execution before truncating to protect small-model context.
MAX_TOOL_RESULT_CHARS = int(os.getenv("MAX_TOOL_RESULT_CHARS", "8000"))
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
# Char budgets per file (Hermes defaults). Writes that would exceed them are refused.
MEMORY_CHAR_LIMIT = int(os.getenv("MEMORY_CHAR_LIMIT", "2200"))
USER_CHAR_LIMIT = int(os.getenv("USER_CHAR_LIMIT", "1375"))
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
