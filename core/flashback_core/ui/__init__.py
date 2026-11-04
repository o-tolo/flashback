"""Integración de la interfaz administrativa en el Core."""

from pathlib import Path

from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from .config import UIOptions
from .router import router, valid_session


class UIAccessMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        if path == "/":
            return RedirectResponse("/ui/", status_code=303)
        if (path == "/ui" or path.startswith("/ui/")) and path not in ("/ui/login",) and not path.startswith("/ui/static/"):
            if not valid_session(request):
                return RedirectResponse("/ui/login", status_code=303)
        return await call_next(request)


def install(app):
    app.state.ui_options = UIOptions()
    app.include_router(router)
    app.mount("/ui/static", StaticFiles(directory=Path(__file__).parent / "static"), name="ui-static")
    app.add_middleware(UIAccessMiddleware)
