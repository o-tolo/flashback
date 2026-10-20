# Integración Core–Mobile v1

## Fuentes inspeccionadas

Se leyó íntegramente el plan, `CORE_MOBILE_API.md`, OpenAPI efectivo, ejemplos HTTP,
fixtures `planning_v1.json`, servicios `planning.py`/`mobile_sync.py`, DTO móviles,
routers de sync/planificación/reseñas/estadísticas y `FINALIZACION_CORE.md`.
El código vigente prevalece sobre ejemplos ilustrativos. No se cambió Core.

Discrepancias resueltas al integrar:

- Las rutas del Core no llevan `/api`: el proxy lo elimina.
- El Core no configura CORS y autentica OPTIONS; una IP distinta por sí sola no
  permite conectar desde el navegador. El despliegue normal comparte origen.
- La identidad de registro es string, mientras grupos/cursos llevan `data.id`
  numérico. Las claves locales usan `record.entity` y `record.id`.
- Las páginas finales incluyen ambos cursores. Para pasar de bootstrap a cambios
  se usa `changes_cursor`; para continuar deltas, `next_cursor`.
- `new_answered_today` cuenta la primera reseña histórica de cada pregunta en
  ese día; `reviews_today` cuenta presentaciones, no preguntas distintas ni minutos.

## Compatibilidad y autenticación

`protocol_version=1`, `selection_version=weighted-finish-v1`,
`scheduler_version=bitacora-fsrs-5-v1`, `offline_rescheduling=false`. Se valida el
conjunto de parámetros y el formato crítico de cada página antes de escribir.
Las revisiones y IDs numéricos deben caber en enteros seguros; la aritmética del
reparto sí usa BigInt para índices y pesos grandes.

Cabecera `X-Device-Token`. Roles review y admin permiten repaso/sync/estadísticas.
Solo admin permite las escrituras de organización. No hay login, emisión de
tokens, refresh ni OAuth. El token admin no se persiste ni se incluye en outbox.

## Endpoints consumidos

| Método y ruta Core | Uso |
| --- | --- |
| GET /stats/overview | prueba autenticada al conectar y snapshot canónico |
| GET /stats/streak | racha y meta confirmadas |
| GET /sync/bootstrap?limit=100[&cursor=...] | descarga recuperable por generación |
| GET /sync/changes?limit=100&cursor=... | deltas hasta `has_more=false` |
| POST /reviews | lotes exactos de 1–500 payloads originales |
| GET /review-groups | lectura de grupos en contrato y herramientas de integración |
| POST /review-groups | crear grupo con admin temporal |
| PUT /review-groups/{id} | renombrar, cambiar peso y activar/desactivar |
| DELETE /review-groups/{id}?reassign_to={id} | borrar con reasignación explícita |
| PUT /courses/{slug}/review-group | asignar curso a grupo |
| GET /questions/due | diagnóstico y prueba de paridad; no dependencia de las sesiones |

La UI obtiene normalmente cursos y grupos de la réplica. No requiere `/health`
para autorizar ni usa APIs del worker. La creación de cursos y preguntas sigue
siendo responsabilidad de Core y su flujo de ingestión.

Ejemplo de cuerpo exacto verificado por HTTP contra Core real aislado:

```json
{"reviews":[{"id":"87654321-4321-8765-4321-876543218765","question_id":"12345678-1234-5678-1234-567812345678","correct":true,"elapsed_ms":6000,"reviewed_at":"2026-03-29T12:00:00.000Z"}]}
```

Los UUID anteriores ilustran el formato; cada ejecución genera su UUID real.
El runner conserva y reenvía el payload efectivamente aceptado, y comprueba
`duplicate`, estado FSRS y contadores sin duplicación. Los ejemplos originales
del Core están en `../../core-module/docs/test-results/mobile-api-examples.json`.

## Recuperación y errores

| Resultado | Tratamiento |
| --- | --- |
| applied / duplicate, ACK | retirar outbox, archivar; conciliar deltas antes de desbloquear selección |
| unknown_question, ACK | archivar rechazo visible; no contar como repaso en Core |
| conflict, sin ACK | conservar inmutable en needs_attention; exportación o archivo explícito |
| 400 invalid_cursor/cursor_required, 410 cursor_obsolete | nuevo staging conservando réplica activa, respuestas y sesiones |
| 401 / 403 | pausar automático y revisar token/permisos; conservar datos |
| 409 scheduler_version_unavailable | pausar automático; reparar Core y reintentar expresamente |
| 422 | conservar payload original, marcar entradas afectadas; comprobar reloj/contrato |
| 503 / timeout / red / ACK perdido | conservar y reenviar mismos UUID con backoff |
| versión/DTO incompatibles | detener aplicación de páginas, conservar material y ofrecer exportación |

Para 422 con índices de validación, solo las entradas identificadas requieren
atención; las demás regresan a pending para la siguiente ronda explícita. Si el
Core no identifica entradas, se marca todo el lote para evitar reintentos ciegos.
No se cambia silenciosamente el UUID, el instante ni la duración.

`legacy_before_checkpoint` indica que el Core preserva un estado heredado que no
puede reproducirse desde esa fecha. `uuid_payload_mismatch` señala otro contenido
para el mismo UUID. El archivo local conserva evidencia; no fuerza una aceptación
remota ni reescribe el historial. La exportación nunca se sube automáticamente.

## Paridad y estadística

Vitest importa todos los fixtures canónicos originales, sin copiar esperados.
La prueba HTTP compara orden de UUID, cuotas y presupuestos entre `planSession`
y `/questions/due` con fecha fija y mismo catálogo. Las opciones pueden variar;
solo se comparan por snapshot cuando se comprueba reanudación local.

El Core confirma revisiones por fecha original UTC. La PWA usa `user_timezone`
para el día de presupuesto y no reutiliza la fecha de snapshot tras medianoche.
Con varios dispositivos offline no puede prometer cupos ni planificación exactos.
Racha, cobertura y preguntas distintas proceden de `/stats/*`, con su timestamp;
los resultados de sesión son locales hasta recibir ACK y deltas.
