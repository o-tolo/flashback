# Guía de Bitácora Mobile

## Conectar y descargar

Abre Bitácora y entra en **Conectar a mi Core**. Usa la URL `/api` si tu servidor
sirve la aplicación y el Core mediante el proxy recomendado. Introduce el token
review que hayas configurado en el Core. La aplicación comprueba autorización con
una petición real y descarga el catálogo. Si falla, corrige la conexión y
reintenta: las páginas confirmadas permiten continuar la descarga.

Con un catálogo anterior puedes estudiar mientras una nueva descarga se recupera.
El material nuevo aparece solo cuando termina y se concilian los cambios. Después
de la primera visita y descarga, el shell y las preguntas funcionan sin Core ni GPU.

Usa HTTPS fuera de localhost. Si conectas desde otra red, necesitas un origen
alcanzable y un certificado válido; la app no sortea restricciones del navegador.
El token review queda guardado en el navegador. Quien pueda ejecutar JavaScript
en este origen o usar tu perfil puede acceder a él. Evita perfiles compartidos.

## Repasar

**Repaso diario** reparte preguntas entre grupos habilitados según sus pesos,
con vencidas antes que nuevas y respetando los presupuestos descargados. Elige
una sesión corta o todas las disponibles dentro del límite de 500 por sesión.
La cifra disponible describe el último estado conocido; no garantiza material
actualizado si llevas tiempo sin sincronizar.

**Repaso por asignaturas** permite seleccionar varios grupos o cursos, incluidos
grupos deshabilitados en diario. Si marcas ambos filtros se aplica su intersección.
Tampoco ignora los presupuestos diarios. Una sesión existente se retoma antes de
crear otra, para conservar su orden y sus opciones.

Elige una opción y pulsa **Confirmar respuesta**. Solo después de guardarla verás
la corrección y explicación. No puedes modificarla. Pulsa **Siguiente** para
continuar. Si falta espacio, la app no avanza: libera espacio y reintenta la misma
pregunta. **Guardar y salir** permite retomar desde Inicio. Una recarga conserva
opciones, selección, feedback y UUID.

Atajos cuando el foco no está sobre otro control: números para elegir opción,
Enter o Espacio para confirmar/continuar, Escape para guardar y salir. También
puedes usar Tab, flechas en opciones y los botones accesibles del navegador.
El tiempo cuenta solo mientras la pregunta está visible y la pestaña tiene foco.
Una pregunta retirada por el Core se omite; una respuesta anterior no se borra.

## Resultados y confirmación

Los resultados de sesión muestran aciertos, errores y tiempo local efectivo.
Una corrección local no implica que Core haya actualizado FSRS o racha. El contador
de pendientes indica cuántas reseñas esperan confirmación. El historial permite
consultar sesiones recientes o retomar una pausada.

La app intenta sincronizar al abrir, recuperar foco/red y después de responder.
También puedes pulsar **Sincronizar ahora**. Envía primero respuestas y después
descarga cambios. No promete envíos si el navegador o la aplicación están cerrados.
Las preguntas respondidas no se repiten hasta recibir confirmación y conciliar
el estado del Core. No se calculan fechas nuevas de repaso offline.

Los datos de racha, meta y cobertura muestran su fecha de cálculo. Los presupuestos
pueden ser provisionales con respuestas locales o tras un cambio de día offline.
El estado del Core puede haber cambiado desde la última conciliación.

## Organizar asignaturas y grupos

En **Asignaturas** puedes buscar nombres o etiquetas y consultar preguntas locales,
grupo, pesos y activación. Las etiquetas son independientes de los grupos: cada
curso pertenece a un solo grupo.

Para editar, introduce explícitamente un token admin temporal en esa pantalla.
Puedes crear o renombrar grupos, cambiar su peso, deshabilitar el repaso diario,
reasignar asignaturas y borrar un grupo eligiendo otro como destino. General no
se elimina. El Core valida permisos y restricciones; los cambios llegan mediante
deltas. Estas acciones requieren conexión.

Al salir de la pantalla, el token admin se olvida. El review guardado no cambia.
La app no administra archivos, workers ni generación de preguntas.

## Errores, conflictos y respaldo

En **Sincronización** encontrarás cada entrada pendiente, su UUID y su motivo.
Un fallo de red, 503 o ACK perdido conserva el payload y reintenta con el mismo
UUID. Core reconoce las repeticiones para evitar duplicar historial.

401 exige revisar el token; 403 indica permisos insuficientes. Una incompatibilidad
del scheduler requiere reparar Core y reintentar. Un 422 puede indicar reloj
incorrecto o datos rechazados. Comprueba la hora del dispositivo y del servidor.
Nunca cambies el UUID o la fecha original para forzar la aceptación.

Un conflicto `legacy_before_checkpoint` necesita revisar el historial heredado
del Core. `uuid_payload_mismatch` indica contenido diferente para ese UUID. Puedes
exportar el JSON y archivar explícitamente la entrada sin volver a enviarla.
Archivar no registra el repaso en Core. `unknown_question` es rechazo definitivo,
visible en el historial y nunca presentado como repaso confirmado.
Tras archivar y completar otra conciliación, la pregunta vuelve a poder elegirse
según el estado canónico. La respuesta archivada conserva su payload original y
solo cuenta provisionalmente en el presupuesto local de su día.

**Exportar respuestas pendientes y conflictos** descarga un archivo local con
UUID, fechas y contenido original, sin tokens. Consérvalo antes de borrar datos.
La app no lo envía automáticamente a ningún servidor. La exportación es evidencia
y respaldo: esta versión no ofrece importación automática del archivo.

## Ajustes, instalación y recuperación

Elige tema claro, oscuro o sistema, reduce movimiento y consulta el almacenamiento.
Solicita almacenamiento persistente si tu navegador lo permite. La denegación
no impide estudiar. El navegador todavía puede eliminar datos: exporta pendientes.

**Restablecer solo catálogo** mantiene respuestas y sesiones; necesita descargar
un nuevo catálogo antes de iniciar otras sesiones. Para olvidar el token o cambiar
servidor debes resolver primero pendientes y conflictos. Revoca el token en el
Core si se ha expuesto: borrarlo aquí no lo revoca remotamente.

**Borrar respuestas no confirmadas** exige escribir `BORRAR RESPUESTAS`. La pérdida
es irreversible y esas respuestas no pueden reconstruirse desde Core si nunca
recibieron ACK. Exporta primero. Limpiar datos del navegador o desinstalar el
perfil también puede borrar IndexedDB.

Cuando aparezca una versión nueva, usa **Actualizar y reabrir**. La app bloquea
esa acción durante guardado o sincronización y conserva la base. Si una versión
incompatible impide sincronizar, exporta pendientes antes de realizar recuperaciones.
