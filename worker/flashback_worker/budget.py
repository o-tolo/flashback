"""Presupuesto de contexto sin recortar los datos recibidos."""
import json
import math


class InputTooLarge(Exception):
    pass


def check_budget(backend, messages, schema, min_free_tokens):
    text = json.dumps({"messages": messages, "schema": schema}, ensure_ascii=False, sort_keys=True)
    count = backend.count_tokens(text)
    if count is None:
        count = math.ceil(len(text) / 4 * 1.2)
    context = backend.context_size()
    if context - count < min_free_tokens:
        raise InputTooLarge(f"El prompt ocupa {count} tokens de {context}; se requieren {min_free_tokens} libres")
    return count
