# Compilar, instalar y actualizar

## Entorno reproducible

JDK 17, Gradle Wrapper 8.11.1 (distribución oficial y SHA-256 fijado), AGP 8.9.2,
Kotlin 2.1.20, KSP compatible, SDK/build tools 35 y minSdk 26. Las versiones están
fijadas en `gradle/libs.versions.toml`; Compose utiliza BOM. Son versiones estables
compatibles entre sí y con el SDK utilizado, sin actualización automática.

El JAR del wrapper se generó con la distribución oficial de Gradle. No contiene
herramientas privadas ni binarios de aplicación de terceros sin procedencia. Las
dependencias se resuelven desde Google Maven y Maven Central.

```sh
./gradlew test lintDebug assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

El applicationId release es `es.bitacora.mobile`, y debug añade `.debug`.
Android 8.0/API 26 es el mínimo. El APK debug contiene las bibliotecas del motor
matemático y no necesita servidor web de la PWA.

El manifest final conserva red, el wake lock acotado y la recepción de reinicio
necesarios para WorkManager, además del permiso de firma interno de AndroidX.
Se eliminan el servicio foreground heredado y su permiso; no se solicita acceso
general a archivos ni autorización de notificaciones. SAF utiliza las concesiones
del archivo elegido por el usuario.

## Red

Release deniega cleartext en el manifiesto, Network Security Config y validación
del endpoint. TLS usa certificados del sistema, sin trust-all ni hostname verifier
personalizado. Los fallos de acceso/TLS se muestran y preservan el catálogo local.

Debug permite HTTP exclusivamente para `localhost`, `127.0.0.1` y `10.0.2.2`,
sin subdominios, y exige activar la casilla de autorización HTTP en Conectar.
Para añadir otra excepción de laboratorio, crea una configuración debug explícita
para ese host y adapta la lista permitida del validador. No amplíes la configuración
release. Para LAN/VPN se recomienda HTTPS confiable; USB evita esa excepción:

```sh
adb reverse tcp:8000 tcp:8000
```

En ese teléfono usa `http://127.0.0.1:8000`; en el emulador puedes usar
`http://10.0.2.2:8000`. Una URL `/api` relativa no es válida en Android.

## Firma release

Conserva un keystore personal fuera del repositorio y de los ZIP distribuidos.
Configura estas variables solo en el entorno local o gestor de secretos de CI:

```sh
export BITACORA_KEYSTORE=/ruta/privada/bitacora.jks
export BITACORA_KEY_ALIAS=bitacora
export BITACORA_STORE_PASSWORD='contraseña-local'
export BITACORA_KEY_PASSWORD='contraseña-local'
./gradlew assembleRelease
```

Con esas variables, Gradle firma `app/build/outputs/apk/release/app-release.apk`.
Sin ellas genera `app-release-unsigned.apk`, que no se presenta como instalable.
No se aporta ni se solicita una clave de producción para esta entrega.

## Actualización y reversión

Exporta los pendientes antes de actualizar. Incrementa `versionCode`, conserva
`applicationId` y la misma clave de firma; instala con `adb install -r` para mantener
datos. La clave debug predeterminada depende de la máquina: conserva esa clave si
necesitas actualizar instalaciones debug existentes desde otro equipo.

No uses `adb uninstall` como paso de actualización: elimina los datos locales.
Debug y release tienen espacios de datos distintos. Para pasar entre ellos,
sincroniza o exporta/importa reseñas con reautenticación y vinculación explícita.

Room v1 no realiza borrados destructivos ante un esquema desconocido. Las versiones
futuras requieren migraciones explícitas y pruebas de conservación de outbox,
sesiones, revisiones y cursores. Reinstalar una versión anterior puede necesitar
una migración de retorno o reimportación manual; no se promete downgrade automático.
El catálogo siempre se puede reconstruir desde Core sin borrar reseñas.

Auto Backup y transferencia automática están deshabilitados/excluidos. Copiar
archivos cifrados del token a otro dispositivo no traslada su clave Keystore.
La recuperación exige el token review y el respaldo manual de reseñas.
