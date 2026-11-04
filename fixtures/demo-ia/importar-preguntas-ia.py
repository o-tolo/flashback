#!/usr/bin/env python3
"""Importa un banco MCQ en Flashback Core v3 sin worker ni embeddings.

Uso (desde core/, con venv del Core y migraciones aplicadas):
    DATA_DIR=/ruta/a/demo-data .venv/bin/python ../importar-preguntas-ia.py \
        --source ../apuntes_inteligencia_artificial.md \
        --bank ../flashback-ia-preguntas.json --apply

Se ejecuta con el Core detenido, para evitar modificaciones simultáneas.
Crea preguntas manuales vinculadas al documento; usa UUID estables.
No sobrescribe archivos existentes distintos ni reinicia el progreso FSRS.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True, help='Apuntes Markdown originales')
    parser.add_argument('--bank', type=Path, required=True, help='Banco JSON generado')
    parser.add_argument('--slug', default='inteligencia-artificial-demo', help='Slug de la asignatura')
    parser.add_argument('--apply', action='store_true', help='Autoriza explícitamente la escritura en DATA_DIR')
    return parser.parse_args()


def main():
    args = parse_args()
    if not os.environ.get('DATA_DIR'):
        raise SystemExit('ERROR: define DATA_DIR explícitamente (no se usará ./data implícito).')
    if not args.source.is_file() or not args.bank.is_file():
        raise SystemExit('ERROR: no se encuentra el Markdown o el JSON; comprueba --source y --bank.')

    from flashback_core.config import Settings
    from flashback_core.db import make_engine, make_session_factory
    from flashback_core.models import Course, Document, Question, ReviewGroup
    from flashback_core.services.ingest import ingest_document
    import yaml
    from flashback_core.services.mcq import validate_mcq
    from flashback_core.services.paths import course_path, validate_slug
    from flashback_core.services.projection import _atomic_write, project_document_questions
    from flashback_core.services.questions import create_reviewable_question, question_source_is_current
    from sqlalchemy import select

    settings = Settings()
    root = settings.data_dir.expanduser().resolve()
    validate_slug(args.slug)
    bank = json.loads(args.bank.read_text(encoding='utf-8'))
    questions = bank.get('questions')
    if not isinstance(questions, list) or not questions:
        raise SystemExit('ERROR: el banco debe contener una lista no vacía de preguntas.')
    prepared, ids = [], set()
    for index, row in enumerate(questions, 1):
        uid = str(UUID(row['id']))
        if uid in ids:
            raise SystemExit(f'ERROR: UUID repetido en la pregunta {index}')
        ids.add(uid)
        data = validate_mcq(row, settings)
        prepared.append((uid, data))

    markdown = args.source.read_text(encoding='utf-8')
    if not markdown.strip():
        raise SystemExit('ERROR: el Markdown está vacío.')
    source_hash = hashlib.sha256(markdown.encode('utf-8')).hexdigest()
    if bank.get('origin_sha256') and bank['origin_sha256'] != source_hash:
        raise SystemExit('ERROR: el archivo Markdown no coincide con el origen del banco JSON.')
    if not settings.db_path.is_file():
        raise SystemExit('ERROR: no existe base de datos. Primero ejecuta alembic upgrade head.')
    target = course_path(settings, args.slug, 'input/apuntes/apuntes_inteligencia_artificial.md')
    if target.exists() and target.read_text(encoding='utf-8') != markdown:
        raise SystemExit('ERROR: el archivo de apuntes en el Core es distinto. No se sobrescribe.')
    print(f'DATA_DIR: {root}\nAsignatura: {args.slug}\nPreguntas válidas: {len(prepared)}')
    if not args.apply:
        print('SIMULACIÓN: no se ha modificado nada. Repite con --apply para importar.')
        return

    # El importador se ejecuta localmente desde core/ usando sus modelos,
    # migraciones, triggers de sync y servicios de ingestión/proyección originales.
    engine = make_engine(settings)
    try:
        factory = make_session_factory(engine)
        with factory() as session:
            group = session.scalar(select(ReviewGroup).where(ReviewGroup.name == 'General'))
            if group is None:
                group = ReviewGroup(name='General', weight=1.0, enabled=True)
                session.add(group)
                session.flush()
            course = session.scalar(select(Course).where(Course.slug == args.slug))
            if course is None:
                course = Course(slug=args.slug, name='Inteligencia Artificial — Demostración',
                                description='Banco MCQ de prueba basado en apuntes adjuntos',
                                review_group_id=group.id)
                session.add(course)
                session.commit()
            else:
                session.commit()
            course_id = course.id

        # El archivo de metadatos permite reconstruir el nombre del curso
        # durante un rescan manual; nunca sobreescribe ediciones del usuario.
        metadata_path = course_path(settings, args.slug, 'course.yaml')
        if not metadata_path.exists():
            with factory() as session:
                course = session.get(Course, course_id)
                course_yaml = yaml.safe_dump({"name": course.name, "description": course.description}, allow_unicode=True)
            _atomic_write(metadata_path, course_yaml)

        # Solo escribe apuntes inexistentes o iguales. No genera trabajos de LLM.
        if not target.exists():
            _atomic_write(target, markdown)
        with factory() as session:
            course = session.get(Course, course_id)
            class OfflineEmbedder:
                def embed(self, texts):
                    return None  # deja embedded_at=NULL, no se requiere GPU
            document, outcome = ingest_document(
                session, course,
                'input/apuntes/apuntes_inteligencia_artificial.md',
                markdown, settings, OfflineEmbedder()
            )
            document_id = document.id

        added = skipped = 0
        with factory() as session:
            course = session.get(Course, course_id)
            document = session.get(Document, document_id)
            for uid, payload in prepared:
                existing = session.get(Question, uid)
                if existing is not None:
                    if (existing.course_id != course.id or
                        existing.source_document_id != document.id or
                        existing.payload != payload or existing.status != 'active' or
                        existing.state is None):
                        raise RuntimeError(f'UUID {uid} ya existe pero no coincide con el banco: no se modifica su progreso.')
                    skipped += 1
                    continue
                new = create_reviewable_question(
                    session, id=uid, course_id=course.id, source_document_id=document.id,
                    chunk_id=None, type='mcq', status='active', payload=payload
                )
                if not question_source_is_current(session, new):
                    raise RuntimeError(f'No es repasable la pregunta {uid}: revisar procedencia')
                added += 1
            project_document_questions(session, document, settings)
            session.commit()
        print(f'OK: {added} preguntas nuevas, {skipped} existentes; documento {document_id} ({outcome}).')
        print('Arranca el Core y sincroniza la app: las preguntas aparecerán como nuevas.')
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
