## @file security.py
# @brief Autenticación monousuario por tokens de dispositivos y autorización por rol.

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

## @brief Roles válidos de devices.conf: review, sync, worker y admin; un token recibe un único rol.
ROLES = ("review", "sync", "worker", "admin")
# Solo health evita la autenticación; incluso documentación y OpenAPI requieren un token reconocido.
## @brief Rutas que evitan autenticación; solo /health. Documentación y OpenAPI requieren token.
PUBLIC_PATHS = ("/health",)


## @brief Lee la correspondencia entre tokens y roles desde devices.conf.
# @details Ignora líneas vacías/comentarios y exige exactamente token y rol permitido por línea. Si el archivo
# no existe devuelve el catálogo vacío; tokens repetidos conservan la última asociación.
# @param path Ruta del archivo que se consulta o publica.
# @return Diccionario token:rol utilizado por el middleware.
# @exception ValueError si una línea tiene formato o rol inválido.
# @exception OSError si falla la lectura del archivo.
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


## @brief Autentica cada dispositivo con un archivo de tokens recargable.
# @details Mantiene caché por instancia y deja la autorización de cada operación a require_role; no introduce
# sesiones de usuario ni inferencia remota.
class DeviceAuthMiddleware(BaseHTTPMiddleware):
    ## @brief Inicializa el middleware con una caché local del archivo de dispositivos.
    # @details Conserva devices_path y comienza sin tokens ni mtime conocido. La primera petición protegida
    # fuerza la lectura del archivo.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param app Aplicación ASGI interior a la que se delegan peticiones autorizadas.
    # @param devices_path Ruta validada al archivo local de tokens y roles.
    # @return None; configura la instancia.
    def __init__(self, app, devices_path: Path):
        super().__init__(app)
        # _cache relaciona token con rol; _mtime detecta cambios para recargar devices.conf bajo demanda.
        ## @brief Ruta del catálogo de tokens; se vuelve a consultar al recibir peticiones protegidas.
        self.devices_path = devices_path
        ## @brief Caché token:rol de esta instancia, vacía hasta cargar por primera vez devices.conf.
        self._cache: dict[str, str] = {}
        ## @brief Último st_mtime leído; None fuerza carga inicial o refleja que el archivo desapareció.
        self._mtime: float | None = None

    ## @brief Actualiza la caché de permisos cuando cambia el archivo de dispositivos.
    # @details Compara st_mtime con _mtime y solo vuelve a parsear cuando difieren. Si desaparece el archivo
    # vacía _cache para que sus tokens dejen de autorizar peticiones.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @return Mapa token:rol actualmente cargado.
    # @exception ValueError si la nueva versión contiene una línea inválida.
    # @exception OSError ante otros fallos de acceso al archivo.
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

    ## @brief Autentica la petición antes de ejecutar su handler.
    # @details Deja pasar PUBLIC_PATHS, busca X-Device-Token en el catálogo y escribe device_role en
    # request.state. Un token ausente o desconocido produce 401 sin llamar a la aplicación interior.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param request Petición FastAPI que proporciona identidad validada y recursos mediante app.state.
    # @param call_next Función asíncrona que continúa la cadena de middleware para una petición permitida.
    # @return Respuesta del siguiente handler o JSONResponse 401.
    async def dispatch(self, request: Request, call_next):
        # La identidad validada se guarda en request.state para que las dependencias comprueben permisos.
        # Un token desconocido falla con 401 antes de ejecutar cualquier handler protegido.
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        token = request.headers.get("X-Device-Token", "")
        role = self._devices().get(token)
        if role is None:
            return JSONResponse({"detail": "token de dispositivo inválido"}, 401)
        request.state.device_role = role
        return await call_next(request)


## @brief Construye una dependencia que comprueba los roles de una ruta.
# @details La clausura conserva allowed como unión de roles solicitados y admin; la autenticación se realizó
# previamente en el middleware.
# @param roles Roles que pueden ejecutar la ruta, además del administrador.
# @return Función dep reutilizable mediante Depends.
def require_role(*roles: str):
    # La clausura convierte los roles de cada ruta en una dependencia reutilizable; admin siempre pertenece.
    allowed = set(roles) | {"admin"}  # admin pasa a todas partes

    ## @brief Autoriza el rol ya autenticado para una ruta concreta.
    # @details Consulta request.state.device_role y lo contrasta con allowed capturado por require_role. No
    # vuelve a leer ni comparar tokens.
    # @param request Petición FastAPI que proporciona identidad validada y recursos mediante app.state.
    # @return Nombre del rol autorizado.
    # @exception HTTPException con 403 si el rol no pertenece al conjunto permitido.
    def dep(request: Request) -> str:
        role = getattr(request.state, "device_role", None)
        if role not in allowed:
            raise HTTPException(403, f"requiere rol: {'/'.join(sorted(roles))}")
        return role

    return dep
