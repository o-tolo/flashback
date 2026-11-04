"""Formato único de error de los endpoints nuevos (C6).

`{"error": {"code": "...", "message": "...", "details": {}}}` con códigos
estables (gate_closed, lease_lost, invalid_output, unsupported_media, ...).
"""

from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}

    def response(self) -> JSONResponse:
        return JSONResponse(status_code=self.status, content={
            "error": {"code": self.code, "message": self.message, "details": self.details}})


def install(app) -> None:
    @app.exception_handler(ApiError)
    def api_error(_request, exc: ApiError):
        return exc.response()
