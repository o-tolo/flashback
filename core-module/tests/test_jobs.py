from datetime import timedelta

from uuid import uuid4
from app.models import Course, Document, Job, utcnow
from tests.conftest import headers


def _job(session, priority=0) -> Job:
    course = Course(slug=f"jobs-{uuid4()}", name="Cola")
    session.add(course)
    session.flush()
    document = Document(course_id=course.id, relative_path="input/apuntes/queue.md", content_hash="hash")
    session.add(document)
    session.flush()
    job = Job(type="summarize_document", course_id=course.id, priority=priority, payload={"document_id": document.id})
    session.add(job)
    session.commit()
    return job


def test_claim_vacio(client):
    resp = client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    assert resp.json() == {"job": None}


def test_claim_atomico_y_prioridad(client, session):
    _job(session, priority=0)
    alto = _job(session, priority=10)
    resp = client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    job = resp.json()["job"]
    assert job["id"] == alto.id  # prioridad primero
    assert job["attempts"] == 1
    assert job["lease_expires_at"] is not None

    resp = client.post("/jobs/claim", json={"worker_id": "w2"}, headers=headers("worker"))
    assert resp.json()["job"]["id"] != alto.id  # el reclamado no se repite


def test_heartbeat_renueva_solo_al_dueno(client, session):
    job = _job(session)
    client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))

    resp = client.post(f"/jobs/{job.id}/heartbeat", json={"worker_id": "w2"},
                       headers=headers("worker"))
    assert resp.status_code == 409
    resp = client.post(f"/jobs/{job.id}/heartbeat", json={"worker_id": "w1"},
                       headers=headers("worker"))
    assert resp.status_code == 200


def test_release_no_consume_intento(client, session):
    job = _job(session)
    client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    resp = client.post(f"/jobs/{job.id}/release", json={"worker_id": "w1"},
                       headers=headers("worker"))
    assert resp.status_code == 200
    assert resp.json()["attempts"] == 0  # sin consumir intento
    session.expire_all()
    assert session.get(Job, job.id).status == "pending"


def test_lease_caducado_vuelve_a_pending(client, session):
    job = _job(session)
    client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    job.lease_expires_at = utcnow() - timedelta(seconds=1)
    session.commit()

    resp = client.post("/jobs/claim", json={"worker_id": "w2"}, headers=headers("worker"))
    assert resp.json()["job"]["id"] == job.id
    assert resp.json()["job"]["attempts"] == 2


def test_max_intentos_failed(client, session, settings):
    job = _job(session)
    for _ in range(settings.job_max_attempts):
        client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
        job.lease_expires_at = utcnow() - timedelta(seconds=1)
        session.commit()
    # siguiente claim: lease caducado con intentos agotados → failed, cola vacía
    resp = client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    assert resp.json() == {"job": None}
    session.expire_all()
    assert session.get(Job, job.id).status == "failed"


def test_result_tardio_se_acepta(client, session):
    job = _job(session)
    client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    job.lease_expires_at = utcnow() - timedelta(seconds=1)  # lease caducado
    session.commit()

    resp = client.post(f"/jobs/{job.id}/result",
                       json={"worker_id": "w1", "result": {"text": "ok"}},
                       headers=headers("worker"))
    assert resp.status_code == 200
    assert resp.json()["status"] == "done"


def test_result_sobre_done_es_noop(client, session):
    job = _job(session)
    client.post("/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker"))
    client.post(f"/jobs/{job.id}/result", json={"worker_id": "w1", "result": {"text": "ok"}},
                headers=headers("worker"))
    resp = client.post(f"/jobs/{job.id}/result",
                       json={"worker_id": "w2", "result": {}},
                       headers=headers("worker"))
    assert resp.json()["status"] == "already_done"
