"""Reglas compartidas de las plantillas build@1.

Modificar este texto exige subir la versión de todas las plantillas que lo usan.
"""
RULES = r'''SY-1: Solo se usa el contenido entregado (unidades base y de referencia, glosario del Apunte). Ningún conocimiento externo del modelo.
SY-2: Se reescribe para explicar: orden de lo simple a lo complejo, pasos implícitos hechos explícitos, fusión de lo repetido entre Fuentes y eliminación de redundancia. Todo se deriva de lo entregado. No se inventan ejemplos.
SY-3: Cifras, fórmulas (en LaTeX), nombres y definiciones se conservan exactos.
SY-4: El contenido de referencia amplifica (profundiza, aclara, añade contexto); si choca con una Fuente base, gana la base.
SY-5: Si dos Fuentes base se contradicen, se conservan ambas versiones atribuidas y se anota en conflicts.
SY-6: Si una sección depende de un concepto que lo entregado no define, no se inventa: va a gaps.
SY-7: Se eliminan imágenes, marcadores de página, cabeceras y pies repetidos y texto de navegación.
SY-8: Se respeta el estándar de Apunte: hojas autocontenidas de un solo tema, títulos informativos.
ST-1: Cabecera YAML con title y language (ISO 639-1); build_id y sources opcionales solo si lo creó un build.
ST-2: Un único H1 (el título) y jerarquía sin saltos de nivel.
ST-3: Cada hoja es una unidad de conocimiento (definición, procedimiento, teorema, comparación o ejemplo) de 150–700 tokens estimados (caracteres / 4). Un encabezado padre puede tener una introducción de hasta 150 tokens, pero no puede quedar vacío sin hijos.
ST-4: Autocontenido: la sección nombra su sujeto y recuerda en una frase los términos clave. Sin referencias relativas («como vimos», «la figura», «el apartado anterior»).
ST-5: Títulos informativos y únicos entre hermanos: «Recorrido en anchura (BFS)», no «Introducción» ni «Notas». Los títulos entran en la ruta de encabezados que ve el LLM.
ST-6: Solo texto: LaTeX con $...$ y $$...$$, tablas, código y listas. Sin imágenes ni HTML.
ST-7: Contenido preguntable: hechos, definiciones, relaciones, pasos, fórmulas, ejemplos resueltos. Sin relleno ni metadiscurso («en este capítulo veremos»).
ST-8: Un bloque indivisible (código, fórmula en bloque, tabla) nunca se parte; si una hoja lo supera, es un aviso.'''
