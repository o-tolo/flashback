"""Recorrido mínimo de administración desde el navegador HTTP."""
import re


def csrf(response):
    return re.search(r'name="csrf" value="([^"]+)"', response.text).group(1)


def test_ui_smoke(client):
    paths = ["/ui/", "/ui/builds", "/ui/builds/1", "/ui/builds/1/partial", "/ui/courses/demo/builds/new", "/ui/courses/demo/builds/proposal", "/ui/courses", "/ui/courses/demo", "/ui/documents/1", "/ui/generation", "/ui/queue", "/ui/queue/partial", "/ui/questions", "/ui/questions/1", "/ui/logout", "/ui/courses/demo/upload", "/ui/documents/1/generate", "/ui/documents/1/reingest", "/ui/queue/gate", "/ui/queue/stop", "/ui/jobs/1/retry"]
    for path in paths:
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303, path
        assert response.headers["location"] == "/ui/login"
    for path in ("/ui/builds/1/cancel", "/ui/builds/1/retry-step", "/ui/builds/1/outline", "/ui/courses/demo/builds", "/ui/documents/1/improve", "/ui/logout", "/ui/courses", "/ui/courses/demo/update", "/ui/courses/demo/delete", "/ui/courses/demo/upload", "/ui/documents/1/reingest", "/ui/documents/1/generate", "/ui/queue/gate", "/ui/queue/stop", "/ui/jobs/1/retry"):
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

    response = client.post('/ui/sources/upload', data={'csrf': token, 'course': 'demo', 'role': 'base'}, files={'files': ('fuente.md', b'---\ntitle: Fuente\nlanguage: es\n---\n# Tema\n\nTexto de ejemplo para el apunte.\n', 'text/markdown')}, follow_redirects=False)
    assert response.status_code == 303, response.text
    new = client.get('/ui/courses/demo/builds/new')
    source_id = re.search(r'name="source_ids" value="(\d+)"', new.text).group(1)
    response = client.post('/ui/courses/demo/builds', data={'csrf': token, 'source_ids': source_id, 'mode': 'identity'}, follow_redirects=False)
    assert response.status_code == 303, response.text
    detail = client.get(response.headers['location'])
    assert detail.status_code == 200 and 'data-status="ready"' in detail.text and 'Informe de construcci' in detail.text
