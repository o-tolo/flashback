package es.flashback.mobile.presentation

import android.app.Application
import android.database.sqlite.SQLiteFullException
import android.os.SystemClock
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import es.flashback.mobile.app.FlashbackApplication
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.data.repository.Dashboard
import es.flashback.mobile.domain.*
import es.flashback.mobile.session.VisibleTimer
import es.flashback.mobile.sync.SyncWorker
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*

class FlashbackViewModel(application: Application) : AndroidViewModel(application) {
    private val app = application as FlashbackApplication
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
    fun flag(session: ReviewSession, kind: String = "wrong") = action { repo.flag(session.id, session.current, kind); SyncWorker.enqueue(app) }
    fun advance(session: ReviewSession) = action { repo.advance(session.id, session.current) }
    fun appearance(theme: String, size: Int, reducedMotion: Boolean) = action { repo.preferences.appearance(theme, size, reducedMotion) }
    fun reset() = action { repo.resetCatalog(); app.sync.sync(true); SyncWorker.enqueue(app) }
    fun disconnect() = action { repo.disconnect(); notice.value = "Token olvidado. El catálogo y el historial local se conservan." }
    fun discard(text: String) = action { repo.discardPending(text) }
    fun archive(id: String) = action { repo.archiveConflict(id) }
}
