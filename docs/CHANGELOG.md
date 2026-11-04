# Registro de cambios

Una entrada por hito ejecutado (las nuevas arriba). Cada entrada lista las
decisiones tomadas, los elementos *Propuesto* convertidos en *Decidido* por la
ejecución y las dependencias nuevas con su justificación.

## H0 — Línea base, limpieza y renombrado (2026-11-04)

**Hecho**
- Renombrado del producto: `bitacora` → `flashback` (paquete Python `flashback_core`, base `flashback.db`, `es.flashback.mobile`, `FlashbackViewModel`, `FlashbackDatabase`, versión de planificador `flashback-fsrs-5-v1`, workflow de Android).
- Estructura del repositorio: `core/`, `app/`, `fixtures/demo-ia/`, `docs/` (`worker/` llega en H1).
- Retirado: `core/~/`, `ReviewReplayBase` y el conflicto `legacy_before_checkpoint`, migraciones 0001–0007 (sustituidas por una única `0001`), `docs/test-results/`, especificaciones antiguas, PWA (`PwaBackup`, paridad, migración), administración dentro de la app, `SESSION_GOAL_MINUTES`, edición manual de preguntas, sincronización inversa Markdown → preguntas, muestreo de jueces y descarte por banda de similitud (solo queda el descarte por igualdad exacta tras normalizar), tipos de material `exercise`/`exam`, resúmenes y scratchpad como artefactos (`GeneratedArtifact`; el diario llega en H1).
- Migración inicial única `0001` (DDL congelado en `0001_initial.sql` + tablas `vec0` + triggers de sync).
- Pruebas: se borran las del prototipo que cubrían lo retirado; se conservan reviews/replay/FSRS, planificación, sync móvil, estadísticas y autenticación; nueva prueba de actualización desde vacío y de humo H0 (subida y troceo de `fixtures/demo-ia`).

**Decisiones tomadas (Propuesto → a confirmar)**
- La carpeta raíz del repositorio local sigue llamándose `do-not-forget` (el remoto de GitHub no se renombra); la estructura interna sí es la de `flashback/`.
- `qwen36-turboquant-docker/` queda **fuera** del repositorio por indicación del usuario (el plan decía integrarla como `deploy/llm/`); H1 la adapta in situ y documenta el cambio.
- Los defectos 1–8 de la lista de revisión se corrigen en sus hitos (H1/H2/H4/H5/H6), no en H0, porque dependen de ellos.

**Dependencias nuevas:** ninguna.
