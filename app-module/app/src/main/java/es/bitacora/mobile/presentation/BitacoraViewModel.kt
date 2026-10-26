package es.bitacora.mobile.presentation

import android.app.Application
import android.database.sqlite.SQLiteFullException
import android.net.Uri
import android.os.SystemClock
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import es.bitacora.mobile.app.BitacoraApplication
import es.bitacora.mobile.data.remote.*
import es.bitacora.mobile.data.repository.Dashboard
import es.bitacora.mobile.domain.*
import es.bitacora.mobile.migration.*
import es.bitacora.mobile.session.VisibleTimer
import es.bitacora.mobile.sync.SyncWorker
import io.ktor.http.HttpMethod
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import kotlinx.serialization.json.JsonElement

class BitacoraViewModel(application: Application) : AndroidViewModel(application) {
    private val app = application as BitacoraApplication
    private val repo = app.repository
    val data = repo.dashboard.catch {
        error.value = "No se pueden abrir los datos locales. Comprueba el espacio y la versión de la app. No se ha borrado la base de datos."
        emit(Dashboard())
    }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), Dashboard())
    val sync = app.sync.status
    val error = MutableStateFlow<String?>(null)
    val notice = MutableStateFlow<String?>(null)
    val busy = MutableStateFlow(false)
    val preview = MutableStateFlow<Plan?>(null)
    val previewError = MutableStateFlow<String?>(null)
    val backup = MutableStateFlow<Backup?>(null)
    val importSummary = MutableStateFlow<ImportSummary?>(null)
    private var timer: VisibleTimer? = null
    private var timerKey = ""
    private var timerSession = ""
    private var timerIndex = -1
    private var visible = false
    private var canTime = false
    init {
        viewModelScope.launch {
            while (isActive) { delay(5000); checkpoint() }
        }
    }
    fun action(block: suspend () -> Unit) {
        if (busy.value) return
        busy.value = true; error.value = null
        viewModelScope.launch {
            try { block() }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { error.value = when(e) {
                is SQLiteFullException -> "No hay espacio local. La respuesta no se ha guardado; libera espacio y reintenta antes de avanzar."
                is ApiError, is ProtocolException, is IllegalArgumentException, is IllegalStateException -> e.message ?: "No se ha podido completar la operación."
                else -> "Error de almacenamiento u operación interrumpida. Comprueba el espacio y reintenta; no se ha confirmado el cambio."
            } }
            finally { busy.value = false; if (visible && canTime) timer?.resume() }
        }
    }
    fun connect(url: String, token: String, debugHttp: Boolean, identity: String, done: () -> Unit) = action {
        repo.connect(url, token, debugHttp, identity)
        notice.value = "Autorización verificada. Descargando catálogo recuperable…"
        app.sync.sync(true); SyncWorker.enqueue(app); done()
    }
    fun synchronize() = action { app.sync.sync(true); SyncWorker.enqueue(app) }
    private var previewJob: Job? = null
    fun preview(criteria: Criteria) {
        previewJob?.cancel()
        previewJob = viewModelScope.launch {
            preview.value = null; previewError.value = null
            try { preview.value = repo.plan(criteria) } catch (e: CancellationException) { throw e } catch (e: Exception) { previewError.value = e.message ?: "Plan no disponible." }
        }
    }
    fun start(criteria: Criteria, done: (String) -> Unit) = action {
        val settings = repo.preferences.get(); repo.preferences.appearance(settings.theme, criteria.limit, settings.reducedMotion)
        repo.preferences.filters(criteria.courseSlugs, criteria.groupIds)
        val session = repo.createSession(criteria); done(session.id)
    }
    fun study(session: ReviewSession) {
        val item = session.items.getOrNull(session.current) ?: return
        val key = "${session.id}:${session.current}:${item.reviewId}:${item.skipped}"
        if (key != timerKey) {
            timer?.pause(); timerKey = key; timerSession = session.id; timerIndex = session.current
            timer = VisibleTimer(item.elapsedMs, SystemClock::elapsedRealtime)
        }
        canTime = item.reviewId == null && item.skipped == null && session.state != "completed"
        if (visible && canTime) timer?.resume() else timer?.pause()
        viewModelScope.launch { try { repo.skipWithdrawn(session.id) } catch (_: Exception) { error.value = "No se pudo comprobar la disponibilidad local de la pregunta." } }
    }
    fun visibility(value: Boolean) {
        visible = value
        if (value && canTime) timer?.resume()
        else { timer?.pause(); viewModelScope.launch { checkpoint() } }
    }
    private suspend fun checkpoint() {
        val id = timerSession; val index = timerIndex; val elapsed = timer?.value() ?: return
        if (canTime && id.isNotEmpty()) try { repo.timer(id, index, elapsed) } catch (_: Exception) { error.value = "No se pudo guardar el tiempo local. Comprueba el espacio antes de responder." }
    }
    fun leaveStudy(id: String) {
        timer?.pause(); val elapsed = timer?.value() ?: 0; val index = timerIndex
        canTime = false
        viewModelScope.launch { try { repo.timer(id, index, elapsed); repo.pause(id) } catch (_: Exception) { error.value = "No se pudo guardar la pausa; las respuestas confirmadas siguen en la base local." } }
    }
    fun answer(session: ReviewSession, selected: String) {
        timer?.pause()
        action { repo.answer(session.id, session.current, selected, timer?.value() ?: session.items[session.current].elapsedMs); canTime = false; SyncWorker.enqueue(app) }
    }
    fun advance(session: ReviewSession) = action { repo.advance(session.id, session.current) }
    fun appearance(theme: String, size: Int, reducedMotion: Boolean) = action { repo.preferences.appearance(theme, size, reducedMotion) }
    fun reset() = action { repo.resetCatalog(); app.sync.sync(true); SyncWorker.enqueue(app) }
    fun disconnect() = action { repo.disconnect(); notice.value = "Token olvidado. El catálogo y el historial local se conservan." }
    fun discard(text: String) = action { repo.discardPending(text) }
    fun archive(id: String) = action { repo.archiveConflict(id) }
    fun admin(path: String, method: HttpMethod, body: JsonElement?, token: String, done: () -> Unit = {}) = action {
        repo.admin(path, method, body, token); app.sync.sync(true); done()
    }
    fun readBackup(uri: Uri) = action {
        val text = withContext(Dispatchers.IO) {
            app.contentResolver.openInputStream(uri)?.use { input ->
                val output = java.io.ByteArrayOutputStream()
                val buffer = ByteArray(8192)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    require(output.size() + count <= MAX_BACKUP_BYTES) { "El respaldo supera 10 MiB." }
                    output.write(buffer, 0, count)
                }
                output.toString("UTF-8")
            } ?: error("No se puede abrir el archivo.")
        }
        val parsed = PwaBackup.parse(text)
        importSummary.value = PwaBackup.summary(repo, parsed); backup.value = parsed
    }
    fun importBackup(confirmed: Boolean) = action {
        val parsed = backup.value ?: error("Elige primero un respaldo.")
        val result = PwaBackup.import(repo, parsed, confirmed)
        notice.value = "Importación transaccional terminada: $result. Pulsa Sincronizar para enviar los pendientes."
        backup.value = null; importSummary.value = null
    }
    fun exportBackup(uri: Uri) = action {
        val json = PwaBackup.export(repo)
        withContext(Dispatchers.IO) { app.contentResolver.openOutputStream(uri, "wt")?.use { it.write(json.toByteArray(Charsets.UTF_8)) } ?: error("No se puede escribir el archivo.") }
        notice.value = "Respaldo exportado sin tokens. Comprueba que puedes abrirlo antes de borrar datos."
    }
}
