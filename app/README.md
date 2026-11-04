# Flashback Android

Aplicación nativa Kotlin + Jetpack Compose + Room. **Solo contesta preguntas**:
la administración de contenido vive en la interfaz web del Core. Se sincroniza
con el Core (protocolo sync v1) cuando es alcanzable por Tailscale.

```sh
cd app
./gradlew test lintDebug assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Requiere JDK 17, SDK Android 35 y Android 8.0 o posterior. Conecta con la URL
absoluta del Core dentro de la tailnet y un token con rol `review`.
