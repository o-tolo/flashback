package es.flashback.mobile.ui

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.*
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavHostController
import es.flashback.mobile.BuildConfig
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.data.repository.Dashboard
import es.flashback.mobile.presentation.FlashbackViewModel
import java.util.Locale

@Composable fun Library(data: Dashboard, vm: FlashbackViewModel) {
    var filter by rememberSaveable { mutableStateOf("") }
    Page("Ideas bien organizadas") {
        Text("Asignaturas, grupos y etiquetas del catálogo offline. La gestión se hace en la interfaz web del Core.")
        Field(filter, { filter = it }, "Buscar por nombre o etiqueta")
        val filtered = data.courses.filter { "${it.name} ${it.tags.joinToString(" ")}".lowercase(Locale.ROOT).contains(filter.lowercase(Locale.ROOT)) }
        if (filtered.isEmpty()) Text("No hay asignaturas que coincidan en la última descarga.")
        filtered.forEach { course ->
            Panel {
                Text(course.name, style = MaterialTheme.typography.titleLarge)
                Text(course.description)
                Text("${data.groups.firstOrNull { it.id == course.review_group_id }?.name ?: "—"} · ${course.tags.joinToString(" · ").ifEmpty { "Sin etiquetas" }}")
                Text("${data.records.count { it.entity == "question" && !it.deleted && it.courseId == course.id }} preguntas locales")
            }
        }
        Text("Grupos de repaso", style = MaterialTheme.typography.titleLarge)
        data.groups.forEach { group -> Panel {
            Text(group.name, style = MaterialTheme.typography.titleMedium)
            Text("Peso ${group.weight} · ${if (group.enabled) "Habilitado en diario" else "Solo manual"}")
        } }
        Text("Última conciliación: ${data.meta?.syncedAt ?: "pendiente"}.")
    }
}

@Composable fun Synchronization(data: Dashboard, vm: FlashbackViewModel) {
    val sync by vm.sync.collectAsStateWithLifecycle(); val busy by vm.busy.collectAsStateWithLifecycle()
    var archive by remember { mutableStateOf<String?>(null) }
    archive?.let { id -> Confirm("Archivar conflicto local", "Conserva el diagnóstico y deja de intentar enviarlo. No registra un repaso en Core. ", { archive = null }) { vm.archive(id) } }
    Page("Todo tiene su estado") {
        Text("Tus respuestas se guardan aquí antes de viajar al Core.")
        Panel {
            Text(sync.message, Modifier.semanticsStatus())
            Text("Fase: ${sync.phase} · ${sync.pages} páginas esta ronda\nÚltima conciliación: ${data.meta?.syncedAt ?: "pendiente"}")
            data.bootstrap?.let { Text("Descarga recuperable: ${it.records} registros · ${it.pages} páginas · ${it.phase}") }
            Button(enabled = !busy, onClick = vm::synchronize) { Text("Sincronizar ahora") }
        }
        Text("${data.outbox.count { it.state == "pending" }} pendientes · ${data.outbox.count { it.state == "sending" }} enviando · ${data.outbox.count { it.state == "needs_attention" }} requieren atención")
        Text("${data.history.count { it.outcome?.let { p -> decode<Outcome>(p).status in listOf("applied", "duplicate") } == true }} confirmadas · ${data.history.count { it.outcome?.let { p -> decode<Outcome>(p).status == "unknown_question" } == true }} rechazadas")
        data.outbox.forEach { entry -> Panel {
            Text(when(entry.state) { "needs_attention" -> "Requiere atención"; "sending" -> "Esperando ACK"; else -> "Pendiente de Core" }, style = MaterialTheme.typography.titleMedium)
            Text(entry.id); Text("${entry.reviewedAt} · ${entry.attempts} intentos")
            entry.error?.let { Text(it) }
            if (entry.state == "needs_attention") {
                Text("El payload y el UUID permanecen inmutables. Revisa el reloj y el historial del Core; exporta para investigar.")
                TextButton(enabled = !busy, onClick = { archive = entry.id }) { Text("Archivar sin enviar de nuevo…") }
            }
        } }
        data.history.filter { it.state == "archived" || it.outcome?.let { p -> decode<Outcome>(p).status == "unknown_question" } == true }.forEach { h -> Panel { Text("Archivo local / rechazo"); Text(h.id); Text(h.error ?: h.outcome?.let { decode<Outcome>(it).status } ?: "Sin confirmación de repaso en Core") } }
        Text("401/403: revisa autorización. 409 scheduler: repara Core. 422: conserva el payload y revisa el reloj. 400/410 cursor: reconstrucción por generaciones. 503/timeout/pérdida de ACK: reintento del mismo UUID. Trabajo en segundo plano best-effort; Android puede posponerlo.")
    }
}
private fun Modifier.semanticsStatus(): Modifier = this.then(Modifier.semantics { liveRegion = androidx.compose.ui.semantics.LiveRegionMode.Polite })

@Composable fun SettingsScreen(data: Dashboard, vm: FlashbackViewModel, nav: NavHostController) {
    var reset by remember { mutableStateOf(false) }; var forget by remember { mutableStateOf(false) }
    var discard by remember { mutableStateOf(false) }; var phrase by remember { mutableStateOf("") }
    var sessionSize by rememberSaveable { mutableStateOf(data.settings.sessionSize.toString()) }
    val busy by vm.busy.collectAsStateWithLifecycle()
    if (reset) Confirm("Reconstruir catálogo", "Se descargará una generación nueva. El catálogo anterior sigue visible hasta la activación atómica. Se conservan las sesiones, UUID y respuestas pendientes.", { reset = false }, vm::reset)
    if (forget) Confirm("Olvidar credencial", "El token review se elimina del dispositivo. Se conserva el catálogo y el historial; necesitarás autenticar de nuevo para sincronizar.", { forget = false }, vm::disconnect)
    Page("Un espacio que es tuyo") {
        Panel {
            Text("Conexión y seguridad", style = MaterialTheme.typography.titleLarge)
            Text(data.settings.endpoint.ifEmpty { "Sin servidor configurado" });
            if (runCatching { java.net.URI(data.settings.endpoint).host?.let { !isPrivateOrTailnet(it) } == true }.getOrDefault(false)) Text("Aviso: el destino no es privado ni pertenece a la tailnet."); Text("Vinculación lógica: ${data.settings.serverId.ifEmpty { "pendiente" }}")
            Button(onClick = { nav.navigate("connect") }) { Text("Configurar conexión / renovar token") }
            OutlinedButton(enabled = !busy && data.outbox.isEmpty() && data.settings.serverId.isNotEmpty(), onClick = { forget = true }) { Text("Olvidar token review…") }
            Text("El token está cifrado en Android Keystore. Resuelve pendientes antes de olvidar credenciales o cambiar de Core.")
        }
        Panel {
            Text("Lectura y apariencia", style = MaterialTheme.typography.titleLarge)
            listOf("system" to "Sistema", "light" to "Claro", "dark" to "Oscuro").forEach { (value,label) -> Check(label, data.settings.theme == value) { if (it) vm.appearance(value, data.settings.sessionSize, data.settings.reducedMotion) } }
            Check("Reducir movimiento", data.settings.reducedMotion) { vm.appearance(data.settings.theme, data.settings.sessionSize, it) }
            Field(sessionSize, { sessionSize = it }, "Tamaño de sesión guardado (1–500)", number = true)
            TextButton(enabled = sessionSize.toIntOrNull() in 1..500 && !busy, onClick = { vm.appearance(data.settings.theme, sessionSize.toInt(), data.settings.reducedMotion) }) { Text("Guardar tamaño") }
            Text("Se respeta el tamaño de fuente del sistema. Idioma: español.")
        }
        Panel {
            Text("Almacenamiento y recuperación", style = MaterialTheme.typography.titleLarge)
            Text("Auto Backup y transferencia automática deshabilitados. Los pendientes antes del ACK solo existen en este dispositivo. Sincroniza antes de desinstalar o cambiar de teléfono.")
            OutlinedButton(enabled = !busy, onClick = { reset = true }) { Text("Reconstruir solo catálogo…") }
            OutlinedButton(enabled = !busy && data.outbox.isNotEmpty(), onClick = { discard = !discard }) { Text("Borrar respuestas no confirmadas…") }
            if (discard) {
                Text("Pérdida irreversible: las respuestas sin confirmar no pueden recuperarse del Core. ")
                Field(phrase, { phrase = it }, "Escribe BORRAR RESPUESTAS")
                Button(enabled = phrase == "BORRAR RESPUESTAS" && !busy, onClick = { vm.discard(phrase); phrase = ""; discard = false }) { Text("Borrar definitivamente pendientes") }
            }
        }
        Panel {
            Text("Flashback ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE}) · ${if (BuildConfig.DEBUG) "debug" else "release"}")
            Text("Room v2 · Core–Mobile v1 · weighted-finish-v1 · FSRS local hasta sincronizar")
            Text("Actualizar: instala el APK firmado con la misma clave usando adb install -r. Las migraciones de BD conservan datos; una versión de esquema desconocida falla sin borrar.")
            TextButton(onClick = { nav.navigate("history") }) { Text("Abrir historial local") }
        }
    }
}
