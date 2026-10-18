"""Autenticación por tokens por dispositivo (decisión 17).

`devices.conf` (solo servidor, texto plano): una línea por dispositivo,
`token rol`, comentarios con `#`. Roles: review | sync | worker | admin.
Una comparación de cadenas por petición; sin rate limiting ni capas extra.
Si el API se expone a Internet, este token es la única barrera: largo y aleatorio.
"""

from pathlib import Path

from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

ROLES = ("review", "sync", "worker", "admin")
PUBLIC_PATHS = ("/health",)


def load_devices(path: Path) -> dict[str, str]:
    """token -> rol. Recarga si el archivo cambia (mtime)."""
    devices: dict[str, str] = {}
    if not path.exists():
        return devices
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 2 or parts[1] not in ROLES:
            raise ValueError(f"línea inválida en devices.conf: {line!r}")
        devices[parts[0]] = parts[1]
    return devices


class DeviceAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, devices_path: Path):
        super().__init__(app)
        self.devices_path = devices_path
        self._cache: dict[str, str] = {}
        self._mtime: float | None = None

    def _devices(self) -> dict[str, str]:
        try:
            mtime = self.devices_path.stat().st_mtime
        except FileNotFoundError:
            self._cache, self._mtime = {}, None
            return self._cache
        if mtime != self._mtime:
            self._cache = load_devices(self.devices_path)
            self._mtime = mtime
        return self._cache

    async def dispatch(self, request: Request, call_next):
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        token = request.headers.get("X-Device-Token", "")
        role = self._devices().get(token)
        if role is None:
            return JSONResponse({"detail": "token de dispositivo inválido"}, 401)
        request.state.device_role = role
        return await call_next(request)


def require_role(*roles: str):
    allowed = set(roles) | {"admin"}  # admin pasa a todas partes

    def dep(request: Request) -> str:
        role = getattr(request.state, "device_role", None)
        if role not in allowed:
            raise HTTPException(403, f"requiere rol: {'/'.join(sorted(roles))}")
        return role

    return dep
