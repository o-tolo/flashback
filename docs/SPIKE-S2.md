# Spike S2: extracción de PDF

## Estado y alcance

**Decisión: `pdfplumber` 0.11 (MIT).** La limpieza determinista de H5 (cabeceras y pies repetidos, guiones de fin de línea, párrafos partidos por salto de página, niveles de encabezado por tamaño de letra, tablas por geometría) se apoya en la geometría que expone pdfplumber y deja el PDF sintético en 6/6. `pymupdf4llm` 2.1 (PyMuPDF, **AGPL**; obligación a considerar si el sistema llegara a distribuirse) se evaluó con el mismo corpus y las mismas comprobaciones: conserva cabeceras y pies, no une las palabras partidas ni los párrafos entre páginas y marca los encabezados en negrita en lugar de por nivel (2/6; la tabla sale bien pero con el texto duplicado fuera de ella). Con la misma limpieza posterior habría quedado cerca, pero sin ventaja que compense la licencia. Si el usuario no está de acuerdo tras probar sus PDF reales, el extractor cambia sin tocar el resto (interfaz `Extractor`, C5).

Se generaron con ReportLab un PDF de texto de tres páginas y otro formado únicamente por una imagen. El primero incluye cabecera y pie repetidos con números de página, palabra partida con guion, dos párrafos que cruzan páginas, encabezados de dos tamaños y una tabla de cuadrícula. Son PDF **sintéticos**, no una muestra representativa de documentos reales. El generador reproducible está en `core/tests/test_sources_h5.py` (`synthetic_pdf`).

## Observaciones en el PDF sintético

Cada columna vale 1 si supera la comprobación concreta de la prueba, 0 si no y «—» si no se pudo evaluar. Las dos primeras filas son salida bruta, mientras la tercera incluye la limpieza propia de H5; no son una comparación justa de bibliotecas terminadas.

| Salida | Orden | Tabla Markdown | Cabecera/pie | Guion | Niveles | Párrafos entre páginas | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| pdfplumber 0.11.7, texto bruto | 1 | 0 | 0 | 0 | 0 | 0 | 1/6 |
| PyMuPDF 1.26.5, texto bruto | 1 | 0 | 0 | 0 | 0 | 0 | 1/6 |
| pdfplumber con limpieza H5 | 1 | 1 | 1 | 1 | 1 | 1 | 6/6 |
| pymupdf4llm 2.1, salida de la biblioteca | 1 | 1 | 0 | 0 | 0 | 0 | 2/6 |

El PDF de imagen se rechazó con `no_text_layer`. El detector de tablas depende de su geometría; columnas, tablas sin líneas, tipografía irregular, ecuaciones y cabeceras no uniformes pueden alterar el resultado. Las heurísticas de encabezados, corte de palabra y unión entre páginas pueden confundirse; no sustituyen la revisión del contenido.

El usuario debe repetir la comprobación con **al menos tres PDF reales suyos**, revisar orden de lectura, tablas, encabezados y guiones y decidir si el extractor elegido es adecuado antes de confiarle la conversión de su biblioteca.
