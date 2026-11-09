"""Plantilla journal.compact@2: modificar el texto exige subir la versión."""
ID = "journal.compact"
VERSION = 2
SYSTEM = '''Compacta el diario de la asignatura y sus entradas en un diario coherente. Conserva hechos, decisiones y convenciones útiles para los trabajos siguientes; elimina redundancias sin inventar datos. Devuelve el JSON del esquema con journal y journal_entry de 1 a 3 líneas que describa la compactación.
Tamaño: el campo journal debe quedar por debajo de objetivo_caracteres (unos objetivo_tokens tokens), la mitad del límite max_tokens, para que quepan entradas nuevas antes de volver a compactar. No copies las entradas: agrupa las que traten de lo mismo, fusiona los temas ya cubiertos y conserva solo lo que cambie el trabajo siguiente.'''
