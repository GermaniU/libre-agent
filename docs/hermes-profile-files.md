# Perfiles con archivos estilo Hermes (SOUL.md + MEMORY.md + USER.md)

LocalAgent puede cargar la personalidad y la memoria desde una carpeta con el **mismo formato que un perfil de Hermes Agent**. Así un tutor o asistente especializado vive en archivos planos, 100 % locales, y la carpeta se puede mover entre LocalAgent y Hermes sin migrar nada.

```
<perfil>/
├── SOUL.md               # system prompt (personalidad + reglas)
├── memories/
│   ├── MEMORY.md         # notas del agente   (entradas separadas por una línea "§")
│   └── USER.md           # datos del usuario  (mismo formato)
├── mcp.json              # opcional: {"mcpServers": {}} para no conectar ningún MCP
├── sessions.db           # opcional, vía LOCALAGENT_DB
└── trace.jsonl           # opcional, vía LOCALAGENT_TRACE
```

Todo se activa con variables de entorno. **Sin ellas, LocalAgent se comporta exactamente igual que antes** (soul en `prompts/soul.md`, memoria en `mcp-memory`).

## Variables

| Variable | Default | Qué hace |
|---|---|---|
| `LOCALAGENT_PROFILE_DIR` | vacío | Carpeta del perfil. Activa los defaults de abajo |
| `SOUL_PATH` | `<perfil>/SOUL.md` | Archivo de personalidad. Si no existe, cae a `prompts/soul.md`. `POST /api/soul` edita este archivo |
| `MEMORY_BACKEND` | `file` con perfil, si no `mcp` | `file` = MEMORY.md/USER.md locales; `mcp` = mcp-memory |
| `MEMORY_DIR` | `<perfil>/memories` | Dónde viven MEMORY.md y USER.md |
| `MEMORY_CHAR_LIMIT` / `USER_CHAR_LIMIT` | 2200 / 1375 | Presupuesto por archivo (igual que Hermes). Escrituras que lo excedan se rechazan |
| `MEMORY_AUTO_EXTRACT` | `0` con `file`, `1` con `mcp` | Extracción automática de hechos tras cada turno. Apagada con `file`: un modelo chico llena de ruido un archivo curado |
| `TOOLS_ALLOWED` | sin definir (todas) | Allowlist **dura** de tools por nombre, locales **y MCP**: filtra lo que se ofrece al modelo y se vuelve a comprobar antes de ejecutar. La UI/request solo puede reducirla. Definida pero vacía = ninguna tool |
| `VAULT_ALLOW` | vacío (todo el vault) | Carpetas o archivos del vault (relativos a `VAULT_DIR`, separados por coma) que `vault_read`/`vault_list_dir` pueden leer; resuelve symlinks y bloquea traversal. Con `VAULT_ALLOW` activo, `vault_search`, `vault_recent` y `vault_pull` se desactivan porque no pueden filtrar por carpeta |
| `LOCALAGENT_DB` / `LOCALAGENT_TRACE` | junto al repo | Sesiones y trazas por perfil |

## Cómo funciona la memoria `file`

- **Lectura:** en cada turno se lee USER.md y MEMORY.md completos y se agregan al system prompt (snapshot), con el uso de caracteres. No hay búsqueda semántica: los archivos son chicos por diseño.
- **Escritura:** la tool `memory_add(content, target)` (`target` = `user` o `memory`) agrega una entrada con escritura atómica y lock (`<archivo>.lock`). Rechaza duplicados, entradas con `§` y desbordes del presupuesto. Solo aparece en el catálogo de tools cuando `MEMORY_BACKEND=file`.
- **Sin red:** con `MEMORY_BACKEND=file` el módulo de memoria nunca abre el bridge MCP.

## Ejemplo de arranque

```bash
#!/usr/bin/env bash
PROFILE="$HOME/.localagent/profiles/tutor"
export LOCALAGENT_PROFILE_DIR="$PROFILE"
export LOCALAGENT_DB="$PROFILE/sessions.db" LOCALAGENT_TRACE="$PROFILE/trace.jsonl"
export MCP_CONFIG="$PROFILE/mcp.json" MEMORY_MCP_SERVER="" CORPUS_KEY=""
export VAULT_DIR="$HOME/vault" VAULT_DAILY_DIR="" VAULT_ALLOW="Libros,Estudio"
export TOOLS_ALLOWED="vault_read,vault_list_dir,get_current_datetime,memory_add"
export LLAMACPP_URL="http://127.0.0.1:8080/v1"   # llama-server, mlx_vlm.server u otro OpenAI-compatible
export DEFAULT_MODEL="mi-modelo"
cd /ruta/a/libre-agent && ./.venv/bin/uvicorn api:app --host 127.0.0.1 --port 8586
```

Usa `--host 127.0.0.1` si el perfil lee notas personales: `0.0.0.0` expone la API (y lo que el modelo puede leer) a toda la LAN.

## Pasar el perfil a Hermes

Copia la carpeta a `~/.hermes/profiles/<nombre>/` (SOUL.md en la raíz, `memories/` igual). El formato de entradas con `§` y los presupuestos de caracteres son los mismos.

## Leer libros completos y verificar citas

- `vault_read(path, offset, max_chars)` pagina notas largas (máx. 7000 caracteres por llamada) y termina con un pie `continúa con offset=N`. Antes los libros se truncaban en silencio.
- `vault_find(path, query)` va directo a un capítulo numerado (`cap 33`, `capítulo 33`, `33`, `chapter 3`) o devuelve los párrafos que mejor coinciden con las palabras (sin acentos). Respeta `VAULT_ALLOW`.
- `SOURCE_VERIFY=1` activa `verify.py`: al terminar cada turno revisa la respuesta y, si encuentra (a) una cita de 8+ palabras que no aparece en lo leído en ese turno, (b) referencias de capítulo/sección afirmadas sin haber leído nada, o (c) autores de `VERIFY_AUTHORS` sin fuente leída que los mencione, agrega una nota «⚠️ Verificador de fuentes» al final y emite un evento `verify`. Ignora el eco de la pregunta del usuario y las referencias dentro de preguntas. Es heurístico: reduce el riesgo, no prueba que algo sea verdad.

| Variable | Default | Qué hace |
|---|---|---|
| `SOURCE_VERIFY` | `0` | Activa el verificador |
| `VERIFY_AUTHORS` | vacío | Autores (coma) cuya mención exige fuente leída, p. ej. `Séneca,Biblia,Platón` |
