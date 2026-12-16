#!/usr/bin/env python3
"""Migrate a profile's run.sh (exported env vars) into its profile.yaml.

Usage:
    python scripts/migrate_profile.py <profile_dir> [--dry-run]

Reads only the TOP-LEVEL ``export`` lines of <profile_dir>/run.sh (exports inside shell
functions, e.g. the model wake-up branches, are per-launch model settings and are skipped),
resolves $PROFILE / $HOME / ${VAR:-default}, and writes <profile_dir>/profile.yaml.

It never touches SOUL.md, sessions, memories or databases. Existing profile.yaml keys are
preserved (migrated keys are set on top) and the previous file is kept as a .bak copy.
--dry-run prints the resulting YAML and writes nothing.
"""
import argparse
import datetime
import os
import re
import shlex
import shutil
import sys

import yaml

# env var -> (yaml key, kind)
MAPPING = {
    "TOOLS_ALLOWED": ("tools_allowed", "list"),
    "MCP_DEFAULT": ("mcp_default", "list"),
    "VAULT_DIR": ("vault_dir", "path"),
    "VAULT_ALLOW": ("vault_allow", "list"),
    "VAULT_DAILY_DIR": ("vault_daily_dir", "str"),
    "MEMORY_BACKEND": ("memory_backend", "str"),
    "MEMORY_AUTO_EXTRACT": ("memory_auto_extract", "bool"),
    "MEMORY_MCP_SERVER": ("memory_mcp_server", "str"),
    "SOURCE_VERIFY": ("source_verify", "bool"),
    "VERIFY_AUTHORS": ("verify_authors", "list"),
    "DEFAULT_CTX": ("default_ctx", "int"),
    "MAX_TOOL_ROUNDS": ("max_tool_rounds", "int"),
    "WORKSPACE_DIR": ("workspace_dir", "path"),
    "MEMORY_CHAR_LIMIT": ("memory_char_limit", "int"),
    "USER_CHAR_LIMIT": ("user_char_limit", "int"),
}
# Implied by the profile layout: checked, not copied.
IMPLIED = {
    "LOCALAGENT_PROFILE_DIR": "",
    "LOCALAGENT_DB": "sessions.db",
    "LOCALAGENT_TRACE": "trace.jsonl",
    "MCP_CONFIG": "mcp.json",
}
# Shared by every profile of one server (model backend, corpus…): not per-profile.
PROCESS_WIDE = {"OLLAMA_URL", "LLAMACPP_URL", "DEFAULT_MODEL", "CORPUS_URL", "CORPUS_KEY",
                "COMFYUI_URL", "PORT"}

_TRUE = ("1", "true", "yes", "si", "sí")
_EXPORT = re.compile(r"^export\s+(.*)$")
_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def _expand(text, variables):
    """Expand ${VAR:-default}, ${VAR} and $VAR with ``variables`` only (never the real env,
    so the result is deterministic). Unknown vars without default expand to ''."""
    def brace(m):
        name, default = m.group(1), m.group(3)
        val = variables.get(name)
        return val if val not in (None, "") else (default or "")
    text = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:-([^}]*))?\}", brace, text)
    return re.sub(r"\$([A-Za-z_][A-Za-z0-9_]*)", lambda m: variables.get(m.group(1), ""), text)


def parse_run_sh(text, profile_dir, home):
    """Top-level exports of a run.sh -> {VAR: value}. Lines indented (inside functions)
    and command substitutions are ignored; PROFILE is the profile dir."""
    variables = {"PROFILE": profile_dir, "HOME": home}
    exports = {}
    for raw in text.splitlines():
        if not raw or raw[0].isspace() or raw.lstrip().startswith("#"):
            continue
        line = raw.strip()
        m = _EXPORT.match(line)
        body = m.group(1) if m else line
        if not _ASSIGN.match(body):
            continue
        try:
            parts = shlex.split(_expand(body, variables), comments=True)
        except ValueError:
            continue
        for part in parts:
            a = _ASSIGN.match(part)
            if not a:
                continue
            name, value = a.group(1), a.group(2)
            if name == "PROFILE" or "$(" in value:
                continue
            variables[name] = value
            if m:
                exports[name] = value
    return exports


def _path(value, profile_dir, home):
    p = os.path.normpath(os.path.expanduser(value))
    if p == profile_dir or p.startswith(profile_dir + os.sep):
        return os.path.relpath(p, profile_dir)  # relative = inside the profile (rename-safe)
    if p == home or p.startswith(home + os.sep):
        return "~" + p[len(home):]
    return p


def to_profile_yaml(exports, profile_dir, home):
    """(config dict, notes) from the exports."""
    cfg, notes = {}, []
    for var, value in exports.items():
        if var in MAPPING:
            key, kind = MAPPING[var]
            if kind == "list":
                cfg[key] = [s.strip() for s in value.split(",") if s.strip()]
            elif kind == "bool":
                cfg[key] = value.strip().lower() in _TRUE
            elif kind == "int":
                try:
                    cfg[key] = int(value)
                except ValueError:
                    notes.append(f"{var}={value!r} no es entero: omitido")
            elif kind == "path":
                cfg[key] = _path(value, profile_dir, home)
            else:
                cfg[key] = value
        elif var in IMPLIED:
            expected = os.path.join(profile_dir, IMPLIED[var]) if IMPLIED[var] else profile_dir
            if os.path.normpath(value) != os.path.normpath(expected):
                notes.append(f"{var}={value} difiere del layout de perfil ({expected}): "
                             "el servidor multi-perfil usará el del layout")
        elif var in PROCESS_WIDE:
            notes.append(f"{var}: global del servidor (no por perfil), ignorada")
        else:
            notes.append(f"{var}: sin equivalente en profile.yaml, ignorada")
    return cfg, notes


def migrate(profile_dir, dry_run=False, home=None, out=sys.stdout, err=sys.stderr):
    profile_dir = os.path.normpath(os.path.abspath(os.path.expanduser(profile_dir)))
    home = os.path.normpath(home or os.path.expanduser("~"))
    run_sh = os.path.join(profile_dir, "run.sh")
    with open(run_sh, encoding="utf-8") as f:
        exports = parse_run_sh(f.read(), profile_dir, home)
    migrated, notes = to_profile_yaml(exports, profile_dir, home)

    target = os.path.join(profile_dir, "profile.yaml")
    existing = {}
    if os.path.exists(target):
        with open(target, encoding="utf-8") as f:
            existing = yaml.safe_load(f) or {}
    cfg = {"display_name": existing.get("display_name") or os.path.basename(profile_dir)}
    cfg.update({k: v for k, v in existing.items() if k != "display_name"})
    cfg.update(migrated)
    text = yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False, default_flow_style=False)

    for n in notes:
        print(f"· {n}", file=err)
    if dry_run:
        out.write(text)
        return cfg
    if os.path.exists(target):
        ts = datetime.datetime.now().strftime("%Y%m%dT%H%M%S")
        shutil.copy2(target, f"{target}.bak-{ts}")
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, target)
    print(f"✓ escrito {target}", file=err)
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser(description="run.sh de un perfil -> profile.yaml")
    ap.add_argument("profile_dir")
    ap.add_argument("--dry-run", action="store_true", help="imprime el YAML, no escribe")
    args = ap.parse_args(argv)
    if not os.path.isfile(os.path.join(args.profile_dir, "run.sh")):
        ap.error(f"no hay run.sh en {args.profile_dir}")
    migrate(args.profile_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
