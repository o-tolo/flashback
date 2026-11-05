"""Pruebas del constructor con respuestas deterministas."""
from io import BytesIO
import pytest
from sqlalchemy import select
from flashback_core.models import Course, Job, NoteBuild, SourceUnit
from flashback_core.services.builds import create_build, start_build
from flashback_core.services.sources import add_source
from tests.conftest import headers

BUILD_TYPES = ['build_inventory', 'build_outline', 'build_refs', 'build_section', 'verify_notes', 'build_fix']


def setup_build(session, settings, embedder, count=3, reference=True):
    course = Course(slug='constructor', name='Constructor')
    session.add(course)
    session.commit()
    sources = []
    for i in range(count):
        text = f'# Concepto {i}\n\n' + (f'El concepto {i} explica una relación concreta entre elementos. ' * 8)
        source, _ = add_source(session, course, f'base{i}.txt', BytesIO(text.encode()), 'base', settings, embedder)
        sources.append(source)
    if reference:
        ref, _ = add_source(session, course, 'ref.txt', BytesIO(b'Concepto referencia y relacion entre elementos adicionales.'), 'reference', settings, embedder)
        sources.append(ref)
    build = create_build(session, course, [s.id for s in sources], settings, mode='synthesis', title='Apunte')
    start_build(session, build, settings, embedder)
    session.commit()
    return build


def topic(title, ids, ref=False):
    return {'title': title, 'objective': 'Explicar', 'unit_ids': ids, 'prerequisites': [],
            'needs_reference': ref, 'reference_hints': ['concepto']}


def answer(job):
    data, kind = job['input'], job['type']
    if kind == 'build_inventory':
        result = {'units': [{'id': u['id'], 'concepts': ['concepto'], 'summary': 'Resumen'} for u in data['units']]}
    elif kind == 'build_outline':
        result = {'topics': [topic('Concepto', [u['unit_id'] for u in data['inventories']], True)], 'discarded': []}
    elif kind == 'build_refs':
        result = {'selected': [{'unit_id': u['unit_id'], 'reason': 'Amplía'} for u in data['candidates']]}
    elif kind == 'build_section':
        result = {'markdown': '## Concepto\n\n' + 'El concepto explica una relación concreta entre elementos. ' * 10,
                  'defines': ['concepto'], 'gaps': [], 'conflicts': [],
                  'used_units': [u['id'] for u in data['base_units'] + data['reference_units']]}
    elif kind == 'verify_notes':
        result = {'sections': [{'id': data['sections'][0]['id'], 'v': 'ok', 'c': [], 'q': []}]}
    else:
        result = {'markdown': '## Concepto\n\n' + 'El concepto explica una relación concreta entre elementos. ' * 10}
    return {**result, 'journal_entry': 'Trabajo completado.'}


def drain(client, handler=answer):
    response = client.put('/admin/queue', headers=headers('admin'), json={'mode': 'drain'})
    assert response.status_code == 200, response.text
    processed = []
    for _ in range(100):
        response = client.post('/jobs/claim', headers=headers('worker'), json={'worker_id': 'fake', 'job_types': BUILD_TYPES})
        assert response.status_code == 200, response.text
        job = response.json()['job']
        if job is None:
            return processed
        output = handler(job)
        response = client.post(f"/jobs/{job['job_id']}/result", headers=headers('worker'),
                               json={'worker_id': 'fake', 'output': output, 'run': {'backend': 'fake', 'model': 'fake'}})
        assert response.status_code == 200, response.text
        processed.append((job, output))
    raise AssertionError('La cola no terminó')


def test_synthesis_complete(client, session, settings, embedder):
    build = setup_build(session, settings, embedder)
    jobs = drain(client)
    session.expire_all()
    build = session.get(NoteBuild, build.id)
    assert build.status == 'ready'
    assert {j['type'] for j, _ in jobs} >= set(BUILD_TYPES) - {'build_fix'}
    assert build.report['lint_status'] in ('ok', 'warn')
    units = [u for u in session.scalars(select(SourceUnit)) if u.source.role == 'base']
    assert {u.id for u in units} == set(build.report['used_units']) | {d['unit_id'] for d in build.report['discarded']}
    assert all(s['verdict']['v'] == 'ok' for s in build.report['sections'])
    assert build.document_id and build.provenance
    reference_ids = {u.id for u in session.scalars(select(SourceUnit)) if u.source.role == 'reference'}
    assert reference_ids & set(next(iter(build.provenance.values())))
    directory = settings.data_dir / 'courses' / 'constructor' / 'output' / 'builds' / str(build.id)
    assert (directory / 'outline.json').is_file() and (directory / 'report.json').is_file()
    assert 'verify' in build.report['timings_ms']


@pytest.mark.parametrize('always_bad', [False, True])
def test_repair(client, session, settings, embedder, always_bad):
    settings.build_fix_rounds = 1
    build = setup_build(session, settings, embedder, count=1, reference=False)
    seen = []
    def handler(job):
        result = answer(job)
        if job['type'] == 'verify_notes' and (always_bad or not seen):
            result['sections'][0].update(v='bad', c=['error'], q=['cita'])
            seen.append(True)
        return result
    jobs = drain(client, handler)
    session.expire_all()
    build = session.get(NoteBuild, build.id)
    assert build.status == 'ready'
    assert len([j for j, _ in jobs if j['type'] == 'build_fix']) == 1
    assert build.report['sections'][0]['warning'] is always_bad


def test_identity_without_llm(session, settings, embedder):
    course = Course(slug='identidad', name='Identidad')
    session.add(course)
    session.commit()
    text = '---\ntitle: Materia\nlanguage: en\n---\n\n# Materia\n\n## Concepto\n\n' + 'The subject is described with a complete example. ' * 12
    source, _ = add_source(session, course, 'apunte.md', BytesIO(text.encode()), 'base', settings, embedder)
    build = create_build(session, course, [source.id], settings)
    assert build.mode == 'identity'
    start_build(session, build, settings)
    session.flush()
    assert build.status == 'ready' and build.document_id
    assert not session.scalar(select(Job).where(Job.build_id == build.id))
    assert session.get(NoteBuild, build.id).report['used_units']
    assert session.get(type(build), build.id).document_id
    from flashback_core.models import Document
    assert session.get(Document, build.document_id).language == 'en'


def test_missing_units_and_order_and_duplicate(client, session, settings, embedder):
    settings.build_plan_rounds = 1
    build = setup_build(session, settings, embedder, reference=False)
    outlines = []
    sections = []
    def handler(job):
        if job['type'] == 'build_outline':
            outlines.append(job)
            if len(outlines) == 1:
                ids = [u['unit_id'] for u in job['input']['inventories']]
                return {'topics': [topic('Primero', ids[:1]), topic('Segundo', ids[1:2])],
                        'discarded': [], 'journal_entry': 'Plan'}
            assert job['input']['missing_unit_ids']
            return {'topics': [], 'discarded': [], 'journal_entry': 'Sin clasificar'}
        if job['type'] == 'build_section':
            session.expire_all()
            index = job['input']['topic']['index']
            assert not session.scalar(select(Job).where(Job.build_id == build.id, Job.step == 'section',
                                                        Job.step_key == f't{index + 1}'))
            sections.append(job)
        return answer(job)
    processed = drain(client, handler)
    session.expire_all()
    build = session.get(NoteBuild, build.id)
    assert build.status == 'ready' and len(outlines) == 2 and len(sections) == 3
    assert build.outline['topics'][-1]['title'] == 'Material sin clasificar'
    assert build.report['unclassified_unit_ids']
    first, output = processed[0]
    before = len(list(session.scalars(select(Job).where(Job.build_id == build.id))))
    response = client.post(f"/jobs/{first['job_id']}/result", headers=headers('worker'),
                           json={'worker_id': 'fake', 'output': output})
    assert response.status_code == 200 and response.json()['duplicate']
    session.expire_all()
    assert len(list(session.scalars(select(Job).where(Job.build_id == build.id)))) == before


def test_outline_rejects_invented_id(client, session, settings, embedder):
    build = setup_build(session, settings, embedder, count=1, reference=False)
    client.put('/admin/queue', headers=headers('admin'), json={'mode': 'drain'})
    job = client.post('/jobs/claim', headers=headers('worker'), json={'worker_id': 'fake', 'job_types': BUILD_TYPES}).json()['job']
    response = client.post(f"/jobs/{job['job_id']}/result", headers=headers('worker'),
                           json={'worker_id': 'fake', 'output': answer(job)})
    assert response.status_code == 200
    job = client.post('/jobs/claim', headers=headers('worker'), json={'worker_id': 'fake', 'job_types': BUILD_TYPES}).json()['job']
    invalid = {'topics': [topic('Inventado', [999999])], 'discarded': [], 'journal_entry': 'Plan'}
    response = client.post(f"/jobs/{job['job_id']}/result", headers=headers('worker'),
                           json={'worker_id': 'fake', 'output': invalid})
    assert response.status_code == 422
    session.expire_all()
    assert session.get(NoteBuild, build.id).status == 'planning'


def test_blocks_split_topics_and_approval(client, session, settings, embedder):
    from flashback_core.services.builds import approve_outline
    settings.build_window_tokens = 1
    settings.build_outline_max_tokens = 1
    settings.build_topic_max_input_tokens = 1
    settings.build_require_outline_approval = True
    build = setup_build(session, settings, embedder, reference=False)
    jobs = drain(client)
    session.expire_all()
    build = session.get(NoteBuild, build.id)
    assert build.status == 'outline_ready'
    assert len([j for j, _ in jobs if j['type'] == 'build_inventory']) == 3
    assert len([j for j, _ in jobs if j['type'] == 'build_outline']) == 3
    assert not any(j['type'] == 'build_section' for j, _ in jobs)
    approve_outline(session, build, settings, embedder)
    session.commit()
    jobs = drain(client)
    session.expire_all()
    build = session.get(NoteBuild, build.id)
    assert build.status == 'ready' and len(build.provenance) == 3
    assert len([j for j, _ in jobs if j['type'] == 'build_section']) == 3


def test_split_topic_by_ordered_units(client, session, settings, embedder):
    settings.build_topic_max_input_tokens = 1
    build = setup_build(session, settings, embedder, reference=False)
    jobs = drain(client)
    session.expire_all()
    build = session.get(NoteBuild, build.id)
    assert [t['title'] for t in build.outline['topics']] == ['Concepto (parte 1)', 'Concepto (parte 2)', 'Concepto (parte 3)']
    assert [j['input']['topic']['index'] for j, _ in jobs if j['type'] == 'build_section'] == [0, 1, 2]


@pytest.mark.parametrize('confirmation,bad_lint', [(True, False), (False, True)])
def test_identity_generation_gate(session, settings, embedder, confirmation, bad_lint):
    settings.generation_require_confirmation = confirmation
    course = Course(slug='gate', name='Gate')
    session.add(course)
    session.commit()
    text = '---\ntitle: Apunte\nlanguage: es\n---\n\n# Apunte\n\n## Tema\n\n' + 'Texto con información útil para estudiar. ' * 12
    if bad_lint:
        text += '\n![imagen](imagen.png)\n'
    source, _ = add_source(session, course, 'apunte.md', BytesIO(text.encode()), 'base', settings, embedder)
    build = create_build(session, course, [source.id], settings, mode='identity')
    start_build(session, build, settings, embedder)
    session.flush()
    assert build.status == 'ready'
    assert (build.report['lint_status'] == 'error') is bad_lint
    assert not session.scalar(select(Job).where(Job.type == 'generate_questions', Job.course_id == course.id))


def test_normalise_headings_preserves_code_and_math():
    from flashback_core.services.builds import _normalise_section
    text = 'Título\n======\n\n##### Detalle\n\n```markdown\n# código\n```\n\n$$\n# fórmula\n$$\n'
    result = _normalise_section(text, 'Tema')
    assert result.startswith('## Tema\n')
    assert '### Detalle' in result
    assert '# código' in result and '# fórmula' in result
