from io import BytesIO

from sqlalchemy import select

from flashback_core.models import Course, Document, NoteBuild, SourceUnit
from flashback_core.services.builds import create_build, start_build
from flashback_core.services.sources import add_source
from tests.conftest import headers
from tests.test_build_synthesis import BUILD_TYPES, answer, drain as synthesis_drain, setup_build, topic

def drain(client, handler=answer):
    BUILD_TYPES.append('build_integrate')
    try:
        return synthesis_drain(client, handler)
    finally:
        BUILD_TYPES.remove('build_integrate')


def source(session, course, settings, embedder, name, text, role='base'):
    return add_source(session, course, name, BytesIO(text.encode()), role, settings, embedder)[0]


def test_integrate_rewrites_only_affected_section(client, session, settings, embedder):
    build = setup_build(session, settings, embedder, reference=False)
    def synthesis(job):
        if job['type'] == 'build_outline':
            ids = [u['unit_id'] for u in job['input']['inventories']]
            return {'topics': [topic('Primero', ids[:1]), topic('Segundo', ids[1:])],
                    'discarded': [], 'journal_entry': 'Plan'}
        return answer(job)
    drain(client, synthesis)
    session.expire_all()
    build = session.get(NoteBuild, build.id)
    document = session.get(Document, build.document_id)
    path = settings.data_dir / 'courses' / 'constructor' / document.relative_path
    before = path.read_text()
    old_hash, doc_id = document.content_hash, document.id
    new = source(session, session.get(Course, build.course_id), settings, embedder, 'cuarta.txt',
                 '# Nueva A\n\n' + 'Primero tema adicional. ' * 30 + '\n\n# Nueva B\n\n' + 'Segundo material cubierto. ' * 30)
    integration = create_build(session, session.get(Course, build.course_id), [new.id], settings)
    assert integration.mode == 'integrate'
    start_build(session, integration, settings, embedder)
    session.commit()
    def integrate(job):
        if job['type'] == 'build_integrate':
            ids = [u['id'] for u in job['input']['new_units']]
            assert len(ids) >= 2
            return {'classifications': [{'unit_id': ids[0], 'class': 'amplía', 'section_path': 'Apunte > Primero'},
                     *[{'unit_id': uid, 'class': 'cubierto'} for uid in ids[1:]]],
                    'new_topics': [], 'journal_entry': 'Clasificado'}
        if job['type'] == 'build_section':
            assert job['input']['existing_markdown']
            result = answer(job)
            result['markdown'] = '## Primero\n\n' + 'Texto revisado con información adicional. ' * 20
            return result
        return answer(job)
    jobs = drain(client, integrate)
    session.expire_all()
    integration = session.get(NoteBuild, integration.id)
    document = session.get(Document, doc_id)
    after = path.read_text()
    assert integration.status == 'ready' and integration.document_id == doc_id and document.content_hash != old_hash
    assert session.query(Document).count() == 1
    assert before.split('## Segundo', 1)[1] == after.split('## Segundo', 1)[1]
    assert len([j for j, _ in jobs if j['type'] == 'build_section']) == 1
    assert all(u.integrated_build_id == integration.id for u in session.scalars(select(SourceUnit).where(SourceUnit.source_id == new.id)))
    assert {c['class'] for c in integration.report['classifications']} == {'amplía', 'cubierto'}


def test_integrate_identity_rejected(client, session, settings, embedder):
    build = setup_build(session, settings, embedder, count=1, reference=False)
    drain(client)
    session.expire_all()
    course = session.get(Course, build.course_id)
    new = source(session, course, settings, embedder, 'nuevo.txt', 'Nuevo concepto ' * 80)
    integration = create_build(session, course, [new.id], settings)
    start_build(session, integration, settings, embedder)
    session.commit()
    assert client.put('/admin/queue', headers=headers('admin'), json={'mode': 'drain'}).status_code == 200
    while True:
        job = client.post('/jobs/claim', headers=headers('worker'), json={'worker_id': 'fake', 'job_types': BUILD_TYPES + ['build_integrate']}).json()['job']
        if job['type'] == 'build_integrate':
            break
        response = client.post(f"/jobs/{job['job_id']}/result", headers=headers('worker'),
            json={'worker_id': 'fake', 'output': answer(job), 'run': {'backend': 'fake', 'model': 'fake'}})
        assert response.status_code == 200, response.text
    uid = job['input']['new_units'][0]['id']
    for classifications in ([], [{'unit_id': uid, 'class': 'cubierto'}] * 2,
                            [{'unit_id': uid, 'class': 'amplía', 'section_path': 'inventada'}]):
        response = client.post(f"/jobs/{job['job_id']}/result", headers=headers('worker'),
            json={'worker_id': 'fake', 'output': {'classifications': classifications, 'new_topics': [], 'journal_entry': 'x'},
                  'run': {'backend': 'fake', 'model': 'fake'}})
        assert response.status_code == 422, response.text


def test_reference_only_and_api(client, session, settings, embedder):
    build = setup_build(session, settings, embedder, count=1, reference=False)
    drain(client)
    session.expire_all()
    course = session.get(Course, build.course_id)
    ref = source(session, course, settings, embedder, 'referencia.txt', 'Concepto explicación adicional. ' * 30, 'reference')
    response = client.post('/courses/constructor/builds', headers=headers('admin'), json={'source_ids': [ref.id]})
    assert response.status_code == 201, response.text
    build_id = response.json()['id']
    assert response.json()['mode'] == 'integrate'
    assert client.get('/courses/constructor/builds', headers=headers('admin')).status_code == 200
    assert client.get(f'/builds/{build_id}', headers=headers('admin')).status_code == 200
    jobs = drain(client)
    session.expire_all()
    integration = session.get(NoteBuild, build_id)
    assert integration.status == 'ready'
    assert 'build_integrate' not in [j['type'] for j, _ in jobs]
    assert integration.report['classifications'] and {c['class'] for c in integration.report['classifications']} == {'amplía'}


def test_api_cancel_late_result_and_retry(client, session, settings, embedder):
    from flashback_core.models import Job
    settings.build_window_tokens = 1
    build = setup_build(session, settings, embedder, count=2, reference=False)
    assert client.put('/admin/queue', headers=headers('admin'), json={'mode': 'drain'}).status_code == 200
    job = client.post('/jobs/claim', headers=headers('worker'), json={'worker_id': 'fake', 'job_types': BUILD_TYPES}).json()['job']
    result = client.post(f'/builds/{build.id}/cancel', headers=headers('admin'))
    assert result.status_code == 200 and result.json()['status'] == 'cancelled'
    session.expire_all()
    jobs = list(session.scalars(select(Job).where(Job.build_id == build.id)))
    assert any(j.status == 'failed' and j.error == 'cancelado' for j in jobs)
    assert session.get(Job, job['job_id']).cancel_requested
    response = client.post(f"/jobs/{job['job_id']}/result", headers=headers('worker'),
        json={'worker_id': 'fake', 'output': answer(job), 'run': {'backend': 'fake', 'model': 'fake'}})
    assert response.status_code == 200 and response.json()['outcome'] == {'cancelled': True}
    session.expire_all()
    assert session.get(NoteBuild, build.id).status == 'cancelled'
    assert all(j.step == 'inventory' for j in session.scalars(select(Job).where(Job.build_id == build.id)))

    other = NoteBuild(course_id=build.course_id, mode='synthesis', status='failed', options={}, error='fallo')
    session.add(other)
    session.flush()
    failed = Job(course_id=build.course_id, build_id=other.id, type='build_inventory', profile='build',
                 step='inventory', step_key='w0', payload={}, status='failed', error='fallo')
    session.add(failed)
    session.commit()
    response = client.post(f'/builds/{other.id}/retry-step', headers=headers('admin'))
    assert response.status_code == 200 and response.json()['status'] == 'inventory'
    session.expire_all()
    assert session.get(Job, failed.id).status == 'pending'


def test_api_outline_validation_and_approval(client, session, settings, embedder):
    settings.build_require_outline_approval = True
    build = setup_build(session, settings, embedder, count=1, reference=False)
    drain(client)
    session.expire_all()
    build = session.get(NoteBuild, build.id)
    assert build.status == 'outline_ready'
    valid = build.outline
    invalid = {**valid, 'topics': [{**valid['topics'][0], 'unit_ids': [999999]}]}
    response = client.put(f'/builds/{build.id}/outline', headers=headers('admin'), json=invalid)
    assert response.status_code == 422 and response.json()['error']['code'] == 'invalid_outline'
    build.outline = invalid
    session.commit()
    response = client.post(f'/builds/{build.id}/approve', headers=headers('admin'))
    assert response.status_code == 422 and response.json()['error']['code'] == 'invalid_outline'
    response = client.put(f'/builds/{build.id}/outline', headers=headers('admin'), json=valid)
    assert response.status_code == 200, response.text
    response = client.post(f'/builds/{build.id}/approve', headers=headers('admin'))
    assert response.status_code == 200, response.text
    assert client.get(f'/builds/{build.id}', headers=headers('review')).status_code == 403


def test_new_topic_contradiction_and_repair(client, session, settings, embedder):
    settings.build_fix_rounds = 1
    build = setup_build(session, settings, embedder, count=1, reference=False)
    drain(client)
    session.expire_all()
    course = session.get(Course, build.course_id)
    new = source(session, course, settings, embedder, 'dos.txt',
                 '# Contradicción\n\n' + 'Concepto existente distinto. ' * 30 +
                 '\n\n# Tema nuevo\n\n' + 'Otro tema completamente nuevo. ' * 30)
    integration = create_build(session, course, [new.id], settings)
    start_build(session, integration, settings, embedder)
    session.commit()
    verified = []
    def handler(job):
        if job['type'] == 'build_integrate':
            ids = [u['id'] for u in job['input']['new_units']]
            assert len(ids) == 2
            return {'classifications': [{'unit_id': ids[0], 'class': 'contradice', 'section_path': 'Apunte > Concepto'},
                                        {'unit_id': ids[1], 'class': 'nuevo'}],
                    'new_topics': [{'title': 'Nuevo tema', 'objective': 'Explicar', 'unit_ids': [ids[1]]}],
                    'journal_entry': 'Clasificado'}
        result = answer(job)
        if job['type'] == 'verify_notes' and not verified:
            result['sections'][0].update(v='bad', c=['error'], q=['cita'])
            verified.append(True)
        return result
    jobs = drain(client, handler)
    session.expire_all()
    build = session.get(NoteBuild, integration.id)
    assert build.status == 'ready'
    sections = [j for j, _ in jobs if j['type'] == 'build_section']
    assert len(sections) == 2
    assert sections[0]['input']['existing_markdown'] and sections[1]['input']['existing_markdown'] is None
    assert len([j for j, _ in jobs if j['type'] == 'build_fix']) == 1
    assert {item['class'] for item in build.report['classifications']} == {'nuevo', 'contradice'}
    document = session.get(Document, build.document_id)
    assert '## Nuevo tema' in (settings.data_dir / 'courses' / 'constructor' / document.relative_path).read_text()


def test_integration_base_and_reference_in_same_build(client, session, settings, embedder):
    build = setup_build(session, settings, embedder, count=1, reference=False)
    drain(client)
    session.expire_all()
    course = session.get(Course, build.course_id)
    base = source(session, course, settings, embedder, 'base-nueva.txt', 'Concepto ampliado ' * 80)
    ref = source(session, course, settings, embedder, 'referencia-nueva.txt', 'Concepto referencia adicional ' * 60, 'reference')
    integration = create_build(session, course, [base.id, ref.id], settings)
    start_build(session, integration, settings, embedder)
    session.commit()
    def handler(job):
        if job['type'] == 'build_integrate':
            return {'classifications': [{'unit_id': u['id'], 'class': 'amplía', 'section_path': 'Apunte > Concepto'}
                                        for u in job['input']['new_units']], 'new_topics': [], 'journal_entry': 'Clasificado'}
        return answer(job)
    jobs = drain(client, handler)
    session.expire_all()
    integration = session.get(NoteBuild, integration.id)
    assert integration.status == 'ready'
    assert any(j['type'] == 'build_refs' for j, _ in jobs)
    assert any(u['id'] for j, _ in jobs if j['type'] == 'build_section' for u in j['input']['reference_units'])
    assert any(session.get(SourceUnit, c['unit_id']).source_id == ref.id for c in integration.report['classifications'])


def test_large_index_is_bounded_by_lexical_search(client, session, settings, embedder):
    from flashback_core.services.journal import estimate_tokens
    import json
    build = setup_build(session, settings, embedder, count=3, reference=False)
    def synthesis(job):
        if job['type'] == 'build_outline':
            ids = [u['unit_id'] for u in job['input']['inventories']]
            return {'topics': [topic('Primero', ids[:1]), topic('Segundo', ids[1:2]), topic('Tercero', ids[2:])],
                    'discarded': [], 'journal_entry': 'Plan'}
        return answer(job)
    drain(client, synthesis)
    session.expire_all()
    course = session.get(Course, build.course_id)
    new = source(session, course, settings, embedder, 'nueva.txt', 'Primero material adicional ' * 50)
    settings.build_outline_max_tokens = 130
    integration = create_build(session, course, [new.id], settings)
    start_build(session, integration, settings, embedder)
    session.commit()
    seen = []
    def handler(job):
        if job['type'] == 'build_integrate':
            index = job['input']['existing_index']
            assert len(index) < 4
            assert estimate_tokens(json.dumps(index, ensure_ascii=False)) <= settings.build_outline_max_tokens
            assert any('Primero' in item['heading_path'] for item in index)
            seen.append(True)
            return {'classifications': [{'unit_id': u['id'], 'class': 'cubierto'} for u in job['input']['new_units']],
                    'new_topics': [], 'journal_entry': 'Clasificado'}
        return answer(job)
    drain(client, handler)
    assert seen


def test_integration_outline_approval(client, session, settings, embedder):
    build = setup_build(session, settings, embedder, count=1, reference=False)
    drain(client)
    session.expire_all()
    course = session.get(Course, build.course_id)
    base = source(session, course, settings, embedder, 'por-aprobar.txt',
                  '# Tema A\n\n' + 'Concepto primero ' * 80 + '\n\n# Tema B\n\n' + 'Ya cubierto segundo ' * 80)
    settings.build_require_outline_approval = True
    integration = create_build(session, course, [base.id], settings)
    start_build(session, integration, settings, embedder)
    session.commit()
    def handler(job):
        if job['type'] == 'build_integrate':
            ids = [u['id'] for u in job['input']['new_units']]
            return {'classifications': [{'unit_id': ids[0], 'class': 'amplía', 'section_path': 'Apunte > Concepto'},
                                        {'unit_id': ids[1], 'class': 'cubierto'}],
                    'new_topics': [], 'journal_entry': 'Clasificado'}
        return answer(job)
    drain(client, handler)
    session.expire_all()
    integration = session.get(NoteBuild, integration.id)
    assert integration.status == 'outline_ready'
    outline = integration.outline
    changed = {**outline, 'topics': [{**outline['topics'][0], 'unit_ids': [999999]}]}
    response = client.put(f'/builds/{integration.id}/outline', headers=headers('admin'), json=changed)
    assert response.status_code == 422 and response.json()['error']['code'] == 'invalid_outline'
    response = client.put(f'/builds/{integration.id}/outline', headers=headers('admin'), json=outline)
    assert response.status_code == 200, response.text
    response = client.post(f'/builds/{integration.id}/approve', headers=headers('admin'))
    assert response.status_code == 200, response.text
    drain(client)
    session.expire_all()
    assert session.get(NoteBuild, integration.id).status == 'ready'
