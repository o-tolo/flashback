# Interfaz web del Core

La interfaz está en `/ui/`. HTMX funciona sobre una página HTML normal: algunos elementos piden un fragmento HTML al servidor y lo sustituyen en su sitio. La cola y el seguimiento del constructor se actualizan cada cinco segundos. HTMX y KaTeX se sirven desde el Core, sin CDN.

El acceso en `/ui/login` requiere un token con rol `admin` de `devices.conf`. Se conserva en una cookie HttpOnly y SameSite=Strict con la duración de `UI_SESSION_HOURS`; `UI_COOKIE_SECURE=true` activa Secure para HTTPS. Cada petición comprueba el rol actual y los formularios llevan protección CSRF. La generación tras ingerir es automática salvo con `GENERATION_REQUIRE_CONFIRMATION=true`; en ese caso se lanza desde Generación. Se cierra la sesión con «Salir».

- `/ui/` (Inicio): panel guiado con avisos (Worker desconectado, cola pausada con trabajos, apuntes con errores de formato, copias atrasadas), los cuatro pasos del flujo y, por asignatura, el siguiente paso recomendado. `/ui/help`: guía y glosario (Worker, compuerta, fragmento, verificación…).
- `/ui/courses`: asignaturas, alta y acceso al detalle.
- `/ui/courses/{slug}`: resumen, diario, cambio de nombre y subida de Markdown o texto.
  - «Administrar asignatura» incluye **Eliminar la asignatura y todo su contenido** (`POST /ui/courses/{slug}/purge`): borra documentos, preguntas, repasos, trabajos y diario. Exige escribir el identificador de la asignatura, toma antes una copia de la base (`backups/db/`), archiva la carpeta en `archive/courses/<slug>-<uuid>/` con los repasos retirados del diario (`reviews-removed.jsonl`) y deja bajas de réplica para que el móvil olvide el curso. Para una asignatura vacía sigue existiendo «Eliminar asignatura vacía».
- `/ui/documents/{id}`: lint, fragmentos, vectorización y reingesta.
- `/ui/builds`: construcciones de todas las asignaturas, con filtro; `/ui/courses/{slug}/builds/new` prepara una construcción y `/ui/builds/{id}` muestra progreso, edición y aprobación del esquema e informe.
- `/ui/generation`: generación por documento, sección o fragmento.
- `/ui/queue`: compuerta, actividad, historial y reintentos; `/ui/queue/partial` actualiza la actividad.
- `/ui/questions` y `/ui/questions/{id}`: consulta y filtros de preguntas.
- `/ui/verification`: marcas pendientes y resultados recientes, preguntas retiradas y calidad por modelo y plantilla. «Revisar marcadas ahora» crea un lote con las marcas elegibles, incluso por debajo de `FLAG_BATCH_SIZE`. El backend mostrado corresponde a la última ejecución del revisor; la configuración actual vive en el Worker. Codex envía el contenido de los fragmentos a un servicio externo.
- `/ui/graph`: salud del grafo de conceptos, de solo lectura (`graph stats` en el CLI y `GET /admin/graph` en JSON). Resume los conceptos por estado, su forma (hojas, concentradores, profundidad, raíces sin prerrequisito), el origen del conocimiento y la etiqueta «estate atento», los veredictos del juez de duplicados, las preguntas bloqueadas por un prerrequisito sin acertar, las atascadas, los trabajos abiertos o fallidos y el coste en tokens por tipo de trabajo y por fuente. Muestra avisos cuando algo requiere atención (preguntas atascadas, trabajos fallidos, conceptos sin padre, definiciones pendientes). Ver [GRAFO.md](GRAFO.md).
- `/ui/stats`: cobertura de fragmentos vigentes por asignatura, repasos diarios de los últimos 30 días en la zona horaria configurada, recuperabilidad media FSRS actual, tasa de aciertos y preguntas difíciles con al menos tres repasos en ese periodo.

En el panel de calidad, las tasas sin datos suficientes aparecen como «Sin datos». El porcentaje de marcas con razón se calcula sobre las marcas revisadas y es la señal de calidad más fiable; las preguntas importadas sin ejecución de generación no aparecen en el desglose por modelo y plantilla.

La ETA usa la mediana de duraciones históricas por tipo. Para el trabajo en curso, el tiempo transcurrido se mide desde que la pantalla observa por primera vez la reserva, porque el Core no guarda su hora de inicio; por ello es una estimación aproximada.

### Fuentes

La navegación «Fuentes» reúne los originales de las asignaturas. Permite subir uno o varios archivos Markdown, texto o PDF con capa de texto, asignarles el rol base o referencia y revisar tamaño, hash, extractor, unidades y avisos. El detalle muestra las unidades y permite eliminar la fuente con confirmación; el original se archiva. La subida no crea apuntes: el constructor selecciona las fuentes extraídas y propone un modo. El rol se fija al subir la fuente.

### Constructor

La estructura automática conserva la de una única fuente base y es libre con varias. La propuesta de modo se actualiza al seleccionar fuentes; puede forzarse otro modo. La integración requiere un apunte generado y fuentes nuevas; actualiza el apunte existente y puede afectar a sus preguntas. En `outline_ready` se pueden editar títulos y objetivos, asignar unidades a temas o descartarlas con motivo antes de aprobar. Las cifras por paso cuentan los trabajos ya creados; los pasos de lint y cierre pueden ejecutarse sin trabajo propio. La ETA suma las medianas históricas por tipo de los trabajos pendientes conocidos, no de pasos futuros. El informe presenta los datos disponibles del servicio, el tiempo real y la estimación del plan por 100 páginas. «Mejorar con IA» en un apunte con lint de aviso o error crea una síntesis con estructura preservada; si no tiene fuente base registrada, se crea a partir del Markdown actual.

## Ajustes y copias

`/ui/settings` muestra configuración efectiva de solo lectura, dispositivos con token enmascarado, versiones y antigüedad de las últimas copias. Una copia inexistente o más antigua que `BACKUP_STALE_WARN_H` muestra un aviso. «Copia ahora» crea una instantánea SQLite y un volcado de preguntas y requiere la sesión administrativa y CSRF. Las copias viven bajo DATA_DIR; la recuperación y sus límites se describen en [BACKUP.md](BACKUP.md).


## Convenciones de la interfaz (revisión de usabilidad, 2026-11-06)

- Los estados internos se muestran en español llano (`labels.py`): «En espera/En curso/Hecho/Fallido/Cancelado», «Pendiente de verificar/Activa/…», «Con errores» en lugar de `error`, etc. Los identificadores originales siguen en la API y en el atributo `title` de los elementos.
- La cabecera muestra en todas las pantallas un indicador del sistema (Worker conectado, compuerta, trabajos en espera) que enlaza a la cola.
- Navegación: Inicio, Asignaturas, Preguntas, Estadísticas, Grafo, «Trabajo de la IA» (generar, cola, verificación, constructor, fuentes), Ayuda, Ajustes.
- Cada pantalla de proceso lleva un texto de qué es y qué hacer, y un bloque plegable de ayuda.
- El informe de lint del apunte se agrupa por regla con una explicación y una acción sugerida (`LINT_RULES` en `labels.py`).
