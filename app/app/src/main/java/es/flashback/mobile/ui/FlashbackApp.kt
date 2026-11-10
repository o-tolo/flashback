package es.flashback.mobile.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.core.tween
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.input.*
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavHostController
import androidx.navigation.compose.*
import es.flashback.mobile.BuildConfig
import es.flashback.mobile.data.repository.*
import es.flashback.mobile.domain.*
import es.flashback.mobile.presentation.FlashbackViewModel
import java.time.Instant

@Composable fun FlashbackApp(vm: FlashbackViewModel) {
    val data by vm.data.collectAsStateWithLifecycle()
    val error by vm.error.collectAsStateWithLifecycle()
    val notice by vm.notice.collectAsStateWithLifecycle()
    val busy by vm.busy.collectAsStateWithLifecycle()
    val dark = when (data.settings.theme) { "dark" -> true; "light" -> false; else -> isSystemInDarkTheme() }
    MaterialTheme(colorScheme = if (dark) darkColorScheme() else lightColorScheme()) {
        val nav = rememberNavController()
        val back by nav.currentBackStackEntryAsState()
        val route = back?.destination?.route ?: "home"
        val tabs = listOf("home" to "Inicio", "prepare" to "Repasar", "library" to "Asignaturas", "sync" to "Sincronizar", "settings" to "Ajustes")
        BoxWithConstraints {
            val wide = maxWidth >= 840.dp
            Row(Modifier.fillMaxSize()) {
                if (wide && !route.startsWith("study")) NavigationRail {
                    tabs.forEach { (path,label) -> NavigationRailItem(selected = route == path, onClick = { nav.tab(path) }, icon = { Text(label.take(1)) }, label = { Text(label) }) }
                }
                Scaffold(modifier = Modifier.weight(1f), bottomBar = {
                    if (!wide && !route.startsWith("study")) NavigationBar { tabs.forEach { (path,label) -> NavigationBarItem(selected = route == path, onClick = { nav.tab(path) }, icon = { Text(label.take(1)) }, label = { Text(label, maxLines = 1) }) } }
                }) { padding ->
                    Column(Modifier.padding(padding).fillMaxSize()) {
                        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth().semantics { contentDescription = "Guardando operación" })
                        error?.let { Banner(it, true) { vm.error.value = null } }
                        notice?.let { Banner(it, false) { vm.notice.value = null } }
                        NavHost(nav, startDestination = "home", modifier = Modifier.weight(1f),
                            enterTransition = { if (data.settings.reducedMotion) EnterTransition.None else fadeIn(tween(180)) },
                            exitTransition = { if (data.settings.reducedMotion) ExitTransition.None else fadeOut(tween(120)) }) {
                            composable("home") { Home(data, vm, nav) }
                            composable("connect") { Connect(data, vm, nav) }
                            composable("prepare") { Prepare(data, vm, nav) }
                            composable("study/{id}") { entry -> Study(data, entry.arguments?.getString("id") ?: "", vm, nav) }
                            composable("results/{id}") { entry -> Results(data, entry.arguments?.getString("id"), vm, nav) }
                            composable("history") { Results(data, null, vm, nav) }
                            composable("library") { Library(data, vm) }
                            composable("sync") { Synchronization(data, vm) }
                            composable("settings") { SettingsScreen(data, vm, nav) }
                        }
                    }
                }
            }
        }
    }
}
private fun NavHostController.tab(path: String) { navigate(path) { popUpTo("home") { saveState = true }; launchSingleTop = true; restoreState = true } }
@Composable fun Page(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp).widthIn(max = 900.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text(title, style = MaterialTheme.typography.headlineLarge, modifier = Modifier.semantics { heading() })
        content(); Spacer(Modifier.height(20.dp))
    }
}
@Composable fun Panel(content: @Composable ColumnScope.() -> Unit) { Card(Modifier.fillMaxWidth()) { Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp), content = content) } }
@Composable fun Banner(text: String, error: Boolean, dismiss: () -> Unit) {
    Surface(color = if (error) MaterialTheme.colorScheme.errorContainer else MaterialTheme.colorScheme.secondaryContainer) {
        Row(Modifier.fillMaxWidth().padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite }); TextButton(onClick = dismiss) { Text("Cerrar") }
        }
    }
}
@Composable fun Field(value: String, change: (String) -> Unit, label: String, password: Boolean = false, number: Boolean = false) {
    OutlinedTextField(value, change, label = { Text(label) }, modifier = Modifier.fillMaxWidth(), singleLine = true,
        visualTransformation = if (password) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (password) KeyboardType.Password else if (number) KeyboardType.Decimal else KeyboardType.Text, autoCorrectEnabled = false))
}
@Composable fun Check(label: String, checked: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(checked, onClick = { change(!checked) }, role = Role.Checkbox), verticalAlignment = Alignment.CenterVertically) { Checkbox(checked, onCheckedChange = null); Text(label, Modifier.padding(start = 8.dp)) }
}
@Composable fun Confirm(title: String, message: String, dismiss: () -> Unit, confirm: () -> Unit) {
    AlertDialog(onDismissRequest = dismiss, title = { Text(title) }, text = { Text(message) }, confirmButton = { TextButton(onClick = { confirm(); dismiss() }) { Text("Confirmar") } }, dismissButton = { TextButton(onClick = dismiss) { Text("Cancelar") } })
}
@Composable private fun Home(data: Dashboard, vm: FlashbackViewModel, nav: NavHostController) {
    val plan by vm.preview.collectAsStateWithLifecycle()
    LaunchedEffect(data.meta?.cursor, data.outbox, data.history, data.currentSession?.id) { if (data.meta != null) vm.preview(Criteria(limit = 500)) }
    Page("Un poco cada día.") {
        Text("Tu espacio de repaso. Sin ruido, a tu ritmo.")
        if (data.settings.endpoint.isEmpty()) {
            Text("Conecta una vez. Lleva tus preguntas contigo, incluso sin conexión.")
            Button(onClick = { nav.navigate("connect") }) { Text("Conectar a mi Core") }
        } else {
            Panel {
                Text("Repaso diario", style = MaterialTheme.typography.titleLarge)
                val catalog = remember(data.records) { data.catalog }
                Text("Para repasar ahora: ${plan?.items?.size ?: 0} (${plan?.due ?: 0} vencidas + ${plan?.fresh ?: 0} nuevas)")
                data.meta?.let { meta -> plan?.usage?.let { u ->
                    val limited = meta.parameters.daily_question_budget < NO_LIMIT || meta.parameters.new_questions_per_day < NO_LIMIT
                    Text(if (limited) "Hoy has respondido ${u.reviews} de ${meta.parameters.daily_question_budget} respuestas posibles y estrenado ${u.newQuestions} de ${meta.parameters.new_questions_per_day} preguntas nuevas." else "Hoy has respondido ${u.reviews} preguntas.")
                    if (plan?.items?.isEmpty() == true) Text(if (limited && catalog.unseen > 0 && u.newRemaining == 0L) "Has llegado al máximo de preguntas nuevas de hoy; mañana se desbloquean más. Las que falles vuelven a aparecer el mismo día." else "No queda nada pendiente por ahora: las que has acertado vuelven cuando toque.")
                } }
                Text("Catálogo: ${catalog.total} preguntas en total · ${catalog.started} ya estrenadas · ${catalog.unseen} sin estrenar.")
                Button(onClick = { nav.navigate(data.currentSession?.let { "study/${it.id}" } ?: "prepare") }) { Text(if (data.currentSession != null) "Continuar mi sesión" else "Preparar repaso") }
                Text("La selección usa el estado guardado en el dispositivo; el Core lo confirma al sincronizar.")
            }
            Panel {
                data.meta?.let { meta ->
                    val usage = es.flashback.mobile.data.repository.effectiveUsage(meta, data.outbox, data.history, java.time.Instant.now())
                    Text("${usage.reviews} / ${meta.parameters.daily_review_goal} repasos hoy · racha local: ${data.localStreak} días")
                }
                data.overview?.let { Text("${it.global.questions_reviewed_today} preguntas distintas · ${it.global.due} vencidas antes de cuotas · cobertura ${(it.global.coverage.ratio * 100).toInt()}%\nCalculado: ${it.calculated_at}") }
            }
            Text("Copia local · última conciliación: ${data.meta?.syncedAt ?: "pendiente"}")
            Text("${data.outbox.size} respuestas pendientes de Core.")
            if (data.meta == null) Button(onClick = vm::synchronize) { Text("Descargar catálogo") }
            data.groups.forEach { Panel { Text(it.name, style = MaterialTheme.typography.titleMedium); Text("Peso ${it.weight} · ${if (it.enabled) "Diario activo" else "Solo selección manual"} · ${data.courses.count { c -> c.review_group_id == it.id }} asignaturas") } }
            TextButton(onClick = { nav.navigate("history") }) { Text("Resultados e historial local") }
        }
    }
}
@Composable private fun Connect(data: Dashboard, vm: FlashbackViewModel, nav: NavHostController) {
    var endpoint by rememberSaveable { mutableStateOf(data.settings.endpoint.ifEmpty { "https://" }) }
    var token by remember { mutableStateOf("") }
    val http = true
    var identity by rememberSaveable { mutableStateOf("") }
    val busy by vm.busy.collectAsStateWithLifecycle()
    DisposableEffect(Unit) { onDispose { token = "" } }
    Page("Conectar a Flashback") {
        Field(endpoint, { endpoint = it; identity = "" }, "URL absoluta de la API")
        Field(token, { token = it }, "Token review", password = true)
        Text("Admite HTTP para Tailscale y HTTPS. El token review se cifra con Android Keystore.")
        if (runCatching { java.net.URI(endpoint).host?.let { !es.flashback.mobile.data.remote.isPrivateOrTailnet(it) } == true }.getOrDefault(false)) Text("Aviso: el destino no es privado ni pertenece a la tailnet.")
        Text("Emulador: http://10.0.2.2:8000. Por USB: adb reverse tcp:8000 tcp:8000 y http://127.0.0.1:8000. En teléfono, localhost apunta al propio teléfono. LAN/VPN: configura la URL del Core. Conserva /api si tu proxy lo requiere.")
        if (data.settings.endpoint.isNotEmpty() && endpoint.trimEnd('/') != data.settings.endpoint) {
            Text("Core v1 no publica identidad estable. Verifica que no mezclas dos instalaciones.")
            Check("Confirmo que ambas direcciones son el mismo Core; conservar vinculación", identity == "same") { identity = if (it) "same" else "" }
            Check("Es otro Core; crear vinculación nueva (requiere resolver pendientes)", identity == "new") { identity = if (it) "new" else "" }
        }
        if (data.outbox.isNotEmpty()) Text("Hay respuestas sin confirmar. Renovar el token conserva UUID y payloads.")
        Button(enabled = !busy && token.isNotBlank(), onClick = { vm.connect(endpoint, token, http, identity) { token = ""; nav.navigate("home") { popUpTo("home") { inclusive = true } } } }) { Text("Conectar y descargar preguntas") }
        data.bootstrap?.let { Text("Descarga recuperable: ${it.pages} páginas · ${it.records} registros") }
    }
}
@Composable private fun Prepare(data: Dashboard, vm: FlashbackViewModel, nav: NavHostController) {
    var manual by rememberSaveable { mutableStateOf(false) }
    var courses by rememberSaveable { mutableStateOf(data.settings.courseSlugs) }
    var groups by rememberSaveable { mutableStateOf(data.settings.groupIds) }
    var limit by rememberSaveable { mutableStateOf(data.settings.sessionSize.toString()) }
    val criteria = Criteria(if (manual) "manual" else "auto", if (manual) courses else emptyList(), if (manual) groups else emptyList(), (limit.toIntOrNull() ?: 1).coerceIn(1,500))
    val plan by vm.preview.collectAsStateWithLifecycle(); val error by vm.previewError.collectAsStateWithLifecycle(); val busy by vm.busy.collectAsStateWithLifecycle()
    LaunchedEffect(criteria, data.meta?.cursor, data.outbox, data.history) { vm.preview(criteria) }
    Page("Prepara tu sesión") {
        data.currentSession?.let { Button(onClick = { nav.navigate("study/${it.id}") }) { Text("Retomar sesión guardada") } }
        Check("Seleccionar asignaturas y grupos manualmente", manual) { manual = it }
        if (manual) {
            Text("Los filtros se intersectan; los grupos deshabilitados también están disponibles aquí.")
            data.groups.forEach { g -> Check("${g.name} · peso ${g.weight}", g.id in groups) { groups = if (it) groups + g.id else groups - g.id } }
            data.courses.forEach { c -> Check(c.name, c.slug in courses) { courses = if (it) courses + c.slug else courses - c.slug } }
        }
        Field(limit, { limit = it }, "Preguntas (1–500)", number = true)
        TextButton(onClick = { limit = minOf(500, plan?.usage?.dailyRemaining ?: 500).coerceAtLeast(1).toString() }) { Text("Todas las disponibles (hasta 500)") }
        plan?.let {
            Text("Para repasar ahora: ${it.items.size} (${it.due} vencidas + ${it.fresh} nuevas)")
            data.meta?.parameters?.takeIf { p -> p.daily_question_budget < NO_LIMIT || p.new_questions_per_day < NO_LIMIT }?.let { _ -> Text("Cupo diario activo: puedes responder ${it.usage.dailyRemaining} más hoy; nuevas que aún puedes estrenar: ${it.usage.newRemaining}.") }
            if (it.invalid > 0) Text("${it.invalid} preguntas inválidas omitidas. Revisa el Core.")
            if (it.items.isEmpty()) Text(if (it.usage.newRemaining == 0L && data.catalog.unseen > 0) "Hoy ya has estrenado el máximo de preguntas nuevas del cupo diario y no hay repasos vencidos. Mañana habrá más." else "No hay preguntas disponibles según el último estado. Comprueba la sincronización.")
        }
        error?.let { Text(it) }
        Button(enabled = !busy && plan?.items?.isNotEmpty() == true && limit.toIntOrNull() in 1..500, onClick = { vm.start(criteria) { nav.navigate("study/$it") } }) { Text("Empezar repaso") }
    }
}
@Composable private fun Study(data: Dashboard, id: String, vm: FlashbackViewModel, nav: NavHostController) {
    val session = data.sessions.firstOrNull { it.id == id }
    val item = session?.items?.getOrNull(session.current)
    var selected by rememberSaveable(id, session?.current) { mutableStateOf("") }
    val busy by vm.busy.collectAsStateWithLifecycle()
    DisposableEffect(id) { onDispose { vm.leaveStudy(id) } }
    BackHandler { vm.leaveStudy(id); nav.navigate("home") { popUpTo("home") } }
    LaunchedEffect(session?.current, item?.reviewId, item?.skipped, data.meta?.cursor, data.meta?.activeGeneration) { session?.let(vm::study) }
    LaunchedEffect(session?.state) { if (session?.state == "completed") nav.navigate("results/$id") { popUpTo("study/$id") { inclusive = true } } }
    Page(if (item?.isNew == true) "Una idea nueva" else "Vamos a recordarlo") {
        TextButton(onClick = { vm.leaveStudy(id); nav.navigate("home") { popUpTo("home") } }) { Text("Guardar y salir") }
        if (session == null || item == null) Text("Buscando sesión en el almacenamiento local…") else {
            Text("${item.courseName} · ${item.groupName} · ${session.current+1} / ${session.items.size}")
            LinearProgressIndicator(progress = { session.current.toFloat()/session.items.size }, modifier = Modifier.fillMaxWidth().semantics { contentDescription = "Progreso de la sesión" })
            if (item.skipped != null) {
                Text(item.skipped, Modifier.semantics { liveRegion = LiveRegionMode.Polite })
                Button(onClick = { vm.advance(session) }, enabled = !busy) { Text("Siguiente") }
            } else {
                Panel { Markdown(item.question.payload.statement, Modifier.fillMaxWidth()) }
                item.options.forEachIndexed { index, option ->
                    Card(Modifier.fillMaxWidth().selectable(selected == option.id, enabled = item.reviewId == null && !busy, onClick = { selected = option.id }, role = Role.RadioButton)) {
                        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                            RadioButton(selected == option.id || item.selectedOptionId == option.id, onClick = null, enabled = item.reviewId == null && !busy)
                            Column(Modifier.weight(1f).padding(start = 8.dp)) { Text("Opción ${index+1}"); Markdown(option.text); if (item.reviewId != null && option.id == item.correctOptionId) Text("✓ Correcta") }
                        }
                    }
                }
                if (item.reviewId == null) Button(enabled = selected.isNotEmpty() && !busy, onClick = { vm.answer(session, selected) }) { Text("Confirmar respuesta") }
                else Panel {
                    Text(if (item.correct == true) "✓ Respuesta correcta" else "Esta vez no. Seguimos aprendiendo.", Modifier.semantics { liveRegion = LiveRegionMode.Polite })
                    Markdown(item.question.payload.explanation)
                    Text("Respuesta guardada. La planificación local se confirma al sincronizar con Core.")
                    TextButton(enabled = !busy, onClick = { vm.flag(session) }) { Text("Marcar para revisión") }
                    Button(enabled = !busy, onClick = { vm.advance(session) }) { Text(if (session.current+1 == session.items.size) "Ver resultados" else "Siguiente") }
                }
            }
        }
    }
}
@Composable private fun Results(data: Dashboard, id: String?, vm: FlashbackViewModel, nav: NavHostController) {
    Page("Cada repaso cuenta") {
        data.sessions.firstOrNull { it.id == id }?.let { session ->
            val answered = session.items.filter { it.reviewId != null }
            Panel {
                Text("Sesión ${if (session.state == "completed") "terminada" else "guardada"}", style = MaterialTheme.typography.titleLarge)
                Text("${answered.count { it.correct == true }} aciertos de ${answered.size} · ${answered.count { it.correct == false }} errores · ${answered.sumOf { it.elapsedMs }/1000} s efectivos")
                Text("Resultados guardados en el dispositivo; Core confirma el historial al sincronizar.")
                Button(onClick = vm::synchronize) { Text("Sincronizar resultados") }
                answered.forEach { item ->
                    val pending = data.outbox.firstOrNull { it.id == item.reviewId }
                    val archived = data.history.firstOrNull { it.id == item.reviewId }
                    Text("${item.courseName}: ${if (item.correct == true) "acierto" else "fallo"} · ${pending?.state ?: archived?.outcome?.let { es.flashback.mobile.data.remote.decode<es.flashback.mobile.data.remote.Outcome>(it).status } ?: "sin ACK"}${if (archived?.reconciledAt != null) " · conciliada" else " · provisional"}")
                }
            }
        }
        Text("Historial local", style = MaterialTheme.typography.titleLarge)
        if (data.sessions.isEmpty()) Text("Todavía no hay sesiones en este dispositivo.")
        data.sessions.forEach { s ->
            OutlinedButton(onClick = { nav.navigate(if (s.state == "completed") "results/${s.id}" else "study/${s.id}") }, modifier = Modifier.fillMaxWidth()) { Text("${s.createdAt}\n${s.items.count { it.reviewId != null }} respuestas · ${s.items.count { it.correct == true }} aciertos · ${s.state}") }
        }
    }
}
