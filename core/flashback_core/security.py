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
## @brief Rutas que evitan autenticación; solo /health. Documentación y OpenAPI requieren token.
PUBLIC_PATHS = ("/health",)
## La UI web (/ui) comprueba su propia cookie de administración; el resto exige X-Device-Token.
UI_PREFIXES = ("/ui",)


def mask_token(token: str) -> str:
    if len(token) <= 4:
        return "••••"
    return token[:4] + "…" if len(token) <= 12 else token[:4] + "…" + token[-4:]


## @brief Lee la correspondencia entre tokens y roles desde devices.conf.
# @details Lee pares token/rol, omite comentarios y líneas vacías y rechaza roles desconocidos. Si falta el
# archivo, devuelve un diccionario vacío.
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
# @details Carga los tokens desde devices.conf y deja a require_role la comprobación de permisos de cada ruta.
class DeviceAuthMiddleware(BaseHTTPMiddleware):
    ## @brief Inicializa el middleware con una caché local del archivo de dispositivos.
    # @details Guarda devices_path e inicia _cache vacía y _mtime en None para cargar el archivo en la primera
    # petición.
    # @param self Instancia de DeviceAuthMiddleware.
    # @param app Aplicación ASGI interior a la que se delegan peticiones autorizadas.
    # @param devices_path Ruta validada al archivo local de tokens y roles.
    def __init__(self, app, devices_path: Path):
        super().__init__(app)
        ## @brief Ruta del catálogo de tokens; se vuelve a consultar al recibir peticiones protegidas.
        self.devices_path = devices_path
        ## @brief Caché token:rol de esta instancia, vacía hasta cargar por primera vez devices.conf.
        self._cache: dict[str, str] = {}
        ## @brief Último st_mtime leído; None fuerza carga inicial o refleja que el archivo desapareció.
        self._mtime: float | None = None

    ## @brief Actualiza la caché de permisos cuando cambia el archivo de dispositivos.
    # @details Recarga devices.conf si cambia st_mtime. Si desaparece, vacía la caché para retirar sus
    # permisos.
    # @param self Instancia de DeviceAuthMiddleware.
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
    # @details Permite PUBLIC_PATHS y comprueba el resto con X-Device-Token. Si encuentra el token, guarda
    # device_role; en otro caso devuelve 401.
    # @param self Instancia de DeviceAuthMiddleware.
    # @param request Petición que aporta los servicios de app.state o el rol validado del dispositivo.
    # @param call_next Función asíncrona que continúa la cadena de middleware para una petición permitida.
    # @return Respuesta del siguiente handler o JSONResponse 401.
    async def dispatch(self, request: Request, call_next):
        # Buscamos el token y guardamos su rol en request.state para comprobar los permisos de la ruta.
        if request.url.path in PUBLIC_PATHS or request.url.path.startswith(UI_PREFIXES):
            return await call_next(request)
        token = request.headers.get("X-Device-Token", "")
        role = self._devices().get(token)
        if role is None:
            return JSONResponse({"detail": "token de dispositivo inválido"}, 401)
        request.state.device_role = role
        return await call_next(request)


## @brief Construye una dependencia que comprueba los roles de una ruta.
# @details Conserva los roles solicitados junto con admin y devuelve la dependencia que los comprueba.
# @param roles Roles que pueden ejecutar la ruta, además del administrador.
# @return Función dep reutilizable mediante Depends.
def require_role(*roles: str):
    # Añadimos admin a los roles permitidos y los conservamos en la dependencia.
    allowed = set(roles) | {"admin"}  # admin pasa a todas partes

    ## @brief Autoriza el rol ya autenticado para una ruta concreta.
    # @details Compara request.state.device_role con los roles capturados en allowed.
    # @param request Petición que aporta los servicios de app.state o el rol validado del dispositivo.
    # @return Nombre del rol autorizado.
    # @exception HTTPException con 403 si el rol no pertenece al conjunto permitido.
    def dep(request: Request) -> str:
        role = getattr(request.state, "device_role", None)
        if role not in allowed:
            raise HTTPException(403, f"requiere rol: {'/'.join(sorted(roles))}")
        return role

    return dep
