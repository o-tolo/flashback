from copy import deepcopy
from flashback_core.models import utcnow

import pytest
from sqlalchemy import select

from flashback_core.models import Job, Question, Verification
from flashback_core.services.results import validate_output
from tests.conftest import headers
from tests.helpers import fix_output, setup_document
from tests.test_mobile_sync import Replica, download

QUESTION = {"statement": "¿Qué conecta una arista en un grafo?", "answer": "Vértices",
            "distractors": ["Colores", "Matrices", "Pesos", "Caminos", "Árboles"],
            "explanation": ("Una arista conecta dos vértices y representa una relación entre ellos en el grafo. En un mapa de carreteras, cada "
                           "carretera une dos ciudades: la ciudad no es la arista sino el punto que enlaza, por eso se habla de relación entre "
                           "nodos y no de colores, pesos ni caminos completos."),
            "kind": "concept", "difficulty": 1}


def output(question=None):
    return {"questions": [deepcopy(question or QUESTION)], "skipped_reason": None, "journal_entry": "Generada."}


@pytest.mark.parametrize("change,rule", [
    (lambda o: o["questions"][0].update(statement=" "), "V1"),
    (lambda o: o["questions"][0].update(distractors=["a", "Ａ", "b", "c", "d"]), "V2"),
    (lambda o: o["questions"][0].update(distractors=["ért", "b", "c", "d", "e"]), "V2"),
    (lambda o: o["questions"][0].update(explanation="Breve"), "V3"),
    (lambda o: o["questions"][0].update(statement="Fórmula $x"), "V4"),
    (lambda o: o["questions"][0].update(statement="Según el texto, ¿qué es?"), "V5"),
    (lambda o: o.update(questions=[]), "V6"),
])
def test_validation_rules(settings, change, rule):
    job = Job(type="generate_questions", payload={"target_count": 1})
    data = output()
    change(data)
    assert any(rule in e for e in validate_output(job, data, settings))


def test_length_bias(settings):
    from flashback_core.services.validation import validate_questions
    data = output()
    data["questions"][0]["answer"] = "Sí"
    payloads, errors = validate_questions(data, 1, settings)
    assert not errors and payloads[0]["length_bias"] is True


def send(client, job_id, data):
    response = client.post(f"/jobs/{job_id}/result", headers=headers("worker"),
                           json={"worker_id": "fake", "output": data,
                                 "run": {"backend": "fake", "model": "reviewer"}})
    assert response.status_code == 200, response.text
    return response.json()["outcome"]


def decision(question_id, verdict, category=None, duplicate=None):
    return {"items": [{"id": question_id, "v": verdict, "c": category, "dup_of": duplicate}],
            "journal_entry": "Revisada."}


@pytest.mark.parametrize("path", ["ok", "fix", "retire"])
def test_pipeline_and_sync(client, session, settings, path):
    doc = setup_document(client, session, settings)
    job = Job(type="generate_questions", profile="generate", course_id=doc.course_id, chunk_id=doc.chunks[0].id,
              payload={"target_count": 1})
    session.add(job)
    session.commit()
    replica = Replica()
    cursor, _ = download(client, replica, "bootstrap")
    result = send(client, job.id, output())
    qid = result["created"][0]
    session.expire_all()
    assert session.get(Question, qid).status == "pending_verification"
    cursor, _ = download(client, replica, "changes", cursor)
    assert ("question", qid) not in replica.data
    verify_id = result["verify_job_id"]
    if path != "ok":
        result = send(client, verify_id, decision(qid, "bad", "ambiguous"))
        fixed = deepcopy(QUESTION)
        fixed["statement"] = "¿Qué elementos conecta una arista?"
        result = send(client, result["fix_jobs"][0], fix_output(qid, fixed))
        verify_id = result["verify_job_id"]
    if path == "retire":
        send(client, verify_id, decision(qid, "bad", "ambiguous"))
        session.expire_all()
        assert session.get(Question, qid).status == "retired"
        return
    send(client, verify_id, decision(qid, "ok"))
    cursor, _ = download(client, replica, "changes", cursor)
    assert replica.data[("question", qid)]["status"] == "active"
    session.expire_all()
    question = session.get(Question, qid)
    question.state.reps = 7
    question.status = "flagged"
    session.commit()
    cursor, pages = download(client, replica, "changes", cursor)
    assert ("question", qid) not in replica.data
    assert any(r["id"] == qid and r["deleted"] for p in pages for r in p["records"])
    question.status = "active"
    session.commit()
    cursor, _ = download(client, replica, "changes", cursor)
    assert replica.data[("question", qid)]["state"]["reps"] == 7
    assert session.scalar(select(Verification).where(Verification.target_id == qid)) is not None


def test_exact_and_semantic_candidates(client, session, settings, embedder):
    doc = setup_document(client, session, settings)
    embedder.up = True
    vector = [1.0] + [0.0] * 767
    other_text = "¿Qué une una arista?"
    embedder.vectors[other_text] = vector
    embedder.vectors[QUESTION["statement"]] = vector
    from flashback_core.services.questions import create_reviewable_question
    from flashback_core.services.dedup import insert_question_vector
    existing = create_reviewable_question(session, course_id=doc.course_id, chunk_id=doc.chunks[0].id,
                                          source_document_id=doc.id, payload={**QUESTION, "statement": other_text}, status="active")
    insert_question_vector(session, existing.id, vector)
    existing.embedded_at = utcnow()
    job = Job(type="generate_questions", profile="generate", course_id=doc.course_id,
              chunk_id=doc.chunks[0].id, payload={"target_count": 1})
    session.add(job)
    session.commit()
    result = send(client, job.id, output())
    session.expire_all()
    assert session.get(Job, result["verify_job_id"]).payload["duplicate_candidates"][0]["other_id"] == existing.id
    exact_job = Job(type="generate_questions", profile="generate", course_id=doc.course_id,
                    chunk_id=doc.chunks[0].id, payload={"target_count": 1})
    session.add(exact_job)
    session.commit()
    exact = deepcopy(QUESTION)
    exact["statement"] = other_text
    result = send(client, exact_job.id, output(exact))
    assert result["verify_job_id"] is None and len(result["dropped"]) == 1
    session.expire_all()
    assert session.get(Question, result["dropped"][0]).status == "retired"


def test_verifier_requires_all_ids_once_and_unfixable(client, session, settings):
    doc = setup_document(client, session, settings)
    job = Job(type="generate_questions", profile="generate", course_id=doc.course_id,
              chunk_id=doc.chunks[0].id, payload={"target_count": 1})
    session.add(job)
    session.commit()
    result = send(client, job.id, output())
    qid, verify_id = result["created"][0], result["verify_job_id"]
    invalid = client.post(f"/jobs/{verify_id}/result", headers=headers("worker"), json={
        "worker_id": "fake", "output": {"items": [], "journal_entry": "Revisada."}})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "invalid_output"
    session.expire_all()
    assert session.get(Question, qid).status == "pending_verification"
    fix_id = send(client, verify_id, decision(qid, "bad", "ungrounded"))["fix_jobs"][0]
    send(client, fix_id, fix_output(qid))
    session.expire_all()
    assert session.get(Question, qid).status == "retired"


@pytest.mark.parametrize("status", ["pending_verification", "flagged", "suspended", "retired"])
def test_nonactive_states_publish_tombstones(client, session, settings, status):
    from tests.helpers import question_for
    doc = setup_document(client, session, settings)
    question = question_for(session, doc)
    replica = Replica()
    cursor, _ = download(client, replica, "bootstrap")
    assert ("question", question.id) in replica.data
    question.status = status
    session.commit()
    _, pages = download(client, replica, "changes", cursor)
    assert ("question", question.id) not in replica.data
    assert any(record["id"] == question.id and record["deleted"]
               for page in pages for record in page["records"])


@pytest.mark.parametrize("verdict", ["ok", "bad"])
def test_edited_chunk_relinks_or_retires_questions(client, session, settings, embedder, verdict):
    """Un fragmento editado se reconcilia: sus preguntas pasan por el revisor contra el texto nuevo."""
    from tests.helpers import upload
    body = "Una arista conecta dos vértices del grafo y modela una relación entre ellos. " * 3
    doc = setup_document(client, session, settings, f"# Grafos\n\n## Aristas\n\n{body}\n")
    chunk = doc.chunks[0]
    question = Question(course_id=doc.course_id, chunk_id=chunk.id, source_document_id=doc.id,
                        payload=dict(QUESTION), status="active")
    session.add(question)
    session.commit()
    qid, old_chunk_id = question.id, chunk.id
    upload(client, f"# Grafos\n\n## Aristas\n\n{body} Una arista dirigida tiene un único sentido.\n")
    session.expire_all()
    old = session.get(type(chunk), old_chunk_id)
    assert old.status == "superseded" and old.superseded_by is not None
    assert session.get(Question, qid).status == "suspended"  # a la espera del revisor, nunca «obsoleta»
    job = session.scalar(select(Job).where(Job.type == "verify_questions"))
    assert job.payload["reverify"] is True
    client.put("/admin/queue", json={"mode": "drain"}, headers=headers("admin"))
    claimed = client.post("/jobs/claim", json={"worker_id": "w", "profiles": ["verify"]}, headers=headers("worker")).json()
    assert claimed["job"]["job_id"] == job.id
    send(client, job.id, decision(qid, verdict, None if verdict == "ok" else "ungrounded"))
    session.expire_all()
    question = session.get(Question, qid)
    if verdict == "ok":
        assert (question.status, question.chunk_id) == ("active", old.superseded_by)
    else:
        assert question.status == "retired"


def test_removed_chunk_without_substitute_suspends_questions(client, session, settings):
    from tests.helpers import upload
    doc = setup_document(client, session, settings, "# A\n\n## Uno\n\nTexto uno único y largo. " * 1 + "\n")
    chunk = doc.chunks[0]
    question = Question(course_id=doc.course_id, chunk_id=chunk.id, payload=dict(QUESTION), status="active")
    session.add(question)
    session.commit()
    upload(client, "# A\n\n## Dos\n\nContenido completamente distinto sobre otra cosa muy diferente.\n")
    session.expire_all()
    assert session.get(Question, question.id).status == "suspended"
    assert session.get(type(chunk), chunk.id).status == "missing"


# ---------------------------------------------------------------------------------------------------------------------
# Corrección y re-verificación en lote
# ---------------------------------------------------------------------------------------------------------------------

SECOND = {**QUESTION, "statement": "¿Qué almacena un vértice de un grafo?", "answer": "Datos"}
NOTE = "Las explicaciones solo reformulan la respuesta."


def two_bad_questions(client, session, settings, batch=None):
    if batch is not None:
        settings.verify_fix_batch = batch
    doc = setup_document(client, session, settings)
    job = Job(type="generate_questions", profile="generate", course_id=doc.course_id, chunk_id=doc.chunks[0].id,
              payload={"target_count": 2})
    session.add(job)
    session.commit()
    made = send(client, job.id, {"questions": [deepcopy(QUESTION), deepcopy(SECOND)], "skipped_reason": None, "journal_entry": "G."})
    items = [{"id": qid, "v": "bad", "c": cat, "dup_of": None} for qid, cat in zip(made["created"], ("bad_explanation", "bad_distractor"))]
    fixes = send(client, made["verify_job_id"], {"items": items, "journal_entry": NOTE})["fix_jobs"]
    session.expire_all()
    return doc, made["created"], fixes


def fixed(statement):
    return {**QUESTION, "statement": statement}


def batch_output(*pairs):
    """pairs: (id, pregunta corregida o None)."""
    return {"items": [{"id": i, "result": "fixed" if q else "unfixable", "question": q} for i, q in pairs], "journal_entry": "C."}


def test_rejections_of_one_verification_are_fixed_in_one_job_with_the_exact_reason(client, session, settings):
    doc, ids, fixes = two_bad_questions(client, session, settings)
    (fix,) = fixes  # un solo trabajo para las dos preguntas
    payload = session.get(Job, fix).payload
    assert [(q["id"], q["category"]) for q in payload["questions"]] == list(zip(ids, ("bad_explanation", "bad_distractor")))
    assert payload["verifier_note"] == NOTE and payload["round"] == 0 and "origin" not in payload
    out = send(client, fix, batch_output((ids[0], fixed("¿Qué elementos conecta una arista de un grafo?")),
                                         (ids[1], fixed("¿Qué guarda cada vértice de un grafo?"))))
    session.expire_all()
    verify = session.get(Job, out["verify_job_id"])  # y una sola re-verificación con las dos
    assert sorted(q["id"] for q in verify.payload["questions"]) == sorted(ids) and verify.payload["round"] == 1
    assert len(session.scalars(select(Job).where(Job.type == "verify_questions")).all()) == 2


def test_fix_batches_split_by_setting_and_the_last_one_reverifies_all(client, session, settings):
    doc, ids, fixes = two_bad_questions(client, session, settings, batch=1)
    assert len(fixes) == 2
    first = send(client, fixes[0], batch_output((ids[0], fixed("¿Qué elementos conecta una arista de un grafo?"))))
    assert first["verify_job_id"] is None  # hay otra corrección en curso: se espera
    last = send(client, fixes[1], batch_output((ids[1], fixed("¿Qué guarda cada vértice de un grafo?"))))
    session.expire_all()
    assert sorted(q["id"] for q in session.get(Job, last["verify_job_id"]).payload["questions"]) == sorted(ids)


def test_unfixable_item_is_retired_and_the_rest_are_reverified(client, session, settings):
    doc, ids, (fix,) = two_bad_questions(client, session, settings)
    out = send(client, fix, batch_output((ids[0], None), (ids[1], fixed("¿Qué guarda cada vértice de un grafo?"))))
    session.expire_all()
    assert out["retired"] == [ids[0]] and session.get(Question, ids[0]).status == "retired"
    assert [q["id"] for q in session.get(Job, out["verify_job_id"]).payload["questions"]] == [ids[1]]


def test_fix_output_must_cover_every_question_once_and_be_valid(client, session, settings):
    doc, ids, (fix,) = two_bad_questions(client, session, settings)
    job = session.get(Job, fix)
    assert any("exactamente una vez" in e for e in validate_output(job, batch_output((ids[0], fixed("¿Otra?"))), settings))
    broken = {**QUESTION, "distractors": ["a", "b"]}
    assert validate_output(job, batch_output((ids[0], broken), (ids[1], fixed("¿Otra pregunta distinta?"))), settings)
    assert validate_output(job, {"items": [{"id": ids[0], "result": "unfixable", "question": fixed("¿X?")},
                                           {"id": ids[1], "result": "fixed", "question": None}], "journal_entry": "C."}, settings)


def test_questions_that_no_longer_wait_do_not_block_the_batch(client, session, settings):
    doc, ids, (fix,) = two_bad_questions(client, session, settings)
    session.get(Question, ids[0]).status = "retired"
    session.commit()
    out = send(client, fix, batch_output((ids[0], fixed("¿Qué elementos conecta una arista?")),
                                         (ids[1], fixed("¿Qué guarda cada vértice de un grafo?"))))
    assert out["skipped"] == [ids[0]]
    session.expire_all()
    assert [q["id"] for q in session.get(Job, out["verify_job_id"]).payload["questions"]] == [ids[1]]


def test_failed_fix_retires_its_questions_and_releases_the_others(client, session, settings):
    from flashback_core.services import jobs as job_service
    doc, ids, fixes = two_bad_questions(client, session, settings, batch=1)
    send(client, fixes[0], batch_output((ids[0], fixed("¿Qué elementos conecta una arista de un grafo?"))))
    failing = session.get(Job, fixes[1])
    failing.status, failing.claimed_by, failing.attempts = "claimed", "w", settings.job_max_attempts
    session.commit()
    job_service.fail(session, failing.id, "w", settings, error_kind="backend_error", message="sin respuesta")
    session.expire_all()
    assert session.get(Question, ids[1]).status == "retired"
    verify = session.scalars(select(Job).where(Job.type == "verify_questions").order_by(Job.id.desc())).first()
    assert [q["id"] for q in verify.payload["questions"]] == [ids[0]]


def test_failed_batch_retires_every_question_it_carried(client, session, settings):
    from flashback_core.services import jobs as job_service
    doc, ids, (fix,) = two_bad_questions(client, session, settings)
    failing = session.get(Job, fix)
    failing.status, failing.claimed_by, failing.attempts = "claimed", "w", settings.job_max_attempts
    session.commit()
    job_service.fail(session, failing.id, "w", settings, error_kind="backend_error", message="sin respuesta")
    session.expire_all()
    assert {session.get(Question, i).status for i in ids} == {"retired"}
