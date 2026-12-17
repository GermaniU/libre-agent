"""HTTP clients for ollama (local models) and the corpus (vault RAG)."""
import json
import logging
import re

import requests

import config

log = logging.getLogger("localagent.clients")

_XML_FN_RE = re.compile(r"<function=([a-zA-Z0-9_.:-]+)\s*>(.*?)(?:</function>|$)", re.DOTALL)
_XML_PARAM_RE = re.compile(r"<parameter=([a-zA-Z0-9_.:-]+)\s*>(.*?)</parameter>", re.DOTALL)
_TOOL_CALL_BLOCK_RE = re.compile(
    r"<tool_call>.*?(?:</tool_call>|$)|<function=[a-zA-Z0-9_.:-]+\s*>.*?(?:</function>|$)",
    re.DOTALL,
)
_FINAL_SYNTHESIS_NUDGE = (
    "Se alcanzó el límite de rondas de herramientas. Ya no hay herramientas disponibles en este turno. "
    "NO emitas <tool_call> ni pidas más búsquedas o lecturas. "
    "Responde ahora al usuario en español sintetizando únicamente con los resultados ya obtenidos."
)


def _coerce_xml_args(name, raw_args, specs):
    """Coerce string XML parameter values using JSON schema types when `specs` is available."""
    if not specs:
        return raw_args
    props = {}
    for s in specs:
        fn = (s or {}).get("function") or {}
        if fn.get("name") == name:
            props = ((fn.get("parameters") or {}).get("properties") or {})
            break
    if not props:
        return raw_args
    out = {}
    for k, v in raw_args.items():
        ptype = (props.get(k) or {}).get("type")
        try:
            if ptype == "integer":
                out[k] = int(v)
                continue
            if ptype == "number":
                out[k] = float(v)
                continue
            if ptype == "boolean":
                out[k] = v.lower() in ("true", "1", "yes", "si", "sí")
                continue
            if ptype in ("array", "object"):
                out[k] = json.loads(v)
                continue
        except (ValueError, TypeError):
            pass
        out[k] = v
    return out


def _parse_xml_tool_calls(chunk, specs=None):
    """Parse Qwen3/Qwen3.5 XML tool calls: <function=name><parameter=k>v</parameter></function>."""
    out = []
    for m in _XML_FN_RE.finditer(chunk):
        name = m.group(1).strip()
        if not name:
            continue
        raw_args = {pm.group(1).strip(): pm.group(2).strip()
                    for pm in _XML_PARAM_RE.finditer(m.group(2))}
        out.append({"function": {"name": name, "arguments": _coerce_xml_args(name, raw_args, specs)}})
    return out


def _parse_text_tool_calls(text, specs=None):
    """Rescue tool calls that a model emitted as TEXT instead of structured tool_calls.

    Supports both Hermes/Qwen JSON (``<tool_call>{"name": ..., "arguments": {...}}</tool_call>``,
    or closing-tag-only) and Qwen3/3.5 XML (``<function=name><parameter=k>v</parameter></function>``).
    Gated on ``<tool_call>`` / ``</tool_call>`` / ``<function=`` markers so plain JSON inside a
    normal answer is never misread as a tool call.
    """
    text = text or ""
    if "tool_call>" not in text and "<function=" not in text:
        return []
    out = []
    if "tool_call>" not in text:
        return _parse_xml_tool_calls(text, specs)
    decoder = json.JSONDecoder()
    parts = text.split("</tool_call>")
    for i, segment in enumerate(parts):
        ended_with_close = i < len(parts) - 1
        if not ended_with_close and "<tool_call>" not in segment:
            continue
        chunk = segment.rsplit("<tool_call>", 1)[-1]
        if "<function=" in chunk:
            out.extend(_parse_xml_tool_calls(chunk, specs))
            continue
        start = chunk.find("{")
        if start < 0:
            continue
        try:
            obj, _ = decoder.raw_decode(chunk[start:].strip())
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("name"):
            args = obj.get("arguments", obj.get("parameters", {}))
            out.append({"function": {"name": obj["name"], "arguments": args}})
    return out


def _strip_tool_call_markup(text):
    """Remove raw <tool_call> / <function=...> XML blocks from a final text reply."""
    cleaned = _TOOL_CALL_BLOCK_RE.sub("", text or "")
    cleaned = cleaned.replace("</tool_call>", "").replace("</function>", "")
    return cleaned.strip()


def _round_messages(msgs, is_final_with_calls):
    """Append an explicit synthesis nudge on the last tool-less round after tool calls."""
    if not is_final_with_calls:
        return msgs
    return list(msgs) + [{"role": "user", "content": _FINAL_SYNTHESIS_NUDGE}]


def _needs_synthesis_fallback(content, reasoning=""):
    """True when a final round emitted raw tool-call markup (or nothing) instead of an answer."""
    raw = (content or "").strip()
    if "tool_call>" in raw or "<tool_call" in raw or "<function=" in raw:
        return len(_strip_tool_call_markup(raw)) < 40
    return not raw and not (reasoning or "").strip()


def _build_synthesis_messages(initial_messages, calls_log):
    """Build a tool-free prompt with gathered tool outputs for a clean final synthesis pass."""
    per_call = max(1000, config.MAX_TOOL_RESULT_CHARS * 2 // max(1, len(calls_log)))
    notes = []
    for i, c in enumerate(calls_log, 1):
        res_s = str(c.get("result") or "")[:per_call]
        notes.append(f"[Fuente {i} · {c.get('tool')}]\n{res_s}")
    digest = "\n\n".join(notes)
    return list(initial_messages) + [{
        "role": "user",
        "content": (
            "Información ya recopilada en este turno (NO quedan herramientas disponibles; "
            "prohibido emitir <tool_call> o <function=...>):\n\n"
            f"{digest}\n\n"
            "Redacta ahora la respuesta final completa al usuario en español usando solo estos datos."
        ),
    }]


# Model id -> OpenAI base URL, for models served by an extra OpenAI-compatible backend
# (llama.cpp). Populated by list_local_models(); used to route chat to the right backend.
_openai_models = {}
_openai_refreshed_at = 0.0  # throttle for on-demand registry refreshes in _is_openai


def _list_openai_models():
    """Models exposed by the OpenAI-compatible backend (llama.cpp), or [] if unreachable.

    Also (re)populates the _openai_models registry so chat can route to it.
    """
    base = config.LLAMACPP_URL
    if not base:
        return []
    try:
        r = requests.get(f"{base}/models", timeout=3)
        r.raise_for_status()
        data = r.json().get("data", [])
    except Exception:
        log.debug("OpenAI backend not reachable at %s", base, exc_info=True)
        return []
    out = []
    for m in data:
        mid = m.get("id")
        if not mid:
            continue
        _openai_models[mid] = base
        low = mid.lower()
        # Servidores como mlx_vlm también listan modelos de voz/embeddings que no sirven para chat.
        kind = ("audio" if any(h in low for h in ("whisper", "parakeet", "tts", "kokoro"))
                else "embed" if any(h in low for h in config.EMBED_HINT) else "chat")
        # fits=True: llama.cpp already loaded it in the configured VRAM budget
        out.append({"name": mid, "size": 0, "gb": 0, "kind": kind,
                    "fits": True, "backend": backend_label(mid)})
    return out


def backend_label(model_id):
    """UI label for a model served by the OpenAI-compatible backend.

    Named by the engine, not the protocol: BACKEND_LABEL wins; else an id mentioning MLX is
    "MLX"; else the neutral "OpenAI-compat" (we can't know what's behind the endpoint).
    """
    if config.BACKEND_LABEL:
        return config.BACKEND_LABEL
    return "MLX" if "mlx" in (model_id or "").lower() else "OpenAI-compat"


# ---------------------------------------------------------------- Ollama
def list_local_models():
    """Returns ALL local models (ollama + any OpenAI-compatible backend; excludes :cloud).

    Each item: {name, size, gb, kind, fits}  kind in {chat, vision, embed};
    fits=False if it does not fit in VRAM (would run partially on CPU, slow).
    """
    out = []
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=8)
        r.raise_for_status()
        for m in r.json().get("models", []):
            name = m["name"]
            size = m.get("size", 0)
            if name.endswith(":cloud") or "cloud" in name:
                continue  # local only
            low = name.lower()
            if any(h in low for h in config.EMBED_HINT):
                kind = "embed"
            elif any(h in low for h in config.VISION_HINT):
                kind = "vision"
            else:
                kind = "chat"
            out.append({"name": name, "size": size, "gb": round(size / 1024**3, 1),
                        "kind": kind, "fits": size <= config.FIT_BYTES, "backend": "Ollama"})
    except Exception:
        # Ollama is optional when an OpenAI-compatible local backend (e.g. MLX) is configured.
        log.info("Ollama unavailable at %s; checking the OpenAI-compatible backend",
                 config.OLLAMA_URL, exc_info=True)
    out.sort(key=lambda x: x["name"])
    return out + _list_openai_models()


def chat_stream(model, messages, temperature=0.4):
    """Generates the local model's response in streaming (yields tokens)."""
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "options": {"temperature": temperature},
    }
    with requests.post(f"{config.OLLAMA_URL}/api/chat", json=payload, stream=True, timeout=300) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            data = json.loads(line)
            tok = data.get("message", {}).get("content", "")
            if tok:
                yield tok
            if data.get("done"):
                break


def context_limit(model):
    """Model's context window: the one loaded at runtime if running, otherwise the modelfile's.

    Models served by the OpenAI-compatible backend are unknown to Ollama (its /api/show
    would just 404), so they get the configured default directly.
    """
    if model in _openai_models:
        return config.DEFAULT_CTX
    try:
        for m in requests.get(f"{config.OLLAMA_URL}/api/ps", timeout=5).json().get("models", []):
            if m.get("name") == model and m.get("context_length"):
                return m["context_length"]
    except Exception:
        log.debug("could not read running context length for %r", model, exc_info=True)
    try:
        info = requests.post(f"{config.OLLAMA_URL}/api/show",
                             json={"model": model}, timeout=8).json().get("model_info", {})
        for k, v in info.items():
            if k.endswith(".context_length"):
                return v
    except Exception:
        log.debug("could not read modelfile context length for %r", model, exc_info=True)
    return config.DEFAULT_CTX  # backend didn't report one (e.g. llama.cpp) -> sane default


def _content_text(content):
    """Text of a message content: plain string, or the text parts of a multimodal list."""
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content
                         if isinstance(p, dict) and p.get("type") == "text")
    return str(content or "")


def _image_urls(content):
    if not isinstance(content, list):
        return []
    return [((p.get("image_url") or {}).get("url") or "") for p in content
            if isinstance(p, dict) and p.get("type") == "image_url"]


def _has_images(messages):
    return any(_image_urls(m.get("content")) or m.get("images") for m in messages or [])


def _ollama_messages(messages):
    """OpenAI multimodal content → ollama's native shape (string content + base64 ``images``).

    Messages with plain string content pass through untouched (same objects).
    """
    out = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            imgs = [u.split(",", 1)[1] for u in _image_urls(content)
                    if u.startswith("data:") and "," in u]
            m = {**m, "content": _content_text(content)}
            if imgs:
                m["images"] = imgs
        out.append(m)
    return out


def _check_response(r, messages):
    """raise_for_status, but a rejected request that carried images says so clearly."""
    if r.status_code >= 400 and _has_images(messages):
        try:
            detail = r.text[:200]
        except Exception:
            detail = ""
        raise RuntimeError(f"Este modelo no acepta imágenes (HTTP {r.status_code}"
                           f"{': ' + detail if detail else ''})")
    r.raise_for_status()


_IMAGE_TOKENS = 1000  # rough per-image context cost for the estimate below


def _ctx_estimate(msgs, measured):
    # with a warm kv-cache prompt_eval_count only counts new tokens;
    # we cover that case by estimating from characters (~4 chars/token)
    by_chars = sum(len(_content_text(m.get("content"))) for m in msgs) // 4
    by_chars += _IMAGE_TOKENS * sum(len(_image_urls(m.get("content"))) + len(m.get("images") or [])
                                    for m in msgs)
    return max(measured, by_chars)


def _err_text(resp):
    """Ollama's error text in lowercase (or '' if the response was OK)."""
    if resp.status_code < 400:
        return ""
    try:
        return (resp.json().get("error") or "").lower()
    except Exception:
        return resp.text.lower()


# ---------------------------------------------------------------- OpenAI-compatible backend (llama.cpp)
def _is_openai(model):
    """True if `model` is served by the OpenAI-compatible backend (llama.cpp)."""
    if model in _openai_models:
        return True
    # Registry empty, or populated before this model was served (e.g. the backend was still
    # loading at startup): refresh once instead of silently falling back to ollama.
    global _openai_refreshed_at
    import time as _t
    if config.LLAMACPP_URL and _t.time() - _openai_refreshed_at > 10:
        _openai_refreshed_at = _t.time()
        _list_openai_models()
    if model not in _openai_models and model == config.DEFAULT_MODEL and config.LLAMACPP_URL:
        # The backend did not answer /models in time (e.g. an on-demand llama-server still
        # waking up, ~40 s): trust the configured default instead of falling back to ollama
        # (404). The chat request itself has a long timeout and waits for the wake-up.
        log.info("modelo %r no listado aún en %s; uso el backend configurado",
                 model, config.LLAMACPP_URL)
        _openai_models[model] = config.LLAMACPP_URL
    return model in _openai_models


_OPENAI_DEFAULT_MAX_TOKENS = 2048


def _messages_tokens(msgs):
    """Rough token estimate for a message list, reusing the text/image heuristics."""
    total = 0
    for m in msgs or []:
        total += _ctx_estimate([m], 0)
        tc = m.get("tool_calls")
        if tc:
            total += len(json.dumps(tc, ensure_ascii=False)) // 4
    return total


def _specs_tokens(specs):
    if not specs:
        return 0
    return len(json.dumps(specs, ensure_ascii=False)) // 4


def _openai_context_budget(model, options):
    opts = options or {}
    if opts.get("num_ctx"):
        try:
            return max(1, int(opts["num_ctx"]))
        except (TypeError, ValueError):
            pass
    try:
        return max(1, int(context_limit(model) or config.DEFAULT_CTX))
    except Exception:
        return config.DEFAULT_CTX


def _reserve_output_tokens(options, budget):
    opts = options or {}
    n = opts.get("num_predict") or _OPENAI_DEFAULT_MAX_TOKENS
    try:
        n = max(0, int(n))
    except (TypeError, ValueError):
        n = _OPENAI_DEFAULT_MAX_TOKENS
    return min(n, max(256, budget // 4))


def _message_units(msgs):
    """Split messages into units that must be trimmed together.

    An assistant message with tool_calls and the tool messages answering it form a single
    unit, so trimming never leaves a ``tool`` result without its ``assistant(tool_calls)``.
    """
    units = []
    i = 0
    while i < len(msgs):
        m = msgs[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            j = i + 1
            while j < len(msgs) and msgs[j].get("role") == "tool":
                j += 1
            units.append((i, j))
            i = j
        else:
            units.append((i, i + 1))
            i += 1
    return units


_CTX_SAFETY = 1.1  # chars//4 underestimates Spanish/code, so leave a 10 % margin


def _prompt_tokens(msgs, specs):
    return int((_messages_tokens(msgs) + _specs_tokens(specs)) * _CTX_SAFETY)


def _fit_messages(model, messages, specs, options, extra_msgs=None):
    """Drop the oldest history units until the request fits the context budget.

    Budget is ``num_ctx`` when the user picked one, else the model's context limit.
    System messages and the unit containing the last user message (plus everything after
    it, i.e. the active tool loop) are never trimmed. ``extra_msgs`` (e.g. the final-round
    nudge) are counted in the budget without being trimmed. Returns (messages, dropped, budget).
    """
    sys_end = 0
    while sys_end < len(messages) and messages[sys_end].get("role") == "system":
        sys_end += 1
    sys_msgs, rest = messages[:sys_end], messages[sys_end:]
    units = _message_units(rest)
    if not units:
        return messages, 0, None
    last_user = -1
    for i, m in enumerate(rest):
        if m.get("role") == "user":
            last_user = i
    keep_idx = len(units) - 1
    if last_user >= 0:
        keep_idx = next(i for i, (s, e) in enumerate(units) if s <= last_user < e)

    budget = _openai_context_budget(model, options)
    reserve = _reserve_output_tokens(options, budget)
    extra = list(extra_msgs or [])

    def fits(msgs):
        return _prompt_tokens(msgs + extra, specs) + reserve <= budget

    if keep_idx == 0:
        return messages, 0, budget
    if fits(messages):
        return messages, 0, budget
    drop_units = 0
    while drop_units < keep_idx:
        drop_units += 1
        kept_rest = []
        for s, e in units[drop_units:]:
            kept_rest.extend(rest[s:e])
        if fits(sys_msgs + kept_rest):
            break
    kept_rest, dropped = [], 0
    for idx, (s, e) in enumerate(units):
        if idx < drop_units:
            dropped += e - s
        else:
            kept_rest.extend(rest[s:e])
    return sys_msgs + kept_rest, dropped, budget


def _fit_messages_info(model, messages, specs, options, extra_msgs=None):
    """Like _fit_messages, plus whether the kept prompt still fits the budget."""
    fitted, dropped, budget = _fit_messages(model, messages, specs, options, extra_msgs)
    if budget is None:
        return fitted, dropped, budget, True
    reserve = _reserve_output_tokens(options, budget)
    extra = list(extra_msgs or [])
    ok = _prompt_tokens(fitted + extra, specs) + reserve <= budget
    return fitted, dropped, budget, ok


def _payload_max_tokens(messages, specs, options, budget):
    """max_tokens capped to whatever room is left in the prompt budget (floor 256)."""
    opts = options or {}
    n = opts.get("num_predict")
    if not n:
        return None
    try:
        n = int(n)
    except (TypeError, ValueError):
        return None
    if not budget:
        return n
    room = budget - _prompt_tokens(messages, specs)
    return max(256, min(n, room))


def _fmt_context(n):
    if n >= 1024:
        return f"{n // 1024}k" if n % 1024 == 0 else f"{round(n / 1024)}k"
    return str(n)


def _trim_warning(dropped, budget):
    plural = "s" if dropped != 1 else ""
    return (f"Recorté {dropped} mensaje{plural} antiguo{plural} para caber en "
            f"{_fmt_context(budget)} de contexto")


def _no_fit_warning(budget):
    return (f"Este turno no cabe en {_fmt_context(budget)} de contexto: "
            "sube Contexto o baja Máx. tokens en ⚙.")


def _turn_warning(dropped, budget, no_fit):
    if no_fit and budget:
        return _no_fit_warning(budget)
    if dropped:
        return _trim_warning(dropped, budget)
    return None


def _emit_warning(on_warning, dropped, budget, no_fit):
    msg = _turn_warning(dropped, budget, no_fit)
    if not msg:
        return
    if on_warning:
        on_warning(msg)
    else:
        log.warning(msg)


def _openai_payload(model, messages, temperature, options, think=None, max_tokens=None):
    payload = {"model": model, "messages": messages, "temperature": temperature}
    opts = options or {}
    if opts.get("top_p") is not None:
        payload["top_p"] = opts["top_p"]
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    elif opts.get("num_predict"):
        payload["max_tokens"] = opts["num_predict"]
    # think=None -> model default; only an explicit False disables reasoning. Disabling it
    # on None broke tool-call synthesis (tool ran, empty reply). Qwen reads this via its template.
    if think is False:
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    return payload


def _run_tool(name, args, bridge, seen=None):
    """Execute a tool (MCP bridge or local) and return its string result.

    ``seen``, if given, is a set shared across one round loop: repeating the exact same
    (name, args) call is a stall, not progress (typically a model stuck retrying a failed
    lookup until max_rounds cuts the whole turn) — short-circuit it without re-executing
    and nudge the model to try something else instead of burning the round budget.
    """
    if seen is not None:
        # default=str: args siempre vienen de JSON (del tool_calls del modelo), así que en la
        # práctica son solo tipos serializables; default=str es solo defensivo, no una ruta real.
        key = (name, json.dumps(args, sort_keys=True, default=str))
        if key in seen:
            return (f"Ya llamaste a {name} con estos mismos argumentos en este turno y no "
                     "avanzó. No lo repitas: prueba otra tool o argumentos distintos, o "
                     "responde ya con lo que tengas.")
        seen.add(key)
    import tools as tools_mod
    if isinstance(args, dict) and "__invalid_json__" in args:
        raw = args["__invalid_json__"]
        return (f"Error: los arguments de {name} llegaron como JSON inválido o truncado "
                f"({len(raw)} chars; cola: …{raw[-120:]}). Probablemente la generación se "
                "cortó por max_tokens. Reintenta con un contenido más corto o en partes.")
    if bridge and name in bridge.tools:
        if not tools_mod._hard_allowed(name):
            return f"Error: la tool '{name}' no está permitida en esta instancia."
        try:
            out = bridge.call(name, args)
        except Exception as e:
            return f"Error ejecutando {name}: {e}"
    else:
        out = tools_mod.execute(name, args)
    return _cap_tool_result(out)


def _cap_tool_result(out):
    """Truncate oversized tool payloads so local 4B/9B context windows don't overflow."""
    text = str(out)
    limit = getattr(config, "MAX_TOOL_RESULT_CHARS", 8000)
    if limit > 0 and len(text) > limit:
        omitted = len(text) - limit
        return f"{text[:limit]}\n...[truncado: {omitted} chars omitidos; pide limit menor u offset]"
    return text


def _openai_collect_calls(streamed, content, specs):
    """[{name, args}] from streamed OpenAI tool_calls; falls back to <tool_call> text."""
    calls = []
    for idx in sorted(streamed):
        slot = streamed[idx]
        if not slot["name"]:
            continue
        try:
            args = json.loads(slot["args"]) if slot["args"].strip() else {}
        except ValueError:
            # truncated (max_tokens) or malformed JSON: never execute with {} — tag it so
            # _run_tool can tell the model what happened and it can retry sensibly
            args = {"__invalid_json__": slot["args"]}
        calls.append({"name": slot["name"], "args": args})
    if not calls and specs:  # some models write the tool call as text instead
        calls = [{"name": tc["function"]["name"], "args": tc["function"]["arguments"]}
                 for tc in _parse_text_tool_calls(content, specs)]
    return calls


def _openai_assistant_turn(calls):
    """OpenAI-style tool_calls list for the assistant message that requested them."""
    return [{"id": f"call_{i}", "type": "function",
             "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
            for i, c in enumerate(calls)]


def _merge_openai_usage(usage, u):
    if not u:
        return
    usage["total"] = usage["ctx"] = u.get("total_tokens", 0)
    usage["gen"] += u.get("completion_tokens", 0)


class _StreamTokenFilter:
    """Holds leading '<...' tokens on a final round until sure it isn't <tool_call> markup."""

    def __init__(self, active=False):
        self.active = active
        self.decided = not active
        self.suppressed = False
        self.pending = []
        self.so_far = []

    def push(self, token):
        self.so_far.append(token)
        if self.suppressed:
            return ()
        if self.decided:
            if self.active:
                joined = "".join(self.so_far)
                if "<tool_call" in joined or "<function=" in joined:
                    self.suppressed = True
                    return ()
            return (token,)
        self.pending.append(token)
        lead = "".join(self.pending).lstrip()
        if not lead:
            return ()
        if lead.startswith("<"):
            if lead.startswith(("<tool_call", "<function=", "</tool_call")):
                self.pending.clear()
                self.decided = True
                self.suppressed = True
                return ()
            if len(lead) < 12 and "\n" not in lead and ">" not in lead:
                return ()
        out = tuple(self.pending)
        self.pending.clear()
        self.decided = True
        return out

    def flush(self):
        if self.suppressed or not self.pending:
            return ()
        out = tuple(self.pending)
        self.pending.clear()
        self.decided = True
        return out


def _openai_stream_once(base, payload, suppress_tool_prefix=False):
    """Execute one streaming OpenAI /chat/completions call, yielding think/token events."""
    r = requests.post(f"{base}/chat/completions", json=payload, stream=True, timeout=600)
    _check_response(r, payload.get("messages"))
    parts, reasoning, streamed, last_usage = [], [], {}, None
    filt = _StreamTokenFilter(active=suppress_tool_prefix)
    stray, saw_data = [], False  # non-SSE lines: some backends answer errors as plain JSON
    for raw in r.iter_lines():
        if not raw:
            continue
        line = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        if not line.startswith("data:"):
            if len(stray) < 50:
                stray.append(line)
            continue
        saw_data = True
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            obj = json.loads(data)
        except ValueError:
            continue
        choices = obj.get("choices") or []
        if choices:
            delta = choices[0].get("delta") or {}
            # reasoning models split thinking into reasoning_content; stream it for
            # live feedback, but the final reply is the answer (content)
            rtok = delta.get("reasoning_content")
            if rtok:
                reasoning.append(rtok)
                yield ("think", rtok)  # separate channel: collapsible reasoning in the UI
            token = delta.get("content")
            if token:
                parts.append(token)
                for out_tok in filt.push(token):
                    yield ("token", out_tok)
            for tc in (delta.get("tool_calls") or []):  # arrive fragmented, by index
                slot = streamed.setdefault(tc.get("index", 0), {"name": "", "args": ""})
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] = fn["name"]
                if fn.get("arguments"):
                    slot["args"] += fn["arguments"]
        if obj.get("error"):
            raise _backend_error(obj["error"], payload.get("messages"))
        if obj.get("usage"):
            last_usage = obj["usage"]
    if not saw_data and stray:
        try:
            body = json.loads("\n".join(stray))
        except ValueError:
            body = None
        if isinstance(body, dict) and body.get("error"):
            raise _backend_error(body["error"], payload.get("messages"))
        log.warning("OpenAI backend answered without SSE events: %s", "\n".join(stray)[:300])
    for out_tok in filt.flush():
        yield ("token", out_tok)
    return "".join(parts), reasoning, streamed, last_usage


def _backend_error(err, messages):
    """RuntimeError for an error object returned inside a 200 response."""
    msg = err.get("message") if isinstance(err, dict) else str(err)
    if _has_images(messages):
        return RuntimeError(f"Este modelo no acepta imágenes o falló al procesarlas: {msg}")
    return RuntimeError(f"Backend OpenAI-compatible: {msg}")


def _openai_stream(base, model, messages, temperature=0.4, options=None, think=None,
                   specs=None, bridge=None, max_rounds=None):
    """Stream a chat from an OpenAI-compatible backend, WITH tool support.

    Yields ("token", str), ("tool", (name, args)) and a final ("done", {reply, calls, usage}).
    """
    if specs:  # tool-calling es poco fiable con reasoning on (modelo abliterated): forzar off
        think = False
    max_rounds = max_rounds or config.MAX_TOOL_ROUNDS
    msgs = list(messages)
    calls_log = []
    seen = set()
    usage = {"total": 0, "ctx": 0, "rounds": 0, "gen": 0}
    trim_dropped, trim_budget, no_fit = 0, None, False
    for _round in range(max_rounds):
        # última ronda: no ofrecer tools → el modelo DEBE sintetizar una respuesta con lo
        # que ya juntó, en vez de seguir llamando tools y morir en "corté el loop".
        _specs = specs if _round < max_rounds - 1 else None
        is_final = bool(specs and _round == max_rounds - 1 and calls_log)
        nudge = [{"role": "user", "content": _FINAL_SYNTHESIS_NUDGE}] if is_final else None
        msgs, dropped, budget, fits = _fit_messages_info(
            model, msgs, _specs, options, nudge)
        trim_dropped += dropped
        if budget:
            trim_budget = budget
        if not fits:
            no_fit = True
        round_msgs = _round_messages(msgs, is_final)
        payload = _openai_payload(
            model, round_msgs, temperature, options, think,
            max_tokens=_payload_max_tokens(round_msgs, _specs, options, budget))
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        if _specs:
            payload["tools"] = _specs
        content, reasoning, streamed, step_u = yield from _openai_stream_once(
            base, payload, suppress_tool_prefix=is_final)
        _merge_openai_usage(usage, step_u)
        usage["rounds"] += 1
        calls = _openai_collect_calls(streamed, content, _specs)
        if not calls:
            if is_final and _needs_synthesis_fallback(content, "".join(reasoning)):
                fb_msgs, fb_dropped, fb_budget, fb_fits = _fit_messages_info(
                    model, _build_synthesis_messages(messages, calls_log), None, options)
                trim_dropped += fb_dropped
                if fb_budget:
                    trim_budget = fb_budget
                if not fb_fits:
                    no_fit = True
                fb_payload = _openai_payload(
                    model, fb_msgs, temperature, options, think,
                    max_tokens=_payload_max_tokens(fb_msgs, None, options, fb_budget))
                fb_payload["stream"] = True
                fb_payload["stream_options"] = {"include_usage": True}
                content, fb_reasoning, _, fb_u = yield from _openai_stream_once(
                    base, fb_payload, suppress_tool_prefix=True)
                reasoning.extend(fb_reasoning)
                _merge_openai_usage(usage, fb_u)
                usage["rounds"] += 1
            warn = _turn_warning(trim_dropped, trim_budget, no_fit)
            if warn:
                yield ("warning", warn)
            reply = _strip_tool_call_markup(content) if calls_log else content
            yield ("done", {"reply": reply or "".join(reasoning), "calls": calls_log, "usage": usage})
            return
        oai = _openai_assistant_turn(calls)
        msgs.append({"role": "assistant", "content": content, "tool_calls": oai})
        for i, c in enumerate(calls):
            yield ("tool", (c["name"], c["args"]))
            result = _run_tool(c["name"], c["args"], bridge, seen)
            calls_log.append({"tool": c["name"], "args": c["args"], "result": result})
            yield ("tool_result", (c["name"], result))
            msgs.append({"role": "tool", "tool_call_id": oai[i]["id"], "content": str(result)})
    warn = _turn_warning(trim_dropped, trim_budget, no_fit)
    if warn:
        yield ("warning", warn)
    yield ("done", {"reply": "⚠️ Corté el loop: máximo de rondas de tools.",
                    "calls": calls_log, "usage": usage})


def _openai_call(base, model, messages, temperature=0.4, options=None, think=None,
                 specs=None, bridge=None, on_tool=None, max_rounds=None, on_warning=None):
    """Non-streaming chat from an OpenAI-compatible backend, WITH tool support.

    Returns (reply, tool_calls_log, usage).
    """
    if specs:  # tool-calling es poco fiable con reasoning on (modelo abliterated): forzar off
        think = False
    max_rounds = max_rounds or config.MAX_TOOL_ROUNDS
    msgs = list(messages)
    calls_log = []
    seen = set()
    usage = {"total": 0, "ctx": 0, "rounds": 0, "gen": 0}
    trim_dropped, trim_budget, no_fit = 0, None, False
    for _round in range(max_rounds):
        # última ronda: sin tools → obliga a sintetizar respuesta (no "corté el loop").
        _specs = specs if _round < max_rounds - 1 else None
        is_final = bool(specs and _round == max_rounds - 1 and calls_log)
        nudge = [{"role": "user", "content": _FINAL_SYNTHESIS_NUDGE}] if is_final else None
        msgs, dropped, budget, fits = _fit_messages_info(
            model, msgs, _specs, options, nudge)
        trim_dropped += dropped
        if budget:
            trim_budget = budget
        if not fits:
            no_fit = True
        round_msgs = _round_messages(msgs, is_final)
        payload = _openai_payload(
            model, round_msgs, temperature, options, think,
            max_tokens=_payload_max_tokens(round_msgs, _specs, options, budget))
        if _specs:
            payload["tools"] = _specs
        r = requests.post(f"{base}/chat/completions", json=payload, timeout=600)
        _check_response(r, payload.get("messages"))
        d = r.json()
        _merge_openai_usage(usage, d.get("usage"))
        usage["rounds"] += 1
        msg = d["choices"][0]["message"]
        content = msg.get("content") or ""
        calls = []
        for tc in (msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            if not fn.get("name"):
                continue
            raw = fn.get("arguments") or ""
            try:
                args = json.loads(raw) if raw.strip() else {}
            except ValueError:
                # truncated/malformed JSON: never execute with {} (same as the streaming path)
                args = {"__invalid_json__": raw}
            calls.append({"name": fn["name"], "args": args})
        if not calls and _specs:
            calls = [{"name": tc["function"]["name"], "args": tc["function"]["arguments"]}
                     for tc in _parse_text_tool_calls(content, _specs)]
        if not calls:
            if is_final and _needs_synthesis_fallback(content):
                fb_msgs, fb_dropped, fb_budget, fb_fits = _fit_messages_info(
                    model, _build_synthesis_messages(messages, calls_log), None, options)
                trim_dropped += fb_dropped
                if fb_budget:
                    trim_budget = fb_budget
                if not fb_fits:
                    no_fit = True
                fb_payload = _openai_payload(
                    model, fb_msgs, temperature, options, think,
                    max_tokens=_payload_max_tokens(fb_msgs, None, options, fb_budget))
                fb_r = requests.post(f"{base}/chat/completions", json=fb_payload, timeout=600)
                fb_r.raise_for_status()
                fb_d = fb_r.json()
                _merge_openai_usage(usage, fb_d.get("usage"))
                usage["rounds"] += 1
                content = (fb_d["choices"][0]["message"].get("content") or "")
            _emit_warning(on_warning, trim_dropped, trim_budget, no_fit)
            reply = _strip_tool_call_markup(content) if calls_log else content
            return reply, calls_log, usage
        oai = _openai_assistant_turn(calls)
        msgs.append({"role": "assistant", "content": content, "tool_calls": oai})
        for i, c in enumerate(calls):
            if on_tool:
                on_tool(c["name"], c["args"])
            result = _run_tool(c["name"], c["args"], bridge, seen)
            calls_log.append({"tool": c["name"], "args": c["args"], "result": result})
            msgs.append({"role": "tool", "tool_call_id": oai[i]["id"], "content": str(result)})
    _emit_warning(on_warning, trim_dropped, trim_budget, no_fit)
    return "⚠️ Corté el loop: máximo de rondas de tools.", calls_log, usage


def _ollama_post(payload, specs, _specs, think, stream):
    """POST to Ollama /api/chat, degrading tools/think if the model rejects them.

    Multimodal (OpenAI-style) content is converted to ollama's ``images`` field here, the
    single choke point every ollama call goes through.
    """
    payload["messages"] = _ollama_messages(payload.get("messages") or [])
    r = None
    for _attempt in range(3):
        r = requests.post(f"{config.OLLAMA_URL}/api/chat", json=payload, stream=stream, timeout=600)
        if r.status_code < 400:
            break
        err = _err_text(r)
        changed = False
        if _specs and "support tools" in err:
            specs = _specs = None
            changed = True
            payload.pop("tools", None)
        if think is not None and "think" in err:
            think, changed = None, True
            payload.pop("think", None)
        if not changed:
            break
    _check_response(r, payload["messages"])
    return r, specs, _specs, think


def _ollama_stream_once(payload, specs, _specs, think, suppress_tool_prefix=False):
    """Execute one streaming Ollama /api/chat call, yielding think/token events."""
    r, specs, _specs, think = _ollama_post(payload, specs, _specs, think, stream=True)
    content_parts, tool_calls, step, gen = [], [], 0, 0
    filt = _StreamTokenFilter(active=suppress_tool_prefix)
    for line in r.iter_lines():
        if not line:
            continue
        data = json.loads(line)
        if data.get("error"):
            raise RuntimeError(f"Ollama: {data['error']}")
        msg = data.get("message", {})
        think_tok = msg.get("thinking")  # ollama puts reasoning here when think=True
        if think_tok:
            yield ("think", think_tok)
        tok = msg.get("content", "")
        if tok:
            content_parts.append(tok)
            for out_tok in filt.push(tok):
                yield ("token", out_tok)
        if msg.get("tool_calls"):
            tool_calls.extend(msg["tool_calls"])
        if data.get("done"):
            step = data.get("prompt_eval_count", 0) + data.get("eval_count", 0)
            gen = data.get("eval_count", 0)
    for out_tok in filt.flush():
        yield ("token", out_tok)
    return "".join(content_parts), tool_calls, step, gen, specs, _specs, think


def chat_with_tools(model, messages, temperature=0.4, max_rounds=None, on_tool=None, bridge=None,
                    use_tools=True, tool_groups=None, think=None, options=None, on_warning=None):
    """Agent loop: the model requests tools, we execute them and return the result.

    Returns (final_response, tool_calls_log, usage). usage = {"total": tokens
    processed across all rounds, "ctx": context used at the end, "rounds": n}.
    on_tool(name, args) is called before executing each tool. bridge is an
    optional MCPBridge whose tools are added to the local ones.

    use_tools=False → no local tools are offered (MCP tools from ``bridge`` still
    apply if connected). ``tool_groups`` optionally filters local tools by group
    (web, vault, html, workspace, skills). think: None=model default, True/False
    forces reasoning mode.
    """
    import tools
    local_specs = tools.specs_for(tool_groups) if use_tools else []
    mcp_specs = [s for s in (bridge.specs if bridge else [])
                 if tools._hard_allowed(s["function"]["name"])]
    specs = (local_specs + mcp_specs) or None
    if _is_openai(model):  # OpenAI-compatible backend (llama.cpp)
        return _openai_call(_openai_models[model], model, messages, temperature, options,
                            think=think, specs=specs, bridge=bridge, on_tool=on_tool,
                            max_rounds=max_rounds, on_warning=on_warning)
    max_rounds = max_rounds or config.MAX_TOOL_ROUNDS
    msgs = list(messages)
    calls_log = []
    seen = set()
    usage = {"total": 0, "ctx": 0, "rounds": 0, "gen": 0}
    for _round in range(max_rounds):
        # última ronda: sin tools → obliga a sintetizar respuesta (no "corté el loop").
        _specs = specs if _round < max_rounds - 1 else None
        is_final = bool(specs and _round == max_rounds - 1 and calls_log)
        round_msgs = _round_messages(msgs, is_final)
        payload = {"model": model, "messages": round_msgs, "stream": False, "keep_alive": "30m",
                   "options": {"temperature": temperature, **(options or {})}}
        if _specs:
            payload["tools"] = _specs
        if think is not None:
            payload["think"] = think
        r, specs, _specs, think = _ollama_post(payload, specs, _specs, think, stream=False)
        data = r.json()
        msg = data["message"]
        step = data.get("prompt_eval_count", 0) + data.get("eval_count", 0)
        usage["total"] += step
        usage["gen"] += data.get("eval_count", 0)
        usage["rounds"] += 1
        usage["ctx"] = _ctx_estimate(round_msgs + [msg], step)
        content = msg.get("content", "")
        tool_calls = msg.get("tool_calls")
        if not tool_calls:
            parsed = _parse_text_tool_calls(content, _specs) if _specs else []
            if not parsed:
                if is_final and _needs_synthesis_fallback(content):
                    fb_msgs = _build_synthesis_messages(messages, calls_log)
                    fb_payload = {"model": model, "messages": fb_msgs, "stream": False,
                                  "keep_alive": "30m",
                                  "options": {"temperature": temperature, **(options or {})}}
                    if think is not None:
                        fb_payload["think"] = think
                    fb_r, _, _, _ = _ollama_post(fb_payload, None, None, think, stream=False)
                    fb_data = fb_r.json()
                    fb_msg = fb_data["message"]
                    fb_step = fb_data.get("prompt_eval_count", 0) + fb_data.get("eval_count", 0)
                    usage["total"] += fb_step
                    usage["gen"] += fb_data.get("eval_count", 0)
                    usage["rounds"] += 1
                    usage["ctx"] = _ctx_estimate(fb_msgs + [fb_msg], fb_step)
                    content = fb_msg.get("content", "")
                reply = _strip_tool_call_markup(content) if calls_log else content
                return reply, calls_log, usage
            # model wrote the tool call as text; rescue it and run it
            tool_calls = parsed
            msgs.append({"role": "assistant", "content": content})
        else:
            msgs.append(msg)
        for tc in tool_calls:
            fn = tc.get("function", {})
            name, args = fn.get("name", "?"), fn.get("arguments") or {}
            if on_tool:
                on_tool(name, args)
            result = _run_tool(name, args, bridge, seen)
            calls_log.append({"tool": name, "args": args, "result": result})
            msgs.append({"role": "tool", "tool_name": name, "content": result})
    return "⚠️ Corté el loop: se alcanzó el máximo de rondas de tools.", calls_log, usage


def chat_stream_with_tools(model, messages, temperature=0.4, max_rounds=None, bridge=None,
                           use_tools=True, tool_groups=None, think=None, options=None):
    """Same as chat_with_tools but STREAMING: it's an event generator.

    Yields tuples (kind, payload):
      ("token", str)              -> a chunk of the final response (to render live)
      ("tool",  (name,args))      -> a tool is about to be executed
      ("tool_result", (name,res)) -> result of the executed tool
      ("done",  {"reply","calls","usage"}) -> end, with the complete result
    Resolves the tool rounds in streaming; the final text tokens come out live.
    """
    import tools
    local_specs = tools.specs_for(tool_groups) if use_tools else []
    mcp_specs = [s for s in (bridge.specs if bridge else [])
                 if tools._hard_allowed(s["function"]["name"])]
    specs = (local_specs + mcp_specs) or None
    if _is_openai(model):  # OpenAI-compatible backend (llama.cpp)
        yield from _openai_stream(_openai_models[model], model, messages, temperature,
                                  options, think, specs=specs, bridge=bridge,
                                  max_rounds=max_rounds)
        return
    max_rounds = max_rounds or config.MAX_TOOL_ROUNDS
    msgs = list(messages)
    calls_log = []
    seen = set()
    usage = {"total": 0, "ctx": 0, "rounds": 0, "gen": 0}
    for _round in range(max_rounds):
        # última ronda: no ofrecer tools → el modelo DEBE sintetizar una respuesta con lo
        # que ya juntó, en vez de seguir llamando tools y morir en "corté el loop".
        _specs = specs if _round < max_rounds - 1 else None
        is_final = bool(specs and _round == max_rounds - 1 and calls_log)
        round_msgs = _round_messages(msgs, is_final)
        payload = {"model": model, "messages": round_msgs, "stream": True, "keep_alive": "30m",
                   "options": {"temperature": temperature, **(options or {})}}
        if _specs:
            payload["tools"] = _specs
        if think is not None:
            payload["think"] = think

        content, tool_calls, step, gen, specs, _specs, think = yield from _ollama_stream_once(
            payload, specs, _specs, think, suppress_tool_prefix=is_final)
        usage["total"] += step
        usage["gen"] += gen
        usage["rounds"] += 1
        usage["ctx"] = _ctx_estimate(round_msgs + [{"role": "assistant", "content": content}], step)

        if not tool_calls:
            parsed = _parse_text_tool_calls(content, _specs) if _specs else []
            if not parsed:
                if is_final and _needs_synthesis_fallback(content):
                    fb_msgs = _build_synthesis_messages(messages, calls_log)
                    fb_payload = {"model": model, "messages": fb_msgs, "stream": True,
                                  "keep_alive": "30m",
                                  "options": {"temperature": temperature, **(options or {})}}
                    if think is not None:
                        fb_payload["think"] = think
                    content, _, fb_step, fb_gen, _, _, _ = yield from _ollama_stream_once(
                        fb_payload, None, None, think, suppress_tool_prefix=True)
                    usage["total"] += fb_step
                    usage["gen"] += fb_gen
                    usage["rounds"] += 1
                    usage["ctx"] = _ctx_estimate(
                        fb_msgs + [{"role": "assistant", "content": content}], fb_step)
                reply = _strip_tool_call_markup(content) if calls_log else content
                yield ("done", {"reply": reply, "calls": calls_log, "usage": usage})
                return
            # model wrote the tool call as text; rescue it and run it
            tool_calls = parsed
            msgs.append({"role": "assistant", "content": content})
        else:
            msgs.append({"role": "assistant", "content": content, "tool_calls": tool_calls})
        for tc in tool_calls:
            fn = tc.get("function", {})
            name, args = fn.get("name", "?"), fn.get("arguments") or {}
            yield ("tool", (name, args))
            result = _run_tool(name, args, bridge, seen)
            calls_log.append({"tool": name, "args": args, "result": result})
            yield ("tool_result", (name, result))
            msgs.append({"role": "tool", "tool_name": name, "content": result})
    yield ("done", {"reply": "⚠️ Corté el loop: máximo de rondas de tools.",
                    "calls": calls_log, "usage": usage})


# ---------------------------------------------------------------- Corpus / RAG
def corpus_search(query, limit=6):
    """Searches in Qdrant (via the corpus API) and normalizes the hits."""
    r = requests.post(
        f"{config.CORPUS_URL}/corpus/search",
        headers={"X-API-Key": config.CORPUS_KEY, "Content-Type": "application/json"},
        json={"q": query, "limit": limit},
        timeout=20,
    )
    r.raise_for_status()
    hits = r.json().get("hits", [])
    res = []
    for h in hits:
        p = h.get("payload", {})
        res.append({
            "file": p.get("filename", "?"),
            "page": p.get("page", "?"),
            "score": round(h.get("score", 0), 3),
            "text": (p.get("text") or "").strip(),
            "summary": (p.get("summary") or "").strip(),
        })
    return res


def build_rag_context(hits):
    """Builds the cited context block that gets injected into the local model."""
    blocks = []
    for i, h in enumerate(hits, 1):
        body = h["text"] or h["summary"]
        blocks.append(f"[{i} · {h['file']} · p.{h['page']}]\n{body}")
    return "\n\n".join(blocks)


def corpus_ok():
    try:
        requests.get(
            f"{config.CORPUS_URL}/health",
            headers={"X-API-Key": config.CORPUS_KEY},
            timeout=5,
        ).raise_for_status()
        return True
    except Exception:
        log.debug("corpus health check failed", exc_info=True)
        return False
