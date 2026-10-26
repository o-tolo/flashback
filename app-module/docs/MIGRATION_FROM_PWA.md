# Pasar de PWA a Android

La PWA original está preservada en `app-module-web-legacy/`, incluido su código,
pruebas y exportador. Android no puede leer IndexedDB del navegador. No copies
archivos internos de Chrome/Brave ni la SQLite del Core dentro de Room.

## A. Con Core accesible

1. Abre la PWA en su origen original. Termina la sesión parcial y sincroniza.
2. Comprueba que no quedan pendientes, conflictos ni rechazos sin revisar. Exporta
   el JSON como respaldo adicional antes de retirar la PWA.
3. Instala el APK y conecta al mismo Core con URL absoluta y token review.
4. Espera la descarga y conciliación completas. El historial y FSRS canónicos
   proceden del Core; prepara la siguiente sesión en Android.

Las preferencias y sesiones locales de la PWA no aparecen automáticamente en
Android. La exportación v1 no incluye catálogo ni snapshot completo de sesiones.
La sesión visual parcial se conserva en la PWA; termina allí antes de cambiar.

Para ejecutar la web preservada, desde la raíz usa `cd app-module-web-legacy`,
`npm ci` y `npm run dev`. Conserva el mismo origen/puerto del navegador que contiene
los datos. Un origen distinto tiene otra IndexedDB; abrir una copia vacía no
recupera los datos del origen anterior.

## B. Pendientes offline

1. En la PWA, abre **Sincronización** y exporta pendientes y conflictos.
2. Guarda el archivo `bitacora-review-backup-v1` y verifica que contiene `reviews`
   y `archived`. No edites UUID, payloads ni fechas.
3. Instala Android, verifica la conexión con el mismo Core y abre **Sincronizar**
   → **Importar respaldo PWA v1**. SAF permite elegir el archivo sin permisos
   generales de almacenamiento.
4. Revisa orígenes y resumen previo. Confirma que todos son la misma instalación
   del Core aunque cambie `/api`, localhost, IP o dominio. Si no puedes verificarlo,
   cancela la importación.
5. La app verifica una petición autenticada y después importa todo en una única
   transacción. Revisa el resumen posterior y pulsa **Sincronizar ahora**.

Se aceptan archivos de hasta 10 MiB y 20.000 entradas, con formato estricto sin
campos de credenciales, UUID/fechas/duración/orígenes válidos. La importación conserva
los payloads; `sending` se recupera como pending y `needs_attention` sigue bloqueado.
Reimportar el mismo UUID y payload es idempotente. Un UUID con payload distinto
aborta toda la importación. Los estados avanzan de pending a atención o terminal;
un respaldo posterior nunca reactiva un conflicto o rechazo.

Los archivados de la PWA no incluyen servidor, sesión ni `was_new`: se conservan
como auditoría bajo la vinculación explícita, sin reenviarlos ni inventar esos
datos. Los ACK ya conocidos localmente prevalecen. Si Core confirmó una reseña
después de exportar, reenviar su UUID idéntico obtiene `duplicate`.

## Recuperación, retirada y vuelta a la web

No retires la PWA hasta comprobar la conciliación de las reseñas y guardar el
archivo original. Los conflictos se pueden exportar y archivar localmente con
confirmación; archivar no representa un repaso confirmado en Core.

Android exporta pendientes y conflictos en el mismo formato v1, sin token. No es
un respaldo de catálogo, preferencias o historial completo de sesiones Android.
Antes de desinstalar, cambiar de dispositivo o borrar datos, exporta y verifica
el archivo. En el otro Android, reautentica, descarga catálogo e importa con
vinculación explícita al mismo Core.

Para volver a la PWA, sincroniza primero todas las respuestas Android y abre la
web preservada contra el mismo Core. La PWA original no dispone de importador:
conserva el APK y la exportación Android si aún hay pendientes. No desinstales
ninguno de los dos clientes mientras haya reseñas no conciliadas.
