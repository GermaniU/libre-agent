# Arquitectura de LocalAgent: LLM, harness y gateways

> Para qué sirve este documento: entender **qué se envía, a quién y dónde empieza y termina
> cada pieza**. Todo lo que aparece aquí está verificado contra el código y contra una captura
> real de un turno (`scripts/capture_turn.py`; ver §6 para reproducirla).

> Visión general del proyecto (módulos, MCP, memoria, seguridad): [`como-funciona.md`](como-funciona.md).
> Este documento es el corte transversal: qué viaja entre capas.

## 1. En una frase

LocalAgent es **un harness pequeño** (el "motor del agente") con **gateways delgados** encima
(las puertas por donde entra la gente), conectado a **un LLM** que no sabe nada de todo lo anterior.

```
 Personas                Navegador (SPA web/)        Telegram              Streamlit
                               │ HTTP + NDJSON          │ Bot API             │ widgets
 ──────────────────────────────┼────────────────────────┼─────────────────────┼──────────
 GATEWAYS (transporte          api.py              telegram_bot.py         app.py
 + guardar sesiones)           (FastAPI :8586)     (long polling)          (UI clásica)
                               └───────────────┬────────┴─────────────────────┘
 ──────────────────────────────────────────────┼─────────────────────────────────────────
 HARNESS (el agente)          agent.run_turn()   ← el MISMO loop para los tres gateways
                              ├─ arma el system prompt: SOUL + AGENTS.md + skills + memoria
                              ├─ loop de tools (clients.py): ronda → ¿pidió tool? → ejecuta → otra ronda
                              ├─ tools locales (tools.py)  y  tools MCP (mcp_bridge.py)
                              ├─ memoria: recall antes / guardado después (memory.py)
                              ├─ verificador de fuentes (verify.py) y traza (trace.py)
                              └─ perfil activo (profiles.py): qué SOUL, tools, vault, memoria, MCP
 ──────────────────────────────────────────────┼─────────────────────────────────────────
                                               │ HTTP: POST /v1/chat/completions (JSON)
 LLM (servidor de modelo)          mlx_vlm :8081  ·  Ollama  ·  llama.cpp  (intercambiables)
                                   Qwen3.5-4B… → pesos en memoria + plantilla de chat
```

## 2. Dónde empieza y termina el LLM

El LLM es **solo el proceso del modelo** (`mlx_vlm.server` en `127.0.0.1:8081`). Su contrato
completo es un endpoint HTTP:

- **Entra:** un JSON con `messages` (lista de mensajes con rol), `tools` (esquemas JSON de las
  funciones que *podría* pedir) y parámetros (`temperature`, `max_tokens`, `enable_thinking`…).
- **Sale:** texto, token por token (streaming SSE), **o** una petición de tool
  (`tool_calls: [{name, arguments}]`). Nada más.

Lo que el LLM **no** hace (y que la gente suele atribuirle):

| Cree uno que el LLM… | En realidad |
|---|---|
| ejecuta las tools | Solo **pide** una tool con argumentos. La ejecuta el harness (`clients._run_tool`). |
| recuerda la conversación | Es **sin estado**: en cada ronda se le reenvía *todo* el historial. |
| conoce el perfil, la sesión o el usuario | Solo ve el texto del `system` que arma el harness. El perfil no viaja. |
| sabe qué es un MCP | Las tools MCP le llegan con el mismo formato que las locales (`servidor__tool`). |
| tiene memoria persistente | La "memoria" son líneas que el harness pega en el `system` antes de llamarlo. |
| decide cuántas vueltas da | El harness limita las rondas (`MAX_TOOL_ROUNDS`, default 6). |

Dentro del servidor del modelo pasa algo más: la **plantilla de chat** (chat template) convierte
ese JSON en un único texto con marcas especiales (`<|im_start|>system…`, `<tool_call>…`), el
modelo predice tokens y el servidor vuelve a convertir esas marcas en JSON. Eso es lo último
que hay antes de los pesos; de ahí hacia arriba todo es software normal.

## 3. El harness (el agente propiamente)

Es lo que convierte "un modelo que completa texto" en "un agente". Vive en:

| Archivo | Qué hace en cada turno |
|---|---|
| `agent.py` | `run_turn()`: **el** loop compartido. `build_system()` arma el system prompt. `finalize()` guarda memoria y traza. |
| `clients.py` | Habla con el LLM (OpenAI-compatible u Ollama). Loop de rondas de tools, parseo de tool calls (incluso las que el modelo escribe como texto/XML), límites y síntesis final. |
| `tools.py` | Tools locales (web, vault, archivos, HTML, memoria, fecha) y sus esquemas. Respeta `tools_allowed` del perfil. |
| `mcp_bridge.py` | Conecta servidores MCP (stdio/HTTP), expone sus tools y mantiene un pool de conexiones por perfil. |
| `memory.py` / `profile_files.py` | Memoria: recall antes de responder y guardado después (backend archivo `MEMORY.md`/`USER.md` o MCP). |
| `profiles.py` | Perfil activo por request (ContextVar). Cambia SOUL, tools, vault, memoria y MCP sin reiniciar. |
| `verify.py` | Revisa la respuesta: ¿cita algo que no leyó en este turno? Agrega la nota "Verificador de fuentes". |
| `uploads.py` | Convierte adjuntos en contenido para el LLM (texto pegado o imagen multimodal). |
| `trace.py` | Escribe `trace.jsonl` con cada turno (prompt, tools, tokens, tiempo). |

**El system prompt se arma en cada turno** (`agent.build_system`), en este orden:

1. `SOUL.md` del perfil (identidad y reglas).
2. `AGENTS.md` (cómo trabaja), si existe.
3. Catálogo de skills, si el perfil permite `use_skill`.
4. Bloque de memoria (`MEMORY.md`/`USER.md`) o hechos recuperados por búsqueda.

Tamaño real medido en los perfiles locales (no en el repo):

| Perfil | System prompt | Esquemas de tools | Se envía en **cada ronda** |
|---|---|---|---|
| tutor (SOUL largo + vault) | ~10 200 chars ≈ 2 500 tokens | 5 tools ≈ 670 tokens | ≈ 3 200 tokens + historial |
| libre (SOUL corto + web) | ~1 400 chars ≈ 360 tokens | 3 tools ≈ 270 tokens | ≈ 630 tokens + historial |

Por eso un turno con 3 tools cuesta ~4 veces el system prompt: cada ronda lo reenvía completo.

## 3.5 Parámetros de inferencia: también son arquitectura

Igual que con los mensajes, **el modelo no sabe nada de estos parámetros si el harness no los
manda en cada llamada**. Y cada backend tiene su default (y sus trampas). Estado real verificado
en el código de LocalAgent y del servidor `mlx_vlm`:

| Parámetro | Qué manda LocalAgent | Con Ollama | Con MLX (`mlx_vlm`) | Trampa |
|---|---|---|---|---|
| **Contexto** (`num_ctx`) | La web solo lo manda si eliges un tamaño (default `auto` → no se manda). Telegram nunca lo manda. | Va en `options.num_ctx`. Si falta, Ollama usa su default (chico). | `_openai_payload` no reenvía `num_ctx` (y `mlx_vlm` no lo acepta por request): el presupuesto lo aplica **LocalAgent**. Efectivo = `num_ctx` elegido o `context_limit(model)` (`DEFAULT_CTX` si el backend no reporta). Antes de cada llamada estima system + historial + esquemas de tools + `max_tokens`; si no cabe, recorta el historial más viejo (emite evento `warning`), nunca el system ni el último mensaje del usuario, y conserva cada `assistant(tool_calls)` junto a sus mensajes `tool`. **No se usa `--max-kv-size`** porque en `mlx_vlm` crea un `RotatingKVCache(keep=0)` que al llenarse descarta los tokens más viejos —empezando por el system prompt— sin avisar. | En Ollama, si el prompt no cabe **trunca en silencio desde el inicio**: lo primero que se pierde es el system prompt (SOUL, skills, memoria) y el agente "olvida quién es" sin error. Más contexto = más memoria para el KV cache. `DEFAULT_CTX` (32 768) alimenta la barra de contexto y la compactación. |
| **Máx. tokens** (`num_predict` / `max_tokens`) | Web: 8192 por defecto. Telegram: `TELEGRAM_MAX_TOKENS` (8192 por defecto). | `options.num_predict` | `max_tokens`; si falta, **2048** (`MLX_VLM_MAX_TOKENS`). | Bajo = respuestas cortadas. Con *thinking*, el razonamiento consume del mismo límite y se puede acabar antes de la respuesta. |
| **Razonamiento** (`think`) | Con tools activas en backend OpenAI-compatible se **fuerza a off** (`clients.py`, poco fiable en el modelo abliterated). Sin tools, lo decides tú. | campo `think` | `chat_template_kwargs.enable_thinking` | Cuesta tokens y latencia **en cada ronda**. LocalAgent **no reenvía** el razonamiento en el historial: va por un canal aparte (`think`) a la UI y no se guarda en la sesión. |
| **Temperatura** | 0.4 por defecto (web y Telegram); 0.3 para resumir al compactar. | `options.temperature` | `temperature` | Baja (0.2–0.4) para tool calling: JSON y argumentos más consistentes. Más alta solo para texto creativo. |
| **Chat template** | `enable_thinking` viaja como argumento del template. | — | — | Define si el modelo "sabe" hacer tool calls. Si no, los escribe como texto: por eso existen `_parse_text_tool_calls`/`_parse_xml_tool_calls`, y con Ollama `_ollama_post` reintenta sin tools o sin think si el modelo los rechaza. |
| **Permanencia en memoria** (`keep_alive`) | `"30m"` en cada llamada a Ollama. | se descarga tras 30 min sin uso | el proceso mantiene el modelo cargado siempre (por eso ocupa RAM aunque no lo uses) | Si el modelo se descarga entre mensajes, el siguiente turno paga la carga en frío. En un bot de Telegram se siente. |

### La fórmula

**Agente = modelo + parámetros de inferencia + contexto que armas en cada llamada + loop que
ejecuta las acciones.**

El modelo solo aporta la primera parte; las otras tres son ingeniería del harness. Por eso un mismo
modelo puede sentirse brillante en un harness y torpe en otro.

## 4. Los gateways (delgados a propósito)

Un gateway solo hace dos cosas: **transporte** (traducir su protocolo a `run_turn` y los eventos
de vuelta) y **persistencia** (guardar la sesión). No arma prompts ni ejecuta tools.

| Gateway | Archivo | Entra | Sale | Guarda en |
|---|---|---|---|---|
| Web (SPA) — el principal | `api.py` + `web/` | `POST /api/chat` JSON + header `X-LocalAgent-Profile` | NDJSON (un evento por línea) | `<perfil>/sessions.db` |
| Telegram | `telegram_bot.py` | mensajes del usuario permitido (`TELEGRAM_ALLOWED_USER`) | mensajes de Telegram | estado del bot |
| Streamlit (clásico) | `app.py` | widgets | widgets | estado de Streamlit |

Los tres llaman al **mismo** `agent.run_turn()`; por eso un cambio en el agente aplica a todos.
`api.py` además expone la administración (perfiles, SOUL, memoria, tools, MCP, subidas, STT).

## 5. Un turno real, paso a paso

Captura de `scripts/capture_turn.py` con el perfil `examples/profiles/demo`. El código que corre
es el real; solo el modelo es de imitación (graba lo que recibe y sigue un guion).

**① Navegador → gateway** (`POST /api/chat`, header `X-LocalAgent-Profile: demo`):
```json
{"session": "captura", "message": "¿Qué día es hoy?", "model": "demo-model",
 "use_tools": true, "tool_groups": ["web"], "use_memory": false, "think": false}
```

**② Gateway** (`api.chat`): activa el perfil, carga la sesión de `sessions.db`, agrega el mensaje
del usuario, carga el SOUL y los MCP del perfil, y llama a `agent.run_turn()`.

**③ Harness → LLM, ronda 1** (`POST /v1/chat/completions`), esto es *todo* lo que ve el modelo:
```json
{"model": "demo-model",
 "messages": [
   {"role": "system", "content": "Eres un asistente local, claro y honesto. Respondes en español neutro… (SOUL del perfil)"},
   {"role": "user",   "content": "¿Qué día es hoy?"}],
 "temperature": 0.4,
 "chat_template_kwargs": {"enable_thinking": false},
 "stream": true, "stream_options": {"include_usage": true},
 "tools": [
   {"type": "function", "function": {"name": "get_current_datetime",
     "description": "Devuelve la fecha, hora local y zona horaria actuales…",
     "parameters": {"type": "object", "properties": {}}}},
   {"type": "function", "function": {"name": "web_search", "…": "…"}},
   {"type": "function", "function": {"name": "web_fetch",  "…": "…"}}]}
```

**④ LLM → harness:** no responde texto; **pide** una tool:
`tool_calls: [{"name": "get_current_datetime", "arguments": "{}"}]`.

**⑤ Harness ejecuta la tool** (no el modelo): `tools.get_current_datetime()` →
`"2026-12-15T20:42:38-06:00 — martes 15 de diciembre de 2026, 20:42 (UTC-0600)"`.
El gateway emite al navegador `{"type":"tool",…}` y `{"type":"tool_result",…}`.

**⑥ Harness → LLM, ronda 2:** reenvía **todo** lo anterior más dos mensajes nuevos:
```json
{"role": "assistant", "content": "", "tool_calls": [{"id": "call_0", "type": "function",
  "function": {"name": "get_current_datetime", "arguments": "{}"}}]},
{"role": "tool", "tool_call_id": "call_0",
 "content": "2026-12-15T20:42:38-06:00 — martes 15 de diciembre de 2026, 20:42 (UTC-0600)"}
```
(El harness renumera los ids: el modelo mandó `call_xyz` y el historial lleva `call_0`.)

**⑦ LLM → harness:** ahora sí, texto en streaming:
"Según el reloj del sistema: martes 15 de diciembre de 2026, 20:42 (UTC-0600)."

**⑧ Harness cierra el turno:** verificador de fuentes (si el perfil lo activa), guardado de memoria
(si está activa y no es incógnito) y traza en `trace.jsonl`.

**⑨ Gateway → navegador** (NDJSON, una línea por evento):
```
{"type":"recall","count":0,"facts":[]}
{"type":"tool","name":"get_current_datetime","args":{}}
{"type":"tool_result","name":"get_current_datetime","result":"2026-12-15T20:42:38-06:00 — martes 15…"}
{"type":"token","token":"Según "}   … un evento por fragmento …
{"type":"done","reply":"Según el reloj del sistema: …","calls":[…],"usage":{…,"rounds":2},"error":null}
```
y guarda en `sessions.db` el mensaje del usuario, la respuesta y las tools usadas.

## 6. Reproducirlo

```bash
.venv/bin/python scripts/capture_turn.py /tmp/turno.json   # no toca ~/.localagent
```
`/tmp/turno.json` trae las tres partes completas: `1_entra_al_gateway`,
`2_rondas_harness_llm` (el payload exacto de cada ronda) y `3_sale_del_gateway_ndjson`.

Para ver lo mismo con el modelo real, `trace.jsonl` de cada perfil registra por turno el prompt,
las tools con sus argumentos, los tokens y el tiempo (no guarda el payload completo).

## 7. Consecuencias prácticas

- **Cambiar de modelo no cambia el agente.** SOUL, tools, memoria y sesiones viven en el harness y
  en la carpeta del perfil; el LLM es intercambiable (MLX, Ollama, llama.cpp en otra máquina).
- **El "rechazo" o la "censura" viven en los pesos**, no en el harness: ninguna regla del SOUL los
  quita de forma confiable; por eso un perfil sin restricciones necesita otro modelo.
- **La privacidad depende del harness:** el modelo solo ve lo que el harness le pega. Lo que no
  está en `messages`/`tools` no existe para él (por eso los perfiles aíslan SOUL, memoria y MCP).
- **El costo crece por ronda:** cada tool usada reenvía system + historial + esquemas completos.
  Menos tools permitidas y un SOUL corto = respuestas más rápidas en un Mac.
- **El harness no corrige al modelo:** si el LLM ignora o tergiversa el resultado de una tool,
  esa respuesta llega tal cual; el único control posterior es `verify.py` (y solo para fuentes).
