"""API administrativa del constructor de apuntes."""
from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import select

from ..deps import get_embedder, get_session, get_settings
from ..errors import ApiError
from ..models import Job, NoteBuild
from ..security import require_role
from ..services import builds
from .sources import find_course

class BuildRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except RequestValidationError:
                return ApiError(422, 'invalid_request', 'La petición no es válida.').response()

        return handle


router = APIRouter(tags=['builds'], dependencies=[Depends(require_role('admin'))], route_class=BuildRoute)


def find_build(session, build_id):
    build = session.get(NoteBuild, build_id)
    if build is None:
        raise ApiError(404, 'build_not_found', 'Build desconocido.')
    return build


def serialize(session, build):
    steps = {}
    for job in session.scalars(select(Job).where(Job.build_id == build.id).order_by(Job.id)):
        step = steps.setdefault(job.step, {'step': job.step, 'total': 0, 'done': 0, 'failed': 0, 'jobs': []})
        step['total'] += 1
        step['done'] += job.status == 'done'
        step['failed'] += job.status == 'failed'
        step['jobs'].append({'id': job.id, 'key': job.step_key, 'status': job.status, 'progress': job.progress})
    return {'id': build.id, 'course_id': build.course_id, 'mode': build.mode, 'status': build.status,
            'document_id': build.document_id, 'options': build.options, 'outline': build.outline,
            'report': build.report, 'error': build.error, 'steps': list(steps.values()),
            'created_at': build.created_at, 'started_at': build.started_at, 'finished_at': build.finished_at}


@router.post('/courses/{slug}/builds', status_code=201)
def create(slug: str, body: dict, session=Depends(get_session), settings=Depends(get_settings), embedder=Depends(get_embedder)):
    ids = body.get('source_ids')
    if not isinstance(ids, list) or any(type(i) is not int for i in ids):
        raise ApiError(422, 'invalid_sources', 'source_ids debe ser una lista de identificadores enteros.')
    if any(body.get(key) is not None and not isinstance(body[key], str)
           for key in ('mode', 'structure', 'title', 'language')):
        raise ApiError(422, 'invalid_request', 'mode, structure, title y language deben ser cadenas.')
    build = builds.create_build(session, find_course(session, slug), ids, settings,
                                mode=body.get('mode'), structure=body.get('structure'),
                                title=body.get('title'), language=body.get('language'))
    builds.start_build(session, build, settings, embedder)
    session.commit()
    return {'id': build.id, 'mode': build.mode, 'status': build.status}


@router.get('/courses/{slug}/builds')
def list_builds(slug: str, session=Depends(get_session)):
    course = find_course(session, slug)
    return {'builds': [serialize(session, b) for b in session.scalars(
        select(NoteBuild).where(NoteBuild.course_id == course.id).order_by(NoteBuild.id.desc()))]}


@router.get('/builds/{build_id}')
def detail(build_id: int, session=Depends(get_session)):
    return serialize(session, find_build(session, build_id))


@router.post('/builds/{build_id}/cancel')
def cancel(build_id: int, session=Depends(get_session)):
    build = find_build(session, build_id)
    builds.cancel_build(session, build)
    session.commit()
    return serialize(session, build)


@router.post('/builds/{build_id}/retry-step')
def retry(build_id: int, session=Depends(get_session)):
    build = find_build(session, build_id)
    builds.retry_step(session, build)
    session.commit()
    return serialize(session, build)


@router.post('/builds/{build_id}/approve')
def approve(build_id: int, session=Depends(get_session), settings=Depends(get_settings), embedder=Depends(get_embedder)):
    build = find_build(session, build_id)
    builds.approve_outline(session, build, settings, embedder)
    session.commit()
    return serialize(session, build)


@router.put('/builds/{build_id}/outline')
def outline(build_id: int, body: dict, session=Depends(get_session)):
    build = find_build(session, build_id)
    builds.update_outline(session, build, body)
    session.commit()
    return serialize(session, build)
