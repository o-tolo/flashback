# Despliegue y conexión

## Desarrollo

Desde `app-module`:

```sh
npm ci
cp .env.example .env
npm run dev
```

Vite sirve la UI y reenvía `/api/...` a las rutas sin prefijo del Core. El destino
se fija en `CORE_PROXY_TARGET`, por defecto `http://127.0.0.1:8000`. El navegador
usa `VITE_API_BASE=/api`; el destino interno no se incluye en el bundle. No guardes
tokens en variables `VITE_*`, argumentos de URL ni archivos de configuración del
frontend. El usuario introduce su review token en Conectar.

`npm run dev` no instala el Service Worker: permite desarrollar sin cachés de
versiones antiguas. Para probar offline o instalación utiliza la compilación:

```sh
npm run build
npm run preview
```

Preview escucha en `http://127.0.0.1:4173`, incluye el mismo proxy y cabeceras CSP.
Sirve para verificar localmente; producción debe usar el proxy HTTPS siguiente.
No publiques Vite ni su puerto de desarrollo en Internet.

## Core y separación de datos

Prepara y migra el Core siguiendo su documentación, en su entorno Python y con
su `DATA_DIR`. Arráncalo en una interfaz interna, por ejemplo el puerto 8000.
La PWA no monta `DATA_DIR`, no lee `devices.conf` y no copia la base SQLite.
El servidor recibe el token por `X-Device-Token`; el proxy no lo añade a logs.

No hace falta cambiar CORS del Core si UI y API comparten origen. Poner una IP
o dominio diferente en Ajustes no evita las restricciones de CORS, certificados,
contenido mixto o CSP. La prueba autenticada muestra un error si el navegador
no permite la petición. Los redirects HTTP se rechazan para evitar reenviar tokens.

## HTTPS con Caddy

Compila, copia **todo** `dist` a un directorio servido de solo lectura y utiliza
el archivo [deploy/Caddyfile](../deploy/Caddyfile). Caddy debe poder llegar al Core.
Define estas variables en el entorno del servicio Caddy:

```text
BITACORA_HOST=<hostname HTTPS controlado por ti>
BITACORA_CORE=<host:puerto interno del Core>
BITACORA_WEB_ROOT=<ruta absoluta a dist desplegado>
```

Valida y arranca con el entorno ya definido:

```sh
caddy validate --config app-module/deploy/Caddyfile --adapter caddyfile
caddy run --config app-module/deploy/Caddyfile --adapter caddyfile
```

Para dominios públicos, Caddy necesita resolver el hostname y gestionar el
certificado según su configuración y red. En una red privada puedes usar una
CA interna, pero instala y confía su certificado en Android antes de conectar.
HTTP a una IP de la LAN no cumple los requisitos normales de Service Worker.
Una VPN permite acceso remoto al mismo origen HTTPS sin publicar el Core.

`handle_path /api/*` quita únicamente `/api` antes del reverse proxy. Las
respuestas API llevan `Cache-Control: no-store`. Nunca dejes que el fallback SPA
responda HTML a `/api`, ni uses una caché compartida para solicitudes autenticadas.
Los recursos con hash de `/assets` admiten caché larga; SW, manifest e index
deben poder revalidarse. El despliegue de una nueva versión debe ser atómico y
conservar temporalmente assets de la versión anterior para pestañas abiertas.

La CSP no permite scripts inline, `eval`, scripts externos ni imágenes remotas.
`style-src 'unsafe-inline'` es necesario para estilos matemáticos de KaTeX.
El frontend no incluye telemetría. Los logs del proxy no deben registrar cabeceras
de autenticación ni cuerpos de `/reviews`.

## Hospedaje en subruta

Antes de compilar configura, por ejemplo:

```text
VITE_BASE_PATH=/bitacora/
VITE_API_BASE=/api
```

Reconstruye el bundle: router, manifest, scope, start_url y fallback incorporan
esa base. En Caddy sustituye el `handle` de la UI por:

```caddyfile
redir /bitacora /bitacora/ 308
handle_path /bitacora/* {
    root * {$BITACORA_WEB_ROOT}
    try_files {path} /index.html
    file_server
}
```

Conserva el bloque independiente `/api/*`. Cambia los matchers de caché a
`/bitacora/sw.js`, `/bitacora/manifest.webmanifest`, `/bitacora/index.html` y
`/bitacora/assets/*`. Mantén `dist` como raíz después de quitar el prefijo.
No instales simultáneamente bases distintas en el mismo origen como usuarios
independientes: comparten el nombre de IndexedDB y el bloqueo de instalación.

La ruta raíz se verificó automáticamente. El ejemplo de subruta es una opción
documentada; verifica proxy, navegación directa y apertura offline en el destino
antes de usarla con respuestas pendientes.

## Instalar desde Android

1. Abre el origen HTTPS en Chromium para Android.
2. Conecta con `/api` y tu token review; espera la conciliación completa.
3. En Ajustes usa «Instalar aplicación» cuando el navegador lo ofrezca, o el
   menú «Instalar aplicación / Añadir a pantalla de inicio».
4. Abre la instalación, activa modo avión y comprueba que puedes comenzar y
   continuar un repaso. Reabre antes de reconectar para comprobar su persistencia.
5. Recupera conexión y sincroniza; comprueba pendientes a cero y estadísticas con
   fecha reciente.

El manifest incluye nombre, idioma, standalone, inicio/scope y PNG de 192/512 px
con variante maskable. Los iconos se generan con `python3 scripts/generate-icons.py`.
Las pruebas automatizadas usan Chromium Linux y viewport móvil; no equivalen a
una instalación física Android. Esa comprobación operativa sigue siendo manual.
