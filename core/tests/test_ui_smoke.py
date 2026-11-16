"""Recorrido mínimo de administración desde el navegador HTTP."""
import re


def csrf(response):
    return re.search(r'name="csrf" value="([^"]+)"', response.text).group(1)


def test_ui_smoke(client):
    paths = ["/ui/verification", "/ui/stats", "/ui/graph", "/ui/", "/ui/builds", "/ui/builds/1", "/ui/builds/1/partial", "/ui/courses/demo/builds/new", "/ui/courses/demo/builds/proposal", "/ui/courses", "/ui/courses/demo", "/ui/documents/1", "/ui/generation", "/ui/queue", "/ui/queue/partial", "/ui/questions", "/ui/questions/1", "/ui/logout", "/ui/courses/demo/upload", "/ui/documents/1/generate", "/ui/documents/1/reingest", "/ui/queue/gate", "/ui/queue/stop", "/ui/jobs/1/retry"]
    for path in paths:
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303, path
        assert response.headers["location"] == "/ui/login"
    for path in ("/ui/verification/review-now", "/ui/builds/1/cancel", "/ui/builds/1/retry-step", "/ui/builds/1/outline", "/ui/courses/demo/builds", "/ui/documents/1/improve", "/ui/logout", "/ui/courses", "/ui/courses/demo/update", "/ui/courses/demo/delete", "/ui/courses/demo/upload", "/ui/documents/1/reingest", "/ui/documents/1/generate", "/ui/queue/gate", "/ui/queue/stop", "/ui/jobs/1/retry", "/ui/courses/demo/purge"):
        assert client.post(path, follow_redirects=False).status_code == 303
    assert client.get("/", follow_redirects=False).headers["location"] == "/ui/"
    login = client.get('/ui/login')
    for token in ('incorrecto', 'tok-worker'):
        response = client.post('/ui/login', data={'csrf': csrf(login), 'token': token}, follow_redirects=False)
        assert response.status_code == 401
        assert 'flashback_ui' not in client.cookies
    response = client.post('/ui/login', data={'csrf': csrf(login), 'token': 'tok-admin'}, follow_redirects=False)
    assert response.status_code == 303
    assert 'flashback_ui' in client.cookies
    listing = client.get('/ui/courses')
    token = csrf(listing)
    assert client.post('/ui/courses', data={'csrf': 'incorrecto'}, follow_redirects=False).status_code == 403
    response = client.post('/ui/courses', data={'csrf': token, 'slug': 'demo', 'name': 'Demo', 'description': ''}, follow_redirects=False)
    assert response.status_code == 303, response.text
    response = client.post('/ui/courses/demo/upload', data={'csrf': token}, files={'file': ('notas.md', b'---\ntitle: Apunte\nlanguage: es\n---\n# Tema\n\nTexto de ejemplo para el apunte.\n', 'text/markdown')}, follow_redirects=False)
    assert response.status_code == 303, response.text
    document = client.get(response.headers['location'])
    assert document.status_code == 200 and 'Informe de lint' in document.text
    document_id = response.headers['location'].rsplit('/', 1)[-1]
    response = client.post(f'/ui/documents/{document_id}/generate', data={'csrf': token}, follow_redirects=False)
    assert response.status_code == 303, response.text
    response = client.post('/ui/queue/gate', data={'csrf': token, 'mode': 'drain'}, follow_redirects=False)
    assert response.status_code == 303, response.text
    assert client.get('/ui/generation').status_code == 200
    assert client.get('/ui/queue/partial').status_code == 200
    queue = client.get('/ui/queue')
    assert queue.status_code == 200 and 'generate_questions' in queue.text
    assert client.get('/ui/questions').status_code == 200
    home = client.get('/ui/')
    assert home.status_code == 200 and 'Demo' in home.text and 'Cómo se trabaja' in home.text
    assert 'Worker' in home.text and 'Glosario' in client.get('/ui/help').text
    assert 'Con errores' not in document.text or 'Qué hacer' in document.text
    assert 'En espera' in client.get('/ui/queue/partial').text or 'Pendiente de hacer' in client.get('/ui/queue/partial').text

    response = client.post('/ui/sources/upload', data={'csrf': token, 'course': 'demo', 'role': 'base'}, files={'files': ('fuente.md', b'---\ntitle: Fuente\nlanguage: es\n---\n# Tema\n\nTexto de ejemplo para el apunte.\n', 'text/markdown')}, follow_redirects=False)
    assert response.status_code == 303, response.text
    new = client.get('/ui/courses/demo/builds/new')
    source_id = re.search(r'name="source_ids" value="(\d+)"', new.text).group(1)
    response = client.post('/ui/courses/demo/builds', data={'csrf': token, 'source_ids': source_id, 'mode': 'identity'}, follow_redirects=False)
    assert response.status_code == 303, response.text
    detail = client.get(response.headers['location'])
    assert detail.status_code == 200 and 'data-status="ready"' in detail.text and 'Informe de construcci' in detail.text


def test_quality_screens_and_forced_batch(client, session, settings):
    from uuid import uuid4
    from sqlalchemy import select
    from flashback_core.models import GenerationRun, Job, QuestionFlag, ReviewLog, Verification, utcnow
    from tests.helpers import question_for, setup_document

    login = client.get('/ui/login')
    client.post('/ui/login', data={'csrf': csrf(login), 'token': 'tok-admin'})
    empty_verification = client.get('/ui/verification')
    empty_stats = client.get('/ui/stats')
    assert empty_verification.status_code == empty_stats.status_code == 200
    assert 'Aún no hay datos de calidad' in empty_verification.text
    assert 'Aún no hay asignaturas' in empty_stats.text
    empty_graph = client.get('/ui/graph')
    assert empty_graph.status_code == 200 and 'Aún no hay conceptos' in empty_graph.text and 'Grafo' in empty_stats.text
    token = csrf(empty_verification)
    assert client.post('/ui/verification/review-now', data={'csrf': 'incorrecto'}).status_code == 403
    empty = client.post('/ui/verification/review-now', data={'csrf': token})
    assert 'No hay marcas pendientes elegibles' in empty.text

    doc = setup_document(client, session, settings)
    active = question_for(session, doc)
    flagged = question_for(session, doc)
    retired = question_for(session, doc)
    run = GenerationRun(kind='generate_questions', profile='generate', model='modelo-prueba', prompt_id='plantilla-prueba', prompt_version=2, outcome='ok')
    reviewer = GenerationRun(kind='verify_flagged', profile='verify', backend='codex_cli', model='revisor', outcome='ok')
    session.add_all([run, reviewer])
    session.flush()
    active.run_id = run.id
    flagged.run_id = run.id
    flagged.status = 'flagged'
    retired.status = 'retired'
    retired.payload = {**retired.payload, 'statement': 'Pregunta retirada de prueba'}
    pending_id, accepted_id, rejected_id = (str(uuid4()) for _ in range(3))
    session.add_all([
        QuestionFlag(id=pending_id, question_id=flagged.id, flagged_at=utcnow(), status='pending'),
        QuestionFlag(id=accepted_id, question_id=active.id, flagged_at=utcnow(), status='accepted'),
        QuestionFlag(id=rejected_id, question_id=active.id, flagged_at=utcnow(), status='rejected'),
        Verification(target_kind='flag', target_id=accepted_id, verdict='bad', category='wrong_answer', user_right=True, reviewer='r'),
        Verification(target_kind='flag', target_id=rejected_id, verdict='ok', user_right=False, reviewer='r'),
        Verification(target_kind='question', target_id=active.id, verdict='bad', category='ambiguous', reviewer='r'),
        Verification(target_kind='question', target_id=retired.id, verdict='bad', category='ungrounded', reviewer='r'),
    ])
    for correct in (True, False, False):
        session.add(ReviewLog(id=str(uuid4()), question_id=active.id, rating='good' if correct else 'again',
                              correct=correct, elapsed_ms=1000, reviewed_at=utcnow()))
    active.state.stability = 5
    active.state.last_review = utcnow()
    session.commit()

    verification = client.get('/ui/verification')
    assert verification.status_code == 200
    for expected in ('1 / 5', 'modelo-prueba', 'plantilla-prueba', 'ambiguous', '50.0 %',
                     'Pregunta retirada de prueba', 'ungrounded', 'servicio externo', active.id, retired.id):
        assert expected in verification.text
    stats = client.get('/ui/stats')
    assert stats.status_code == 200
    for expected in ('Grafos', 'con pregunta activa', '3 repasos', '33.3 %', active.id, '¿Qué estructura usa BFS?'):
        assert expected in stats.text
    response = client.post('/ui/verification/review-now', data={'csrf': token})
    assert 'Se ha creado un lote' in response.text
    session.expire_all()
    job = session.scalar(select(Job).where(Job.type == 'verify_flagged'))
    assert job is not None and job.payload['flag_ids'] == [pending_id]
    assert session.get(QuestionFlag, pending_id).batch_job_id == job.id


def test_settings_warns_about_stale_backups(client, session):
    from datetime import timedelta
    from flashback_core.models import BackupRun, utcnow
    session.add(BackupRun(kind="questions", path="backups/questions/antigua.jsonl", bytes=1,
                          status="ok", created_at=utcnow() - timedelta(hours=200)))
    session.commit()
    login_response = client.get("/ui/login")
    client.post("/ui/login", data={"csrf": csrf(login_response), "token": "tok-admin"})
    response = client.get("/ui/settings")
    assert response.status_code == 200
    assert "Aviso: copia atrasada" in response.text
    assert "tok-admin" not in response.text


def test_recent_jobs_are_ordered_by_completion_not_by_id(client, session):
    """Un trabajo con id alto que terminó antes no debe tapar a los que terminaron después."""
    from datetime import timedelta

    from flashback_core.models import Job, utcnow

    login = client.get('/ui/login')
    client.post('/ui/login', data={'csrf': csrf(login), 'token': 'tok-admin'}, follow_redirects=False)
    now = utcnow()
    # Primero se crea (id bajo) y se termina el último; el de id alto terminó hace mucho.
    late = Job(type='fix_question', profile='generate', priority=5, payload={}, status='done', attempts=1,
               created_at=now - timedelta(hours=2), updated_at=now)
    early = Job(type='journal_compact', profile='build', priority=10, payload={}, status='done', attempts=1,
                created_at=now - timedelta(hours=1), updated_at=now - timedelta(hours=1))
    session.add_all([late, early])
    session.commit()
    assert early.id > late.id
    text = client.get('/ui/queue/partial').text
    recent = text.split('Últimos trabajos', 1)[1]
    assert recent.index('Corregir una pregunta') < recent.index('Resumir diario')


def test_upload_does_not_generate_when_confirmation_is_required(client, app, session):
    from sqlalchemy import select

    from flashback_core.models import Job

    app.state.ui_options.generation_require_confirmation = True
    login = client.get('/ui/login')
    client.post('/ui/login', data={'csrf': csrf(login), 'token': 'tok-admin'}, follow_redirects=False)
    token = csrf(client.get('/ui/courses'))
    client.post('/ui/courses', data={'csrf': token, 'slug': 'demo', 'name': 'Demo', 'description': ''}, follow_redirects=False)
    notes = b'---\ntitle: Apunte\nlanguage: es\n---\n# Tema\n\nTexto de ejemplo para el apunte, lo bastante largo para formar un fragmento propio y generar preguntas.\n'
    response = client.post('/ui/courses/demo/upload', data={'csrf': token}, files={'file': ('notas.md', notes, 'text/markdown')}, follow_redirects=False)
    assert response.status_code == 303
    document_id = response.headers['location'].rsplit('/', 1)[-1]
    assert session.scalars(select(Job).where(Job.type == 'generate_questions')).all() == []
    client.post(f'/ui/documents/{document_id}/generate', data={'csrf': token}, follow_redirects=False)
    session.expire_all()
    assert session.scalars(select(Job).where(Job.type == 'generate_questions')).all() != []
