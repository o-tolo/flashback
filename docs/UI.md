# Interfaz web del Core

La interfaz está en `/ui/`. HTMX funciona sobre una página HTML normal: algunos elementos piden un fragmento HTML al servidor y lo sustituyen en su sitio. La cola se actualiza cada cinco segundos. HTMX y KaTeX se sirven desde el Core, sin CDN.

El acceso en `/ui/login` requiere un token con rol `admin` de `devices.conf`. Se conserva en una cookie HttpOnly y SameSite=Strict con la duración de `UI_SESSION_HOURS`; `UI_COOKIE_SECURE=true` activa Secure para HTTPS. Cada petición comprueba el rol actual y los formularios llevan protección CSRF. La generación tras ingerir es automática salvo con `GENERATION_REQUIRE_CONFIRMATION=true`; en ese caso se lanza desde Generación. Se cierra la sesión con «Salir».

- `/ui/courses`: asignaturas, alta y acceso al detalle.
- `/ui/courses/{slug}`: resumen, diario, cambio de nombre y subida de Markdown o texto.
- `/ui/documents/{id}`: lint, fragmentos, vectorización y reingesta.
- `/ui/generation`: generación por documento, sección o fragmento.
- `/ui/queue`: compuerta, actividad, historial y reintentos; `/ui/queue/partial` actualiza la actividad.
- `/ui/questions` y `/ui/questions/{id}`: consulta y filtros de preguntas.

La ETA usa la mediana de duraciones históricas por tipo. Para el trabajo en curso, el tiempo transcurrido se mide desde que la pantalla observa por primera vez la reserva, porque el Core no guarda su hora de inicio; por ello es una estimación aproximada.

### Fuentes

La navegación «Fuentes» reúne los originales de las asignaturas. Permite subir uno o varios archivos Markdown, texto o PDF con capa de texto, asignarles el rol base o referencia y revisar tamaño, hash, extractor, unidades y avisos. El detalle muestra las unidades y permite eliminar la fuente con confirmación; el original se archiva. La subida no crea apuntes: esa construcción corresponde al hito H6.
