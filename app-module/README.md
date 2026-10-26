# Bitácora Android

Aplicación nativa Kotlin y Jetpack Compose para Android 8.0 o posterior (API 26).
Descarga el catálogo de tu Core, permite repasar offline y conserva cada respuesta
antes de mostrar el feedback. FSRS y el historial canónico permanecen en Core.

## Arranque rápido

Requisitos: JDK 17, Android SDK con `platforms;android-35` y `build-tools;35.0.0`,
licencias aceptadas y acceso a Google Maven/Maven Central en la primera compilación.
Configura `ANDROID_HOME` o un `local.properties` con `sdk.dir=/ruta/al/sdk`.
No se necesita Android Studio.

```sh
cd app-module
./gradlew test lintDebug
./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Abre **Bitácora**, pulsa **Conectar a mi Core** e introduce la URL absoluta y un
token `review` de `devices.conf`. No introduzcas el token admin en ese campo.
El Core se arranca siguiendo [su documentación](../README.md#arranque-y-actualización).
La app declara `INTERNET` y `ACCESS_NETWORK_STATE`. WorkManager añade los permisos
normales `WAKE_LOCK` y `RECEIVE_BOOT_COMPLETED` para ejecutar y recuperar sus tareas.
AndroidX añade un permiso propio de firma para proteger receptores internos.

- Emulador: `http://10.0.2.2:8000`, activando la casilla HTTP local de **debug**.
- Teléfono por USB: ejecuta `adb reverse tcp:8000 tcp:8000` y usa
  `http://127.0.0.1:8000` en debug.
- Teléfono por LAN/VPN: URL HTTPS con certificado confiable, incluido `/api`
  si tu proxy lo requiere. Release acepta exclusivamente HTTPS.

Completa la descarga antes de salir de la red. Cada respuesta se guarda con UUID,
fecha, duración y opciones de la sesión. La sincronización envía pendientes,
concilia deltas y actualiza estadísticas, en ese orden.

## Pruebas y distribución

```sh
./scripts/verify.sh
./gradlew connectedAndroidTest
CORE_TEST_PYTHON=/ruta/al/python-del-core ./scripts/test-real-core.sh
./gradlew assembleRelease
```

APK instalable: `app/build/outputs/apk/debug/app-debug.apk`.
Release queda sin firmar si no configuras una clave personal externa al repositorio.
Debug y release tienen identificadores distintos; los datos no se transfieren solos.

## Documentación

- [Arquitectura, datos y transacciones](docs/ARCHITECTURE.md)
- [Integración Core–Mobile v1](docs/CORE_INTEGRATION.md)
- [Migración y recuperación de la PWA](docs/MIGRATION_FROM_PWA.md)
- [Pruebas reproducibles y resultados](docs/TESTING.md)
- [Instalación, firma y actualización](docs/DEPLOYMENT_ANDROID.md)
- [Equivalencia funcional web → Android](docs/PARITY.md)

La [PWA anterior](../app-module-web-legacy/README.md) se conserva íntegra en
`app-module-web-legacy/`. No desinstales su origen ni borres IndexedDB hasta
sincronizar los pendientes o verificar su exportación e importación.
