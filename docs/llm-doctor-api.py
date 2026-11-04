#!/usr/bin/env python3
"""Comprobación de la API del LLM que necesita el Worker de Flashback:
/health, /tokenize y salida JSON-schema CON razonamiento activo a la vez."""
import json, sys, time, urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
MODEL = "qwen3.6-35b-a3b-local"

def call(path, body=None, timeout=600):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())

print("health:", call("/health"))
tok = call("/tokenize", {"content": "Hola mundo"})
print("tokenize:", len(tok["tokens"]), "tokens")
schema = {"type": "object", "additionalProperties": False, "required": ["answer", "journal_entry"],
          "properties": {"answer": {"type": "integer"}, "journal_entry": {"type": "string", "minLength": 1}}}
t0 = time.time()
r = call("/v1/chat/completions", {
    "model": MODEL, "temperature": 0.0,
    "messages": [{"role": "user", "content": "¿Cuánto es 17*23? Razona y responde en JSON."}],
    "response_format": {"type": "json_schema", "json_schema": {"name": "out", "strict": True, "schema": schema}},
    "chat_template_kwargs": {"enable_thinking": True}})
msg = r["choices"][0]["message"]
out = json.loads(msg["content"])
reasoning = msg.get("reasoning_content") or ""
assert out["answer"] == 391, out
print(f"schema+thinking OK en {time.time()-t0:.0f}s; razonamiento: {len(reasoning)} caracteres; usage={r.get('usage')}")
if not reasoning:
    print("AVISO: no hay reasoning_content; el razonamiento puede no estar activo")
