"""LocalAgent persistent memory over mcp-memory, namespace 'localagent'.

The core's "heartbeat": auto-recall before answering + auto-save afterwards.
mcp-memory (Qdrant) is the ONLY owner of the store — here we just call its API through
the same MCP bridge the app already uses, without duplicating collections or embeddings.

The bridge is a module-level singleton (framework-agnostic) so this layer works the same
under the SPA (FastAPI), the Streamlit UI and the Telegram bot.
"""
import json
import logging
import re
import threading

import config
import mcp_bridge
import profile_files
import prompts

log = logging.getLogger("localagent.memory")

NAMESPACE = "localagent"


def _tool(server, tool):
    # mcp_bridge namespaces tools as "<safe_server>__<tool>"; mirror that sanitization here.
    return f"{re.sub(r'[^a-zA-Z0-9_]', '_', server)}__{tool}"


_bridge_lock = threading.Lock()
# One dedicated bridge per (profile, server), built once and cached (None = unavailable).
# The memory server comes from config.MEMORY_MCP_SERVER, which is per profile.
_bridges = {}


def _key():
    import profiles
    return (profiles.current_name(), config.MEMORY_MCP_SERVER)


def _names():
    srv = config.MEMORY_MCP_SERVER
    return _tool(srv, "memory_search"), _tool(srv, "memory_save")


def _bridge():
    """Dedicated, persistent bridge to the memory MCP of the active profile (or legacy)."""
    key = _key()
    if key in _bridges:
        return _bridges[key]
    with _bridge_lock:
        if key in _bridges:
            return _bridges[key]
        server = key[1]
        b = None
        if server:
            try:
                b = mcp_bridge.MCPBridge([server])
                b = b if _tool(server, "memory_search") in b.tools else None
            except Exception:
                log.debug("memory bridge unavailable (server %r)", server, exc_info=True)
                b = None
        _bridges[key] = b
        return b


def reset_profile(profile_name):
    """Drop (and close) every cached memory bridge of one profile (rename/delete)."""
    with _bridge_lock:
        keys = [k for k in _bridges if isinstance(k, tuple) and k[0] == profile_name]
        dropped = [_bridges.pop(k) for k in keys]
    for b in dropped:
        if b is not None:
            try:
                b.close()
            except Exception:
                log.debug("error closing memory bridge for profile %r", profile_name,
                          exc_info=True)


def is_file_backend():
    """True when memory lives in Hermes-style MEMORY.md/USER.md files (no MCP, no network)."""
    return config.MEMORY_BACKEND == "file"


def available():
    """True if the configured memory backend is usable."""
    if is_file_backend():
        return bool(config.MEMORY_DIR)
    return _bridge() is not None


def recall(query, k=4, min_score=0.35):
    """Up to k relevant memories from the localagent namespace (list of strings; [] on failure).

    The server (via MCP) returns a direct JSON list; we also tolerate {"result": [...]}.
    """
    if is_file_backend():
        # The whole (small) file set is injected as a snapshot by agent.build_system.
        return []
    b = _bridge()
    if not b or not (query or "").strip():
        return []
    try:
        raw = b.call(_names()[0], {"query": query, "limit": k, "namespace": NAMESPACE}, timeout=20)
        data = json.loads(raw)
        items = data.get("result", []) if isinstance(data, dict) else data
    except Exception:
        log.debug("memory recall failed for query %r", query, exc_info=True)
        return []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        score = item.get("score")
        if score is not None and score < min_score:
            continue
        content = (item.get("content") or "").strip()
        if content:
            out.append(content)
    return out


def remember(content, tags=None):
    """Save a fact in the localagent namespace (best-effort, never breaks the chat)."""
    if is_file_backend():
        try:
            ok, _ = profile_files.add_entry(content, "memory")
            return ok
        except Exception:
            log.debug("file memory save failed", exc_info=True)
            return False
    b = _bridge()
    content = (content or "").strip()
    if not b or len(content) < 8:
        return False
    try:
        res = b.call(_names()[1], {"content": content, "namespace": NAMESPACE,
                             "tags": tags or ["localagent"]}, timeout=20)
        return not str(res).startswith("Error del tool")
    except Exception:
        log.debug("memory save failed", exc_info=True)
        return False


def remember_from_exchange(user_msg, assistant_msg, extractor_model):
    """Extract durable facts from the exchange with a local model and save them.

    Returns the list of saved facts (to show in the UI). Never breaks on failure.
    """
    import clients
    if not config.MEMORY_AUTO_EXTRACT or not available():
        return []
    template = prompts.load("memory_extract.txt")
    prompt = template.format(u=(user_msg or "")[:2000], a=(assistant_msg or "")[:2000])
    try:
        raw, _, _ = clients.chat_with_tools(
            extractor_model, [{"role": "user", "content": prompt}],
            temperature=0.2, use_tools=False, think=False)
    except Exception:
        log.debug("memory extraction call failed", exc_info=True)
        return []
    if not raw or raw.strip().upper().startswith("NADA"):
        return []
    saved = []
    for line in raw.splitlines():
        fact = line.strip("-•* \t")
        if len(fact) >= 8 and "NADA" not in fact.upper() and remember(fact):
            saved.append(fact)
    return saved
