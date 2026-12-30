"""Textos en lenguaje llano para la interfaz web.

Los identificadores internos (estados, tipos de trabajo, reglas de lint) se conservan en la base
de datos y en la API; aquí solo se traducen para quien usa la pantalla.
"""
import hashlib
from pathlib import Path

## @brief Huella corta del CSS y el JS propios: se añade como `?v=` a sus URL para que el navegador no use una copia vieja tras una actualización.
ASSET_VERSION = hashlib.sha256(b"".join((Path(__file__).parent / "static" / name).read_bytes()
                                        for name in ("app.css", "app.js", "graph_map.js", "htmx.min.js"))).hexdigest()[:10]

LINT_STATUS = {"ok": "Correcto", "warn": "Con avisos", "error": "Con errores"}
LINT_HELP = {
    "ok": "No se han detectado problemas en el apunte.",
    "warn": "Hay detalles menores (por ejemplo, secciones muy cortas). Puedes generar preguntas igualmente.",
    "error": "Se han detectado problemas de formato que pueden afectar a las preguntas (por ejemplo, imágenes que la IA no puede leer "
             "o una cabecera que falta). Puedes generar preguntas igualmente, pero conviene corregir el archivo y volver a subirlo, "
             "o usar «Mejorar con IA».",
}
SEVERITY = {"error": "Error", "warn": "Aviso", "info": "Nota"}

# regla -> (qué significa, qué hacer)
LINT_RULES = {
    "L01": ("Falta la cabecera del archivo (título e idioma).", "Añade al inicio del .md un bloque YAML con title e idioma."),
    "L02": ("Los encabezados saltan de nivel (por ejemplo de # a ###).", "Revisa la jerarquía de títulos."),
    "L03": ("Sección larga: se trocea sola en varios fragmentos y se procesa con normalidad.",
            "No hace falta hacer nada. Si la divides con subtítulos, cada fragmento tendrá un tema más coherente."),
    "L04": ("Hay secciones muy cortas que no llegan al tamaño mínimo para generar preguntas.", "Normalmente no hace falta hacer nada: se agrupan solas."),
    "L05": ("Hay títulos sin contenido debajo.", "Añade contenido o elimina el título."),
    "L06": ("Hay referencias a archivos o enlaces relativos que aquí no se pueden seguir.", "Sustitúyelos por texto."),
    "L07": ("Hay imágenes o HTML dentro de las secciones; la IA no puede leer las imágenes.",
            "Describe la imagen con texto, o usa «Mejorar con IA» para reescribir el apunte."),
    "L08": ("Hay títulos genéricos o repetidos («Introducción», «Ejemplo»...).", "Hazlos más específicos."),
    "L09": ("Hay secciones con muy poco texto.", "Amplíalas o únelas a otra sección."),
    "L10": ("Hay bloques indivisibles (tablas, código) demasiado grandes.", "Divídelos si puedes."),
    "L11": ("Hay frases que hablan del propio documento («como vimos antes», «en esta sección»).", "Reescríbelas para que cada sección se entienda sola."),
    "L12": ("Hay fórmulas con delimitadores $ sin cerrar.", "Revisa el LaTeX."),
}

JOB_TYPE = {
    "generate_questions": "Generar preguntas", "verify_questions": "Verificar preguntas",
    "fix_question": "Corregir una pregunta", "improve_explanation": "Mejorar una explicación",
    "journal_compact": "Resumir diario de la asignatura",
    "verify_flagged": "Revisar preguntas marcadas", "verify_notes": "Verificar apunte",
    "build_inventory": "Constructor · inventario", "build_outline": "Constructor · esquema",
    "build_refs": "Constructor · referencias", "build_section": "Constructor · redacción",
    "build_integrate": "Constructor · integración", "build_fix": "Constructor · reparación",
    "extract_nodes": "Grafo · extraer conceptos", "judge_nodes": "Grafo · comparar conceptos parecidos",
    "verify_nodes": "Grafo · verificar conceptos", "adopt_stub": "Grafo · definir conceptos citados",
    "link_parents": "Grafo · enlazar con lo que requiere", "node_question": "Grafo · pregunta de un concepto",
}
JOB_TYPE_HELP = {
    "generate_questions": "La IA lee un fragmento del apunte y propone preguntas tipo test.",
    "verify_questions": "Una segunda pasada comprueba que cada pregunta es correcta antes de activarla.",
    "fix_question": "La IA corrige una pregunta que el verificador ha rechazado.",
    "improve_explanation": "La IA reescribe la explicación de una pregunta para que enseñe y no solo repita la respuesta.",
    "verify_flagged": "Revisa las preguntas que tú has marcado como erróneas.",
    "journal_compact": "Resume las notas internas que la IA guarda sobre la asignatura.",
    "extract_nodes": "La IA lee un fragmento y extrae los conceptos que merecen una pregunta, con su cita literal.",
    "judge_nodes": "Decide si un concepto nuevo es el mismo que otro parecido, un detalle suyo o algo distinto.",
    "verify_nodes": "Comprueba que cada concepto dice lo que el apunte dice antes de darlo por bueno.",
    "adopt_stub": "Escribe la definición de un concepto que otros mencionan y ningún fragmento define.",
    "link_parents": "Decide de qué concepto depende cada uno que quedó sin prerrequisito.",
    "node_question": "La IA redacta la pregunta tipo test de un concepto.",
}

# Etiquetas de la página del grafo, por grupo; un valor desconocido se muestra tal cual.
GRAPH_LABELS = {
    "status": {"candidate": "Candidato", "active": "Activo", "stub": "Sin definir (stub)", "duplicate": "Duplicado",
               "rejected": "Rechazado", "suspended": "Suspendido"},
    "provenance": {"text": "Con cita del apunte", "inferred": "Deducido de sus hijos", "external": "Conocimiento general"},
    "semantic": {"definition": "Definición", "property": "Propiedad", "procedure": "Procedimiento", "comparison": "Comparación",
                 "formula": "Fórmula", "fact": "Dato puntual"},
    "verdict": {"same": "Es el mismo", "distinct": "Distinto (relacionado)", "detail_of": "Detalle de otro", "parent_of": "Es el concepto general de otro",
                "contradicts": "Contradice a otro"},
    "reason": {"exact": "Mismo texto", "judge": "El juez dijo «es el mismo»", "filled_stub": "Rellenó un concepto sin definir",
               "quote_not_in_source": "La cita no está en el apunte", "unsupported": "No respaldado por el apunte",
               "not_self_contained": "No se entiende solo", "multiple_ideas": "Varias ideas", "trivia": "Trivial", "wrong_type": "Tipo erróneo"},
    "adoption": {"pending": "Pendiente", "queued": "En cola", "verifying": "Verificando", "none": "Sin definición posible",
                 "failed": "Rechazada al verificar", "done": "Hecha"},
    "edge": {"requires": "Requiere (bloquea)", "related": "Relacionado", "contradicts": "Contradice"},
    "attention": {"inferred": "Deducido", "external": "Conocimiento general", "conflict": "En conflicto"},
    "kind": {**{k: v for k, v in JOB_TYPE.items() if k in ("extract_nodes", "judge_nodes", "verify_nodes", "adopt_stub", "link_parents", "node_question")},
             "verify_questions": "Verificar preguntas", "fix_question": "Corregir preguntas"},
}

JOB_STATUS = {"pending": "En espera", "claimed": "En curso", "done": "Hecho", "failed": "Fallido", "cancelled": "Cancelado"}
JOB_STATUS_CLASS = {"pending": "", "claimed": "warn", "done": "ok", "failed": "error", "cancelled": ""}

QUESTION_STATUS = {"pending_verification": "Pendiente de verificar", "active": "Activa", "flagged": "Marcada",
                   "suspended": "Suspendida", "retired": "Retirada"}
QUESTION_STATUS_CLASS = {"pending_verification": "warn", "active": "ok", "flagged": "error", "suspended": "", "retired": ""}
QUESTION_STATUS_HELP = {
    "pending_verification": "Recién generada; aún no se ha comprobado. No aparece en el repaso.",
    "active": "Verificada. Aparece en el repaso del móvil.",
    "flagged": "Marcada como errónea; espera revisión.",
    "suspended": "Oculta temporalmente porque su fragmento ha cambiado.",
    "retired": "Descartada de forma definitiva.",
}
GRAPH_LABELS["qstatus"] = QUESTION_STATUS
ORIGIN = {"generated": "Generada por IA", "manual": "Escrita a mano"}

GATE_MODE = {"paused": "Pausada", "run_n": "Ejecutar un número de trabajos", "drain": "Procesar toda la cola",
             "window": "Solo en un horario"}

BUILD_STATUS = {"queued": "En cola", "inventory": "Inventariando fuentes", "planning": "Planificando el esquema",
                "outline_ready": "Esquema listo: necesita tu revisión", "refs": "Preparando referencias",
                "writing": "Redactando", "linting": "Comprobando formato", "verifying": "Verificando",
                "fixing": "Reparando", "ready": "Terminado", "failed": "Fallido", "cancelled": "Cancelado"}
BUILD_STATUS_CLASS = {"ready": "ok", "failed": "error", "outline_ready": "warn", "cancelled": ""}
BUILD_MODE = {"identity": "Identidad (limpiar y conservar)", "synthesis": "Síntesis (reescribir varias fuentes)",
              "integrate": "Integración (añadir a un apunte existente)"}
SOURCE_ROLE = {"base": "Base", "reference": "Referencia"}

VERDICT = {"ok": "Correcta", "bad": "Con problemas"}


def lookup(table, value, default=None):
    return table.get(value, default if default is not None else (value if value is not None else ""))


def job_status_label(job):
    if job.status == "failed" and (job.error or "").strip().lower() == "cancelado":
        return "Cancelado"
    return JOB_STATUS.get(job.status, job.status)


def job_status_class(job):
    if job.status == "failed" and (job.error or "").strip().lower() == "cancelado":
        return ""
    return JOB_STATUS_CLASS.get(job.status, "")


def install(env):
    """Registra filtros y funciones en el entorno Jinja."""
    f = env.filters
    f["lint_label"] = lambda v: LINT_STATUS.get(v, v)
    f["severity"] = lambda v: SEVERITY.get(v, v)
    f["job_type"] = lambda v: JOB_TYPE.get(v, v)
    f["qstatus"] = lambda v: QUESTION_STATUS.get(v, v)
    f["origin"] = lambda v: ORIGIN.get(v, v)
    f["gate_mode"] = lambda v: GATE_MODE.get(v, v)
    f["build_status"] = lambda v: BUILD_STATUS.get(v, v)
    f["build_mode"] = lambda v: BUILD_MODE.get(v, v)
    f["role"] = lambda v: SOURCE_ROLE.get(v, v)
    f["verdict"] = lambda v: VERDICT.get(v, v)
    f["basename"] = lambda v: (v or "").rsplit("/", 1)[-1]
    f["graph_label"] = lambda v, group: GRAPH_LABELS.get(group, {}).get(v, v)
    env.globals.update(
        asset_v=ASSET_VERSION,
        job_status_label=job_status_label, job_status_class=job_status_class,
        QUESTION_STATUS=QUESTION_STATUS, QUESTION_STATUS_CLASS=QUESTION_STATUS_CLASS,
        QUESTION_STATUS_HELP=QUESTION_STATUS_HELP, LINT_HELP=LINT_HELP, LINT_RULES=LINT_RULES,
        JOB_TYPE=JOB_TYPE, JOB_TYPE_HELP=JOB_TYPE_HELP, GATE_MODE=GATE_MODE, BUILD_STATUS_CLASS=BUILD_STATUS_CLASS,
        ORIGIN=ORIGIN, VERDICT=VERDICT)
