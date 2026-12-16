#!/usr/bin/env python3
"""Captura un turno REAL de LocalAgent de punta a punta, para ver qué viaja entre capas.

    navegador ──POST /api/chat──▶ GATEWAY (api.py) ──▶ HARNESS (agent.py + clients.py)
                                                          │  cada ronda: POST /v1/chat/completions
                                                          ▼
                                                    "LLM" de imitación (graba lo que recibe)

El código de LocalAgent que corre es el real; lo único falso es el modelo: un servidor
OpenAI-compatible mínimo que en la ronda 1 pide la tool `get_current_datetime` y en la ronda 2
responde con texto usando el resultado que le llegó. Así se ve exactamente:
  1. qué entra por el gateway,
  2. qué payload recibe el LLM en CADA ronda (system, historial, tools, resultados),
  3. qué eventos NDJSON vuelven al navegador.

No toca ~/.localagent: usa un LOCALAGENT_HOME temporal con el perfil examples/profiles/demo.

Uso:  .venv/bin/python scripts/capture_turn.py [salida.json]
"""
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tempfile.gettempdir(), "localagent-turno.json")
rounds: list[dict] = []


def _sse(chunks):
    return "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"


class FakeLLM(BaseHTTPRequestHandler):
    """Servidor OpenAI-compatible de imitación: graba cada request y responde con un guion fijo."""

    def log_message(self, format, *args):  # silencio: no ensuciar la salida
        pass

    def _send(self, body, ctype):
        body = body.encode()
        self.send_response(200)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # GET /v1/models
        self._send(json.dumps({"object": "list", "data": [{"id": "demo-model", "object": "model"}]}),
                   "application/json")

    def do_POST(self):  # POST /v1/chat/completions
        req = json.loads(self.rfile.read(int(self.headers["content-length"])))
        n = len(rounds) + 1
        tool_msgs = [m for m in req["messages"] if m["role"] == "tool"]
        if not tool_msgs:  # ronda 1: el modelo decide pedir una tool (no la ejecuta: solo la pide)
            chunks = [
                {"choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [
                    {"index": 0, "id": "call_xyz", "type": "function",
                     "function": {"name": "get_current_datetime", "arguments": "{}"}}]}}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                 "usage": {"prompt_tokens": 0, "completion_tokens": 12, "total_tokens": 12}},
            ]
            said = {"tool_calls": [{"name": "get_current_datetime", "arguments": {}}]}
        else:  # ronda 2: con el resultado que le pegó el harness, responde en texto
            text = "Según el reloj del sistema: " + tool_msgs[-1]["content"].split(" — ")[-1] + "."
            chunks = [{"choices": [{"index": 0, "delta": {"content": w + " "}}]} for w in text.split()]
            chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 0, "completion_tokens": len(chunks),
                                     "total_tokens": len(chunks)}})
            said = {"content": text}
        rounds.append({"ronda": n, "lo_que_recibe_el_llm": req, "lo_que_responde_el_llm": said})
        self._send(_sse(chunks), "text/event-stream")


def main():
    home = tempfile.mkdtemp(prefix="la-capture-")
    os.makedirs(os.path.join(home, "profiles"))
    shutil.copytree(os.path.join(REPO, "examples", "profiles", "demo"), os.path.join(home, "profiles", "demo"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    os.environ.update(LOCALAGENT_HOME=home, LOCALAGENT_DEFAULT_PROFILE="demo",
                      LLAMACPP_URL=f"http://127.0.0.1:{port}/v1", DEFAULT_MODEL="demo-model",
                      OLLAMA_URL="http://127.0.0.1:9")  # sin Ollama: solo el backend OpenAI-compatible
    sys.path.insert(0, REPO)
    os.chdir(REPO)
    from fastapi.testclient import TestClient

    import api

    body = {"session": "captura", "message": "¿Qué día es hoy?", "model": "demo-model",
            "use_tools": True, "tool_groups": ["web"], "use_memory": False, "think": False}
    r = TestClient(api.app).post("/api/chat", json=body, headers={"X-LocalAgent-Profile": "demo"})
    events = [json.loads(line) for line in r.text.splitlines() if line.strip()]

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"1_entra_al_gateway": {"method": "POST", "path": "/api/chat",
                                          "headers": {"X-LocalAgent-Profile": "demo"}, "body": body},
                   "2_rondas_harness_llm": rounds,
                   "3_sale_del_gateway_ndjson": events}, f, ensure_ascii=False, indent=2)
    srv.shutdown()
    shutil.rmtree(home, ignore_errors=True)
    print(f"rondas al LLM: {len(rounds)} · eventos al navegador: {[e['type'] for e in events]}")
    print(f"captura completa → {OUT}")


if __name__ == "__main__":
    main()
