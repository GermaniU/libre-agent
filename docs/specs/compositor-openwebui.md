# Spec — Compositor estilo Open WebUI (Fase 1.5)

Estado: APROBADO — implementado en feat/perfiles-hot-swap
Rama: `feat/perfiles-hot-swap` (mismo worktree; se entrega en el mismo PR o en uno encadenado)
Referencia visual: Open WebUI (captura de referencia, dic-2026).

## 1. Problema
El compositor actual tiene 6 chips sueltos (Web · Vault · Files · HTML · Thinking · Memoria) en la caja,
botones "Nuevo / Incógnito / Compactar" debajo y el modelo solo en la barra superior. Ocupa espacio,
no permite adjuntar archivos/imágenes ni dictar por voz.

## 2. Objetivo (layout)
Una sola cápsula redondeada (radio ~24px), texto arriba y una fila de controles abajo:

```
┌───────────────────────────────────────────────────────────────┐
│ Pregunta lo que sea…                                          │
│ [chip adjunto.pdf ✕] [miniatura img ✕]                        │
│ (+)  [🌐 Web] [🧠 Thinking]          Qwen 4B ⌄   ⚙   🎙   (➤) │
└───────────────────────────────────────────────────────────────┘
```
- **Izquierda:** botón `+` (abre menú hacia arriba) y, a su lado, píldoras SOLO de lo que esté activo
  (p.ej. "🌐 Web" con ✕ para quitarlo). Si nada está activo, no hay píldoras.
- **Derecha:** selector de modelo (nombre corto, p.ej. "Qwen3.5 4B", con ⌄; abre el menú de modelos
  existente), ⚙ (abre Parámetros avanzados existente), 🎙 micrófono, y botón circular de enviar
  (se vuelve ■ Detener durante la generación).
- "Nuevo", "Incógnito" y "Compactar" salen del compositor: Nuevo/Incógnito ya existen arriba;
  Compactar pasa al menú "Más acciones" (⋯) de la barra superior. Atajos y contadores se conservan.
- Incógnito conserva su color morado en el borde de la cápsula.

## 3. Menú `+` (se abre hacia arriba, cierra con clic afuera / Esc, navegable con flechas)
| Ítem | Comportamiento |
|---|---|
| 📎 **Subir archivos** | Selector de archivos (múltiple). Texto/código/MD/CSV/JSON/PDF → adjunto de contexto. Imágenes (png/jpg/webp/gif) → adjunto de imagen. También drag & drop sobre la cápsula y pegar imagen con ⌘V. |
| 📸 **Captura** | Captura de pantalla vía `getDisplayMedia` (el usuario elige ventana/pestaña), toma 1 frame y lo adjunta como imagen. Si el navegador no lo permite, ítem deshabilitado con tooltip. |
| — separador — | |
| 🔧 **Herramientas** › | Submenú con switches: Vault · Archivos y terminal (Files) · HTML · Memoria. Subtítulo: "Ámbitos seleccionados: N". Respeta `tools_allowed` del perfil: lo no permitido aparece deshabilitado con tooltip "Desactivado en este perfil". |
| 🌐 **Búsqueda web** | Switch (equivale al chip Web actual). |
| 🧠 **Razonamiento** | Switch (equivale a Thinking). |

El estado de los switches se guarda igual que hoy (por chat/perfil). Memoria sigue desactivada en incógnito.

## 4. Adjuntos (backend)
- **POST `/api/upload`** (multipart, por perfil): guarda en `<perfil>/uploads/<sesión>/<uuid>-<nombre>`;
  límite 20 MB por archivo, 5 por mensaje. Responde `{id, name, kind: "text"|"image", size, chars?}`.
  - text: extrae texto (UTF-8; PDF con `pypdf` si está, si no error claro). Trunca a `UPLOAD_TEXT_LIMIT`
    (default 40000 chars) y lo reporta (`truncated: true`).
  - image: valida tipo real por magic bytes; reescala a máx 1600px de lado si Pillow está disponible.
- **ChatRequest** gana `attachments: list[str]` (ids). El backend:
  - text → antepone al mensaje del usuario un bloque `📎 <nombre>:\n<texto>` (solo en ese turno;
    en la sesión se guarda la referencia al adjunto, no el texto completo, para no inflar el historial).
  - image → manda la imagen al modelo en formato OpenAI (`content: [{type:"text"},{type:"image_url", image_url:{url:"data:..."}}]`)
    vía el backend OpenAI-compatible (MLX `mlx_vlm`). Si el modelo/back-end no acepta imágenes,
    error claro en el stream ("Este modelo no acepta imágenes") — sin romper la sesión.
- **GET `/api/upload/{id}`** sirve el archivo (para miniaturas). Adjuntos en incógnito: en `/tmp`,
  se borran al terminar la sesión.
- Seguridad: nombre saneado, nada fuera de `uploads/`, sin ejecución.

## 5. Micrófono (backend)
- **POST `/api/transcribe`** (multipart `file`): proxy a `STT_URL` (default
  `http://127.0.0.1:8765/v1/audio/transcriptions`, OpenAI-compatible; Whisper MLX local). Idioma
  `STT_LANGUAGE` (default `es`). Responde `{text}`. Si el STT no responde: 503 con mensaje claro y
  el botón 🎙 se deshabilita tras el primer fallo con tooltip.
- UI: clic 🎙 → graba con `MediaRecorder` (indicador rojo + temporizador + cancelar); clic de nuevo →
  sube, transcribe e inserta el texto en el compositor (NO envía solo). Máx 2 min.

## 6. No funcionales
- Sin dependencias de CDN; íconos SVG inline de trazo fino y estilo uniforme (como Open WebUI).
- Responsive: en ~390px el selector de modelo se reduce a ícono y las píldoras hacen scroll horizontal.
- Accesible: menú con roles `menu/menuitem/menuitemcheckbox`, foco gestionado, Esc cierra.
- Compat: sin adjuntos, el request a `/api/chat` es idéntico al actual (tests existentes verdes).
- Repo público: `uploads/` nunca entra al repo (gitignore + test de higiene).

## 7. Criterios de aceptación
1. pytest verde (existentes + nuevos: upload text/imagen/rechazo por tipo y tamaño, path traversal en
   nombre, adjunto de texto inyectado solo en ese turno, request con imagen arma el content multimodal,
   transcribe proxy con STT simulado y con STT caído → 503).
2. En navegador real (:8586, perfil de prueba): menú `+` completo, switches de herramientas reflejan
   `tools_allowed`, adjuntar un .md y preguntar por su contenido → respuesta correcta; adjuntar una
   imagen → el Qwen 4B la describe; dictar una frase en español → aparece en el compositor.
3. Sin errores de consola; layout correcto a 390px.

## 8. Reparto
- Backend + frontend: Claude Code (opus) en el worktree. Revisión, prueba en navegador y validación: Hermes.
