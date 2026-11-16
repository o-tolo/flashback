package es.flashback.mobile.ui

import androidx.compose.foundation.layout.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.background
import androidx.compose.foundation.shape.RoundedCornerShape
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
    val fb = LocalFb.current
    var filter by rememberSaveable { mutableStateOf("") }
    Page("Ideas bien organizadas", eyebrow = "Catálogo offline", lead = "Asignaturas, grupos y etiquetas. La gestión se hace en la interfaz web del Core.") {
        Field(filter, { filter = it }, "Buscar por nombre o etiqueta")
        val filtered = data.courses.filter { "${it.name} ${it.tags.joinToString(" ")}".lowercase(Locale.ROOT).contains(filter.lowercase(Locale.ROOT)) }
        if (filtered.isEmpty()) InfoBox("No hay asignaturas que coincidan en la última descarga.")
        filtered.forEach { course ->
            val count = data.records.count { it.entity == "question" && !it.deleted && it.courseId == course.id }
            Panel {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    Text(course.name.take(2).uppercase(), Modifier.background(fb.side, RoundedCornerShape(2.dp)).padding(horizontal = 8.dp, vertical = 4.dp), style = MaterialTheme.typography.labelSmall, color = fb.lime)
                    Eyebrow("$count preguntas locales")
                }
                Text(course.name, style = MaterialTheme.typography.titleLarge)
                if (course.description.isNotBlank()) Text(course.description, color = fb.muted)
                Text("${data.groups.firstOrNull { it.id == course.review_group_id }?.name ?: "—"} · ${course.tags.joinToString(" · ").ifEmpty { "Sin etiquetas" }}", style = MaterialTheme.typography.bodySmall, color = fb.soft)
            }
        }
        Text("Grupos de repaso", style = MaterialTheme.typography.titleLarge)
        data.groups.forEach { group -> Panel {
            Text(group.name, style = MaterialTheme.typography.titleMedium)
            Text("Peso ${group.weight} · ${if (group.enabled) "Habilitado en diario" else "Solo manual"}", color = fb.muted)
        } }
        Text("Última conciliación: ${data.meta?.syncedAt ?: "pendiente"}.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
    }
}

@Composable fun Synchronization(data: Dashboard, vm: FlashbackViewModel) {
    val fb = LocalFb.current
    val sync by vm.sync.collectAsStateWithLifecycle(); val busy by vm.busy.collectAsStateWithLifecycle()
    var archive by remember { mutableStateOf<String?>(null) }
    archive?.let { id -> Confirm("Archivar conflicto local", "Conserva el diagnóstico y deja de intentar enviarlo. No registra un repaso en Core. ", { archive = null }) { vm.archive(id) } }
    val confirmed = data.history.count { it.outcome?.let { p -> decode<Outcome>(p).status in listOf("applied", "duplicate") } == true }
    val rejected = data.history.count { it.outcome?.let { p -> decode<Outcome>(p).status == "unknown_question" } == true }
    val (badgeText, badgeTone) = when {
        data.settings.endpoint.isEmpty() -> "Sin conectar" to "warn"
        sync.phase == "paused" || sync.phase == "waiting" -> "Core no disponible" to "warn"
        sync.phase == "sending" || sync.phase == "downloading" || sync.phase == "statistics" -> "Sincronizando" to "info"
        else -> "Core disponible" to "ok"
    }
    Page("Todo tiene su estado", eyebrow = "Dispositivo ⇄ Core", lead = "Tus respuestas se guardan aquí antes de viajar al Core.") {
        Panel {
            Badge(badgeText, badgeTone)
            Text(sync.message, Modifier.semanticsStatus(), style = MaterialTheme.typography.titleLarge)
            Text("Fase: ${sync.phase} · ${sync.pages} páginas esta ronda\nÚltima conciliación: ${data.meta?.syncedAt ?: "pendiente"}", color = fb.muted)
            data.bootstrap?.let { Text("Descarga recuperable: ${it.records} registros · ${it.pages} páginas · ${it.phase}", color = fb.muted) }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Metric("Pendientes", "${data.outbox.count { it.state == "pending" }}", "por enviar", Modifier.weight(1f))
            Metric("Confirmadas", "$confirmed", "en Core", Modifier.weight(1f))
            Metric("Atención", "${data.outbox.count { it.state == "needs_attention" }}", "por revisar", Modifier.weight(1f))
        }
        Text("${data.outbox.count { it.state == "pending" }} pendientes · ${data.outbox.count { it.state == "sending" }} enviando · ${data.outbox.count { it.state == "needs_attention" }} requieren atención · $confirmed confirmadas · $rejected rechazadas", style = MaterialTheme.typography.bodySmall, color = fb.soft)
        PrimaryButton("Sincronizar ahora", vm::synchronize, enabled = !busy, icon = "sync")
        data.outbox.forEach { entry -> Panel {
            Text(when(entry.state) { "needs_attention" -> "Requiere atención"; "sending" -> "Esperando ACK"; else -> "Pendiente de Core" }, style = MaterialTheme.typography.titleMedium)
            Text(entry.id, style = MaterialTheme.typography.bodySmall, color = fb.soft); Text("${entry.reviewedAt} · ${entry.attempts} intentos", color = fb.muted)
            entry.error?.let { InfoBox(it, "error") }
            if (entry.state == "needs_attention") {
                Text("El payload y el UUID permanecen inmutables. Revisa el reloj y el historial del Core; exporta para investigar.", color = fb.muted)
                GhostButton("Archivar sin enviar de nuevo…", { archive = entry.id }, enabled = !busy)
            }
        } }
        data.history.filter { it.state == "archived" || it.outcome?.let { p -> decode<Outcome>(p).status == "unknown_question" } == true }.forEach { h -> Panel { Text("Archivo local / rechazo", style = MaterialTheme.typography.titleMedium); Text(h.id, style = MaterialTheme.typography.bodySmall, color = fb.soft); Text(h.error ?: h.outcome?.let { decode<Outcome>(it).status } ?: "Sin confirmación de repaso en Core", color = fb.muted) } }
        Text("401/403: revisa autorización. 409 scheduler: repara Core. 422: conserva el payload y revisa el reloj. 400/410 cursor: reconstrucción por generaciones. 503/timeout/pérdida de ACK: reintento del mismo UUID. Trabajo en segundo plano best-effort; Android puede posponerlo.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
    }
}
private fun Modifier.semanticsStatus(): Modifier = this.then(Modifier.semantics { liveRegion = androidx.compose.ui.semantics.LiveRegionMode.Polite })

@Composable fun SettingsScreen(data: Dashboard, vm: FlashbackViewModel, nav: NavHostController) {
    val fb = LocalFb.current
    var reset by remember { mutableStateOf(false) }; var forget by remember { mutableStateOf(false) }
    var discard by remember { mutableStateOf(false) }; var phrase by remember { mutableStateOf("") }
    var sessionSize by rememberSaveable { mutableStateOf(data.settings.sessionSize.toString()) }
    val busy by vm.busy.collectAsStateWithLifecycle()
    if (reset) Confirm("Reconstruir catálogo", "Se descargará una generación nueva. El catálogo anterior sigue visible hasta la activación atómica. Se conservan las sesiones, UUID y respuestas pendientes.", { reset = false }, vm::reset)
    if (forget) Confirm("Olvidar credencial", "El token review se elimina del dispositivo. Se conserva el catálogo y el historial; necesitarás autenticar de nuevo para sincronizar.", { forget = false }, vm::disconnect)
    Page("Un espacio que es tuyo", eyebrow = "Ajustes", lead = "Conexión, apariencia y datos de este dispositivo.") {
        Panel {
            Text("Conexión y seguridad", style = MaterialTheme.typography.titleLarge)
            Text(data.settings.endpoint.ifEmpty { "Sin servidor configurado" }, style = MaterialTheme.typography.titleSmall)
            if (runCatching { java.net.URI(data.settings.endpoint).host?.let { !isPrivateOrTailnet(it) } == true }.getOrDefault(false)) InfoBox("Aviso: el destino no es privado ni pertenece a la tailnet.", "warn")
            Text("Vinculación lógica: ${data.settings.serverId.ifEmpty { "pendiente" }}", style = MaterialTheme.typography.bodySmall, color = fb.soft)
            PrimaryButton("Configurar conexión / renovar token", { nav.navigate("connect") })
            SecondaryButton("Olvidar token review…", { forget = true }, enabled = !busy && data.outbox.isEmpty() && data.settings.serverId.isNotEmpty())
            Text("El token está cifrado en Android Keystore. Resuelve pendientes antes de olvidar credenciales o cambiar de Core.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
        }
        Panel {
            Text("Lectura y apariencia", style = MaterialTheme.typography.titleLarge)
            listOf("system" to "Sistema", "light" to "Claro", "dark" to "Oscuro").forEach { (value,label) -> Check(label, data.settings.theme == value) { if (it) vm.appearance(value, data.settings.sessionSize, data.settings.reducedMotion) } }
            Check("Reducir movimiento", data.settings.reducedMotion) { vm.appearance(data.settings.theme, data.settings.sessionSize, it) }
            Field(sessionSize, { sessionSize = it }, "Tamaño de sesión guardado (1–500)", number = true)
            GhostButton("Guardar tamaño", { vm.appearance(data.settings.theme, sessionSize.toInt(), data.settings.reducedMotion) }, enabled = sessionSize.toIntOrNull() in 1..500 && !busy)
            Text("Se respeta el tamaño de fuente del sistema. Idioma: español.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
        }
        Panel {
            Text("Almacenamiento y recuperación", style = MaterialTheme.typography.titleLarge)
            Text("Auto Backup y transferencia automática deshabilitados. Los pendientes antes del ACK solo existen en este dispositivo. Sincroniza antes de desinstalar o cambiar de teléfono.", color = fb.muted)
            SecondaryButton("Reconstruir solo catálogo…", { reset = true }, enabled = !busy)
            SecondaryButton("Borrar respuestas no confirmadas…", { discard = !discard }, enabled = !busy && data.outbox.isNotEmpty())
            if (discard) {
                InfoBox("Pérdida irreversible: las respuestas sin confirmar no pueden recuperarse del Core.", "error")
                Field(phrase, { phrase = it }, "Escribe BORRAR RESPUESTAS")
                PrimaryButton("Borrar definitivamente pendientes", { vm.discard(phrase); phrase = ""; discard = false }, enabled = phrase == "BORRAR RESPUESTAS" && !busy)
            }
        }
        Panel {
            Text("Flashback ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE}) · ${if (BuildConfig.DEBUG) "debug" else "release"}", style = MaterialTheme.typography.titleSmall)
            Text("Room v4 · Core–Mobile v1 · ${data.meta?.parameters?.selection_version ?: "—"} · FSRS local hasta sincronizar", style = MaterialTheme.typography.bodySmall, color = fb.soft)
            Text("Actualizar: instala el APK firmado con la misma clave usando adb install -r. Las migraciones de BD conservan datos; una versión de esquema desconocida falla sin borrar.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
            GhostButton("Abrir historial local", { nav.navigate("history") })
        }
    }
}
