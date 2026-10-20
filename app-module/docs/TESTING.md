# Pruebas de Bitácora Mobile

## Entorno y reproducción

Node 22.19.0, npm 10.9.3, Python 3.12.3 y Chromium 141.0.7390.107 para Linux Mint.
Las versiones directas y transitivas quedan fijadas en `package-lock.json`.
Vue 3.5.44, Vite 7.3.7, Dexie 4.2.1, Vitest 4.1.11, Playwright 1.56.1,
Markdown-it 14.3.3 y KaTeX 0.19.0 se verifican con el runtime instalado.

Desde `app-module`:

```sh
npm ci
npm run typecheck
npm run lint
npm test
npm run build
npm run test:e2e
```

`npm run check` agrupa typecheck, lint, Vitest y build. Vitest escribe JUnit en
`docs/test-results/vitest.xml`; Playwright en `docs/test-results/playwright.xml` y
`docs/test-results/playwright-core.xml`. Las ejecuciones finales se conservan
directamente allí para que una batería no borre la evidencia de otra.
No se editan sus cifras.

El archivo `.npmrc` fija `legacy-peer-deps=true`: npm 10.9.3 fallaba internamente
con `Cannot read properties of null (reading 'edgesOut')` al resolver los peers
opcionales de browser/devtools de Vitest. Se fijaron los peers necesarios de la
aplicación y del parser Vue, y se verificó el conjunto con compilación y navegador.
No se depende de esa resolución opcional para ejecutar ninguna prueba.

## Batería de dominio, componentes e IndexedDB

La batería usa Vitest, Vue Testing Library y fake-indexeddb. Ejecuta el código real
de repositorios, transacciones y cliente HTTP, sin sustituir Dexie por mocks.

| Suite | Cobertura principal |
| --- | --- |
| planning | todos los fixtures originales: streams, slots, selección, empates, 99:1, grandes índices BigInt, DST y recuperabilidad |
| budgets | día local, pendientes, ACK sin conciliar, nuevas distintas, subidas tardías, límites y servidores separados |
| security-and-timing | snapshot MCQ, duplicados normalizados, Markdown/KaTeX seguro, reloj visible, tokens y errores HTTP |
| sessions | rollback por falta de espacio, doble respuesta en dos conexiones, progreso, tombstones, export y migración v1–v2 |
| replica | staging multipágina/vacío, referencias tardías, reanudación, watermark, atomicidad, revisión/tombstone/restauración, 400/410 y lease perdido |
| outbox | applied/duplicate/unknown/conflict, motivos heredados, ACK perdido, 401/409/422/503, lotes mixtos/desordenados y lote 501 |

Las pruebas de disco inyectan un fallo mediante hooks Dexie después de escribir
registros y antes de actualizar cursor/sesión, y comprueban rollback real. Las de
concurrencia abren dos conexiones IndexedDB al mismo nombre. Los tests de lease
reproducen pérdida de propietario y reloj atrasado, incluyendo rollback de la
limpieza de generaciones.

## E2E compilados y Service Worker

`npm run test:e2e` arranca un backend HTTP de prueba derivado de
`mobile-api-examples.json` y un preview de la PWA compilada. Usa puertos libres
4173 y 4174; no conecta a tu Core ni a tu `DATA_DIR`. La configuración usa
`/usr/bin/chromium`; puedes indicar otro ejecutable con
`PLAYWRIGHT_CHROMIUM_EXECUTABLE`. Para un Chromium descargado con Playwright,
instálalo con `npx playwright install chromium` y configura su ejecutable.

Se ejercitan nueve recorridos:

1. Conectar, bootstrap con página vacía y múltiples páginas, grupos manuales,
   dos preguntas, ACK/deltas, estadísticas y manifest/caché.
2. Responder offline, cerrar pestaña, abrir otra en el mismo perfil, recuperar
   opciones y UUID, seguir respondiendo y conciliar.
3. Commit remoto con pérdida de ACK y reintento idempotente con el mismo payload.
4. Tombstone de pregunta pendiente de contestar, conservando otra respuesta
   todavía sin confirmar.
5. Rotación de época y nuevo bootstrap conservando conflicto y sesión terminada.
6. Dos pestañas: una interacción y un emisor activo, con progreso observable.
7. Worker actualizado byte a byte con bundle compatible, reactivación, DB intacta
   y apertura offline. Una transacción abierta en otra pestaña retrasa el reload.
   `/api` no obtiene JSON stale de Workbox.
8. Grupo admin y asignación por deltas, sin persistir el token admin.
9. Teclado, foco, anchura de 320 px, HTML hostil y matemáticas.

El servidor simulado no implementa FSRS. Sus transiciones de estado son fixtures
de integración, y no prueban la fórmula persistente. La integración real siguiente
sí utiliza la implementación Python del Core. No se hacen capturas automáticas ni
trazas con los campos de autenticación.

## Core real aislado

Desde la raíz del repositorio:

```sh
python3 -m venv /tmp/bitacora-app-venv
/tmp/bitacora-app-venv/bin/pip install -r core-module/docs/test-requirements.txt -e './core-module[dev]'
cd app-module
npm run test:core
npm run test:e2e:core
```

Puedes elegir otro Python con `CORE_PYTHON=/ruta/al/entorno/bin/python`. El runner
HTTP admite `CORE_TEST_PORT`; la prueba de navegador reserva 8100. Se necesita
permiso para abrir sockets locales y lanzar Chromium. En este entorno el sandbox
devolvió EPERM en los sockets; las pruebas HTTP y de navegador se ejecutaron con
la autorización correspondiente fuera de esa restricción.

`isolated-core.py` crea su propio `TemporaryDirectory`, reemplaza `DATA_DIR`,
ejecuta Alembic hasta head y siembra 12 preguntas válidas, tres cursos y dos
grupos. Usa tokens ficticios, reloj 2026-03-29 y SQLite/sqlite-vec reales.
El directorio se elimina al terminar. No lee ni migra datos de producción.

`test:core` compara la selección TypeScript y `/questions/due` con mismo estado y
contexto; verifica orden de 12 UUID, cuotas 4:8, presupuestos, respuesta nueva,
ACK, deltas FSRS, estadísticas, duplicate y administración con reasignación.
`test:e2e:core` realiza la operación desde la UI compilada, responde sin red,
recarga y sincroniza con el Core real. Comprueba reps, estado review, nuevas
del día y duplicación idempotente.

La instalación editable de Python puede regenerar metadatos `egg-info` del
paquete; no es una migración ni un cambio funcional. En la entrega se conserva
el contenido original de esos archivos del Core.

## Incidencias corregidas durante la verificación

- `fetch` como propiedad de instancia provocaba una invocación inválida en el
  navegador; se invoca como función independiente. La prueba HTTP de Node no
  detectaba esa diferencia de contexto.
- Arrays reactivos de Vue no eran clonables por IndexedDB; los repositorios
  materializan preferencias y criterios como valores planos.
- La limpieza de generaciones no comprobaba pérdida de lease en la misma
  transacción; podía borrar un catálogo recién activado. Se añadieron fencing y
  regresiones antes de cerrar la entrega.
- Respuestas a snapshots omitidos/ausentes y lease tras atrasar el reloj se
  rechazaban o recuperaban incorrectamente. Se corrigieron y quedaron cubiertos.
- Conexión a otro servidor tras olvidar token mantenía metadatos antiguos; ahora
  se comprueba también la identidad de réplica/staging y se protege la outbox.
- Se corrigieron esperas E2E entre preguntas, una carrera al observar el reload
  del SW y el espacio de scroll de los controles frente a la navegación móvil.
- El navegador real con reloj fijo descubrió un lease pendiente tras recarga:
  cuando Web Locks confirma exclusividad, el dueño nuevo recupera de inmediato
  ese lease. También se protegió el checkpoint de tiempo posterior a la última
  pregunta y la reanudación de selección tras archivar un conflicto explícitamente.
- La auditoría inicial identificó dependencias vulnerables. Se actualizaron Vue,
  Markdown, KaTeX, Vite, Vitest y herramientas asociadas antes de la verificación
  final. La consulta posterior devolvió cero avisos.

## Límites de la evidencia

Chromium Linux con emulación móvil no es Android físico. No se ha probado la
instalación en un teléfono, Safari/iOS, un lector de pantalla real, certificados
del servidor del usuario ni un despliegue Caddy en su red. La ruta raíz y el SW
compilado se prueban; el ejemplo de subruta necesita su validación en destino.

La prueba de actualización cambia el worker manteniendo un bundle compatible;
la migración v1–v2 se valida por separado en IndexedDB. No equivale a demostrar
compatibilidad con cualquier bundle o esquema futuro. La recuperación offline
conserva el mismo perfil de navegador; eliminar ese perfil borra sus datos.

KaTeX y Markdown se cargan junto a la vista de repaso. Vite advierte un chunk de
aproximadamente 648 kB sin comprimir, unos 209 kB gzip; el precache total es de
aproximadamente 1,55 MB con fuentes locales. Es el coste del renderizado matemático
offline. No se ha medido rendimiento en hardware Android de gama baja.

La planificación exacta de varios días sin Core está fuera del contrato. El
producto muestra su provisionalidad y limita repetición; no presenta un calendario
FSRS inventado. No hay importación automática del respaldo JSON ni envíos con la
aplicación completamente cerrada.

## Resultados finales — 20 de octubre de 2026

| Comando | Resultado real | Evidencia |
| --- | --- | --- |
| npm ci --offline --cache /tmp/bitacora-npm-cache --no-fund --no-audit | salida 0; instalación reproducible, 585 paquetes | lockfile y configuración npm incluidos |
| npm run check | salida 0: typecheck, lint, 124 pruebas y build | [quality.log](test-results/quality.log), [JUnit Vitest](test-results/vitest.xml) |
| npm run test:e2e | salida 0; 9/9, sin omitidos, 16,66 s | [log](test-results/e2e.log), [JUnit](test-results/playwright.xml) |
| npm run test:e2e:core | salida 0; 1/1, sin omitidos, 4,78 s | [log](test-results/e2e-core.log), [JUnit](test-results/playwright-core.xml) |
| npm run test:core | salida 0; 7 comprobaciones HTTP reales | [core-integration.log](test-results/core-integration.log) |
| npm audit --json --cache /tmp/bitacora-npm-cache | salida 0; 0 avisos en 636 dependencias contabilizadas | [audit.json](test-results/audit.json) |
| git diff --check | salida 0 | sin errores de whitespace |

El build genera 61 recursos precacheados, 1544,09 KiB de contenido enumerado por
Workbox. Conserva el aviso de tamaño del chunk matemático descrito arriba.
Los avisos NO_COLOR/FORCE_COLOR son del ejecutor de pruebas; `socket hang up` en
el E2E corresponde al corte de ACK inyectado expresamente. npm informa también
deprecaciones de eslint, lucide-vue-next y whatwg-encoding; la auditoría no
identifica vulnerabilidades conocidas en el lockfile verificado.

Se conserva [una ejecución E2E previa](test-results/e2e-before-final-fixes.xml)
con cuatro fallos: esperas entre preguntas, doble pestaña y observación de reload.
La ejecución final corrige esos casos y pasa los nueve recorridos.

### Aceptación y comprobaciones pendientes

Las condiciones de implementación 2–7 del plan cuentan con evidencia automatizada:
réplica, selección canónica, sesiones durables, recuperación de fallos, confirmación
Core, pantallas y controles de calidad. La condición 1 tiene manifest y shell
offline verificados en Chromium, pero **la instalación física en Android no está
verificada**. Para la condición 8 están entregados documentación y proxy; **Caddy
no está instalado en este entorno y no se ha desplegado HTTPS en la red del usuario**.

No quedan apartados de código pendientes identificados en los recorridos
verificados. Permanecen como validación operativa la instalación Android real,
el certificado/proxy de destino, el ejemplo de subruta y un lector de pantalla
real. No se declaran satisfechas esas comprobaciones físicas por emulación.
