#!/usr/bin/env bash
# LocalAgent multi-perfil: UN solo uvicorn (127.0.0.1:8586) atiende todos los perfiles de
# $LOCALAGENT_HOME/profiles/; la UI elige el perfil por request (X-LocalAgent-Profile).
# El modelo es compartido por todos los perfiles.
#
# Uso:
#   ./run-profiles.sh          → local: modelo MLX compartido en 127.0.0.1:8081 (lo levanta si no responde)
#   ./run-profiles.sh local    → igual que el anterior
#   ./run-profiles.sh pop      → 9B de Pop vía túnel SSH (ÚNICO modo que toca Pop)
#   ./run-profiles.sh auto     → alias de local: ya no despierta Pop por su cuenta
#
# Variables (todas opcionales):
#   LOCALAGENT_HOME             default ~/.localagent
#   LOCALAGENT_DEFAULT_PROFILE  perfil sin header (default: el primero por orden alfabético)
#   PORT                        default 8586
#   LOCAL_MODEL                 modelo MLX (default ~/.cache/models/Qwen3.5-4B-Uncensored-MLX-8bit)
#   MLX_SERVER                  binario mlx_vlm.server (default ~/.venvs/mlx-qwen/bin/mlx_vlm.server)
#   MODEL_URL + MODEL_NAME      cualquier otro servidor OpenAI-compatible (salta MLX/Pop)
#   POP_HOST                    alias SSH de Pop (default pop-os-dev)
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:-local}"
PORT="${PORT:-8586}"
export LOCALAGENT_HOME="${LOCALAGENT_HOME:-$HOME/.localagent}"
LOCAL_MODEL="${LOCAL_MODEL:-$HOME/.cache/models/Qwen3.5-4B-Uncensored-MLX-8bit}"
MLX_SERVER="${MLX_SERVER:-$HOME/.venvs/mlx-qwen/bin/mlx_vlm.server}"
MLX_PORT=8081
TUNNEL_PORT=18095   # Mac:18095 → Pop:127.0.0.1:8095 (llama-wake, despierta el 9B bajo demanda)
POP_HOST="${POP_HOST:-pop-os-dev}"
LOG_DIR="$LOCALAGENT_HOME/logs"
mkdir -p "$LOG_DIR"

# Process-wide (shared by every profile). No ollama by default in this MLX setup.
export OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:9}"

if [[ -z "${LOCALAGENT_DEFAULT_PROFILE:-}" ]]; then
  first=$(ls -1 "$LOCALAGENT_HOME/profiles" 2>/dev/null | grep -E '^[a-z0-9][a-z0-9_-]{0,31}$' | head -n1 || true)
  [[ -n "$first" ]] && export LOCALAGENT_DEFAULT_PROFILE="$first"
fi

MLX_PID=""; TUNNEL_PID=""
cleanup() {
  [[ -n "$TUNNEL_PID" ]] && kill "$TUNNEL_PID" 2>/dev/null || true
  # Only stop the MLX model if THIS script started it — and WAIT for it: launchd relanza en cuanto
  # salimos, y si el MLX viejo aún responde, el script nuevo lo "reutiliza" y se queda sin modelo.
  if [[ -n "$MLX_PID" ]]; then
    kill "$MLX_PID" 2>/dev/null || true
    for _ in $(seq 1 30); do kill -0 "$MLX_PID" 2>/dev/null || break; sleep 0.5; done
    kill -9 "$MLX_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

start_pop() {
  if ! curl -s -m 2 "http://127.0.0.1:$TUNNEL_PORT/v1/models" >/dev/null; then
    # Self-healing tunnel: reconnects after a Wi-Fi blip or a Pop reboot.
    (
      trap 'kill $SSH_PID 2>/dev/null; exit 0' TERM
      while true; do
        ssh -N -o ExitOnForwardFailure=yes -o ConnectTimeout=6 \
            -o ServerAliveInterval=10 -o ServerAliveCountMax=3 \
            -L "$TUNNEL_PORT:127.0.0.1:8095" "$POP_HOST" >>"$LOG_DIR/tunnel.log" 2>&1 &
        SSH_PID=$!; wait $SSH_PID
        echo "$(date '+%F %T') túnel caído; reconectando en 3 s" >>"$LOG_DIR/tunnel.log"
        sleep 3
      done
    ) &
    TUNNEL_PID=$!
    sleep 2
  fi
  echo "→ Despertando Qwen3.5-9B en Pop (la primera vez tarda ~40 s)…"
  if curl -s -m 180 "http://127.0.0.1:$TUNNEL_PORT/v1/models" | grep -q qwen3.5-9b; then
    export LLAMACPP_URL="http://127.0.0.1:$TUNNEL_PORT/v1" DEFAULT_MODEL="qwen3.5-9b"
    export DEFAULT_CTX="${MODEL_CTX:-65536}"   # llama-server de Pop corre con -c 65536
    return 0
  fi
  [[ -n "$TUNNEL_PID" ]] && kill "$TUNNEL_PID" 2>/dev/null || true; TUNNEL_PID=""
  return 1
}

start_local() {
  export LLAMACPP_URL="http://127.0.0.1:$MLX_PORT/v1" DEFAULT_MODEL="$LOCAL_MODEL"
  export DEFAULT_CTX="${MODEL_CTX:-32768}"
  if curl -s -m 2 "http://127.0.0.1:$MLX_PORT/v1/models" >/dev/null; then
    echo "→ MLX compartido ya responde en 127.0.0.1:$MLX_PORT (lo reutilizo)"
    return 0
  fi
  echo "→ Levantando MLX compartido en 127.0.0.1:${MLX_PORT}…"
  "$MLX_SERVER" --host 127.0.0.1 --port "$MLX_PORT" \
      --model "$LOCAL_MODEL" --log-level WARNING >"$LOG_DIR/mlx.log" 2>&1 &
  MLX_PID=$!
  for _ in $(seq 1 90); do
    curl -s -m 2 "http://127.0.0.1:$MLX_PORT/v1/models" >/dev/null && return 0
    sleep 2
  done
  echo "✗ MLX no respondió en 180 s (ver $LOG_DIR/mlx.log)"; exit 1
}

if [[ -n "${MODEL_URL:-}" ]]; then
  export LLAMACPP_URL="$MODEL_URL" DEFAULT_MODEL="${MODEL_NAME:?define MODEL_NAME junto con MODEL_URL}"
else
  case "$MODE" in
    pop)        start_pop || { echo "✗ Pop no responde (¿encendido? ¿Tailscale?)"; exit 1; } ;;
    local|auto) start_local ;;
    *)          echo "Uso: run-profiles.sh [local|pop|auto]"; exit 2 ;;
  esac
fi

echo "→ Modelo: $DEFAULT_MODEL"
echo "→ Perfiles: $LOCALAGENT_HOME/profiles (por defecto: ${LOCALAGENT_DEFAULT_PROFILE:-ninguno → legacy})"
export PORT   # write_html lee PORT para anunciar la URL correcta (el default 8585 anunciaba un puerto equivocado)
echo "→ UI en http://127.0.0.1:$PORT"
cd "$REPO"
if [[ -x ./.venv/bin/uvicorn ]]; then UVICORN=./.venv/bin/uvicorn; else UVICORN="python3 -m uvicorn"; fi
# uvicorn en segundo plano + wait: bash solo atiende SIGTERM/SIGINT entre comandos, así que con
# uvicorn en primer plano un `kill`/`launchctl stop` dejaba el uvicorn huérfano ocupando el puerto.
$UVICORN api:app --host 127.0.0.1 --port "$PORT" &
API_PID=$!
trap 'kill "$API_PID" 2>/dev/null; wait "$API_PID" 2>/dev/null; exit 0' TERM INT
wait "$API_PID"
