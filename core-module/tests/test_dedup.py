"""Dedup por bandas (decisión 12) + pipeline de resultados generate_chunk."""

import math

from sqlalchemy import select

from app.models import Job, JudgeDecision, Question
from app.services.dedup import check_duplicate, insert_question_vector
from tests.conftest import NOTES_MD, headers, make_course


def _unit(dim, i):
    v = [0.0] * dim
    v[i] = 1.0
    return v


def _vec_cos(cos_value: float, dim=1024):
    sim = math.sqrt(max(0.0, 1 - cos_value**2))
    return [cos_value, sim] + [0.0] * (dim - 2)


def _existing_question(session, course_id, embedding):
    q = Question(course_id=course_id, payload={
        "statement": "existente", "answer": "a", "distractors": ["b", "c", "d"], "explanation": "",
    })
    session.add(q)
    session.flush()
    insert_question_vector(session, q.id, embedding)
    session.commit()
    return q


def test_banda_drop_descarta_y_registra(client, session, settings, embedder):
    course = make_course(client)
    _existing_question(session, course["id"], _unit(1024, 0))
    embedder.up = True
    embedder.vectors["nueva idéntica"] = _unit(1024, 0)  # coseno = 1.0

    verdict = check_duplicate(session, "nueva idéntica", course["id"], settings, embedder)
    assert verdict.action == "drop"


def test_banda_judge_arbitra(client, session, settings, embedder):
    course = make_course(client)
    _existing_question(session, course["id"], _unit(1024, 0))
    embedder.up = True
    embedder.vectors["parecida"] = _vec_cos(0.83)  # entre 0.78 y 0.88

    verdict = check_duplicate(session, "parecida", course["id"], settings, embedder)
    assert verdict.action == "judge"
    assert verdict.related_question_id is not None


def test_banda_baja_acepta(client, session, settings, embedder):
    course = make_course(client)
    _existing_question(session, course["id"], _unit(1024, 0))
    embedder.up = True
    embedder.vectors["distinta"] = _unit(1024, 5)  # coseno = 0

    verdict = check_duplicate(session, "distinta", course["id"], settings, embedder)
    assert verdict.action == "accept"


def test_otra_asignatura_no_cuenta(client, session, settings, embedder):
    course = make_course(client)
    client.post("/courses", json={"slug": "otra", "name": "Otra"},
                headers=headers("admin"))
    from sqlalchemy import select as s
    from app.models import Course
    other = session.scalars(s(Course).where(Course.slug == "otra")).one()
    _existing_question(session, other.id, _unit(1024, 0))  # mismo vector, OTRO curso
    embedder.up = True
    embedder.vectors["x"] = _unit(1024, 0)

    verdict = check_duplicate(session, "x", course["id"], settings, embedder)
    assert verdict.action == "accept"


def test_pipeline_generate_chunk_completo(client, session, settings, embedder):
    course = make_course(client)
    resp = client.post(
        "/courses/grafos/documents",
        files={"file": ("apuntes.md", NOTES_MD.encode(), "text/markdown")},
        headers=headers("admin"),
    )
    doc_id = resp.json()["id"]
    client.post("/generation", json={"document_ids": [doc_id]}, headers=headers("admin"))

    claim = client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    job = claim.json()["job"]
    assert job["type"] == "generate_chunk"

    settings.judge_qa_sampling = 1.0  # forzar juez sobre todas
    embedder.up = True
    result = {"questions": [{
        "statement": "¿Qué complejidad tiene BFS?",
        "answer": "O(V + E)",
        "distractors": ["O(V²)", "O(E log V)", "O(V)", "O(1)", "O(log E)"],
        "explanation": "Cada vértice y arista se visita una vez.",
    }]}
    resp = client.post(f"/jobs/{job['id']}/result",
                       json={"worker_id": "w1", "result": result},
                       headers=headers("worker"))
    assert resp.status_code == 200, resp.text
    outcome = resp.json()["outcome"]
    assert len(outcome["created"]) == 1
    assert outcome["dropped"] == []

    q = session.scalars(select(Question)).one()
    assert q.status == "active"
    assert q.embedded_at is not None  # servicio arriba → vectorizado
    assert len(q.payload["distractors"]) == 5  # DISTRACTORS_STORED

    judge_jobs = session.scalars(
        select(Job).where(Job.type == "judge_qa")
    ).all()
    assert len(judge_jobs) == 1
    assert judge_jobs[0].priority == settings.priority_judge
    # contexto limpio: pregunta + fragmento, sin restos del prompt
    assert set(judge_jobs[0].payload) == {"question_id", "statement", "answer", "source"}

    # veredicto del juez: inválida → suspendida + decisión registrada
    client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    resp = client.post(
        f"/jobs/{judge_jobs[0].id}/result",
        json={"worker_id": "w1",
              "result": {"verdict": "invalid", "reasoning": "respuesta ambigua"}},
        headers=headers("worker"),
    )
    assert resp.status_code == 200
    session.expire_all()
    assert session.get(Question, q.id).status == "suspended"
    decision = session.scalars(select(JudgeDecision)).one()
    assert decision.kind == "qa" and decision.verdict == "invalid"
    assert decision.reverted is False


def test_pipeline_dedup_drop_registra_sin_vector(client, session, settings, embedder):
    course = make_course(client)
    resp = client.post(
        "/courses/grafos/documents",
        files={"file": ("apuntes.md", NOTES_MD.encode(), "text/markdown")},
        headers=headers("admin"),
    )
    client.post("/generation", json={"document_ids": [resp.json()["id"]]},
                headers=headers("admin"))
    settings.judge_qa_sampling = 0.0
    embedder.up = True
    _existing_question(session, course["id"], _unit(1024, 0))

    job = client.post("/jobs/claim", json={"worker_id": "w1"},
                      headers=headers("worker")).json()["job"]
    embedder.vectors["¿Qué complejidad tiene BFS?"] = _unit(1024, 0)  # duplicada
    resp = client.post(
        f"/jobs/{job['id']}/result",
        json={"worker_id": "w1", "result": {"questions": [{
            "statement": "¿Qué complejidad tiene BFS?", "answer": "O(V+E)",
            "distractors": ["x", "y", "z"], "explanation": "",
        }]}},
        headers=headers("worker"),
    )
    outcome = resp.json()["outcome"]
    assert outcome["created"] == [] and len(outcome["dropped"]) == 1
    decision = session.scalars(select(JudgeDecision)).one()
    assert decision.kind == "dedup" and decision.verdict == "dropped"


def test_resultado_invalido_marca_failed(client, session):
    course = make_course(client)
    resp = client.post(
        "/courses/grafos/documents",
        files={"file": ("apuntes.md", NOTES_MD.encode(), "text/markdown")},
        headers=headers("admin"),
    )
    client.post("/generation", json={"document_ids": [resp.json()["id"]]},
                headers=headers("admin"))
    job = client.post("/jobs/claim", json={"worker_id": "w1"},
                      headers=headers("worker")).json()["job"]
    resp = client.post(f"/jobs/{job['id']}/result",
                       json={"worker_id": "w1", "result": {"questions": [{"answer": "x"}]}},
                       headers=headers("worker"))
    assert resp.status_code == 422
    session.expire_all()
    assert session.get(Job, job["id"]).status == "failed"
