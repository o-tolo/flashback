"""G7: prerrequisitos efectivos, desbloqueo por primer acierto, feed móvil y selección weighted-finish-v3 (GRAFO.md §8)."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text

from flashback_core.db import make_engine
from flashback_core.models import Course, Node, NodeEdge, Question, QuestionState, ReviewGroup
from flashback_core.services import planning
from flashback_core.services.prerequisites import refresh
from tests.conftest import headers

NOW = datetime(2026, 3, 29, 12, tzinfo=timezone.utc)
PAST = (NOW - timedelta(days=1)).replace(tzinfo=None)
FUTURE = (NOW + timedelta(days=5)).replace(tzinfo=None)
PAYLOAD = {"statement": "¿Cuál es la respuesta?", "answer": "París",
           "distractors": ["Roma", "Lima", "Oslo", "Quito", "Tokio"], "explanation": "París es la respuesta correcta."}
VECTORS = json.loads((Path(__file__).parent / "fixtures/planning_v1.json").read_text())


def course(session, number=11, group_id=1):
    row = Course(id=number, slug=f"curso-{number}", name=f"Curso {number}", review_group_id=group_id)
    session.add(row)
    session.commit()
    return row


def node(session, owner, number, name, *, parents=(), provenance="text", status="active", question=True, new=True,
         qstatus="active", **state):
    """Nodo con su pregunta (opcional) y sus aristas `requires` desde `parents`; confirma, como cualquier escritor del Core."""
    row = Node(id=str(UUID(int=900 + number)), name=name, claim=f"{name}.", status=status, provenance=provenance,
               course_id=owner.id, semantic_type="definition")
    session.add(row)
    session.flush()
    for parent in parents:
        session.add(NodeEdge(parent_id=parent.id, child_id=row.id, type="requires"))
    item = None
    if question:
        item = Question(id=str(UUID(int=number)), course_id=owner.id, node_id=row.id, payload=dict(PAYLOAD), status=qstatus, type="mcq")
        values = {"state": "new" if new else "review", "reps": 0 if new else 1, "lapses": 0,
                  "stability": 0 if new else 1, "difficulty": 0 if new else 5,
                  "due": None if new else PAST, "last_review": None if new else (NOW - timedelta(days=2)).replace(tzinfo=None)}
        values.update(state)
        item.state = QuestionState(**values)
        session.add(item)
    session.commit()
    return row, item


def ids(plan):
    return [candidate.question.id for candidate in plan["candidates"]]


# ---------------------------------------------------------------------------------------------------------------------
# Prerrequisitos efectivos
# ---------------------------------------------------------------------------------------------------------------------

def test_prerequisites_are_flattened_through_transparent_nodes(session):
    owner = course(session)
    root, q_root = node(session, owner, 1, "Raíz")
    stub, _ = node(session, owner, 2, "Stub", status="stub", question=False, parents=[root])
    child, q_child = node(session, owner, 3, "Hijo", parents=[stub])
    _, q_leaf = node(session, owner, 4, "Hoja", parents=[child])
    assert session.get(Question, q_child.id).prerequisites == [q_root.id]  # el stub es transparente: se salta a su padre
    assert session.get(Question, q_leaf.id).prerequisites == [q_child.id]
    assert not session.get(Question, q_root.id).prerequisites
    q_root.status = "retired"  # su pregunta deja de estar activa: pasa a ser transparente y no tiene padres
    session.commit()
    assert session.get(Question, q_child.id).prerequisites == []
    q_root.status = "active"
    session.commit()
    assert session.get(Question, q_child.id).prerequisites == [q_root.id]


def test_shared_ancestors_are_listed_once_and_sorted(session):
    owner = course(session)
    top, q_top = node(session, owner, 1, "Cima")
    left, q_left = node(session, owner, 2, "Izquierda", parents=[top])
    right, _ = node(session, owner, 3, "Derecha", question=False, parents=[top])
    _, q_bottom = node(session, owner, 4, "Fondo", parents=[left, right])
    assert session.get(Question, q_bottom.id).prerequisites == sorted([q_left.id, q_top.id])


def test_attention_comes_from_the_node_and_clears_with_textual_evidence(session):
    owner = course(session)
    inferred, q_inf = node(session, owner, 1, "Inferido", provenance="inferred")
    external, q_ext = node(session, owner, 2, "Externo", provenance="external")
    a, q_a = node(session, owner, 3, "A")
    b, q_b = node(session, owner, 4, "B")
    assert (q_inf.attention, q_ext.attention, q_a.attention) == ("inferred", "external", None)
    session.add(NodeEdge(parent_id=a.id, child_id=b.id, type="contradicts"))
    session.commit()
    assert (session.get(Question, q_a.id).attention, session.get(Question, q_b.id).attention) == ("conflict", "conflict")
    inferred.provenance = "text"  # llegó evidencia textual: la etiqueta se retira sola
    session.commit()
    assert session.get(Question, q_inf.id).attention is None


def test_refresh_only_writes_what_changed(session):
    owner = course(session)
    root, _ = node(session, owner, 1, "Raíz")
    node(session, owner, 2, "Hijo", parents=[root])
    assert refresh(session) == 0


# ---------------------------------------------------------------------------------------------------------------------
# Desbloqueo desde el historial
# ---------------------------------------------------------------------------------------------------------------------

def send_reviews(client, question, *answers):
    batch = [{"id": str(uuid4()), "question_id": question.id, "correct": correct, "elapsed_ms": 3000,
              "reviewed_at": (NOW + timedelta(minutes=minute)).isoformat()} for minute, correct in answers]
    response = client.post("/reviews", json={"reviews": batch}, headers=headers("review"))
    assert response.status_code == 200, response.text


def test_unlock_is_the_first_correct_answer_and_never_reverts(client, session):
    owner = course(session)
    _, question = node(session, owner, 1, "Raíz")
    send_reviews(client, question, (0, False))
    session.expire_all()
    state = session.get(QuestionState, question.id)
    assert state.unlocked_at is None and state.last_correct is False
    send_reviews(client, question, (10, True))
    session.expire_all()
    state = session.get(QuestionState, question.id)
    assert state.unlocked_at == (NOW + timedelta(minutes=10)).replace(tzinfo=None) and state.last_correct is True
    send_reviews(client, question, (20, False))
    session.expire_all()
    state = session.get(QuestionState, question.id)
    assert state.unlocked_at == (NOW + timedelta(minutes=10)).replace(tzinfo=None) and state.last_correct is False
    # una respuesta antigua que llega tarde adelanta el desbloqueo: la reconciliación es el mínimo
    send_reviews(client, question, (5, True))
    session.expire_all()
    assert session.get(QuestionState, question.id).unlocked_at == (NOW + timedelta(minutes=5)).replace(tzinfo=None)


# ---------------------------------------------------------------------------------------------------------------------
# Feed móvil
# ---------------------------------------------------------------------------------------------------------------------

def feed(client, kind, cursor=None):
    params = {"limit": 500, **({"cursor": cursor} if cursor else {})}
    response = client.get(f"/sync/{kind}", params=params, headers=headers("review"))
    assert response.status_code == 200, response.text
    return response.json()


def question_records(page):
    return {r["id"]: r["data"] for r in page["records"] if r["entity"] == "question" and not r["deleted"]}


def test_feed_publishes_prerequisites_attention_and_unlock_state(client, session):
    owner = course(session)
    root, q_root = node(session, owner, 1, "Raíz")
    _, q_child = node(session, owner, 2, "Hijo", parents=[root], provenance="inferred")
    boot = feed(client, "bootstrap")
    assert boot["parameters"]["selection_version"] == "weighted-finish-v3"
    records = question_records(boot)
    assert records[q_child.id]["prerequisite_question_ids"] == [q_root.id] and records[q_child.id]["attention"] == "inferred"
    assert records[q_root.id]["prerequisite_question_ids"] == [] and records[q_root.id]["attention"] is None
    assert records[q_root.id]["state"]["unlocked_at"] is None and records[q_root.id]["state"]["last_correct"] is None
    cursor = boot["changes_cursor"]
    # un cambio del grafo (otra arista) publica una revisión nueva de la pregunta afectada
    other, q_other = node(session, owner, 3, "Otra raíz")
    cursor = feed(client, "changes", cursor)["changes_cursor"]
    child = session.get(Node, q_child.node_id)
    session.add(NodeEdge(parent_id=other.id, child_id=child.id, type="requires"))
    session.commit()
    changes = feed(client, "changes", cursor)
    assert question_records(changes)[q_child.id]["prerequisite_question_ids"] == sorted([q_root.id, q_other.id])
    # contestar bien publica el desbloqueo
    cursor = changes["changes_cursor"]
    send_reviews(client, q_root, (0, True))
    state = question_records(feed(client, "changes", cursor))[q_root.id]["state"]
    assert state["last_correct"] is True and state["unlocked_at"].startswith("2026-03-29T12:00:00")


def test_a_withdrawn_parent_question_updates_its_children_in_the_feed(client, session):
    owner = course(session)
    root, q_root = node(session, owner, 1, "Raíz")
    _, q_child = node(session, owner, 2, "Hijo", parents=[root])
    cursor = feed(client, "bootstrap")["changes_cursor"]
    q_root.status = "retired"
    session.commit()
    changes = feed(client, "changes", cursor)
    assert question_records(changes)[q_child.id]["prerequisite_question_ids"] == []


# ---------------------------------------------------------------------------------------------------------------------
# Selección weighted-finish-v3
# ---------------------------------------------------------------------------------------------------------------------

def plan(session, settings, app):
    return planning.build_daily_plan(session, settings, app.state.scheduler, now=NOW)


def test_a_new_question_stays_blocked_until_its_parent_is_answered_correctly(session, settings, app):
    owner = course(session)
    root, q_root = node(session, owner, 1, "Raíz")
    _, q_child = node(session, owner, 2, "Hijo", parents=[root])
    assert ids(plan(session, settings, app)) == [q_root.id]
    q_root.state.unlocked_at, q_root.state.state, q_root.state.reps = PAST, "review", 1
    q_root.state.due, q_root.state.last_review, q_root.state.stability = FUTURE, PAST, 1.0
    session.commit()
    assert set(ids(plan(session, settings, app))) == {q_child.id}  # la raíz no vence todavía; el hijo ya está desbloqueado


def test_older_selection_versions_ignore_the_graph(session, settings, app):
    owner = course(session)
    root, q_root = node(session, owner, 1, "Raíz")
    _, q_child = node(session, owner, 2, "Hijo", parents=[root])
    settings.selection_version = "weighted-finish-v2"
    assert set(ids(plan(session, settings, app))) == {q_root.id, q_child.id}


def test_blocking_does_not_depend_on_the_parents_course_or_group(session, settings, app):
    session.add(ReviewGroup(id=2, name="Apagado", weight=1, enabled=False))
    session.commit()
    elsewhere, mine = course(session, 11, 2), course(session, 12, 1)
    root, _ = node(session, elsewhere, 1, "Raíz de otro curso")
    _, q_child = node(session, mine, 2, "Hijo", parents=[root])
    assert ids(plan(session, settings, app)) == []  # el padre está en un grupo deshabilitado y sin acertar: el hijo espera


def test_a_failed_child_makes_the_immediate_parent_due_again(session, settings, app):
    owner = course(session)
    grand, q_grand = node(session, owner, 1, "Abuelo", new=False, unlocked_at=PAST, due=FUTURE, last_correct=True)
    parent, q_parent = node(session, owner, 2, "Padre", parents=[grand], new=False, unlocked_at=PAST, due=FUTURE,
                            last_review=(NOW - timedelta(days=3)).replace(tzinfo=None), last_correct=True)
    _, q_child = node(session, owner, 3, "Hijo", parents=[parent], new=False, unlocked_at=PAST, due=FUTURE,
                      last_review=(NOW - timedelta(hours=1)).replace(tzinfo=None), last_correct=False)
    assert ids(plan(session, settings, app)) == [q_parent.id]  # solo el padre inmediato; ni el abuelo ni el hijo (aún no vence)
    q_parent.state.last_review = (NOW - timedelta(minutes=10)).replace(tzinfo=None)  # ya se repasó después del fallo
    session.commit()
    assert ids(plan(session, settings, app)) == []
    settings.selection_version = "weighted-finish-v2"
    q_parent.state.last_review = (NOW - timedelta(days=3)).replace(tzinfo=None)
    session.commit()
    assert ids(plan(session, settings, app)) == []  # v2 no propaga


# ---------------------------------------------------------------------------------------------------------------------
# Vectores portables (los comparte la app)
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("case", VECTORS["gate_cases"], ids=lambda c: c["name"][:60])
def test_portable_gate_vectors(case):
    def instant(value):
        return None if value is None else datetime.fromtimestamp(value, timezone.utc).replace(tzinfo=None)

    gates = {q["id"]: planning.Gate(q["id"], q["is_new"], instant(q["last_review_unix"]),
                                    instant(1) if q["unlocked"] else None, q["last_correct"], q["prerequisites"])
             for q in case["questions"]}
    assert sorted(planning.blocked_new(gates)) == case["expected_blocked_new"]
    assert sorted(planning.failure_due(gates)) == case["expected_failure_due"]


# ---------------------------------------------------------------------------------------------------------------------
# Migración 0010
# ---------------------------------------------------------------------------------------------------------------------

def insert(conn, table, **values):
    """INSERT crudo que rellena con valores neutros las columnas NOT NULL sin valor por defecto."""
    row = dict(values)
    for _cid, name, kind, notnull, default, _pk in conn.exec_driver_sql(f"PRAGMA table_info({table})").all():
        if name not in row and notnull and default is None:
            upper = kind.upper()
            row[name] = 0 if "INT" in upper or "BOOL" in upper else ("{}" if "JSON" in upper else
                        "2026-01-01 00:00:00" if "DATE" in upper else "x")
    columns = ",".join(row)
    conn.execute(text(f"INSERT INTO {table}({columns}) VALUES ({','.join(':' + k for k in row)})"), row)


def test_migration_0010_backfills_unlock_state_and_recaptures_the_feed(settings, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "0009")
    engine = make_engine(settings)
    try:
        with engine.begin() as conn:
            insert(conn, "courses", id=1, slug="c", name="C", review_group_id=1)
            qid = str(UUID(int=1))
            insert(conn, "questions", id=qid, course_id=1, type="mcq", status="active", payload=json.dumps(PAYLOAD))
            insert(conn, "question_states", question_id=qid, state="review", reps=3, lapses=1, stability=1.0, difficulty=5.0)
            for index, (minute, correct) in enumerate(((0, 0), (5, 1), (9, 0))):
                insert(conn, "review_logs", id=str(UUID(int=100 + index)), question_id=qid, rating="good" if correct else "again",
                       correct=correct, elapsed_ms=1000, reviewed_at=f"2026-03-29 12:{minute:02d}:00", scheduler_version="v")
        command.upgrade(config, "head")
        with engine.connect() as conn:
            unlocked, last = conn.execute(text("SELECT unlocked_at, last_correct FROM question_states")).one()
            assert unlocked.startswith("2026-03-29 12:05") and last == 0
            payload = json.loads(conn.execute(text(
                "SELECT payload FROM sync_changes WHERE entity='question' ORDER BY seq DESC LIMIT 1")).scalar())
            assert payload["prerequisite_question_ids"] == [] and payload["attention"] is None
            assert payload["state"]["unlocked_at"].startswith("2026-03-29 12:05") and payload["state"]["last_correct"] is False
    finally:
        engine.dispose()
