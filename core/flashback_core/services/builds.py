"""Operaciones de selección y contabilidad de fuentes del constructor."""

from pathlib import Path
import json
import yaml

from sqlalchemy import select

from ..errors import ApiError
from ..models import Course, Document, Job, NoteBuild, NoteBuildSource, Source, SourceUnit, JOB_TYPE_PROFILE, utcnow
from .lint import lint_markdown
from .paths import course_path
from .chunker import frontmatter
from .projection import _atomic_write


def _sources(session, build):
    return list(session.scalars(select(Source).join(NoteBuildSource).where(
        NoteBuildSource.build_id == build.id).order_by(NoteBuildSource.ordinal)))


def _base_units(session, build):
    return list(session.scalars(select(SourceUnit).join(Source).join(NoteBuildSource).where(
        NoteBuildSource.build_id == build.id, Source.role == 'base').order_by(
        NoteBuildSource.ordinal, SourceUnit.ordinal)))


def _enqueue(session, build, kind, step, key, payload, settings, parent=None):
    existing = session.scalar(select(Job).where(Job.build_id == build.id, Job.step == step, Job.step_key == key))
    if existing:
        return existing
    job = Job(type=kind, profile=JOB_TYPE_PROFILE[kind], course_id=build.course_id,
              build_id=build.id, step=step, step_key=key, payload=payload,
              priority=settings.priority_manual, parent_job_id=parent.id if parent else None)
    session.add(job)
    session.flush()
    return job


def _unit(unit):
    return {'id': unit.id, 'heading_path': unit.heading_path, 'content': unit.content}


def _windows(items, limit, size):
    group, total = [], 0
    for item in items:
        n = size(item)
        if group and total + n > limit:
            yield group
            group, total = [], 0
        group.append(item)
        total += n
    if group:
        yield group


def create_build(session, course, source_ids, settings, mode=None, structure=None, title=None, language=None):
    ids = list(source_ids)
    if not ids or len(ids) != len(set(ids)):
        raise ApiError(422, 'invalid_sources', 'Selecciona fuentes distintas y al menos una fuente base.')
    sources = [session.get(Source, source_id) for source_id in ids]
    if any(s is None or s.course_id != course.id or s.extract_status != 'ok' for s in sources):
        raise ApiError(422, 'invalid_sources', 'Las fuentes deben pertenecer a la asignatura y estar extraídas.')
    bases = [s for s in sources if s.role == 'base']
    mode = mode or propose_mode(session, course, sources, settings)
    if mode == 'integrate':
        document = session.scalar(select(Document).where(Document.course_id == course.id,
            Document.build_id.is_not(None), Document.deleted_at.is_(None)).order_by(Document.id.desc()).limit(1))
        if document is None:
            raise ApiError(422, 'invalid_mode', 'Integración requiere un apunte generado vigente.')
        previous = set(session.scalars(select(NoteBuildSource.source_id).join(NoteBuild).where(
            NoteBuild.document_id == document.id, NoteBuild.status == 'ready')))
        new_ids = [s.id for s in sources if s.id not in previous]
        if not new_ids:
            raise ApiError(422, 'invalid_sources', 'No hay fuentes nuevas para integrar.')
    elif not bases:
        raise ApiError(422, 'invalid_sources', 'Se necesita al menos una fuente base.')
    if mode not in ('identity', 'synthesis', 'integrate'):
        raise ApiError(422, 'invalid_mode', 'Modo de construcción desconocido.')
    if mode == 'identity' and (len(sources) != 1 or Path(bases[0].original_name).suffix.lower() != '.md'):
        raise ApiError(422, 'invalid_mode', 'Identidad requiere una sola fuente base Markdown.')
    structure = structure or ('preserve' if len(bases) == 1 else 'free')
    if structure not in ('preserve', 'free'):
        raise ApiError(422, 'invalid_structure', 'La estructura debe ser preserve o free.')
    build = NoteBuild(course_id=course.id, mode=mode, status='queued', started_at=utcnow(),
                      options={'structure': structure, 'title': title or (course.name if mode == 'synthesis' else None),
                               'language': language})
    if mode == 'integrate':
        build.document_id = document.id
        build.options = {**build.options, 'new_source_ids': new_ids, 'previous_build_id': document.build_id}
    session.add(build)
    session.flush()
    session.add_all([NoteBuildSource(build_id=build.id, source_id=s.id, ordinal=i) for i, s in enumerate(sources)])
    session.flush()
    return build


def _header(build, title, language, sources, body, metadata=None):
    fields = dict(metadata or {})
    fields.update(title=title, language=language, build_id=build.id, sources=[s.id for s in sources])
    return '---\n' + yaml.safe_dump(fields, allow_unicode=True, sort_keys=False) + '---\n\n' + body.lstrip('\n')


def _publish(session, build, settings, embedder, markdown, report):
    from .ingest import ingest_document, enqueue_generation
    if embedder is None:
        class DeferredEmbedder:
            def embed(self, texts, kind='document'):
                return None
        embedder = DeferredEmbedder()
    course = session.get(Course, build.course_id)
    relative = session.get(Document, build.document_id).relative_path if build.mode == 'integrate' else f'input/apuntes/build-{build.id}.md'
    _atomic_write(course_path(settings, course.slug, relative), markdown)
    document, _ = ingest_document(session, course, relative, markdown, settings, embedder, commit=False)
    lint = lint_markdown(markdown, settings)
    report['lint_status'] = lint['lint_status']
    build.document_id, build.report, build.status, build.finished_at = document.id, report, 'ready', utcnow()
    directory = course_path(settings, course.slug, f'output/builds/{build.id}')
    _atomic_write(directory / 'outline.json', json.dumps(build.outline or {}, ensure_ascii=False, indent=2))
    _atomic_write(directory / 'report.json', json.dumps(report, ensure_ascii=False, indent=2))
    if not settings.generation_require_confirmation and lint['lint_status'] != 'error':
        enqueue_generation(session, [document.id], settings, commit=False, priority=settings.priority_bulk)
    session.flush()


def start_build(session, build, settings, embedder=None):
    if build.status != 'queued':
        return build
    sources = _sources(session, build)
    if build.mode == 'identity':
        course = session.get(Course, build.course_id)
        original = course_path(settings, course.slug, f'{sources[0].relative_dir}/extracted.md').read_text(encoding='utf-8')
        meta, body, valid = frontmatter(original)
        title = build.options['title'] or meta.get('title') or Path(sources[0].original_name).stem
        language = build.options['language'] or meta.get('language') or 'es'
        markdown = _header(build, title, language, sources, body if valid else original, meta)
        units = _base_units(session, build)
        from ..models import BuildSectionUnit
        provenance = {}
        for unit in units:
            path = unit.heading_path or title
            provenance.setdefault(path, []).append(unit.id)
            session.add(BuildSectionUnit(build_id=build.id, section_path=path, unit_id=unit.id, kind='base'))
        build.provenance = provenance
        _publish(session, build, settings, embedder, markdown,
                 {'used_units': [u.id for u in units], 'discarded': [], 'sections': [], 'conflicts': [], 'gaps': [],
                  'timings_ms': {}, 'total_seconds': (utcnow() - build.started_at).total_seconds(),
                  'estimate_hours_per_100_pages': [2, 5], 'tokens_in': 0, 'tokens_out': 0})
        return build
    if build.mode != 'integrate':
        build.options = {**build.options, 'language': build.options['language'] or 'es'}
    units = _base_units(session, build)
    if build.mode == 'integrate':
        document = session.get(Document, build.document_id)
        build.options = {**build.options, 'language': build.options['language'] or document.language}
        units = [u for u in units if u.source_id in build.options['new_source_ids']]
        if not units:
            if any(s.role == 'base' and s.id in build.options['new_source_ids'] for s in sources):
                raise ApiError(422, 'empty_sources', 'Las fuentes base nuevas no contienen unidades.')
            _reference_integration(session, build, settings, embedder)
            return build
    if not units:
        raise ApiError(422, 'empty_sources', 'Las fuentes base no contienen unidades.')
    build.status = 'inventory'
    for i, group in enumerate(_windows(units, settings.build_window_tokens, lambda u: u.tokens)):
        _enqueue(session, build, 'build_inventory', 'inventory', f'w{i}',
                 {'build_id': build.id, 'units': [{**_unit(u), 'tokens': u.tokens} for u in group],
                  'language': build.options['language']}, settings)
    return build


def propose_mode(session, course, sources, settings):
    """Elige integración para fuentes nuevas o identidad para un único Markdown conforme."""
    document = session.scalar(select(Document).where(
        Document.course_id == course.id, Document.build_id.is_not(None), Document.deleted_at.is_(None)
    ).order_by(Document.id.desc()).limit(1))
    if document is not None:
        previous = set(session.scalars(select(NoteBuildSource.source_id).join(
            NoteBuild, NoteBuild.id == NoteBuildSource.build_id
        ).where(NoteBuild.document_id == document.id, NoteBuild.status == "ready")))
        if any(source.id not in previous for source in sources):
            return "integrate"
    if len(sources) == 1:
        source = sources[0]
        if source.role == "base" and source.extract_status == "ok" and Path(source.original_name).suffix.lower() == ".md":
            extracted = course_path(settings, course.slug, f"{source.relative_dir}/extracted.md")
            if lint_markdown(extracted.read_text(encoding="utf-8"), settings)["lint_status"] != "error":
                return "identity"
    return "synthesis"


def outline_coverage(outline, base_unit_ids):
    """Devuelve las unidades base que el esquema no asigna ni descarta."""
    accounted = {unit_id for topic in outline["topics"] for unit_id in topic["unit_ids"]}
    accounted.update(item["unit_id"] for item in outline["discarded"])
    return [unit_id for unit_id in base_unit_ids if unit_id not in accounted]


def update_outline(session, build, outline):
    """Valida y sustituye el esquema pendiente de aprobación."""
    from .schemas import build_schema, schema_errors
    if build.status != 'outline_ready':
        raise ApiError(409, 'outline_not_ready', 'El esquema no está pendiente de aprobación.')
    if not isinstance(outline, dict):
        raise ApiError(422, 'invalid_outline', 'El esquema debe ser un objeto.')
    schema_outline = outline
    if build.mode == 'integrate' and isinstance(outline.get('topics'), list):
        original = (build.outline or {}).get('topics', [])
        keys = ('section_path', 'existing_markdown', 'reference_only')
        if len(original) != len(outline['topics']) or any(
            not isinstance(topic, dict) or any(topic.get(k) != original[i].get(k) for k in keys)
            or (original[i].get('section_path') and topic.get('title') != original[i].get('title'))
            for i, topic in enumerate(outline['topics'])
        ):
            raise ApiError(422, 'invalid_outline', 'No se pueden alterar las secciones de origen.')
        schema_outline = {**outline, 'topics': [{k: v for k, v in topic.items() if k not in keys}
                                                 for topic in outline['topics']]}
    errors = schema_errors(build_schema('build_outline'), {**schema_outline, 'journal_entry': 'edición'})
    if errors:
        raise ApiError(422, 'invalid_outline', 'El esquema no es válido.', {'errors': errors})
    if build.mode == 'integrate':
        expected = {item['unit_id'] for item in (build.report or {}).get('classifications', [])
                    if item['class'] != 'cubierto'}
    else:
        expected = {u.id for u in _base_units(session, build)}
    assigned = [uid for topic in outline['topics'] for uid in topic['unit_ids']]
    assigned += [item['unit_id'] for item in outline['discarded']]
    unknown = set(assigned) - expected
    duplicate = len(assigned) != len(set(assigned))
    missing = outline_coverage(outline, expected)
    bad_duplicates = [item['unit_id'] for item in outline['discarded']
                      if item['reason'] == 'duplicate_of' and item.get('duplicate_of') not in expected]
    if unknown or duplicate or missing or bad_duplicates:
        raise ApiError(422, 'invalid_outline', 'El esquema debe asignar cada unidad base exactamente una vez.',
                       {'unknown': sorted(unknown), 'missing': sorted(missing), 'duplicate': duplicate,
                        'invalid_duplicate_of': bad_duplicates})
    build.outline = outline
    session.flush()
    return build


def cancel_build(session, build):
    """Cancela el build y solicita detener sus trabajos reclamados."""
    if build.status in ("ready", "cancelled"):
        if build.status == "cancelled":
            return
        raise ApiError(409, "build_not_cancellable", "El build ya ha terminado.")
    build.status, build.finished_at = "cancelled", utcnow()
    for job in session.scalars(select(Job).where(Job.build_id == build.id,
                                                 Job.status.in_(["pending", "claimed"]))):
        if job.status == "pending":
            job.status, job.error = "failed", "cancelado"
        else:
            job.cancel_requested = True
    session.flush()


def retry_step(session, build):
    """Reencola el trabajo fallido de un build sin crear una segunda identidad."""
    if build.status != "failed":
        raise ApiError(409, "build_not_failed", "El build no está fallido.")
    job = session.scalar(select(Job).where(Job.build_id == build.id, Job.status == "failed")
                         .order_by(Job.id.desc()).limit(1))
    if job is None:
        raise ApiError(409, "build_step_not_found", "No hay un paso fallido para reintentar.")
    job.status, job.error, job.claimed_by = "pending", None, None
    job.attempts, job.cancel_requested, job.progress, job.lease_expires_at = 0, False, None, None
    build.status = {"inventory": "inventory", "outline": "planning", "integrate": "planning",
                    "refs": "refs", "section": "writing", "verify": "verifying",
                    "fix": "fixing"}.get(job.step, "queued")
    build.error, build.finished_at = None, None
    session.flush()
    return job


def _inventory_entry(unit):
    return {'unit_id': unit.id, 'heading_path': unit.heading_path, 'tokens': unit.tokens,
            'concepts': unit.inventory['concepts'], 'summary': unit.inventory['summary']}


def _outline_job(session, build, units, key, round_, missing, settings, parent):
    return _enqueue(session, build, 'build_outline', 'outline', key,
                    {'build_id': build.id, 'inventories': [_inventory_entry(u) for u in units],
                     'missing_unit_ids': missing, 'round': round_, 'structure': build.options['structure'],
                     'language': build.options['language'], 'title_hint': build.options['title']}, settings, parent)


def _all_done(session, job, step, prefix=None):
    jobs = list(session.scalars(select(Job).where(Job.build_id == job.build_id, Job.step == step)))
    if prefix is not None:
        jobs = [j for j in jobs if j.step_key.startswith(prefix)]
    return all(j.id == job.id or j.status == 'done' for j in jobs)


def _plan(session, build, job, settings):
    from .journal import estimate_tokens
    units = _base_units(session, build)
    groups = list(_windows(units, settings.build_outline_max_tokens,
                           lambda u: estimate_tokens(json.dumps(_inventory_entry(u), ensure_ascii=False))))
    build.status = 'planning'
    for i, group in enumerate(groups):
        _outline_job(session, build, group, f'b{i}' if len(groups) > 1 else 'r0', 0, None, settings, job)


def _complete_outline(session, build, outline, settings):
    units = {u.id: u for u in _base_units(session, build)}
    topics = []
    for topic in outline['topics']:
        groups = list(_windows(topic['unit_ids'], settings.build_topic_max_input_tokens, lambda i: units[i].tokens))
        for n, group in enumerate(groups):
            item = dict(topic, unit_ids=group)
            if len(groups) > 1:
                item['title'] = f"{topic['title']} (parte {n + 1})"
            topics.append(item)
    titles = set()
    for topic in topics:
        name = topic['title']
        suffix = 2
        while topic['title'].casefold() in titles:
            topic['title'] = f'{name} ({suffix})'
            suffix += 1
        titles.add(topic['title'].casefold())
    outline['topics'] = topics
    build.outline = outline
    build.status = 'outline_ready'


def _next_after_outline(session, build, settings, embedder, parent=None):
    from .sources import search_reference_units
    if not build.outline['topics']:
        _finish(session, build, settings, embedder)
        return
    selected_sources = {s.id for s in _sources(session, build) if s.role == 'reference'
                        and (build.mode != 'integrate' or s.id in build.options['new_source_ids'])}
    created = []
    for i, topic in enumerate(build.outline['topics']):
        if not topic['needs_reference']:
            continue
        query = ' '.join([topic['title'], *topic['reference_hints']])
        reference_count = session.query(SourceUnit).join(Source).filter(
            Source.course_id == build.course_id, Source.role == 'reference').count()
        candidates = [u for u in search_reference_units(session, build.course_id, query,
                         max(settings.build_ref_candidates, reference_count), embedder) if u.source_id in selected_sources]
        candidates = candidates[:settings.build_ref_candidates]
        kept, total = [], 0
        for u in candidates:
            if total + u.tokens > settings.build_ref_max_tokens:
                continue
            kept.append({'unit_id': u.id, 'heading_path': u.heading_path, 'content': u.content})
            total += u.tokens
        created.append(_enqueue(session, build, 'build_refs', 'refs', f't{i}',
                       {'build_id': build.id, 'topic': {k: topic[k] for k in ('title', 'objective', 'reference_hints')},
                        'candidates': kept}, settings, parent))
    if created:
        build.status = 'refs'
    else:
        _write_section(session, build, 0, settings, parent)


def approve_outline(session, build, settings, embedder=None):
    if build.status != 'outline_ready':
        raise ApiError(409, 'outline_not_ready', 'El esquema no está pendiente de aprobación.')
    update_outline(session, build, build.outline)
    _next_after_outline(session, build, settings, embedder)


def advance(session, job, output, settings, embedder):
    build = session.get(NoteBuild, job.build_id)
    state = dict(build.report or {})
    if job.step == 'inventory':
        for item in output['units']:
            session.get(SourceUnit, item['id']).inventory = {'concepts': item['concepts'], 'summary': item['summary']}
        session.flush()
        if _all_done(session, job, 'inventory'):
            if build.mode == 'integrate':
                _integrate_plan(session, build, job, settings)
            else:
                _plan(session, build, job, settings)
    elif job.step == 'integrate':
        _accept_integration(session, build, output, settings, embedder, job)
    elif job.step == 'outline':
        parts = dict(state.get('_outlines', {}))
        parts[job.step_key] = {'topics': output['topics'], 'discarded': output['discarded']}
        state['_outlines'] = parts
        build.report = state
        if job.step_key.startswith('b') and not _all_done(session, job, 'outline', 'b'):
            return {'status': build.status}
        if job.step_key.startswith('b'):
            outline = {'topics': [], 'discarded': []}
            for key in sorted((k for k in parts if k.startswith('b')), key=lambda k: int(k[1:])):
                outline['topics'].extend(parts[key]['topics'])
                outline['discarded'].extend(parts[key]['discarded'])
            round_ = 0
        else:
            round_ = int(job.step_key[1:])
            if round_ == 0:
                outline = parts[job.step_key]
            else:
                outline = state['_outline_current']
                wanted = set(job.payload['missing_unit_ids'])
                added_topics = [dict(t, unit_ids=[u for u in t['unit_ids'] if u in wanted]) for t in output['topics']]
                outline = {'topics': outline['topics'] + [t for t in added_topics if t['unit_ids']],
                           'discarded': outline['discarded'] + [d for d in output['discarded'] if d['unit_id'] in wanted]}
        units = _base_units(session, build)
        missing = outline_coverage(outline, [u.id for u in units])
        if missing and round_ < settings.build_plan_rounds:
            state['_outline_current'] = outline
            build.report = state
            _outline_job(session, build, units, f'r{round_ + 1}', round_ + 1, missing, settings, job)
        else:
            if missing:
                outline['topics'].append({'title': 'Material sin clasificar', 'objective': '', 'unit_ids': missing,
                    'prerequisites': [], 'needs_reference': False, 'reference_hints': []})
                state['unclassified_unit_ids'] = missing
                build.report = state
            _complete_outline(session, build, outline, settings)
            if not settings.build_require_outline_approval:
                _next_after_outline(session, build, settings, embedder, job)
    elif job.step == 'refs':
        refs = dict(state.get('_refs', {}))
        refs[job.step_key[1:]] = [item['unit_id'] for item in output['selected']]
        state['_refs'] = refs
        build.report = state
        if _all_done(session, job, 'refs'):
            if build.mode == 'integrate':
                topics, selected = [], {}
                for i, topic in enumerate(build.outline['topics']):
                    ids = refs.get(str(i), [])
                    if ids or not topic.get('reference_only'):
                        selected[str(len(topics))] = ids
                        topics.append(topic)
                build.outline = {'topics': topics, 'discarded': []}
                build.report = {**state, '_refs': selected}
                if not topics:
                    _finish_integration(session, build, settings, embedder)
                    return {'status': build.status}
            _write_section(session, build, 0, settings, job)
    elif job.step == 'section':
        index = int(job.step_key[1:])
        sections = dict(state.get('_sections', {}))
        sections[str(index)] = {k: output[k] for k in ('markdown', 'defines', 'gaps', 'conflicts', 'used_units')}
        state['_sections'] = sections
        build.report = state
        _write_section(session, build, index + 1, settings, job)
    elif job.step == 'verify':
        index_text, round_text = job.step_key[1:].split('.')
        index, round_ = int(index_text), int(round_text)
        sections = dict(state['_sections'])
        section = dict(sections[str(index)])
        verdict = output['sections'][0]
        issues = _section_lint(build, index, section['markdown'], settings)
        needs_fix = verdict['v'] == 'bad' or any(i['severity'] == 'error' for i in issues)
        if needs_fix and round_ < settings.build_fix_rounds:
            title = build.options['title'] or 'Apunte'
            payload = {'build_id': build.id, 'heading_path': f"{title} > {build.outline['topics'][index]['title']}",
                       'markdown': section['markdown'], 'lint_issues': issues,
                       'reviewer_quotes': verdict['q'], 'reviewer_categories': verdict['c'],
                       'units': [_unit(session.get(SourceUnit, uid)) for uid in section['used_units']],
                       'language': build.options['language']}
            _enqueue(session, build, 'build_fix', 'fix', f's{index}.{round_ + 1}', payload, settings, job)
            build.status = 'fixing'
        else:
            section.update(verdict=verdict, warning=needs_fix, lint_issues=issues)
            sections[str(index)] = section
            state['_sections'] = sections
            build.report = state
            if all('verdict' in sections[str(i)] for i in range(len(build.outline['topics']))):
                _finish(session, build, settings, embedder)
    elif job.step == 'fix':
        index_text, round_text = job.step_key[1:].split('.')
        index, round_ = int(index_text), int(round_text)
        sections = dict(state['_sections'])
        section = dict(sections[str(index)], markdown=output['markdown'])
        sections[str(index)] = section
        state['_sections'] = sections
        build.report = state
        _verify_section(session, build, index, round_, settings, job)
    return {'status': build.status}


def _write_section(session, build, index, settings, parent=None):
    topics = build.outline['topics']
    if index >= len(topics):
        _begin_verification(session, build, settings, parent)
        return
    topic = topics[index]
    state = build.report or {}
    sections = state.get('_sections', {})
    previous = [sections[str(i)] for i in range(index)]
    refs = state.get('_refs', {}).get(str(index), [])
    payload = {'build_id': build.id,
               'topic': {'index': index, **{k: topic[k] for k in ('title', 'objective', 'prerequisites')}},
               'base_units': [_unit(session.get(SourceUnit, uid)) for uid in topic['unit_ids']],
               'reference_units': [_unit(session.get(SourceUnit, uid)) for uid in refs],
               'glossary': [term for section in previous for term in section['defines']],
               'previous_titles': [t['title'] for t in topics[:index]],
               'structure': build.options['structure'], 'language': build.options['language'],
               'existing_markdown': topic.get('existing_markdown')}
    _enqueue(session, build, 'build_section', 'section', f't{index}', payload, settings, parent)
    build.status = 'writing'


def _normalise_section(markdown, title):
    from .chunker import _display_math_ranges, _md, _source_lines
    lines = _source_lines(markdown)
    parsed = _md.parse(markdown)
    math_ranges = _display_math_ranges(lines, parsed)
    headings = [(token, parsed[i + 1].content.strip()) for i, token in enumerate(parsed)
                if token.type == 'heading_open' and token.level == 0 and token.map is not None
                and not any(a <= token.map[0] < b for a, b in math_ranges)]
    if headings:
        starts_with_heading = headings[0][0].map[0] == 0
        first = int(headings[0][0].tag[1])
        previous = 2
        replacements = []
        for i, (token, text) in enumerate(headings):
            if i == 0 and starts_with_heading:
                level, text = 2, title
            else:
                level = max(3, min(6, int(token.tag[1]) - first + 2, previous + 1))
            previous = level
            replacements.append((token.map, '#' * level + ' ' + text + '\n'))
        for (start, end), replacement in reversed(replacements):
            lines[start:end] = [replacement]
        if starts_with_heading:
            return ''.join(lines).strip()
    return f'## {title}\n\n' + ''.join(lines).strip()


def _section_lint(build, index, markdown, settings):
    title = build.options['title'] or 'Apunte'
    body = _normalise_section(markdown, build.outline['topics'][index]['title'])
    text = _header(build, title, build.options['language'], [], f'# {title}\n\n{body}\n')
    report = lint_markdown(text, settings)
    return [issue for section in report['sections'] for issue in section['issues']]


def _verify_section(session, build, index, round_, settings, parent):
    section = build.report['_sections'][str(index)]
    title = build.options['title'] or 'Apunte'
    path = f"{title} > {build.outline['topics'][index]['title']}"
    units = [_unit(session.get(SourceUnit, uid)) for uid in section['used_units']]
    payload = {'build_id': build.id, 'sections': [{'id': f's{index}', 'heading_path': path,
               'markdown': _normalise_section(section['markdown'], build.outline['topics'][index]['title']),
               'units': units}], 'language': build.options['language']}
    _enqueue(session, build, 'verify_notes', 'verify', f's{index}.{round_}', payload, settings, parent)
    build.status = 'verifying'


def _begin_verification(session, build, settings, parent):
    if not build.outline['topics']:
        raise ApiError(422, 'empty_outline', 'El esquema no contiene temas.')
    for index in range(len(build.outline['topics'])):
        _verify_section(session, build, index, 0, settings, parent)


def _finish(session, build, settings, embedder):
    if build.mode == 'integrate':
        return _finish_integration(session, build, settings, embedder)
    from ..models import BuildSectionUnit, GenerationRun
    sources = _sources(session, build)
    title = build.options['title'] or 'Apunte'
    sections = (build.report or {}).get('_sections', {})
    provenance, body, used, gaps, conflicts, summary = {}, [], set(), [], [], []
    for i, topic in enumerate(build.outline['topics']):
        section = sections[str(i)]
        path = f"{title} > {topic['title']}"
        body.append(_normalise_section(section['markdown'], topic['title']))
        ids = list(dict.fromkeys(section['used_units']))
        provenance[path] = ids
        for uid in ids:
            unit = session.get(SourceUnit, uid)
            session.add(BuildSectionUnit(build_id=build.id, section_path=path, unit_id=uid, kind=unit.source.role))
            if unit.source.role == 'base':
                used.add(uid)
        gaps.extend(section['gaps'])
        conflicts.extend(section['conflicts'])
        summary.append({'heading_path': path, 'verdict': section['verdict'], 'warning': section['warning'],
                        'lint_issues': section['lint_issues']})
    markdown = _header(build, title, build.options['language'], sources,
                       f"# {title}\n\n" + '\n\n'.join(body) + '\n')
    runs = list(session.scalars(select(GenerationRun).join(Job).where(Job.build_id == build.id)))
    timings = {}
    step_spans = {}
    for run in runs:
        job = session.get(Job, run.job_id)
        timings[job.step] = timings.get(job.step, 0) + run.duration_ms
        if run.finished_at:
            start, end = step_spans.get(job.step, (job.created_at, run.finished_at))
            step_spans[job.step] = (min(start, job.created_at), max(end, run.finished_at))
    discarded = list(build.outline['discarded'])
    accounted = used | {d['unit_id'] for d in discarded}
    unused = [{'unit_id': u.id, 'reason': 'not_used_by_section'} for u in _base_units(session, build) if u.id not in accounted]
    elapsed = (utcnow() - build.started_at).total_seconds() if build.started_at else 0
    report = {'used_units': sorted(used), 'discarded': discarded + unused, 'conflicts': conflicts, 'gaps': gaps,
              'sections': summary, 'unclassified_unit_ids': build.report.get('unclassified_unit_ids', []),
              'timings_ms': timings, 'step_elapsed_seconds': {step: (end - start).total_seconds()
                   for step, (start, end) in step_spans.items()},
              'total_seconds': elapsed, 'estimate_hours_per_100_pages': [2, 5],
              'tokens_in': sum(r.tokens_in for r in runs), 'tokens_out': sum(r.tokens_out for r in runs)}
    build.provenance = provenance
    _publish(session, build, settings, embedder, markdown, report)


def _integration_document(session, build, settings):
    from .chunker import split_sections, _md, _source_lines, _display_math_ranges
    document = session.get(Document, build.document_id)
    original = course_path(settings, document.course.slug, document.relative_path).read_text(encoding='utf-8')
    meta, body, valid = frontmatter(original)
    if not valid:
        body = original
    lines = _source_lines(body)
    tokens = _md.parse(body)
    math = _display_math_ranges(lines, tokens)
    heads = [t for t in tokens if t.type == 'heading_open' and t.level == 0 and t.map
             and not any(a <= t.map[0] < b for a, b in math)]
    sections = [s for s in split_sections(body) if s.level]
    entries = []
    for i, (token, section) in enumerate(zip(heads, sections)):
        end = heads[i + 1].map[0] if i + 1 < len(heads) else len(lines)
        text = ''.join(lines[token.map[0]:end])
        entries.append({'heading_path': section.heading_path, 'title': section.title, 'level': section.level,
                        'start': token.map[0], 'end': end, 'markdown': text})
    return meta, body, entries


def _integration_state(session, build, settings):
    from .chunker import estimate_tokens
    meta, body, entries = _integration_document(session, build, settings)
    if len({e['heading_path'] for e in entries}) != len(entries):
        raise ApiError(422, 'ambiguous_sections', 'El apunte contiene rutas de sección repetidas.')
    build.options = {**build.options, 'title': build.options['title'] or meta.get('title') or 'Apunte',
                     'language': build.options['language'] or meta.get('language') or 'es'}
    return {'_original_body': body, '_existing_sections': entries, '_metadata': meta,
            '_existing_index': [{'heading_path': e['heading_path'], 'first_300_chars': e['markdown'][:300],
                                 'tokens': estimate_tokens(e['markdown'])} for e in entries]}


def _integrate_plan(session, build, parent, settings):
    import re
    from .journal import estimate_tokens
    state = _integration_state(session, build, settings)
    units = [u for u in _base_units(session, build) if u.source_id in build.options['new_source_ids']]
    index = state['_existing_index']
    if estimate_tokens(json.dumps(index, ensure_ascii=False)) > settings.build_outline_max_tokens:
        # FTS5 solo selecciona candidatos; el modelo clasifica todas las unidades.
        import sqlite3
        db = sqlite3.connect(':memory:')
        try:
            db.execute('CREATE VIRTUAL TABLE sections USING fts5(path, content)')
            db.executemany('INSERT INTO sections(rowid,path,content) VALUES (?,?,?)',
                           [(i + 1, x['heading_path'], x['first_300_chars']) for i, x in enumerate(index)])
            terms = list(dict.fromkeys(re.findall(r'\w+', ' '.join(u.content for u in units).lower())))[:128]
            query = ' OR '.join('"' + t + '"' for t in terms)
            order = [row[0] - 1 for row in db.execute(
                'SELECT rowid FROM sections WHERE sections MATCH ? ORDER BY bm25(sections)', (query,))] if query else []
            ranked = set(order)
            order.extend(i for i in range(len(index)) if i not in ranked)
            selected = []
            for i in order:
                if estimate_tokens(json.dumps([*selected, index[i]], ensure_ascii=False)) <= settings.build_outline_max_tokens:
                    selected.append(index[i])
            index = selected
        finally:
            db.close()
    build.report = state
    build.status = 'planning'
    _enqueue(session, build, 'build_integrate', 'integrate', 'i0',
             {'build_id': build.id, 'existing_index': index,
              'new_units': [{'id': u.id, 'heading_path': u.heading_path, 'tokens': u.tokens,
                             'concepts': u.inventory['concepts'], 'summary': u.inventory['summary']} for u in units],
              'language': build.options['language']}, settings, parent)


def _accept_integration(session, build, output, settings, embedder, parent):
    entries = {e['heading_path']: e for e in build.report['_existing_sections']}
    grouped = {}
    for item in output['classifications']:
        if item['class'] in ('amplía', 'contradice'):
            grouped.setdefault(item['section_path'], []).append(item['unit_id'])
    topics = []
    for path, ids in grouped.items():
        entry = entries[path]
        topics.append({'title': entry['title'], 'objective': 'Integrar material nuevo', 'unit_ids': ids,
                       'prerequisites': [], 'needs_reference': False, 'reference_hints': [],
                       'section_path': path, 'existing_markdown': entry['markdown']})
    for topic in output['new_topics']:
        topics.append({**topic, 'prerequisites': [], 'needs_reference': False, 'reference_hints': [],
                       'section_path': None, 'existing_markdown': None})
    _add_reference_topics(session, build, topics, settings, embedder)
    build.report = {**build.report, 'classifications': output['classifications']}
    build.outline = {'topics': topics, 'discarded': []}
    if topics:
        build.status = 'outline_ready'
        if not settings.build_require_outline_approval:
            _next_after_outline(session, build, settings, embedder, parent)
    else:
        _finish_integration(session, build, settings, embedder)


def _add_reference_topics(session, build, topics, settings, embedder):
    from .sources import search_reference_units
    new_refs = {s.id for s in _sources(session, build)
                if s.role == 'reference' and s.id in build.options['new_source_ids']}
    if not new_refs:
        return
    for entry in build.report['_existing_sections']:
        if entry['level'] == 1 and not '\n'.join(entry['markdown'].splitlines()[1:]).strip():
            continue
        query = entry['title'] + ' ' + entry['markdown'][:300]
        candidates = search_reference_units(session, build.course_id, query, 10000, embedder)
        if not any(u.source_id in new_refs for u in candidates):
            continue
        topic = next((t for t in topics if t.get('section_path') == entry['heading_path']), None)
        if topic is None:
            topic = {'title': entry['title'], 'objective': 'Ampliar con referencias', 'unit_ids': [],
                     'prerequisites': [], 'section_path': entry['heading_path'],
                     'existing_markdown': entry['markdown'], 'reference_only': True}
            topics.append(topic)
        topic.update(needs_reference=True, reference_hints=[entry['markdown'][:300]])


def _reference_integration(session, build, settings, embedder):
    state = _integration_state(session, build, settings)
    build.report = {**state, 'classifications': [], '_reference_only': True}
    topics = []
    _add_reference_topics(session, build, topics, settings, embedder)
    build.outline = {'topics': topics, 'discarded': []}
    if topics:
        build.status = 'outline_ready'
        if not settings.build_require_outline_approval:
            _next_after_outline(session, build, settings, embedder)
    else:
        _finish_integration(session, build, settings, embedder)


def _finish_integration(session, build, settings, embedder):
    from ..models import BuildSectionUnit, GenerationRun
    from .chunker import _source_lines
    state = build.report or {}
    entries = {e['heading_path']: e for e in state['_existing_sections']}
    old = session.get(NoteBuild, build.options['previous_build_id'])
    provenance = {path: list(ids) for path, ids in ((old.provenance or {}) if old else {}).items()}
    sections = state.get('_sections', {})
    replacements, additions, summaries, gaps, conflicts = [], [], [], [], []
    classifications = list(state.get('classifications', []))
    for i, topic in enumerate(build.outline['topics']):
        section = sections[str(i)]
        path = topic.get('section_path') or f"{build.options['title']} > {topic['title']}"
        text = _normalise_section(section['markdown'], topic['title'])
        if topic.get('section_path'):
            entry = entries[path]
            from .chunker import _md, _display_math_ranges
            lines = text.splitlines(keepends=True)
            parsed = _md.parse(text)
            math = _display_math_ranges(lines, parsed)
            for n in range(len(parsed) - 1, -1, -1):
                token = parsed[n]
                if (token.type != 'heading_open' or token.level != 0 or token.map is None
                        or any(a <= token.map[0] < b for a, b in math)):
                    continue
                level = max(1, min(6, int(token.tag[1]) + entry['level'] - 2))
                lines[token.map[0]:token.map[1]] = ['#' * level + ' ' + parsed[n + 1].content.strip() + '\n']
            replacements.append((entry['start'], entry['end'], ''.join(lines).rstrip() + '\n\n'))
        else:
            additions.append(text)
        ids = provenance.setdefault(path, [])
        for uid in section['used_units']:
            if uid not in ids:
                ids.append(uid)
            if session.get(SourceUnit, uid).source.role == 'reference' and session.get(SourceUnit, uid).source_id in build.options['new_source_ids']:
                classifications.append({'unit_id': uid, 'class': 'amplía', 'section_path': path})
        gaps.extend(section['gaps'])
        conflicts.extend(section['conflicts'])
        summaries.append({'heading_path': path, 'verdict': section['verdict'], 'warning': section['warning'],
                          'lint_issues': section['lint_issues']})
    body = _source_lines(state['_original_body'])
    for start, end, replacement in sorted(replacements, reverse=True):
        body[start:end] = [replacement]
    assembled = ''.join(body).rstrip() + '\n'
    if additions:
        assembled += '\n' + '\n\n'.join(additions) + '\n'
    previous_sources = state['_metadata'].get('sources', [])
    source_ids = list(dict.fromkeys([*previous_sources, *(s.id for s in _sources(session, build))]))
    sources = [session.get(Source, uid) for uid in source_ids]
    sources = [source for source in sources if source is not None]
    markdown = _header(build, build.options['title'], build.options['language'], sources, assembled, state['_metadata'])
    for path, ids in provenance.items():
        provenance[path] = [uid for uid in ids if session.get(SourceUnit, uid) is not None]
        for uid in provenance[path]:
            unit = session.get(SourceUnit, uid)
            if unit:
                session.add(BuildSectionUnit(build_id=build.id, section_path=path, unit_id=uid, kind=unit.source.role))
    for unit in session.scalars(select(SourceUnit).where(SourceUnit.source_id.in_(build.options['new_source_ids']))):
        unit.integrated_build_id = build.id
    runs = list(session.scalars(select(GenerationRun).join(Job).where(Job.build_id == build.id)))
    timings, spans = {}, {}
    for run in runs:
        job = session.get(Job, run.job_id)
        step = job.step
        timings[step] = timings.get(step, 0) + run.duration_ms
        if run.finished_at:
            start, end = spans.get(step, (job.created_at, run.finished_at))
            spans[step] = (min(start, job.created_at), max(end, run.finished_at))
    build.provenance = provenance
    used = {uid for ids in provenance.values() for uid in ids}
    unused = [c['unit_id'] for c in classifications if c['class'] in ('nuevo', 'amplía', 'contradice')
              and c['unit_id'] not in used]
    report = {'classifications': classifications,
              'used_units': sorted(uid for uid in used if session.get(SourceUnit, uid).source.role == 'base'),
              'reference_units': sorted(uid for uid in used if session.get(SourceUnit, uid).source.role == 'reference'),
              'discarded': [{'unit_id': c['unit_id'], 'reason': 'cubierto'} for c in classifications if c['class'] == 'cubierto'],
              'warnings': [f'Unidad {uid} no utilizada en la redacción.' for uid in unused],
              'sections': summaries, 'gaps': gaps, 'conflicts': conflicts, 'timings_ms': timings,
              'step_elapsed_seconds': {step: (end - start).total_seconds() for step, (start, end) in spans.items()},
              'total_seconds': (utcnow() - build.started_at).total_seconds(),
              'estimate_hours_per_100_pages': [2, 5],
              'tokens_in': sum(r.tokens_in for r in runs), 'tokens_out': sum(r.tokens_out for r in runs)}
    _publish(session, build, settings, embedder, markdown, report)
