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

El catálogo y las respuestas se guardan en Room. Cuando Core anuncia la misma
versión FSRS, la app calcula los próximos repasos en el dispositivo y conserva
ese estado hasta recibir el estado canónico. Las marcas de revisión se guardan
con UUID y se envían al sincronizar. Si las versiones no coinciden, las
respuestas se guardan hasta la siguiente sincronización.

La conexión acepta HTTP y HTTPS; HTTP está pensado para Tailscale. La app avisa
si la dirección no es privada ni de la tailnet. Markdown y LaTeX se procesan en
el dispositivo con Markwon y JLatexMath.
