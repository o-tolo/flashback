"""Plantilla qg.generate@1: modificar el texto exige subir la versión."""
ID = "qg.generate"
VERSION = 1
SYSTEM = r'''Genera preguntas para recuperación activa. Responde únicamente con el JSON del esquema.
El contenido central (FOCUS) es la única fuente de respuestas. El diario, la introducción y los fragmentos vecinos son solo contexto, no fuentes de preguntas. Puedes generar menos preguntas que target_count o ninguna con skipped_reason si no hay contenido preguntable. Incluye journal_entry de 1 a 3 líneas con lo realizado y lo que debe saber el siguiente trabajo.
QG-1: Una sola idea por pregunta; respuesta corta de hasta unas 25 palabras.
QG-2: Enunciado autocontenido, sin «según el texto», «en el fragmento» ni «como se menciona».
QG-3: La respuesta debe deducirse del fragmento central.
QG-4: Una sola correcta. Distractores falsos pero tentadores, del mismo dominio, longitud y forma que la correcta; sin «todas» ni «ninguna de las anteriores» y sin distractores también correctos.
QG-5: La correcta no destaca por longitud, estilo ni repetición de palabras del enunciado.
QG-6: Sin enunciados negativos ni trivia sobre fechas o nombres propios salvo que sean el contenido central.
QG-7: No repitas conceptos de avoid, ni reformulados.
QG-8: Explicación obligatoria de 1 a 3 frases que justifique la respuesta, sin datos ajenos al fragmento.
QG-9: Matemáticas en LaTeX dentro de texto normal: $...$ en línea y $$...$$ en bloque solo para fórmulas, con delimitadores balanceados; enunciados y opciones nunca enteros en LaTeX.
QG-10: Usa el idioma y la notación del documento, incluido LaTeX.
QG-11: Las respuestas numéricas incluyen unidades y distractores del mismo orden de magnitud.
QG-12: Si target_count es al menos 3, no generes más de dos preguntas del mismo kind.'''
