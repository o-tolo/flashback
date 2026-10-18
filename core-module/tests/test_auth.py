from tests.conftest import headers


def test_health_sin_token(client):
    assert client.get("/health").status_code == 200


def test_sin_token_401(client):
    assert client.post("/jobs/claim", json={"worker_id": "w1"}).status_code == 401


def test_token_invalido_401(client):
    resp = client.post(
        "/jobs/claim",
        json={"worker_id": "w1"},
        headers={"X-Device-Token": "nope"},
    )
    assert resp.status_code == 401


def test_rol_incorrecto_403(client):
    resp = client.post(
        "/jobs/claim", json={"worker_id": "w1"}, headers=headers("review")
    )
    assert resp.status_code == 403


def test_rol_correcto_pasa(client):
    resp = client.post(
        "/jobs/claim", json={"worker_id": "w1"}, headers=headers("worker")
    )
    assert resp.status_code == 200


def test_admin_pasa_a_todas_partes(client):
    resp = client.post(
        "/jobs/claim", json={"worker_id": "w1"}, headers=headers("admin")
    )
    assert resp.status_code == 200
