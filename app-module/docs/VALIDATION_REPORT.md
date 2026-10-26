# Informe de validación — 24 de octubre de 2026

## Resultado

`app-module` contiene la aplicación Android nativa Kotlin + Jetpack Compose,
compilada e instalada en emulador Android 15/API 35. El flujo de repaso, la
persistencia offline, la recuperación entre procesos, la administración y la
sincronización con Core real se han ejecutado correctamente. No hay WebView.
FSRS permanece exclusivamente en Core; no se modificaron sus fuentes para adaptar
el cliente Android. Se conservaron los cambios que ya tenía el usuario en Core.

La PWA anterior permanece en `app-module-web-legacy`. Los 79 archivos seguidos
por Git coinciden byte a byte con el original, según
[legacy-preservation.json](legacy-preservation.json). El bytecode generado durante
las pruebas del Core se retiró del diff sin revertir sus cambios previos de código.

## Artefactos

- APK debug instalable: [`app-debug.apk`](../app/build/outputs/apk/debug/app-debug.apk),
  14,871,347 bytes, `es.bitacora.mobile.debug`, versión 1.0.0 (1), minSdk 26.
- Firma debug verificada con `apksigner`: APK Signature Scheme v2 válida.
- SHA-256 debug: `049f5ec18b1877f2b997f707dfdea6fd13be7fce596bbaeb4ac6d27d39ed5b69`.
- Release compilada: `app/build/outputs/apk/release/app-release-unsigned.apk`.
  Necesita la clave personal externa descrita en [despliegue](DEPLOYMENT_ANDROID.md).
- [Hashes y tamaños completos](test-results/artifacts.json).

Instalación desde `app-module`:

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Conecta con URL absoluta y token review. Emulador debug:
`http://10.0.2.2:8000`, autorizando HTTP local. Teléfono por USB:
`adb reverse tcp:8000 tcp:8000` y `http://127.0.0.1:8000`. Release utiliza HTTPS.

## Verificaciones ejecutadas

| Verificación | Resultado | Evidencia |
| --- | --- | --- |
| JVM debug | 35 correctas; 1 omitida porque la integración HTTP tiene runner propio | [XML](test-results/jvm-debug/) |
| JVM release | 35 correctas; la misma omisión explícita | [XML](test-results/jvm-release/) |
| Android conjunto, Core real | 8 correctas de 9; recuperación entre procesos ejecutada aparte | [XML](test-results/android-connected.xml) |
| Core inaccesible, force-stop y reapertura | Dos fases correctas; SQLite contiene exactamente 1 reseña y 1 UUID tras retransmitir | [Log](test-results/android-process-recovery.log) |
| Paridad HTTP Kotlin–Core con reloj fijo | 1 correcta: selección, applied/duplicate/conflict, FSRS, estadísticas y delta admin | [XML](test-results/core-http.xml) |
| Regresión del Core | 251 correctas, ejecutadas durante la migración del 23 de octubre | [XML](test-results/core-regression.xml) |
| PWA preservada | `npm run check`: typecheck, ESLint, 124 pruebas y build correctos el 23 de octubre | [Proyecto preservado](../../app-module-web-legacy/README.md) |
| Android Lint | 0 errores; conserva avisos de versiones de dependencias y recomendaciones | [XML](test-results/lint-debug.xml) |
| Compilación | Debug, release y APK de instrumentación correctos | [Log](test-results/acceptance.log) |

El resumen legible por máquina está en [summary.json](test-results/summary.json).
No se presentan las omisiones de la ejecución ordinaria como pruebas realizadas:
los runners dedicados de HTTP y recuperación sí se ejecutaron por separado.

Comando de aceptación de la compilación y pruebas generales:

```sh
./gradlew test lintDebug assembleDebug assembleRelease connectedDebugAndroidTest \
  -Pandroid.testInstrumentationRunnerArguments.coreUrl=http://10.0.2.2:18101
```

Los scripts HTTP y recuperación arrancan Core con `TemporaryDirectory`, migran,
siembran datos propios y limpian al terminar. No usan el `DATA_DIR` personal.
Las pruebas de recuperación también retiran su túnel adb. Las ejecuciones no
registran tokens de usuario; solo utilizan credenciales del fixture local.

## Cobertura funcional comprobada

- Fixtures originales de `weighted-finish-v1`, slots, selección y curva de recuerdo.
  El caso adicional 3:2:1 se generó desde la función real del Core, con procedencia
  y hash, incluyendo slots hasta `10^80`. No se alteraron los esperados existentes.
- Room/SQLite: respuesta y snapshot atómicos, fallo de escritura inyectado,
  doble respuesta, cursor y registros con rollback conjunto, staging reanudable,
  tombstones, identidad de Core y presupuestos provisionales sin doble gasto.
- Outbox: UUID/payload inmutables, pérdida de ACK, duplicate, outcomes reordenados
  o incompletos, errores HTTP, lotes 500+1, dos emisores y cursor obsoleto.
- Importación PWA v1: resumen, validación, vinculación explícita, idempotencia,
  conflictos que nunca vuelven a pending y rechazo de payload distinto con el mismo UUID.
- Android real: Room en disco y reapertura, Keystore, navegación y recreación de
  Activity, sesión preparada y respondida mediante Compose, pausa, reanudación,
  resultados y conciliación. La recuperación entre procesos confirma Core
  inaccesible antes de planificar/responder y conserva el UUID al reconectar.
- Administración mediante Compose: crear/editar/borrar grupo, mover un curso,
  descargar sus deltas y olvidar el token admin al recrear la Activity.
- Markdown nativo offline: español, negrita, listas, código, tabla y matemáticas
  inline/bloque en oscuro. Se esperó la carga de ambos drawables y se revisó la
  [captura del emulador](test-results/markdown-dark.png).

La [matriz de equivalencia](PARITY.md) enlaza cada flujo y módulo web con su port.

## Fallos encontrados y corregidos

La comprobación conjunta detectó un GET sobre una conexión keep-alive cerrada por
Core. Una prueba aislada lo reprodujo esperando siete segundos; ahora el GET
interrumpido se repite una sola vez. POST/PUT/DELETE administrativos no se repiten
automáticamente; las reseñas conservan el mecanismo idempotente de outbox.
La regresión nativa y la batería conjunta final pasan.

La prueba admin también asumía que el primer curso visible siempre era el mismo.
La réplica usa reemplazos de registros; se estabilizó el orden visible por ID y
la prueba identifica el curso mediante su filtro, esperando a que termine cada
escritura. El CRUD completo pasa en la ejecución conjunta.

Otros defectos corregidos durante la implementación: carrera al cambiar de Core
mientras se guarda una respuesta, reimportación que podía reactivar conflictos,
precisión decimal de pesos, pregunta retirada durante el repaso, reloj al rotar,
color de fórmulas en oscuro y reutilización del renderer matemático.

El primer entorno sin KVM no completó la instrumentación. Tras reanudar se
utilizó KVM; la instalación y las pruebas Android finales sí están acreditadas.

## Límites y validaciones pendientes

No había teléfono físico conectado. No se acreditan pruebas físicas, TalkBack
manual ni comportamiento de batería de fabricantes. Queda revisión manual de
pantallas/tablets particulares, certificados TLS propios, LAN/VPN y macros
matemáticas avanzadas de todo el banco; las muestras nativas y errores TLS de
cliente tienen pruebas automatizadas.

La PWA exporta reseñas y auditoría v1, no snapshots completos de sesiones activas,
catálogo ni preferencias. La migración de una sesión visual parcial requiere
terminarla en la PWA preservada. Android lo explica antes de importar.

WorkManager es best-effort: puede posponerse por Doze o batería. Usa sus permisos
normales de wake lock acotado y recepción de reinicio; no se incorpora un servicio
foreground ni wakelocks propios. Los permisos efectivos constan en
[apk-permissions.txt](test-results/apk-permissions.txt).

No se dispone de una clave personal de publicación: release queda sin firmar.
El APK debug sí está firmado e instalado. El calendario de varios días offline
sigue siendo provisional; ningún cliente modifica FSRS fuera del Core.
