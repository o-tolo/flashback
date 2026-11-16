"""Valida los resultados del Worker y aplica sus efectos transaccionales."""

from sqlalchemy import update

from ..models import DocumentChunk, NoteBuild, Question, QuestionFlag, Verification
from .dedup import check_duplicate
from .questions import create_reviewable_question
from .schemas import output_schema, schema_errors
from .validation import explanation_errors, validate_questions


class ResultValidationError(ValueError):
    def __init__(self, message, errors=None):
        super().__init__(message)
        self.errors = errors or [message]


class ResultConflictError(ResultValidationError):
    pass


def validate_output(job, output, settings):
    if not isinstance(output, dict):
        return ["$: la salida debe ser un objeto"]
    errors = schema_errors(output_schema(job.type, job.payload, settings), output)
    if not errors and not output["journal_entry"].strip():
        errors.append("V1: journal_entry no puede estar vacío")
    if not errors and job.type == "generate_questions":
        _, errors = validate_questions(output, int(job.payload.get("target_count") or 1), settings)
    if not errors and job.type == "fix_question":
        errors = _fix_errors(job, output, settings)
    if not errors and job.type == "improve_explanation":
        errors = explanation_errors(output["explanation"], job.payload.get("statement", ""), job.payload.get("answer", ""),
                                    settings, "explanation")
    if not errors and job.type in ("extract_nodes", "judge_nodes", "verify_nodes", "adopt_stub", "node_question", "link_parents"):
        errors.extend(_node_errors(job, output, settings))
    if not errors and job.type == "verify_flagged":
        expected = [q["id"] for q in job.payload["questions"]]
        actual = [item["id"] for item in output["items"]]
        if len(actual) != len(expected) or len(set(actual)) != len(actual) or set(actual) != set(expected):
            errors.append("items debe contener todos los ids exactamente una vez")
        if any(item["user_right"] != (item["c"] is not None) for item in output["items"]):
            errors.append("user_right requiere categoría si y solo si es verdadero")
    if not errors and job.type in ("build_inventory", "build_outline", "build_refs", "build_section", "build_integrate", "verify_notes"):
        errors.extend(_build_identity_errors(job, output))
    return errors


def _fix_errors(job, output, settings):
    """Un item por pregunta del trabajo; `fixed` lleva la pregunta corregida (válida) y `unfixable` no."""
    expected = [q["id"] for q in job.payload["questions"]]
    actual = [item["id"] for item in output["items"]]
    if len(actual) != len(expected) or set(actual) != set(expected) or len(set(actual)) != len(actual):
        return ["items debe contener todas las preguntas exactamente una vez"]
    errors = []
    for item in output["items"]:
        if item["result"] == "unfixable" and item["question"] is not None:
            errors.append(f"{item['id']}: unfixable requiere question nula")
        elif item["result"] == "fixed" and item["question"] is None:
            errors.append(f"{item['id']}: fixed requiere question")
        elif item["result"] == "fixed":
            _, found = validate_questions({"questions": [item["question"]], "skipped_reason": None,
                                           "journal_entry": output["journal_entry"]}, 1, settings)
            errors.extend(f"{item['id']}: {e}" for e in found)
    return errors


def _node_errors(job, output, settings):
    """Comprobaciones deterministas de los trabajos del grafo (sin LLM)."""
    payload, errors = job.payload, []
    if job.type == "extract_nodes":
        keys = [item["name"].strip().lower() for item in output["nodes"]]
        if len(set(keys)) != len(keys):
            errors.append("nodes: los nombres deben ser distintos")
        if not output["nodes"] and not (output.get("skipped_reason") or "").strip():
            errors.append("nodes: sin nodos hace falta skipped_reason")
    elif job.type == "judge_nodes":
        expected = {item["id"]: {n["id"] for n in item["neighbors"]} for item in payload["items"]}
        actual = [item["id"] for item in output["items"]]
        if set(actual) != set(expected) or len(actual) != len(set(actual)):
            errors.append("items: debe haber un elemento por candidato exactamente una vez")
        else:
            for item in output["items"]:
                got = [v["neighbor_id"] for v in item["verdicts"]]
                if set(got) != expected[item["id"]] or len(got) != len(set(got)):
                    errors.append(f"verdicts: {item['id']} debe juzgar cada vecino exactamente una vez")
    elif job.type == "verify_nodes":
        expected = [n["id"] for n in payload["nodes"]]
        actual = [item["id"] for item in output["items"]]
        if len(actual) != len(expected) or set(actual) != set(expected) or len(set(actual)) != len(actual):
            errors.append("items debe contener todos los ids exactamente una vez")
        if any((item["v"] == "ok") != (item["c"] is None) for item in output["items"]):
            errors.append("ok requiere categoría nula y bad requiere categoría")
    elif job.type == "adopt_stub":
        expected = [item["stub"]["id"] for item in payload["stubs"]]
        actual = [item["id"] for item in output["items"]]
        if len(actual) != len(expected) or set(actual) != set(expected) or len(set(actual)) != len(actual):
            errors.append("items debe contener todos los stubs exactamente una vez")
        for item in output["items"]:
            result, tag = item["result"], item["id"]
            if result == "none" and any(item.get(k) for k in ("claim", "quote")):
                errors.append(f"{tag}: none requiere claim y quote nulos")
            if result != "none" and not (item.get("claim") or "").strip():
                errors.append(f"{tag}: {result} requiere claim")
            if result == "text" and not (item.get("quote") or "").strip():
                errors.append(f"{tag}: text requiere quote literal de section")
            if result in ("inferred", "external") and item.get("quote"):
                errors.append(f"{tag}: {result} requiere quote nula")
            if result == "external" and not payload.get("allow_external"):
                errors.append(f"{tag}: external no está permitido")
    elif job.type == "link_parents":
        errors = _link_errors(job, output)
    elif job.type == "node_question":
        from .nodes import question_node_ids
        questions = [{**{k: v for k, v in q.items() if k != "node_id"}, "kind": "concept", "difficulty": 2}
                     for q in output["questions"]]
        _, errors = validate_questions({"questions": questions, "skipped_reason": None,
                                        "journal_entry": output["journal_entry"]}, len(questions), settings)
        ids = [q["node_id"] for q in output["questions"]]
        if len(set(ids)) != len(ids) or not set(ids) <= set(question_node_ids(job)):
            errors.append("cada node_id debe ser de este trabajo y no repetirse")
    return errors


def _link_errors(job, output):
    """Un item por nodo; `root` sin padres; `link` con 1-2 padres que salen de los candidatos de ese nodo."""
    errors = []
    by_id = {item["id"]: item for item in job.payload["nodes"]}
    ids = [item["id"] for item in output["items"]]
    if len(ids) != len(by_id) or set(ids) != set(by_id):
        errors.append("items debe contener todos los ids exactamente una vez")
        return errors
    for item in output["items"]:
        parents = item["parents"]
        if item["decision"] == "root" and parents:
            errors.append(f"{item['id']}: root no lleva padres")
        if item["decision"] == "link" and not parents:
            errors.append(f"{item['id']}: link requiere al menos un padre")
        for ref in parents:
            if bool(ref["node_id"]) == bool(ref["new_name"]):
                errors.append(f"{item['id']}: cada padre lleva node_id o new_name, no ambos ni ninguno")
            elif ref["node_id"] and (ref["node_id"] not in by_id[item["id"]]["candidate_nodes"] or ref["chunk_id"] is not None):
                errors.append(f"{item['id']}: node_id debe ser un candidato del nodo y sin chunk_id")
            elif ref["new_name"] and ref["chunk_id"] is not None and ref["chunk_id"] not in by_id[item["id"]]["candidate_chunks"]:
                errors.append(f"{item['id']}: chunk_id debe ser un chunk candidato del nodo")
    return errors


def _build_identity_errors(job, output):
    """Comprueba que el resultado solo menciona identidades entregadas al Worker."""
    payload, errors = job.payload, []
    if job.type == "build_inventory":
        expected = {u["id"] for u in payload["units"]}
        actual = [u["id"] for u in output["units"]]
        if set(actual) != expected or len(actual) != len(set(actual)):
            errors.append("units: el inventario debe incluir cada unidad entregada una sola vez")
    elif job.type == "build_outline":
        expected = {u.get("unit_id", u.get("id")) for u in payload.get("inventories", payload.get("units", []))}
        mentioned = {i for topic in output["topics"] for i in topic["unit_ids"]}
        for discarded in output["discarded"]:
            mentioned.add(discarded["unit_id"])
            if discarded["reason"] == "duplicate_of" and "duplicate_of" not in discarded:
                errors.append("discarded: duplicate_of requiere identificar la unidad duplicada")
            if "duplicate_of" in discarded:
                mentioned.add(discarded["duplicate_of"])
        if mentioned - expected:
            errors.append(f"outline: unidades desconocidas {sorted(mentioned - expected)}")
    elif job.type == "build_refs":
        expected = {u.get("unit_id", u.get("id")) for u in payload["candidates"]}
        if {u["unit_id"] for u in output["selected"]} - expected:
            errors.append("selected: contiene unidades ajenas a los candidatos")
    elif job.type == "build_section":
        expected = {u["id"] for u in payload["base_units"] + payload["reference_units"]}
        if set(output["used_units"]) - expected:
            errors.append("used_units: contiene unidades no entregadas")
    elif job.type == "build_integrate":
        expected = {u["id"] for u in payload.get("new_units", payload.get("units", []))}
        actual = [item["unit_id"] for item in output["classifications"]]
        mentioned = {i for topic in output["new_topics"] for i in topic["unit_ids"]}
        if set(actual) != expected or len(actual) != len(set(actual)) or mentioned - expected:
            errors.append("classifications: debe clasificar cada unidad entregada una sola vez")
        paths = {section['heading_path'] for section in payload.get('existing_index', [])}
        for item in output['classifications']:
            if (item['class'] in ('amplía', 'contradice') or item.get('section_path') is not None) and item.get('section_path') not in paths:
                errors.append("section_path: debe identificar una sección existente")
        new_ids = {item['unit_id'] for item in output['classifications'] if item['class'] == 'nuevo'}
        topic_ids = [uid for topic in output['new_topics'] for uid in topic['unit_ids']]
        if set(topic_ids) != new_ids or len(topic_ids) != len(set(topic_ids)):
            errors.append("new_topics: debe asignar cada unidad nueva a un único tema")
    elif job.type == "verify_notes":
        sections = output["sections"]
        expected = payload.get("sections", [{"id": payload.get("section_id")}])
        if len(sections) != 1 or len(expected) != 1 or sections[0]["id"] != expected[0]["id"]:
            errors.append("sections: debe contener el identificador de la sección entregada")
        for section in sections:
            if any(len(quote.split()) > 12 for quote in section["q"]):
                errors.append("q: las citas admiten hasta 12 palabras")
            if section["v"] == "ok" and section["q"]:
                errors.append("q: solo se admiten citas con veredicto bad")
    return errors


def process_generate_questions(session, job, output, settings, embedder, run):
    from .verification import enqueue_verification
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
        raise ResultValidationError("chunk origen ya no existe")
    if job.invalidated_at is not None or any(
        key in job.payload and job.payload[key] != value
        for key, value in {"content": chunk.content, "heading_path": chunk.heading_path,
                           "language": chunk.document.language}.items()
    ):
        raise ResultValidationError("versión del origen del trabajo ya no es vigente")
    payloads, errors = validate_questions(output, int(job.payload.get("target_count") or 1), settings)
    if errors:
        raise ResultValidationError("preguntas inválidas", errors)
    from .pending_embeddings import retry_questions
    retry_questions(session, settings, embedder, settings.embedding_retry_batch)
    created, dropped, pending, candidates = [], [], [], []
    for payload in payloads:
        verdict = check_duplicate(session, payload["statement"], job.course_id, settings, embedder)
        question = create_reviewable_question(session, course_id=job.course_id, chunk_id=chunk.id, run_id=run.id,
                     source_document_id=chunk.document_id, payload=payload,
                     status="retired" if verdict.action == "drop" else "pending_verification")
        if verdict.action == "drop":
            session.add(Verification(target_kind="question", target_id=question.id, verdict="bad", category="duplicate",
                                     dup_of=verdict.related_question_id, reviewer="core:exact", run_id=run.id, job_id=job.id))
            dropped.append(question.id)
        else:
            created.append(question.id)
            pending.append(question)
            candidates.extend({"question_id": question.id, **candidate} for candidate in verdict.candidates or [])
    verify = enqueue_verification(session, job, chunk, pending, candidates, 0, settings)
    return {"created": created, "dropped": dropped, "skipped_reason": output.get("skipped_reason"),
            "verify_job_id": verify.id if verify else None}


def process_improve_explanation(session, job, output, settings):
    """Sustituye solo la explicación; la pregunta conserva su estado, su respuesta y su programación FSRS."""
    question = session.get(Question, job.payload.get("question_id"))
    if question is None or question.status not in ("active", "pending_verification"):
        raise ResultConflictError("la pregunta ya no está vigente")
    question.payload = {**question.payload, "explanation": output["explanation"].strip()}
    question.payload_version += 1
    session.execute(update(QuestionFlag).where(QuestionFlag.question_id == question.id, QuestionFlag.kind == "explanation",
                                               QuestionFlag.status == "pending").values(status="accepted"))
    from .projection import project_document_questions
    from .questions import question_document
    document = question_document(session, question)
    if document is not None:
        project_document_questions(session, document, settings)
    return {"improved": [question.id]}


def process_result(session, job, output, settings, embedder, run):
    if job.build_id:
        build = session.get(NoteBuild, job.build_id)
        if build is not None and build.status == "cancelled":
            return {"cancelled": True}
        from .builds import advance
        return advance(session, job, output, settings, embedder)
    if job.type == "generate_questions":
        return process_generate_questions(session, job, output, settings, embedder, run)
    if job.type in ("extract_nodes", "judge_nodes", "verify_nodes", "adopt_stub", "node_question", "link_parents"):
        from . import nodes
        return getattr(nodes, f"process_{job.type}")(session, job, output, settings, embedder, run)
    if job.type == "verify_questions":
        from .verification import process_verification
        return process_verification(session, job, output, settings, embedder, run)
    if job.type == "verify_flagged":
        from .flag_review import process_flag_review
        return process_flag_review(session, job, output, settings, embedder, run)
    if job.type == "fix_question":
        from .verification import process_fix
        return process_fix(session, job, output, settings, embedder, run)
    if job.type == "journal_compact":
        from .journal import apply_compaction
        return apply_compaction(session, job, output)
    if job.type == "improve_explanation":
        return process_improve_explanation(session, job, output, settings)
    raise ResultValidationError(f"tipo de trabajo desconocido: {job.type}")
