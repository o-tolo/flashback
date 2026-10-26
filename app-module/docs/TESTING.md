# Pruebas reproducibles

## Comandos

```sh
./gradlew test
./gradlew lintDebug
./gradlew assembleDebug assembleRelease assembleDebugAndroidTest
./gradlew connectedAndroidTest
CORE_TEST_PYTHON=/ruta/al/python-del-core ./scripts/test-real-core.sh
```

`scripts/verify.sh` reúne pruebas JVM, Lint y compilación debug/instrumentación.
`RUN_DEVICE_TESTS=1` añade connected y `RUN_CORE_TESTS=1` añade la integración HTTP.
CI está en `.github/workflows/android.yml` y conserva APK/reportes como artifacts.

Usa un emulador o dispositivo de pruebas con instalación debug separada. Las
pruebas instrumentadas crean BD temporales; la configuración debug de conexión
puede cambiar durante la prueba. Nunca apuntes estas pruebas a tu Core personal.

## JVM y SQLite

`DomainTest` lee directamente los fixtures originales de
`core-module/tests/fixtures/planning_v1.json` y `fsrs_v1.json`: no mantiene copias
reescritas de sus esperados. Cubre streams racionales, slots, selección, DST,
precisión de fechas, MCQ, versiones y reloj. Añade el caso de decimal wire `1e23`
para evitar diferencias de representación de `Double` en Java.
El caso adicional 3:2:1 procede directamente de `weighted_group_at` del Core;
`scripts/generate-planning-fixtures.py` conserva su procedencia y el hash de la
fuente en `app/src/test/resources/core-weighted-3-2-1.json`. Incluye slots hasta
`10^80`; no se han sustituido los esperados de los fixtures canónicos existentes.

`RepositoryTest` ejecuta Room con SQLite nativo bajo Robolectric API 34. Inyecta
fallos mediante triggers SQLite para comprobar rollback real de outbox/snapshot y
registro/cursor. Cubre staging invisible/reanudable, ACK hasta delta final,
tombstones, cambios de servidor, presupuestos, importación idempotente y conflictos,
pérdida de ACK, conjuntos incompletos/desordenados, errores HTTP, lotes 500+1,
concurrencia de emisores y reconstrucción tras cursor obsoleto.

`HttpTest` usa Ktor MockEngine para cabeceras, redacción de errores, índices 422,
`Retry-After`, URL/TLS declarativa y páginas incompatibles. Las pruebas de ambas
variantes verifican que release rechaza HTTP incluso con la opción de debug.

## Core real aislado

Instala las dependencias de `core-module/docs/test-requirements.txt` y el propio
Core en un virtualenv de pruebas. Pasa su Python con `CORE_TEST_PYTHON`.
El runner HTTP reutiliza `app-module-web-legacy/scripts/isolated-core.py`: crea
`TemporaryDirectory`, sustituye `DATA_DIR`, migra y siembra 12 preguntas. No lee ni
escribe el `DATA_DIR` personal. El trap detiene el proceso y limpia su directorio.

`RealCoreTest` fija el reloj, descarga bootstrap/deltas, compara IDs ordenados con
`/questions/due`, aplica una reseña, repite el UUID como duplicate, comprueba conflicto
de payload y que reps aumenta una sola vez. También valida estadísticas y un
cambio admin de grupo recibido por delta. Se omite explícitamente sin el runner.

## Android real

`NativePersistenceTest` abre una BD Room en disco, confirma una respuesta, cierra y
reabre, compara snapshot/outbox y prueba un fallo de escritura. También verifica
que el ciphertext Keystore no contiene el token y se descifra al reabrir.
`NavigationTest` recorre pantallas Compose y recrea la Activity.
`StudyFlowTest` prepara una sesión desde la interfaz, responde con envío automático
pausado, rota la Activity, reanuda, termina y concilia desde el botón de sincronizar.
`AdminFlowTest` crea, edita y elimina un grupo, reasigna un curso y verifica que el
token admin se olvida al recrear la Activity. Ambos requieren `coreUrl`.
`IdleConnectionTest` deja vencer el keep-alive del Core y verifica que el siguiente
GET recupera la conexión. La regresión se reprodujo antes de aplicar el reintento
limitado; POST/PUT/DELETE no adquieren ese reintento automático.
`MarkdownRenderingTest` renderiza texto, listas, código, tabla y dos fórmulas
inline/bloque en tema oscuro. Espera los drawables y guarda una captura verificable.

`NativeCoreTest` requiere un Core desechable y argumento `coreUrl`:

```sh
CORE_TEST_PORT=18101 /ruta/python ./scripts/isolated-core.py
./gradlew connectedDebugAndroidTest -Pandroid.testInstrumentationRunnerArguments.coreUrl=http://10.0.2.2:18101
```

El runner Android utiliza el instante del arranque para sembrar datos. La prueba
descarga, responde sin enviar, reabre Room, concilia, retransmite el UUID y comprueba
que el estado remoto solo añade un repaso. Sin `coreUrl`, se omite explícitamente.

La prueba entre procesos usa una BD exclusiva, token Keystore y dos ejecuciones
de instrumentación separadas por `am force-stop`:

```sh
CORE_TEST_PYTHON=/ruta/python ./scripts/test-process-recovery.sh
```

El script arranca otro Core temporal, instala ambos APK, configura `adb reverse`,
guarda la respuesta, fuerza el cierre y reabre para conciliar y comprobar duplicate.
Antes de guardar, cambia la ruta del Core de prueba a un puerto loopback cerrado
y comprueba el fallo HTTP. Planifica y responde con Core inaccesible; después del
cierre forzado verifica el mismo servidor lógico, reconecta y concilia el UUID.
El runner comprueba directamente en la SQLite temporal del Core que existe una
sola reseña y un solo UUID tras la retransmisión, y retira el túnel adb al terminar.
Requiere un único dispositivo adb seleccionado (o `ANDROID_SERIAL`) y no modifica
datos de producción del servidor.

## Evidencias y comprobaciones manuales

Los XML y el resumen de ejecución de esta entrega están en `docs/test-results/`.
Consulta [VALIDATION_REPORT.md](VALIDATION_REPORT.md) para los resultados finales,
fallos del entorno y hash/ruta del APK. Los resultados de Gradle también quedan
en `app/build/reports/` y `app/build/test-results/`.

Pendientes de comprobación manual cuando haya teléfono: TalkBack, letra grande,
pantalla pequeña/tablet, tema oscuro, fórmulas reales complejas, fallo TLS con
certificado no confiable, USB/LAN/VPN y restricciones de batería del fabricante.
Una prueba Robolectric no acredita un teléfono físico ni una revisión visual.
