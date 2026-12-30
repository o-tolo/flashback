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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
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
    FlashbackTheme(dark) {
        val fb = LocalFb.current
        LaunchedEffect(notice) { if (notice != null) { kotlinx.coroutines.delay(6000); vm.notice.value = null } }
        val nav = rememberNavController()
        val back by nav.currentBackStackEntryAsState()
        val route = back?.destination?.route ?: "home"
        val tabs = listOf(Triple("home", "Inicio", "home"), Triple("prepare", "Repasar", "bolt"), Triple("library", "Asignaturas", "book"), Triple("sync", "Sincronizar", "sync"), Triple("settings", "Ajustes", "settings"))
        BoxWithConstraints {
            val wide = maxWidth >= 840.dp
            Row(Modifier.fillMaxSize()) {
                if (wide && !route.startsWith("study")) NavigationRail(containerColor = fb.rail, contentColor = fb.ink) {
                    tabs.forEach { (path, label, glyph) -> NavigationRailItem(selected = route == path, onClick = { nav.tab(path) }, icon = { FbIcon(glyph) }, label = { Text(label) },
                        colors = NavigationRailItemDefaults.colors(selectedIconColor = fb.lime, selectedTextColor = fb.ink, unselectedIconColor = fb.soft, unselectedTextColor = fb.soft, indicatorColor = fb.raised)) }
                }
                Scaffold(modifier = Modifier.weight(1f), containerColor = fb.bg, bottomBar = {
                    if (!wide && !route.startsWith("study")) FbNavBar(tabs, route) { nav.tab(it) }
                }) { padding ->
                    Column(Modifier.padding(padding).fillMaxSize()) {
                        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth().semantics { contentDescription = "Guardando operación" }, color = fb.lime, trackColor = fb.line)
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

@Composable private fun FbNavBar(tabs: List<Triple<String, String, String>>, route: String, onTab: (String) -> Unit) {
    val fb = LocalFb.current
    Column(Modifier.background(fb.side)) {
        Box(Modifier.fillMaxWidth().height(1.dp).background(fb.line))
        Row(Modifier.fillMaxWidth().padding(horizontal = 7.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
            tabs.forEach { (path, label, glyph) ->
                val on = route == path
                Column(Modifier.weight(1f).heightIn(min = 57.dp).selectable(on, onClick = { onTab(path) }, role = Role.Tab).drawBehind { if (on) drawRect(fb.accent, size = androidx.compose.ui.geometry.Size(size.width, 2.dp.toPx())) }.padding(vertical = 4.dp),
                    horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(3.dp, Alignment.CenterVertically)) {
                    Box(Modifier.size(44.dp, 25.dp).background(if (on) fb.raised else Color.Transparent), contentAlignment = Alignment.Center) { FbIcon(glyph, tint = if (on) fb.lime else fb.soft) }
                    Text(label, maxLines = 1, style = MaterialTheme.typography.bodySmall.copy(fontSize = 11.sp, fontWeight = if (on) FontWeight.SemiBold else FontWeight.Normal), color = if (on) fb.ink else fb.soft)
                }
            }
        }
        Spacer(Modifier.fillMaxWidth().windowInsetsBottomHeight(WindowInsets.navigationBars))
    }
}

@Composable fun Page(title: String, eyebrow: String = "", lead: String = "", brand: Boolean = false, trailing: @Composable () -> Unit = {}, top: @Composable () -> Unit = {}, content: @Composable ColumnScope.() -> Unit) {
    val fb = LocalFb.current
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 12.dp).widthIn(max = 900.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        if (brand) BrandHeader(trailing = trailing)
        top()
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (eyebrow.isNotEmpty()) Eyebrow(eyebrow)
            Text(title, style = MaterialTheme.typography.headlineLarge, color = fb.ink, modifier = Modifier.semantics { heading() })
            if (lead.isNotEmpty()) Text(lead, style = MaterialTheme.typography.bodyLarge, color = fb.muted)
        }
        content(); Spacer(Modifier.height(20.dp))
    }
}
@Composable fun Banner(text: String, error: Boolean, dismiss: () -> Unit) {
    val fb = LocalFb.current
    Row(Modifier.fillMaxWidth().background(if (error) fb.errorBg else fb.raised).padding(start = 16.dp, end = 4.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(text, Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite }, color = if (error) fb.error else fb.blueSoft, style = MaterialTheme.typography.bodyMedium)
        TextButton(onClick = dismiss) { Text("Cerrar", color = if (error) fb.error else fb.lime) }
    }
}
@Composable fun Field(value: String, change: (String) -> Unit, label: String, password: Boolean = false, number: Boolean = false) {
    val fb = LocalFb.current
    OutlinedTextField(value, change, label = { Text(label) }, modifier = Modifier.fillMaxWidth(), singleLine = true, shape = RoundedCornerShape(2.dp),
        colors = OutlinedTextFieldDefaults.colors(focusedBorderColor = fb.lime, unfocusedBorderColor = fb.lineStrong, focusedContainerColor = fb.side, unfocusedContainerColor = fb.side,
            focusedLabelColor = fb.lime, unfocusedLabelColor = fb.muted, cursorColor = fb.lime),
        visualTransformation = if (password) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (password) KeyboardType.Password else if (number) KeyboardType.Decimal else KeyboardType.Text, autoCorrectEnabled = false))
}
@Composable fun Check(label: String, checked: Boolean, change: (Boolean) -> Unit) {
    val fb = LocalFb.current
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(checked, onClick = { change(!checked) }, role = Role.Checkbox), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked, onCheckedChange = null, colors = CheckboxDefaults.colors(checkedColor = fb.lime, checkmarkColor = fb.onLime, uncheckedColor = fb.lineStrong)); Text(label, Modifier.padding(start = 8.dp))
    }
}
@Composable fun Confirm(title: String, message: String, dismiss: () -> Unit, confirm: () -> Unit) {
    val fb = LocalFb.current
    AlertDialog(onDismissRequest = dismiss, containerColor = fb.panel, titleContentColor = fb.ink, textContentColor = fb.muted,
        title = { Text(title, style = MaterialTheme.typography.titleLarge) }, text = { Text(message) },
        confirmButton = { TextButton(onClick = { confirm(); dismiss() }) { Text("Confirmar", color = fb.lime) } }, dismissButton = { TextButton(onClick = dismiss) { Text("Cancelar", color = fb.blueSoft) } })
}

private fun connectionBadge(data: Dashboard, phase: String): Pair<String, String> = when {
    data.settings.endpoint.isEmpty() -> "Sin conectar" to "warn"
    phase == "paused" || phase == "waiting" -> "Sin conexión" to "warn"
    phase == "sending" || phase == "downloading" || phase == "statistics" -> "Sincronizando" to "info"
    data.meta?.syncedAt != null -> "Core disponible" to "ok"
    else -> "Sin sincronizar" to "warn"
}

@Composable private fun Home(data: Dashboard, vm: FlashbackViewModel, nav: NavHostController) {
    val fb = LocalFb.current
    val plan by vm.preview.collectAsStateWithLifecycle()
    val sync by vm.sync.collectAsStateWithLifecycle()
    LaunchedEffect(data.meta?.cursor, data.outbox, data.history, data.currentSession?.id) { if (data.meta != null) vm.preview(Criteria(limit = 500)) }
    val (badgeText, badgeTone) = connectionBadge(data, sync.phase)
    Page("Repaso diario", eyebrow = "Tu plan de hoy", lead = "Estudia con las preguntas de tu dispositivo.", brand = true,
        trailing = { if (data.settings.endpoint.isNotEmpty()) Badge(badgeText, badgeTone, Modifier.clickable { nav.navigate("sync") }) }) {
        if (data.settings.endpoint.isEmpty()) {
            Panel {
                Text("Conecta una vez. Lleva tus preguntas contigo, incluso sin conexión.", color = fb.muted)
                PrimaryButton("Conectar a mi Core", { nav.navigate("connect") }, icon = "arrow")
            }
        } else {
            val catalog = remember(data.records) { data.catalog }
            Hero {
                Eyebrow("Listas para repasar", color = fb.heroInk)
                Text("${plan?.items?.size ?: 0}", style = TextStyle(fontFamily = Serif, fontFeatureSettings = "lnum", fontWeight = FontWeight.Medium, fontSize = 62.sp, letterSpacing = (-1.5).sp), color = Color.White, modifier = Modifier.semantics { contentDescription = "${plan?.items?.size ?: 0} listas para repasar" })
                Text("${plan?.due ?: 0} vencidas · ${plan?.fresh ?: 0} nuevas", color = fb.heroInk, style = MaterialTheme.typography.bodyLarge)
                Spacer(Modifier.height(10.dp))
                PrimaryButton(if (data.currentSession != null) "Continuar mi sesión" else "Preparar repaso", { nav.navigate(data.currentSession?.let { "study/${it.id}" } ?: "prepare") }, icon = "arrow")
            }
            data.meta?.let { meta ->
                val usage = plan?.usage ?: es.flashback.mobile.data.repository.effectiveUsage(meta, data.outbox, data.history, java.time.Instant.now())
                val goal = meta.parameters.daily_review_goal
                Panel {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("Tu objetivo", style = MaterialTheme.typography.titleMedium)
                        Text("${usage.reviews} / $goal", style = MaterialTheme.typography.labelSmall, color = fb.lime)
                    }
                    Bar(if (goal > 0) usage.reviews.toFloat() / goal else 0f)
                    Text("${usage.reviews} de $goal repasos registrados hoy · racha local: ${data.localStreak} días", color = fb.muted)
                    val p = meta.parameters
                    if (p.daily_question_budget < NO_LIMIT || p.new_questions_per_day < NO_LIMIT) Text("Cupo diario activo: puedes responder ${usage.dailyRemaining} más hoy; nuevas que aún puedes estrenar: ${usage.newRemaining}.", color = fb.muted)
                    if (plan?.items?.isEmpty() == true) Text(if (p.new_questions_per_day < NO_LIMIT && catalog.unseen > 0 && usage.newRemaining == 0L) "Has llegado al máximo de preguntas nuevas de hoy; mañana se desbloquean más. Las que falles vuelven a aparecer el mismo día." else "No queda nada pendiente por ahora: las que has acertado vuelven cuando toque.", color = fb.muted)
                }
            }
            Panel {
                Text("Catálogo: ${catalog.total} preguntas en total · ${catalog.started} ya estrenadas · ${catalog.unseen} sin estrenar.", color = fb.muted)
                Text("Copia local · última conciliación: ${data.meta?.syncedAt ?: "pendiente"} · ${data.outbox.size} respuestas pendientes de Core.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
                if (data.meta == null) PrimaryButton("Descargar catálogo", vm::synchronize)
            }
            data.groups.forEach { g -> Panel { Text(g.name, style = MaterialTheme.typography.titleMedium); Text("Peso ${g.weight} · ${if (g.enabled) "Diario activo" else "Solo selección manual"} · ${data.courses.count { c -> c.review_group_id == g.id }} asignaturas", color = fb.muted) } }
            LinkRow("Historial de sesiones") { nav.navigate("history") }
        }
    }
}
@Composable private fun Connect(data: Dashboard, vm: FlashbackViewModel, nav: NavHostController) {
    val fb = LocalFb.current
    var endpoint by rememberSaveable { mutableStateOf(data.settings.endpoint.ifEmpty { "https://" }) }
    var token by remember { mutableStateOf("") }
    val http = true
    var identity by rememberSaveable { mutableStateOf("") }
    val busy by vm.busy.collectAsStateWithLifecycle()
    DisposableEffect(Unit) { onDispose { token = "" } }
    Page("Conectar a Flashback", eyebrow = "Dispositivo ⇄ Core", lead = "Introduce la dirección de tu Core y un token con rol review.",
        top = { TextButton(onClick = { nav.popBackStack() }) { FbIcon("back", tint = fb.blueSoft); Spacer(Modifier.width(7.dp)); Text("Volver", color = fb.blueSoft) } }) {
        Field(endpoint, { endpoint = it; identity = "" }, "URL absoluta de la API")
        Field(token, { token = it }, "Token review", password = true)
        Text("Admite HTTP para Tailscale y HTTPS. El token review se cifra con Android Keystore.", color = fb.muted)
        if (runCatching { java.net.URI(endpoint).host?.let { !es.flashback.mobile.data.remote.isPrivateOrTailnet(it) } == true }.getOrDefault(false)) InfoBox("Aviso: el destino no es privado ni pertenece a la tailnet.", "warn")
        Text("Emulador: http://10.0.2.2:8000. Por USB: adb reverse tcp:8000 tcp:8000 y http://127.0.0.1:8000. En teléfono, localhost apunta al propio teléfono. LAN/VPN: configura la URL del Core. Conserva /api si tu proxy lo requiere.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
        if (data.settings.endpoint.isNotEmpty() && endpoint.trimEnd('/') != data.settings.endpoint) {
            InfoBox("Core v1 no publica identidad estable. Verifica que no mezclas dos instalaciones.", "warn")
            Check("Confirmo que ambas direcciones son el mismo Core; conservar vinculación", identity == "same") { identity = if (it) "same" else "" }
            Check("Es otro Core; crear vinculación nueva (requiere resolver pendientes)", identity == "new") { identity = if (it) "new" else "" }
        }
        if (data.outbox.isNotEmpty()) InfoBox("Hay respuestas sin confirmar. Renovar el token conserva UUID y payloads.")
        PrimaryButton("Conectar y descargar preguntas", { vm.connect(endpoint, token, http, identity) { token = ""; nav.navigate("home") { popUpTo("home") { inclusive = true } } } }, enabled = !busy && token.isNotBlank(), icon = "arrow")
        data.bootstrap?.let { Text("Descarga recuperable: ${it.pages} páginas · ${it.records} registros", color = fb.muted) }
    }
}
@Composable private fun Prepare(data: Dashboard, vm: FlashbackViewModel, nav: NavHostController) {
    val fb = LocalFb.current
    var manual by rememberSaveable { mutableStateOf(false) }
    var courses by rememberSaveable { mutableStateOf(data.settings.courseSlugs) }
    var groups by rememberSaveable { mutableStateOf(data.settings.groupIds) }
    var limit by rememberSaveable { mutableStateOf(data.settings.sessionSize.toString()) }
    val criteria = Criteria(if (manual) "manual" else "auto", if (manual) courses else emptyList(), if (manual) groups else emptyList(), (limit.toIntOrNull() ?: 1).coerceIn(1,500))
    val plan by vm.preview.collectAsStateWithLifecycle(); val error by vm.previewError.collectAsStateWithLifecycle(); val busy by vm.busy.collectAsStateWithLifecycle()
    LaunchedEffect(criteria, data.meta?.cursor, data.outbox, data.history) { vm.preview(criteria) }
    Page("Prepara tu sesión", eyebrow = "Preparar repaso", lead = "Elige las preguntas y el tamaño de la sesión.") {
        data.currentSession?.let { PrimaryButton("Retomar sesión guardada", { nav.navigate("study/${it.id}") }, icon = "arrow") }
        Segmented(listOf("auto" to "Diario", "manual" to "Manual"), if (manual) "manual" else "auto") { manual = it == "manual" }
        if (manual) {
            Text("Los filtros se intersectan; los grupos deshabilitados también están disponibles aquí.", color = fb.muted)
            data.groups.forEach { g -> Check("${g.name} · peso ${g.weight}", g.id in groups) { groups = if (it) groups + g.id else groups - g.id } }
            data.courses.forEach { c -> Check(c.name, c.slug in courses) { courses = if (it) courses + c.slug else courses - c.slug } }
        }
        Panel {
            Eyebrow(if (manual) "Selección manual" else "Repaso programado")
            Text("${plan?.items?.size ?: 0} para repasar ahora", style = MaterialTheme.typography.titleLarge)
            plan?.let {
                Text("${it.due} vencidas + ${it.fresh} nuevas", color = fb.muted)
                data.meta?.parameters?.takeIf { p -> p.daily_question_budget < NO_LIMIT || p.new_questions_per_day < NO_LIMIT }?.let { _ -> Text("Cupo diario activo: puedes responder ${it.usage.dailyRemaining} más hoy; nuevas que aún puedes estrenar: ${it.usage.newRemaining}.", color = fb.muted) }
                if (it.invalid > 0) InfoBox("${it.invalid} preguntas inválidas omitidas. Revisa el Core.", "warn")
                if (it.items.isEmpty()) Text(if (it.usage.newRemaining == 0L && data.catalog.unseen > 0) "Hoy ya has estrenado el máximo de preguntas nuevas del cupo diario y no hay repasos vencidos. Mañana habrá más." else "No hay preguntas disponibles según el último estado. Comprueba la sincronización.", color = fb.muted)
            }
        }
        Field(limit, { limit = it }, "Preguntas (1–500)", number = true)
        GhostButton("Todas las disponibles (hasta 500)", { limit = minOf(500, plan?.usage?.dailyRemaining ?: 500).coerceAtLeast(1).toString() })
        error?.let { InfoBox(it, "error") }
        PrimaryButton("Empezar repaso", { vm.start(criteria) { nav.navigate("study/$it") } }, enabled = !busy && plan?.items?.isNotEmpty() == true && limit.toIntOrNull() in 1..500, icon = "arrow")
    }
}
@Composable private fun Study(data: Dashboard, id: String, vm: FlashbackViewModel, nav: NavHostController) {
    val fb = LocalFb.current
    val session = data.sessions.firstOrNull { it.id == id }
    val item = session?.items?.getOrNull(session.current)
    var selected by rememberSaveable(id, session?.current) { mutableStateOf("") }
    val busy by vm.busy.collectAsStateWithLifecycle()
    DisposableEffect(id) { onDispose { vm.leaveStudy(id) } }
    BackHandler { vm.leaveStudy(id); nav.navigate("home") { popUpTo("home") } }
    LaunchedEffect(session?.current, item?.reviewId, item?.skipped, data.meta?.cursor, data.meta?.activeGeneration) { session?.let(vm::study) }
    LaunchedEffect(session?.state) { if (session?.state == "completed") nav.navigate("results/$id") { popUpTo("study/$id") { inclusive = true } } }
    val leave = { vm.leaveStudy(id); nav.navigate("home") { popUpTo("home") } }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp).widthIn(max = 900.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        TextButton(onClick = leave) { FbIcon("back", tint = fb.blueSoft); Spacer(Modifier.width(7.dp)); Text("Guardar y salir", color = fb.blueSoft, style = MaterialTheme.typography.labelLarge) }
        if (session == null || item == null) Text("Buscando sesión en el almacenamiento local…", color = fb.muted) else {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Eyebrow("${item.courseName} · ${item.groupName}", Modifier.weight(1f))
                Text("%02d / %02d".format(session.current + 1, session.items.size), style = MaterialTheme.typography.labelSmall, color = fb.soft)
            }
            Bar(session.current.toFloat() / session.items.size, Modifier.semantics { contentDescription = "Progreso de la sesión" })
            if (item.skipped != null) {
                Text(item.skipped, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = fb.muted)
                PrimaryButton("Siguiente", { vm.advance(session) }, enabled = !busy)
            } else {
                Eyebrow(if (item.isNew) "Una idea nueva" else "Vamos a recordarlo", color = fb.accent)
                item.question.attention?.let { Badge(Planning.attentionText(it), "warn", Modifier.semantics { contentDescription = Planning.attentionText(it) }) }
                Markdown(item.question.payload.statement, Modifier.fillMaxWidth(), serif = true, sizeSp = 23f)
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    item.options.forEachIndexed { index, option ->
                        val answered = item.reviewId != null
                        val state = when {
                            answered && option.id == item.correctOptionId -> "correct"
                            answered && option.id == item.selectedOptionId -> "wrong"
                            !answered && selected == option.id -> "picked"
                            else -> "idle"
                        }
                        Choice(('A' + index).toString(), "Opción ${index + 1}", state, enabled = !answered && !busy, onClick = { selected = option.id }) { Markdown(option.text, sizeSp = 15f) }
                    }
                }
                if (item.reviewId == null) {
                    Text("Selecciona una opción y confirma tu respuesta.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
                    PrimaryButton("Confirmar respuesta", { vm.answer(session, selected) }, enabled = selected.isNotEmpty() && !busy)
                } else {
                    val ok = item.correct == true
                    Column(Modifier.fillMaxWidth().background(if (ok) fb.okBg else fb.errorBg).padding(14.dp).semantics { liveRegion = LiveRegionMode.Polite }, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(if (ok) "✓ Respuesta correcta" else "Esta vez no. Seguimos aprendiendo.", style = MaterialTheme.typography.titleSmall, color = if (ok) fb.ok else fb.error)
                        Markdown(item.question.payload.explanation, sizeSp = 15f)
                    }
                    Text("Respuesta guardada. La planificación local se confirma al sincronizar con Core.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
                    var marking by rememberSaveable(id, session.current) { mutableStateOf(false) }
                    GhostButton("Marcar para revisión", { marking = true }, enabled = !busy, icon = "flag")
                    if (marking) FlagDialog(dismiss = { marking = false }) { kind -> marking = false; vm.flag(session, kind) }
                    PrimaryButton(if (session.current + 1 == session.items.size) "Ver resultados" else "Siguiente", { vm.advance(session) }, enabled = !busy, icon = "arrow")
                }
            }
        }
        Spacer(Modifier.height(20.dp))
    }
}
@Composable private fun Results(data: Dashboard, id: String?, vm: FlashbackViewModel, nav: NavHostController) {
    val fb = LocalFb.current
    Page("Cada repaso cuenta", eyebrow = "Resultados", lead = "Tus sesiones quedan guardadas en este dispositivo.",
        top = { TextButton(onClick = { nav.navigate("home") { popUpTo("home") } }) { FbIcon("back", tint = fb.blueSoft); Spacer(Modifier.width(7.dp)); Text("Volver", color = fb.blueSoft) } }) {
        data.sessions.firstOrNull { it.id == id }?.let { session ->
            val answered = session.items.filter { it.reviewId != null }
            val right = answered.count { it.correct == true }
            Hero {
                Eyebrow("Sesión ${if (session.state == "completed") "terminada" else "guardada"}", color = fb.heroInk)
                Text("$right / ${answered.size}", style = TextStyle(fontFamily = Serif, fontFeatureSettings = "lnum", fontWeight = FontWeight.Medium, fontSize = 50.sp, letterSpacing = (-1.2).sp), color = Color.White)
                Text("aciertos · ${answered.count { it.correct == false }} errores · ${answered.sumOf { it.elapsedMs }/1000} s efectivos", color = fb.heroInk)
            }
            Panel {
                Text("Resultados guardados en el dispositivo; Core confirma el historial al sincronizar.", color = fb.muted)
                PrimaryButton("Sincronizar resultados", vm::synchronize, icon = "sync")
                answered.forEach { item ->
                    val pending = data.outbox.firstOrNull { it.id == item.reviewId }
                    val archived = data.history.firstOrNull { it.id == item.reviewId }
                    Text("${item.courseName}: ${if (item.correct == true) "acierto" else "fallo"} · ${pending?.state ?: archived?.outcome?.let { es.flashback.mobile.data.remote.decode<es.flashback.mobile.data.remote.Outcome>(it).status } ?: "sin ACK"}${if (archived?.reconciledAt != null) " · conciliada" else " · provisional"}", style = MaterialTheme.typography.bodySmall, color = fb.muted)
                }
            }
        }
        Text("Historial local", style = MaterialTheme.typography.titleLarge)
        if (data.sessions.isEmpty()) Text("Todavía no hay sesiones en este dispositivo.", color = fb.muted)
        data.sessions.forEach { s ->
            SecondaryButton("${s.createdAt}\n${s.items.count { it.reviewId != null }} respuestas · ${s.items.count { it.correct == true }} aciertos · ${s.state}", { nav.navigate(if (s.state == "completed") "results/${s.id}" else "study/${s.id}") })
        }
    }
}

/** Elige qué marcar de la pregunta: un error (la oculta hasta revisarla) o una explicación que no enseña. */
@Composable private fun FlagDialog(dismiss: () -> Unit, choose: (String) -> Unit) {
    val fb = LocalFb.current
    AlertDialog(onDismissRequest = dismiss, containerColor = fb.panel, titleContentColor = fb.ink, textContentColor = fb.muted,
        title = { Text("¿Qué quieres marcar?", style = MaterialTheme.typography.titleLarge) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                SecondaryButton("Pregunta o respuesta errónea", { choose("wrong") })
                Text("La pregunta se oculta hasta que se revise.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
                SecondaryButton("Mejorar la explicación", { choose("explanation") })
                Text("La pregunta sigue disponible; la IA reescribirá su explicación.", style = MaterialTheme.typography.bodySmall, color = fb.soft)
            }
        },
        confirmButton = {}, dismissButton = { TextButton(onClick = dismiss) { Text("Cancelar", color = fb.blueSoft) } })
}
