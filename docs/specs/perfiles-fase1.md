# Spec — Perfiles con cambio en caliente + panel de agente (Fase 1)

Estado: APROBADO — implementado en feat/perfiles-hot-swap
Rama: `feat/perfiles-hot-swap` (worktree `~/Sites/libre-agent-wt/perfiles`, base `0719e8d` = `private/pop-deploy`)
Fase 2 (fuera de alcance): Skills, Modelo por perfil, bot de Telegram multi-perfil.

## 1. Problema
Hoy cada perfil es una carpeta + un `run.sh` que exporta ~20 variables de entorno y levanta su propio
uvicorn. `config.py` lee todo al importar, así que cambiar de perfil = reiniciar proceso. La UI no tiene
dónde ver/editar memoria, tools ni MCPs por perfil.

## 2. Objetivo
Un solo servidor (`:8586`) que atiende N perfiles; el perfil se elige en la UI y se cambia sin reiniciar.
Panel de agente estilo Hermes con secciones: **Perfiles, Alma (SOUL + USER + AGENTS), Memoria, Tools, MCP**.

## 3. Modelo de datos — carpeta de perfil
`$LOCALAGENT_HOME/profiles/<nombre>/` (default `LOCALAGENT_HOME=~/.localagent`). Nombre: `^[a-z0-9][a-z0-9_-]{0,31}$`.

```
SOUL.md               # quién es el agente (identidad, tono, límites)
AGENTS.md             # NUEVO, opcional — cómo trabaja (procedimientos, flujos); formato Hermes/OpenClaw
profile.yaml          # NUEVO — reemplaza las env del run.sh
mcp.json
memories/MEMORY.md, memories/USER.md
sessions.db, trace.jsonl, workspace/
diario.db (u otros DB de MCP, referenciados desde mcp.json)
```

`profile.yaml` (todas las claves opcionales; ausente = default global actual de config.py):
```yaml
display_name: "Estudio"
memory_backend: file          # file | mcp
memory_auto_extract: false
memory_mcp_server: ""         # servidor de mcp.json usado como backend 'mcp'
tools_allowed: [vault_read, web_search, diario__memory_search]   # null/ausente = sin restricción; [] = ninguna
mcp_default: [diario]
vault_dir: "~/notas"
vault_allow: ["02 - Personal CEO/Estudio - Transformación Interior"]
source_verify: false
verify_authors: []
default_ctx: 32768
max_tool_rounds: 6
```
Claves desconocidas se conservan al reescribir. Rutas con `~` se expanden.

## 4. Requisitos funcionales
- **RF1 Resolución por request.** Cada request de API lleva el perfil (`X-LocalAgent-Profile` header o
  `?profile=`). Sin perfil → `LOCALAGENT_DEFAULT_PROFILE` → si no, modo legacy (env actual, compat 100%).
- **RF2 Sin carreras.** El perfil se aplica con `contextvars` (no mutando globals de `config`). Dos requests
  concurrentes de perfiles distintos NO comparten SOUL, memoria, tools, sesiones, traza ni MCP. Incluye el
  generador streaming de `/api/chat` (el contexto debe vivir durante todo el stream).
- **RF3 Aislamiento de MCP.** El pool de `mcp_bridge` se indexa por `(perfil, servidor)`: `diario` de
  `estudio` y `diario` de `libre` son procesos distintos con su propio `DB_PATH`.
- **RF4 Store y trace por perfil** (`sessions.db`, `trace.jsonl` de la carpeta del perfil).
- **RF5 CRUD de perfiles.** Crear (vacío o clonando otro: copia SOUL/profile.yaml/mcp.json, NUNCA
  sesiones, memorias ni DBs), renombrar, borrar (borrar = mover a `profiles/.trash/<nombre>-<ts>`; jamás `rm`).
- **RF6 Memoria.** Leer/editar entradas de MEMORY.md / USER.md (formato `§`, límites de chars actuales);
  si el perfil tiene un MCP mcp-memory: listar, buscar, borrar y exportar entradas; toggles
  `memory_backend` y `memory_auto_extract`.
- **RF6b AGENTS.md.** Si existe, se inyecta en el system prompt justo después del SOUL (antes de la memoria),
  leído fresco cada turno como el SOUL. Tope `AGENTS_CHAR_LIMIT` (default 8000): si se excede, se trunca al
  inyectar y la API lo reporta (`over_limit: true`). Ausente = cero costo. No se crea IDENTITY.md (va en el SOUL).
- **RF7 Tools.** Catálogo de tools locales + tools de los MCP del perfil, con estado on/off que escribe
  `tools_allowed` del `profile.yaml`. El server sigue siendo la autoridad (la UI no puede ampliar más allá).
- **RF8 MCP.** Los endpoints `/api/mcps*` actuales pasan a operar sobre el `mcp.json` del perfil activo;
  nuevo `POST /api/mcps/{name}/test` → `{ok, tools:[...], error}` (timeout 30 s).
- **RF9 Migración.** Script `scripts/migrate_profile.py <dir>` que lee las variables de un `run.sh`
  existente y escribe su `profile.yaml` sin tocar SOUL/sesiones/DBs. Se corre sobre `estudio` y `libre`.
- **RF10 Lanzador único.** `run-profiles.sh`: un uvicorn en :8586 + el MLX compartido (:8081), con el
  mismo comportamiento de "auto/pop/local" que hoy, sin arrancar el 9B de Pop salvo `pop` explícito.

## 5. Contrato de API (nuevo)
| Método | Ruta | Respuesta |
|---|---|---|
| GET | `/api/profiles` | `{profiles:[{name, display_name, sessions, has_soul, mcps:[..]}], default}` |
| POST | `/api/profiles` | body `{name, clone_from?}` → 201 perfil |
| POST | `/api/profiles/{name}/rename` | body `{new_name}` |
| DELETE | `/api/profiles/{name}` | `{ok, trashed_to}` |
| GET/PUT | `/api/agents-md` | `{content, chars, limit, over_limit}` / body `{content}` ("" = borrar archivo) |
| GET/PUT | `/api/profile/config` | `profile.yaml` como JSON (PUT valida tipos, 400 si inválido) |
| GET | `/api/memory/files` | `{memory:{entries:[], chars, limit}, user:{...}}` |
| PUT | `/api/memory/files/{target}` | body `{entries:[...]}` (400 si excede límite) |
| GET | `/api/memory/store?q=&limit=` | entradas del MCP mcp-memory del perfil (404 si no tiene) |
| DELETE | `/api/memory/store/{id}` | `{ok}` |
| GET | `/api/memory/store/export` | JSONL (descarga) |
| GET | `/api/tools` | `{tools:[{name, source:"local"|"mcp:<srv>", description, enabled}]}` |
| PUT | `/api/tools` | body `{enabled:[...]}` → escribe `tools_allowed` |
| POST | `/api/mcps/{name}/test` | `{ok, tools, error}` |

Endpoints existentes (`/api/soul`, `/api/sessions*`, `/api/mcps*`, `/api/chat`, `/api/traces`, `/api/compact`)
mantienen forma y pasan a ser por-perfil. Errores: `{detail}` como hoy.

## 6. UI (web/app.js, vanilla, misma estética actual)
- Selector de perfil en la barra superior (nombre + crear/clonar/renombrar/borrar con confirmación).
  Cambiar de perfil recarga sesiones/SOUL/MCPs sin recargar la página; se recuerda en `localStorage`.
- Panel "Agente" con pestañas: **Alma** con 3 sub-secciones — *SOUL* (quién es), *USER* (quién eres tú, entradas
  `§` con contador de chars) y *AGENTS* (cómo trabaja, opcional, contador vs tope) —; **Memoria** (MEMORY.md con
  contador de chars + explorador del store con búsqueda/borrar/exportar + toggles), **Tools** (lista agrupada por origen con switches),
  **MCP** (lo actual + botón Probar).
- Estados: carga, vacío, error y guardado para cada sección. Textos en español LatAm.
- Toda llamada `fetch` envía `X-LocalAgent-Profile`.

## 7. No funcionales / seguridad
- Server solo en `127.0.0.1`. Validación de nombre de perfil contra path traversal (`..`, `/`).
- **Repo público:** ningún perfil real, SOUL, sesión, DB ni ruta personal entra al repo. Se agrega
  `examples/profiles/demo/` neutro y un test que falla si `git ls-files` contiene `*.db`, `sessions*`,
  `diario*` o `~/.localagent`.
- El token/env de MCPs nunca se devuelve completo (como hoy: solo `env_keys`).
- Compat: sin `profile.yaml` ni header, el comportamiento es idéntico al actual (tests existentes verdes).

## 8. Criterios de aceptación (evidencia requerida)
1. `pytest` completo verde (existentes + nuevos: resolución de perfil, aislamiento concurrente con 2 hilos,
   pool MCP por perfil, CRUD con papelera, path traversal, test de repo-sin-datos-privados).
2. Migración de `estudio` y `libre`: conteo de sesiones y de entradas de `diario.db` idéntico antes/después.
3. Con un solo server: chat en `estudio` usa su SOUL + vault; con un `AGENTS.md` de prueba, la traza del turno
   muestra su contenido inyectado después del SOUL y sin él no aparece; chat en `libre` no ve tools de vault;
   `diario__memory_search` en cada perfil devuelve solo su propio diario.
4. UI verificada en navegador real: cambiar de perfil, editar una entrada de memoria, apagar una tool y
   comprobar que el modelo ya no la ve, probar un MCP. Sin errores de consola.
5. Diff revisado por un revisor independiente; sin cambios a `.env`, sin datos personales en el diff.

## 9. Reparto
- Backend (RF1–RF5, RF8–RF10, contrato §5, tests): subagente.
- Frontend (§6) contra el contrato §5: AGY (`gemini-4-hydrogen-high`), solo `web/`.
- Revisión + validación real + migración: Hermes.
