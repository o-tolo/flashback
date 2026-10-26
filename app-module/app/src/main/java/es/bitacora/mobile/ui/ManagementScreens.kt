package es.bitacora.mobile.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.*
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavHostController
import es.bitacora.mobile.BuildConfig
import es.bitacora.mobile.data.remote.*
import es.bitacora.mobile.data.repository.Dashboard
import es.bitacora.mobile.presentation.BitacoraViewModel
import io.ktor.http.*
import kotlinx.serialization.json.*
import java.time.LocalDate
import java.util.Locale

@Composable fun Library(data: Dashboard, vm: BitacoraViewModel) {
    var filter by rememberSaveable { mutableStateOf("") }
    var token by remember { mutableStateOf("") }; var admin by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf<Long?>(null) }
    var name by remember { mutableStateOf("") }; var weight by remember { mutableStateOf("1") }; var enabled by remember { mutableStateOf(true) }
    var reassign by remember { mutableStateOf(1L) }; var confirmDelete by remember { mutableStateOf(false) }
    val busy by vm.busy.collectAsStateWithLifecycle()
    fun clear() { editing = null; name = ""; weight = "1"; enabled = true }
    DisposableEffect(Unit) { onDispose { token = ""; admin = false } }
    if (confirmDelete) Confirm("Borrar grupo y reasignar", "El grupo se eliminará y sus asignaturas pasarán al grupo elegido. Core conserva las preguntas y el historial.", { confirmDelete = false }) {
        editing?.let { vm.admin("/review-groups/$it?reassign_to=$reassign", HttpMethod.Delete, null, token) { clear() } }
    }
    Page("Ideas bien organizadas") {
        Text("Asignaturas, grupos y etiquetas del catálogo offline.")
        Field(filter, { filter = it }, "Buscar por nombre o etiqueta")
        val filtered = data.courses.filter { "${it.name} ${it.tags.joinToString(" ")}".lowercase(Locale.ROOT).contains(filter.lowercase(Locale.ROOT)) }
        if (filtered.isEmpty()) Text("No hay asignaturas que coincidan en la última descarga.")
        filtered.forEach { course ->
            Panel {
                Text(course.name, style = MaterialTheme.typography.titleLarge)
                Text(course.description)
                Text("${data.groups.firstOrNull { it.id == course.review_group_id }?.name ?: "—"} · ${course.tags.joinToString(" · ").ifEmpty { "Sin etiquetas" }}")
                Text("${data.records.count { it.entity == "question" && !it.deleted && it.courseId == course.id }} preguntas locales")
                if (admin) {
                    Text("Asignar grupo (online):")
                    data.groups.forEach { group ->
                        FilterChip(selected = course.review_group_id == group.id, enabled = !busy, onClick = { vm.admin("/courses/${course.slug.encodeURLPathPart()}/review-group", HttpMethod.Put, buildJsonObject { put("group_id", group.id) }, token) }, label = { Text(group.name) })
                    }
                }
            }
        }
        Text("Grupos de repaso", style = MaterialTheme.typography.titleLarge)
        data.groups.forEach { group -> Panel {
            Text(group.name, style = MaterialTheme.typography.titleMedium)
            Text("Peso ${group.weight} · ${if (group.enabled) "Habilitado en diario" else "Solo manual"}")
            if (admin) TextButton(onClick = { editing = group.id; name = group.name; weight = group.weight.toString(); enabled = group.enabled; reassign = data.groups.firstOrNull { it.id != group.id }?.id ?: 1 }) { Text("Editar") }
        } }
        Panel {
            Text("Administración ligera", style = MaterialTheme.typography.titleLarge)
            if (!admin) {
                Text("Requiere un token admin independiente. Solo permanece en memoria mientras esta pantalla esté abierta. Core comprueba permisos en cada escritura.")
                Field(token, { token = it }, "Token admin temporal", password = true)
                Button(enabled = token.isNotBlank(), onClick = { admin = true }) { Text("Abrir administración") }
            } else {
                TextButton(onClick = { admin = false; token = ""; clear() }) { Text("Cerrar administración y olvidar token") }
                Text(if (editing == null) "Crear grupo" else "Editar grupo $editing", style = MaterialTheme.typography.titleMedium)
                Field(name, { name = it }, "Nombre (máximo 120 caracteres)")
                Field(weight, { weight = it }, "Peso positivo", number = true)
                Check("Habilitado para repaso diario", enabled) { enabled = it }
                val w = weight.toDoubleOrNull()
                Button(enabled = !busy && name.isNotBlank() && name.length <= 120 && w != null && w.isFinite() && w > 0, onClick = {
                    vm.admin(editing?.let { "/review-groups/$it" } ?: "/review-groups", if (editing == null) HttpMethod.Post else HttpMethod.Put, buildJsonObject { put("name", name); put("weight", w!!); put("enabled", enabled) }, token) { clear() }
                }) { Text("Guardar grupo en Core") }
                if (editing != null) TextButton(onClick = { clear() }) { Text("Cancelar edición / crear otro grupo") }
                if (editing != null && editing != 1L) {
                    Text("Reasignar asignaturas al eliminar:")
                    data.groups.filter { it.id != editing }.forEach { group -> Check(group.name, reassign == group.id) { if (it) reassign = group.id } }
                    OutlinedButton(enabled = !busy && data.groups.any { it.id == reassign && it.id != editing }, onClick = { confirmDelete = true }) { Text("Borrar grupo y reasignar…") }
                }
            }
        }
        Text("Última conciliación: ${data.meta?.syncedAt ?: "pendiente"}. Los cambios admin requieren Core accesible y se reciben por deltas.")
    }
}

@Composable fun Synchronization(data: Dashboard, vm: BitacoraViewModel) {
    val sync by vm.sync.collectAsStateWithLifecycle(); val busy by vm.busy.collectAsStateWithLifecycle()
    val backup by vm.backup.collectAsStateWithLifecycle(); val summary by vm.importSummary.collectAsStateWithLifecycle()
    var sameCore by remember { mutableStateOf(false) }; var archive by remember { mutableStateOf<String?>(null) }
    val export = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { it?.let(vm::exportBackup) }
    val import = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { it?.let { uri -> sameCore = false; vm.readBackup(uri) } }
    archive?.let { id -> Confirm("Archivar conflicto local", "Conserva el diagnóstico y deja de intentar enviarlo. No registra un repaso en Core. Exporta el JSON antes de archivar.", { archive = null }) { vm.archive(id) } }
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
        OutlinedButton(enabled = !busy, onClick = { export.launch("bitacora-pendientes-${LocalDate.now()}.json") }) { Text("Exportar pendientes y conflictos (JSON)") }
        Text("Contiene UUID, fechas y payloads originales. Nunca contiene tokens. No incluye el catálogo ni snapshots de sesiones.")
        OutlinedButton(enabled = !busy, onClick = { import.launch(arrayOf("application/json", "text/plain", "application/octet-stream")) }) { Text("Importar respaldo PWA v1…") }
        if (backup != null && summary != null) Panel {
            Text("Resumen previo: $summary")
            Text("Origen del archivo: ${summary!!.sources.joinToString()}\nDestino Android: ${data.settings.endpoint}")
            Text("El archivo no contiene sesiones completas ni progreso visual. Conflictos y rechazos se conservan. UUID ya conocidos con el mismo payload no se reenvían; uno distinto cancela toda la importación.")
            Check("He verificado que todos los orígenes del archivo y esta dirección son el MISMO Core", sameCore) { sameCore = it }
            Button(enabled = !busy && sameCore, onClick = { vm.importBackup(sameCore) }) { Text("Verificar conexión e importar atómicamente") }
            TextButton(onClick = { vm.backup.value = null; vm.importSummary.value = null }) { Text("Cancelar importación") }
        }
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

@Composable fun SettingsScreen(data: Dashboard, vm: BitacoraViewModel, nav: NavHostController) {
    var reset by remember { mutableStateOf(false) }; var forget by remember { mutableStateOf(false) }
    var discard by remember { mutableStateOf(false) }; var phrase by remember { mutableStateOf("") }
    var sessionSize by rememberSaveable { mutableStateOf(data.settings.sessionSize.toString()) }
    val busy by vm.busy.collectAsStateWithLifecycle()
    if (reset) Confirm("Reconstruir catálogo", "Se descargará una generación nueva. El catálogo anterior sigue visible hasta la activación atómica. Se conservan las sesiones, UUID y respuestas pendientes.", { reset = false }, vm::reset)
    if (forget) Confirm("Olvidar credencial", "El token review se elimina del dispositivo. Se conserva el catálogo y el historial; necesitarás autenticar de nuevo para sincronizar.", { forget = false }, vm::disconnect)
    Page("Un espacio que es tuyo") {
        Panel {
            Text("Conexión y seguridad", style = MaterialTheme.typography.titleLarge)
            Text(data.settings.endpoint.ifEmpty { "Sin servidor configurado" }); Text("Vinculación lógica: ${data.settings.serverId.ifEmpty { "pendiente" }}")
            Button(onClick = { nav.navigate("connect") }) { Text("Configurar conexión / renovar token") }
            OutlinedButton(enabled = !busy && data.outbox.isEmpty() && data.settings.serverId.isNotEmpty(), onClick = { forget = true }) { Text("Olvidar token review…") }
            Text("El token está cifrado en Android Keystore; admin solo en memoria. Resuelve pendientes antes de olvidar credenciales o cambiar de Core.")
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
            Text("Auto Backup y transferencia automática deshabilitados. Los pendientes antes del ACK solo existen en este dispositivo. Exporta antes de desinstalar o cambiar de teléfono.")
            Button(onClick = { nav.navigate("sync") }) { Text("Exportar / importar datos") }
            OutlinedButton(enabled = !busy, onClick = { reset = true }) { Text("Reconstruir solo catálogo…") }
            OutlinedButton(enabled = !busy && data.outbox.isNotEmpty(), onClick = { discard = !discard }) { Text("Borrar respuestas no confirmadas…") }
            if (discard) {
                Text("Pérdida irreversible: las respuestas sin confirmar no pueden recuperarse del Core. Exporta primero.")
                Field(phrase, { phrase = it }, "Escribe BORRAR RESPUESTAS")
                Button(enabled = phrase == "BORRAR RESPUESTAS" && !busy, onClick = { vm.discard(phrase); phrase = ""; discard = false }) { Text("Borrar definitivamente pendientes") }
            }
        }
        Panel {
            Text("Bitácora ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE}) · ${if (BuildConfig.DEBUG) "debug" else "release"}")
            Text("Room v1 · Core–Mobile v1 · weighted-finish-v1 · FSRS exclusivamente en Core")
            Text("Actualizar: instala el APK firmado con la misma clave usando adb install -r. Las migraciones de BD conservan datos; una versión de esquema desconocida falla sin borrar. Exporta los pendientes antes de una actualización.")
            TextButton(onClick = { nav.navigate("history") }) { Text("Abrir historial local") }
        }
    }
}
