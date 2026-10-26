# Equivalencia funcional PWA → Android

La migración utiliza como especificación `Plan-migracion-Bitacora-Android-Kotlin.md`
y el código real de los dos módulos. Las implementaciones fuente de la PWA están
en `app-module-web-legacy/src`. El Core no se ha modificado para adaptar Android.
El manifiesto [legacy-preservation.json](legacy-preservation.json) acredita los
79 archivos web seguidos por Git, conservados byte a byte frente a `HEAD`.
También se mantienen los archivos locales previamente presentes, incluido el ZIP.

## Flujos de producto

| Flujo web | Implementación nativa | Equivalencia / adaptación |
| --- | --- | --- |
| Conectar | `ui/BitacoraApp.kt::Connect`, `Repository.connect` | URL absoluta, prueba autenticada, token cifrado; vinculación explícita al cambiar ruta/Core |
| Inicio | `Home` | Repaso diario, presupuesto provisional, racha/estadísticas canónicas, catálogo local y continuar sesión |
| Preparar | `Prepare`, `Repository.plan/createSession` | Diario/manual, filtros intersectados, grupos deshabilitados solo manual, cuotas, límite 500 y snapshot previo |
| Repasar | `Study`, `BitacoraViewModel`, `VisibleTimer` | MCQ persistida, feedback/expli­cación, tiempo visible, doble toque, pausa/reanudación, Back y retirada de pregunta |
| Resultados/historial | `Results` | Aciertos/fallos/tiempo local, sesiones completas o pausadas y estado individual de ACK/conciliación |
| Biblioteca | `ManagementScreens.kt::Library` | Búsqueda de cursos/etiquetas offline, grupos/pesos/habilitación; crear/editar/borrar/reasignar con admin en memoria |
| Sincronización | `Synchronization`, `SyncCoordinator` | Fase, páginas, staging recuperable, pendientes/ACK/rechazos/conflictos, reintento manual y archivo explícito |
| Ajustes | `SettingsScreen`, DataStore/Keystore | Tema claro/oscuro/sistema, fuente del sistema, tamaño/filtros, conexión, reset conservador, borrado confirmado y versión |
| Exportación | `PwaBackup.export` + SAF | JSON v1 sin tokens, UUID/fechas/payload originales, pendientes y auditoría |
| Importación | `PwaBackup.parse/import` + SAF | Función nueva Android: validar, resumir, vincular Core, importar atómicamente y evitar reactivar conflictos |
| Markdown/KaTeX | `Markdown.kt`, Markwon/JLatexMath | Texto, listas, tablas, código, enlaces externos seguros, fórmulas inline/bloque offline, sin WebView |
| Instalación/actualización PWA | APK/Gradle/Room | `adb install -r`, firma estable, esquema v1 exportado; sin navegador/service worker |

No se exige equivalencia píxel a píxel con CSS. La navegación usa barra inferior
en móvil y rail en anchos de al menos 840 dp. Los controles Material respetan
objetivos táctiles y semántica de selección; errores/feedback tienen anuncios
de estado. La preferencia de movimiento reducido elimina el fundido de navegación.

## Correspondencia de módulos e invariantes

| Fuente web / Core | Destino Kotlin | Prueba |
| --- | --- | --- |
| `api/client.ts`, `dto.ts`, `mobile_dto.py` | `data/remote/CoreApi.kt`, `Protocol.kt` | `HttpTest`, `DomainTest`, `RealCoreTest` |
| `db/database.ts`, `replica.ts` | `data/local/Database.kt`, `SyncCoordinator` | Rollback de registro/cursor, staging, revisión/tombstone, esquema Room |
| `db/repository.ts` | `Repository`, `PwaBackup`, `Preferences` | Vinculación de Core, filtros, reset y exportación/importación |
| `sync/coordinator.ts`, `outbox.ts`, `lock.ts` | `SyncCoordinator`, `SyncWorker`, mutex compartido | UUID perdido/duplicate, outcomes reordenados/incompletos, 500+1, estados HTTP, dos emisores y cursor obsoleto |
| `planning/index.ts`, Core `planning_v1.json` | `domain/Planning.kt` | Fixtures genuinos weighted/slots/selección; 99:1, decimales, posiciones grandes, alternancia y agotamiento |
| `budgets.ts` | `effectiveUsage` | Preguntas nuevas únicas, servidor/día y ACK conciliado sin doble gasto |
| `mcq.ts` | `Mcq` | Normalización NFKC/Unicode, unicidad y IDs de opciones |
| `sessions/service.ts`, `timer.ts` | `Repository.answer/advance/timer`, `VisibleTimer` | Respuesta+snapshot atómicos, fallo de disco, doble respuesta, retirada, reloj visible |
| Core `fsrs_v1.json` | `Planning.retrievability` | Solo curva de ordenación; ningún cálculo local de fechas o actualización FSRS |

## Diferencias deliberadas y límites

- Se conserva la PWA completa como vía de exportación y reversión. No se borran
  IndexedDB ni datos del Core.
- La PWA v1 exporta reseñas y auditoría; no permite trasladar una sesión visual
  parcial, preferencias ni historial completo de sesiones. Android lo explica
  antes de importar. No se ha prometido un exportador v2 inexistente.
- Android añade Keystore, SAF y WorkManager. La ejecución en segundo plano puede
  posponerse; tras force-stop, el usuario debe volver a abrir la app.
- HTTP de debug queda limitado a loopback/emulador y consentimiento explícito;
  LAN/VPN usa HTTPS o una excepción debug compilada para un host concreto.
- Markdown conserva el conjunto funcional utilizado, pero JLatexMath y KaTeX no
  son motores idénticos. Las extensiones de HTML/enlaces/imágenes no se ejecutan;
  una macro matemática no soportada requiere revisar su representación visual.
- Se conservan los límites de enteros seguros y la normalización MCQ de la PWA,
  incluidas sus diferencias Unicode excepcionales respecto a Python `casefold`.
- Los archivados/rechazos se conservan sin convertirlos en éxitos remotos.
  Reconstruir catálogo nunca elimina outbox ni sesiones.
- La firma release personal, pruebas en teléfono físico, TalkBack manual y la
  revisión visual de fórmulas complejas requieren el entorno correspondiente.
  El estado real de verificación consta en [TESTING.md](TESTING.md).
