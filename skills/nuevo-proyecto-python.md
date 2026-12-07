---
name: nuevo-proyecto-python
description: Scaffoldea un proyecto Python nuevo en el workspace (estructura + venv + deps) listo para correr
---

# Skill: nuevo proyecto Python

Cuando el usuario pida arrancar un proyecto/script Python, sigue estos pasos con las tools
(todo confinado a `WORKSPACE_DIR`):

1. **Elige un nombre** en kebab-case (ej: `mi-scraper`). Confirma con el usuario si no lo dio.
2. **Crea la estructura** con `make_dir`:
   - `nombre/` y `nombre/src/`
3. **Escribe los archivos base** con `write_file`:
   - `nombre/README.md` — qué hace, cómo correrlo.
   - `nombre/requirements.txt` — una dependencia por línea (solo las que de verdad usa).
   - `nombre/src/main.py` — el código, con un bloque `if __name__ == "__main__":`.
4. **Crea el venv e instala deps** con `run_cmd` (una línea; si `requirements.txt` está vacío, solo crea el venv):
   `python3 -m venv nombre/.venv && nombre/.venv/bin/pip install -q -r nombre/requirements.txt`
5. **Verifica** con `run_cmd`: `nombre/.venv/bin/python nombre/src/main.py` (si es seguro correrlo).
6. **Cierra** diciéndole al usuario la ruta y el comando exacto para ejecutarlo a mano.

Reglas: código real y mínimo (nada de placeholders inútiles). No metas dependencias que no se usan. Si el script hace algo con red o archivos del usuario, avisa qué va a hacer antes de correrlo.
