"""add_edge debe tolerar que otra transacción cree la misma arista antes de confirmar la propia."""
from flashback_core.models import Node, NodeEdge
from flashback_core.services import nodes


def test_add_edge_survives_concurrent_duplicate(app):
    factory = app.state.session_factory
    with factory() as setup:
        a, b = Node(name="a", status="active"), Node(name="b", status="active")
        setup.add_all([a, b])
        setup.commit()
        a_id, b_id = a.id, b.id
    with factory() as first, factory() as second:
        # La segunda transacción ya hizo su comprobación (no vio nada) cuando la primera confirma.
        second.get = lambda *args, **kwargs: None
        assert nodes.add_edge(first, a_id, b_id, "requires", None) is True
        first.commit()
        assert nodes.add_edge(second, a_id, b_id, "requires", None) is False
        second.commit()
    with factory() as check:
        assert check.query(NodeEdge).count() == 1


def test_add_edge_is_idempotent_in_one_session(session):
    a, b = Node(name="a", status="active"), Node(name="b", status="active")
    session.add_all([a, b])
    session.commit()
    assert nodes.add_edge(session, a.id, b.id, "related", None) is True
    assert nodes.add_edge(session, b.id, a.id, "related", None) is False  # simétrica: misma arista
    assert nodes.add_edge(session, a.id, a.id, "requires", None) is False
