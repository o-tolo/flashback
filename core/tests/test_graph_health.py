"""G9: salud del grafo (GRAFO.md §11): métricas, endpoint administrativo, CLI y página `/ui/graph`."""
import json
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from flashback_core.cli import main
from flashback_core.models import Course, GenerationRun, Job, Node, NodeEdge, NodeEvidence, NodeSubject, Question, QuestionState, utcnow
from flashback_core.services import graph_health
from tests.conftest import NOTES_MD, headers
from tests.helpers import setup_document
from tests.test_graph_unlock import NOW, PAST, course, node


@pytest.fixture
def doc(client, session, settings, embedder):
    embedder.up = True
    return setup_document(client, session, settings, NOTES_MD)


def nid(number):
    """Id del nodo que crea `node(session, owner, number, ...)`."""
    return str(UUID(int=900 + number))


def build_graph(session, doc):
    """Raíz R con cuatro hijos (concentrador); E bajo A; X huérfano que no es definición (con sujeto); Y huérfano definición."""
    owner = course(session)
    chunk = doc.chunks[0]
    root, q_root = node(session, owner, 1, "R", new=False, unlocked_at=PAST, last_correct=True, last_review=PAST, due=PAST)
    a, _ = node(session, owner, 2, "A", parents=[root])
    node(session, owner, 3, "B", parents=[root])
    node(session, owner, 4, "C", parents=[root], provenance="inferred")
    node(session, owner, 5, "D", parents=[root])
    node(session, owner, 6, "E", parents=[a])
    x, _ = node(session, owner, 7, "X")
    node(session, owner, 8, "Y")
    for number in (1, 2, 3, 4, 5, 6, 7, 8):  # todos en el mismo fragmento
        session.get(Node, nid(number)).chunk_id = chunk.id
    session.get(Node, a.id).semantic_type = "fact"
    session.get(Node, x.id).semantic_type = "property"
    session.add(NodeSubject(node_id=x.id, name="R"))
    session.add(Node(name="S", status="stub", provenance="text", course_id=owner.id, draft={"adoption": "pending"}))
    session.add(Node(name="dup", status="duplicate", reject_reason="exact", course_id=owner.id))
    session.add(Node(name="bad", status="rejected", reject_reason="unsupported", course_id=owner.id))
    session.add(Node(name="judged", status="duplicate", reject_reason="judge", course_id=owner.id,
                     draft={"verdicts": {"n1": "same", "n2": "distinct", "n3": "distinct"}}))
    session.commit()
    return owner, chunk


def test_shape_questions_and_provenance(session, doc):
    build_graph(session, doc)
    stats = graph_health.graph_stats(session)
    assert stats["nodes"]["by_status"] == {"active": 8, "stub": 1, "duplicate": 2, "rejected": 1}
    assert stats["nodes"]["stubs_pending"] == 1 and stats["nodes"]["stubs_by_adoption"] == {"pending": 1}
    shape = stats["shape"]
    assert shape["hubs"] == 1 and shape["max_children"] == 4 and shape["with_children"] == 2  # R y A
    assert shape["leaves"] == 6 and shape["depth_max"] == 2 and shape["depth_mean"] == round((0 + 1 + 1 + 1 + 1 + 2 + 0 + 0) / 8, 2)
    assert shape["orphans"] == {"total": 3, "definitions": 2, "non_definitions": 1, "with_subjects": 1, "without_subjects": 2}
    assert shape["chunks_with_nodes"] == 1 and shape["nodes_per_chunk_max"] == 8
    assert stats["provenance"]["counts"] == {"text": 7, "inferred": 1} and stats["provenance"]["attention_ratio"] == 0.125
    assert stats["semantic_types"]["fact_ratio"] == 0.125
    assert stats["judge"]["verdicts"] == {"same": 1, "distinct": 2}
    assert stats["discarded"] == {"duplicates_by_reason": {"exact": 1, "judge": 1}, "rejected_by_reason": {"unsupported": 1}}
    q = stats["questions"]
    assert q["by_status"] == {"active": 8} and q["new"] == 7 and q["unlocked"] == 1
    assert q["with_prerequisites"] == 5 and q["blocked_new"] == 1  # A, B, C y D esperan a R, que está desbloqueada; E espera a A, que no
    assert q["attention"] == {"inferred": 1} and q["active_nodes_without_question"] == 0 and q["stuck_pending"] == 0


def test_children_of_an_unanswered_parent_count_as_blocked(session, doc):
    owner, _ = build_graph(session, doc)
    session.get(QuestionState, "00000000-0000-0000-0000-000000000001").unlocked_at = None
    session.commit()
    q = graph_health.graph_stats(session)["questions"]
    assert q["unlocked"] == 0 and q["blocked_new"] == 5  # A, B, C y D esperan a R, y E espera a A


def test_stuck_and_retired_questions_are_reported(session, doc):
    owner, chunk = build_graph(session, doc)
    a = session.get(Node, nid(2))
    question = session.scalars(select(Question).where(Question.node_id == a.id)).one()
    question.status = "pending_verification"
    question.chunk_id = chunk.id
    other = session.scalars(select(Question).where(Question.node_id == nid(3))).one()
    other.status = "retired"
    session.commit()
    q = graph_health.graph_stats(session)["questions"]
    assert q["stuck_pending"] == 1 and q["active_nodes_without_question"] == 2 and q["retired_nodes"] == 1
    job = Job(type="node_question", profile="generate", chunk_id=chunk.id, payload={"node_ids": []})  # una generación pendiente: no está atascada
    session.add(job)
    session.commit()
    assert graph_health.graph_stats(session)["questions"]["stuck_pending"] == 0


def test_tokens_by_kind_and_source_and_open_jobs(session, doc):
    owner, chunk = build_graph(session, doc)
    graph_node = session.get(Node, nid(1))
    graph_node.created_at = utcnow() - timedelta(hours=1)
    extract = Job(type="extract_nodes", profile="generate", course_id=owner.id, chunk_id=chunk.id, payload={}, status="done")
    judge = Job(type="judge_nodes", profile="verify", course_id=owner.id, payload={}, status="failed")
    session.add_all([extract, judge])
    session.flush()
    session.add_all([GenerationRun(job_id=extract.id, kind="extract_nodes", outcome="ok", tokens_in=1000, tokens_out=100, duration_ms=3000),
                     GenerationRun(job_id=extract.id, kind="verify_questions", outcome="ok", tokens_in=500, tokens_out=50, duration_ms=1000),
                     GenerationRun(job_id=judge.id, kind="judge_nodes", outcome="ok", tokens_in=200, tokens_out=20, duration_ms=500),
                     GenerationRun(job_id=extract.id, kind="generate_questions", outcome="ok", tokens_in=9999, tokens_out=9, duration_ms=1)])
    session.commit()
    tokens = graph_health.graph_stats(session)["tokens"]
    assert [row["kind"] for row in tokens["by_kind"]] == ["extract_nodes", "verify_questions", "judge_nodes"]  # ordenado por entrada; sin generate_questions
    assert tokens["total"] == {"calls": 3, "tokens_in": 1700, "tokens_out": 170, "seconds": 4}
    by_source = {(row["course"], row["source"]): row for row in tokens["by_source"]}
    document_course = session.get(Course, doc.course_id).slug
    assert by_source[(document_course, doc.relative_path)]["tokens_in"] == 1500
    assert by_source[("curso-11", "(trabajos sin fragmento)")]["tokens_in"] == 200
    legacy = Job(type="fix_question", profile="generate", payload={}, status="failed", created_at=utcnow() - timedelta(days=30))
    session.add(legacy)  # anterior al grafo: no es un aviso del grafo
    session.commit()
    assert graph_health.graph_stats(session)["jobs_open"] == {"judge_nodes": {"failed": 1}}


def test_empty_database_has_no_data_but_does_not_fail(session):
    stats = graph_health.graph_stats(session)
    assert stats["nodes"]["by_status"] == {} and stats["shape"]["depth_mean"] is None and stats["provenance"]["attention_ratio"] is None
    assert stats["tokens"]["since"] is None and stats["questions"]["blocked_new"] == 0


def test_admin_endpoint_requires_admin_and_matches_the_service(client, session, doc):
    build_graph(session, doc)
    assert client.get("/admin/graph", headers=headers("review")).status_code == 403
    body = client.get("/admin/graph", headers=headers("admin"))
    assert body.status_code == 200
    assert body.json() == json.loads(json.dumps(graph_health.graph_stats(session), default=str))


def test_cli_prints_the_same_json(settings, session, doc, capsys):
    build_graph(session, doc)
    assert main(["graph", "stats", "--data-dir", str(settings.data_dir)]) == 0
    assert json.loads(capsys.readouterr().out)["nodes"]["active"] == 8


def test_graph_page_renders_the_metrics(client, session, doc):
    build_graph(session, doc)
    login = client.get("/ui/login")
    import re
    client.post("/ui/login", data={"csrf": re.search(r'name="csrf" value="([^"]+)"', login.text).group(1), "token": "tok-admin"})
    page = client.get("/ui/graph")
    assert page.status_code == 200
    for text in ("Grafo de conceptos", "Concentradores", "Veredictos del juez", "Es el mismo", "Deducido de sus hijos", "Coste en tokens",
                 "Conceptos sin definir", "la consolidación de padres"):
        assert text in page.text, text
