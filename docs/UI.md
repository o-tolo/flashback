# Interfaz web del Core

La interfaz está en `/ui/`. HTMX funciona sobre una página HTML normal: algunos elementos piden un fragmento HTML al servidor y lo sustituyen en su sitio. La cola y el seguimiento del constructor se actualizan cada cinco segundos. HTMX y KaTeX se sirven desde el Core, sin CDN.

El acceso en `/ui/login` requiere un token con rol `admin` de `devices.conf`. Se conserva en una cookie HttpOnly y SameSite=Strict con la duración de `UI_SESSION_HOURS`; `UI_COOKIE_SECURE=true` activa Secure para HTTPS. Cada petición comprueba el rol actual y los formularios llevan protección CSRF. La generación tras ingerir es automática salvo con `GENERATION_REQUIRE_CONFIRMATION=true`; en ese caso se lanza desde Generación. Se cierra la sesión con «Salir».

- `/ui/courses`: asignaturas, alta y acceso al detalle.
- `/ui/courses/{slug}`: resumen, diario, cambio de nombre y subida de Markdown o texto.
- `/ui/documents/{id}`: lint, fragmentos, vectorización y reingesta.
- `/ui/builds`: construcciones de todas las asignaturas, con filtro; `/ui/courses/{slug}/builds/new` prepara una construcción y `/ui/builds/{id}` muestra progreso, edición y aprobación del esquema e informe.
- `/ui/generation`: generación por documento, sección o fragmento.
- `/ui/queue`: compuerta, actividad, historial y reintentos; `/ui/queue/partial` actualiza la actividad.
- `/ui/questions` y `/ui/questions/{id}`: consulta y filtros de preguntas.

La ETA usa la mediana de duraciones históricas por tipo. Para el trabajo en curso, el tiempo transcurrido se mide desde que la pantalla observa por primera vez la reserva, porque el Core no guarda su hora de inicio; por ello es una estimación aproximada.

### Fuentes

La navegación «Fuentes» reúne los originales de las asignaturas. Permite subir uno o varios archivos Markdown, texto o PDF con capa de texto, asignarles el rol base o referencia y revisar tamaño, hash, extractor, unidades y avisos. El detalle muestra las unidades y permite eliminar la fuente con confirmación; el original se archiva. La subida no crea apuntes: el constructor selecciona las fuentes extraídas y propone un modo. El rol se fija al subir la fuente.

### Constructor

La estructura automática conserva la de una única fuente base y es libre con varias. La propuesta de modo se actualiza al seleccionar fuentes; puede forzarse otro modo. La integración requiere un apunte generado y fuentes nuevas; actualiza el apunte existente y puede afectar a sus preguntas. En `outline_ready` se pueden editar títulos y objetivos, asignar unidades a temas o descartarlas con motivo antes de aprobar. Las cifras por paso cuentan los trabajos ya creados; los pasos de lint y cierre pueden ejecutarse sin trabajo propio. La ETA suma las medianas históricas por tipo de los trabajos pendientes conocidos, no de pasos futuros. El informe presenta los datos disponibles del servicio, el tiempo real y la estimación del plan por 100 páginas. «Mejorar con IA» en un apunte con lint de aviso o error crea una síntesis con estructura preservada; si no tiene fuente base registrada, se crea a partir del Markdown actual.
