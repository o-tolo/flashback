package es.flashback.mobile.sync

import androidx.room.withTransaction
import es.flashback.mobile.data.local.*
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.data.repository.Repository
import es.flashback.mobile.domain.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import java.time.Instant
import java.util.UUID

@Serializable data class SyncControl(val paused: Boolean = false, val nextAttempt: Long = 0, val failures: Int = 0, val message: String = "")
data class SyncStatus(val phase: String = "idle", val message: String = "Lista para sincronizar.", val pages: Int = 0)
enum class SyncResult { SUCCESS, RETRY, PAUSED }
class SyncCoordinator(private val repository: Repository) {
    private val store = repository.store; private val db = repository.db
    private val mutableStatus = MutableStateFlow(SyncStatus())
    val status = mutableStatus.asStateFlow()
    private fun status(phase: String, message: String, pages: Int = mutableStatus.value.pages) { mutableStatus.value = SyncStatus(phase, message, pages) }
    suspend fun sync(force: Boolean = false): SyncResult = repository.mutex.withLock {
        val control = repository.meta<SyncControl>("syncControl") ?: SyncControl()
        if (!force && control.paused) { status("paused", control.message); return@withLock SyncResult.PAUSED }
        if (!force && control.nextAttempt > System.currentTimeMillis()) { status("waiting", control.message); return@withLock SyncResult.RETRY }
        try {
            val config = repository.preferences.get()
            if (config.serverId.isEmpty()) return@withLock SyncResult.SUCCESS
            val api = repository.api()
            status("sending", "Enviando respuestas con sus UUID originales…", 0)
            upload(api, config.serverId)
            uploadFlags(api)
            val reconcile = store.archives().filter { it.serverId == config.serverId && it.reconciledAt == null }.map { it.id }.toSet()
            var resets = 0
            while (true) {
                try { download(api, config.serverId, reconcile); break }
                catch (e: ApiError) {
                    if (e.status in listOf(400,410) && e.code in listOf("invalid_cursor", "cursor_required", "cursor_obsolete") && resets++ < 2) {
                        repository.putMeta("bootstrap", Bootstrap(config.serverId, UUID.randomUUID().toString()))
                    } else throw e
                }
            }
            status("statistics", "Actualizando estadísticas confirmadas…")
            val overview = api.overview(); val streak = api.streak()
            db.withTransaction {
                repository.putMeta("overview", overview); repository.putMeta("streak", streak)
                repository.putMeta("syncControl", SyncControl())
                val meta = repository.meta<ReplicaMeta>("replica")
                val bootstrap = repository.meta<Bootstrap>("bootstrap")
                store.cleanRecords(meta?.activeGeneration ?: "", bootstrap?.generation ?: "")
            }
            status("idle", "Catálogo y respuestas conciliados con Core.")
            SyncResult.SUCCESS
        } catch (e: CancellationException) { throw e }
        catch (e: Exception) {
            val paused = e is ProtocolException || e is IllegalStateException || (e is ApiError && (e.status in listOf(401,403) || (e.status == 409 && e.code == "scheduler_version_unavailable")))
            val failures = (control.failures + 1).coerceAtMost(30)
            val delay = maxOf((e as? ApiError)?.retryAfterMs ?: 0, minOf(300000, 2000L * (1L shl failures.coerceAtMost(7))))
            val message = when(e) { is ApiError, is ProtocolException, is IllegalStateException -> e.message ?: "Sincronización interrumpida."; else -> "No se ha completado la sincronización. Las respuestas siguen guardadas. Comprueba el espacio local y reintenta." }
            val now = System.currentTimeMillis()
            repository.putMeta("syncControl", SyncControl(paused, if (delay > Long.MAX_VALUE - now) Long.MAX_VALUE else now + delay, failures, message))
            status(if (paused) "paused" else "waiting", message)
            if (paused) SyncResult.PAUSED else SyncResult.RETRY
        }
    }
    suspend fun upload(api: CoreApi, serverId: String) {
        store.recoverSending(serverId)
        while (true) {
            val batch = store.outbox().filter { it.serverId == serverId && it.state == "pending" }.take(500)
            if (batch.isEmpty()) return
            db.withTransaction { batch.forEach { store.updateEntry(it.copy(state = "sending", attempts = it.attempts + 1, lastAttempt = Instant.now().toString(), error = null)) } }
            try {
                val outcomes = api.reviews(batch.map { decode<ReviewPayload>(it.payload) })
                requireProtocol(outcomes.size == batch.size && outcomes.map { canonicalUuid(it.review_id) }.toSet() == batch.map { canonicalUuid(it.id) }.toSet())
                val byId = outcomes.associateBy { canonicalUuid(it.review_id) }; requireProtocol(byId.size == outcomes.size)
                db.withTransaction {
                    batch.forEach { original ->
                        val row = store.entry(original.id) ?: throw ProtocolException()
                        val outcome = byId.getValue(canonicalUuid(row.id))
                        if (outcome.status == "conflict") store.updateEntry(row.copy(state = "needs_attention", error = outcome.reason ?: "conflict"))
                        else {
                            store.putArchive(ArchiveRow(row.id, row.serverId, row.sessionId, row.questionId, row.payload, row.wasNew, "acknowledged", wire.encodeToString(outcome), outcome.reason, Instant.now().toString()))
                            store.deleteEntry(row.id)
                        }
                    }
                }
            } catch (e: Exception) {
                db.withTransaction {
                    batch.forEachIndexed { index, original ->
                        store.entry(original.id)?.let { row ->
                            val rejected = e is ApiError && e.status == 422 && (e.invalidIndices.isEmpty() || index in e.invalidIndices)
                            store.updateEntry(row.copy(state = if (rejected) "needs_attention" else "pending", error = if (rejected) "validation_422: comprueba fecha y datos originales" else null))
                        }
                    }
                }
                throw e
            }
        }
    }
    suspend fun uploadFlags(api: CoreApi) {
        for (flag in store.flags().filter { it.sentAt == null }) {
            val result = api.flag(FlagPayload(flag.id, flag.questionId, flag.flaggedAt, flag.kind))
            requireProtocol(result.id == flag.id && result.status in listOf("recorded", "duplicate", "unknown_question", "conflict") && result.acknowledged == (result.status != "conflict"))
            if (result.status == "conflict") throw IllegalStateException("La marca de revisión tiene un conflicto de UUID y sigue guardada.")
            // Una marca de explicación no oculta nada: una vez enviada no hace falta conservarla.
            if (flag.kind == "explanation") store.deleteFlag(flag.id) else store.putFlag(flag.copy(sentAt = Instant.now().toString()))
        }
    }
    private suspend fun applyRecords(generation: String, records: List<SyncRecord>) {
        for (record in records) {
            val previous = store.record(generation, record.entity, record.id)
            if (previous != null && previous.revision >= record.revision) continue
            if (record.entity == "question" && !record.deleted && previous?.deleted == true) {
                store.flags().filter { it.questionId == record.id && it.sentAt != null }.forEach { store.deleteFlag(it.id) }
            }
            val courseId = if (!record.deleted && record.entity == "question") record.question().course_id else 0
            val groupId = if (!record.deleted && record.entity == "course") record.course().review_group_id else 0
            store.putRecord(ReplicaRow(generation, record.entity, record.id, record.revision, record.deleted, courseId, groupId, if (record.deleted) null else record.data.toString()))
        }
    }
    private suspend fun noteCanonicalRecords(ids: Set<String>, records: List<SyncRecord>) {
        val questions = records.filter { it.entity == "question" }.map { it.id }.toSet()
        ids.forEach { id -> store.archive(id)?.let { if (it.questionId in questions) repository.putMeta("canonical_seen:$id", true) } }
    }
    private suspend fun reconcile(ids: Set<String>, page: SyncPage) {
        ids.forEach { id -> store.archive(id)?.let { row ->
            if (row.reconciledAt == null && repository.meta<Boolean>("canonical_seen:$id") == true) {
                store.putArchive(row.copy(reconciledAt = page.generated_at, countsInUsage = row.state == "acknowledged" && row.outcome?.let { decode<Outcome>(it).status != "unknown_question" } == true))
                if (store.outbox().none { it.questionId == row.questionId }) { store.deleteProvisional(row.questionId); store.deleteProgress(row.questionId) }
                store.deleteMeta("canonical_seen:$id")
            }
        } }
    }
    suspend fun applyBootstrapPage(expected: Bootstrap, page: SyncPage, reconcileIds: Set<String>) {
        page.validate()
        requireProtocol(!page.has_more || page.next_cursor != expected.cursor)
        if (expected.phase == "bootstrap" && !page.has_more) requireProtocol(!page.changes_cursor.isNullOrEmpty())
        db.withTransaction {
            requireProtocol(repository.meta<Bootstrap>("bootstrap") == expected)
            applyRecords(expected.generation, page.records)
            noteCanonicalRecords(reconcileIds, page.records)
            val next = expected.copy(phase = if (expected.phase == "bootstrap" && !page.has_more) "changes" else expected.phase,
                cursor = if (expected.phase == "bootstrap" && !page.has_more) page.changes_cursor else page.next_cursor, pages = expected.pages + 1, records = expected.records + page.records.size)
            if (expected.phase == "changes" && !page.has_more) {
                repository.putMeta("replica", ReplicaMeta(expected.serverId, expected.generation, page.next_cursor, page.parameters, page.daily_usage, page.generated_at, Instant.now().toString()))
                store.deleteMeta("bootstrap"); reconcile(reconcileIds, page)
            } else repository.putMeta("bootstrap", next)
        }
    }
    suspend fun applyDeltaPage(expected: ReplicaMeta, page: SyncPage, reconcileIds: Set<String>) {
        page.validate(); requireProtocol(!page.has_more || page.next_cursor != expected.cursor)
        db.withTransaction {
            requireProtocol(repository.meta<ReplicaMeta>("replica") == expected)
            applyRecords(expected.activeGeneration, page.records)
            noteCanonicalRecords(reconcileIds, page.records)
            repository.putMeta("replica", expected.copy(cursor = page.next_cursor, parameters = page.parameters, daily_usage = page.daily_usage, generated_at = page.generated_at, syncedAt = if (page.has_more) expected.syncedAt else Instant.now().toString()))
            if (!page.has_more) reconcile(reconcileIds, page)
        }
    }
    private suspend fun download(api: CoreApi, serverId: String, reconcileIds: Set<String>) {
        if (repository.meta<ReplicaMeta>("replica") == null && repository.meta<Bootstrap>("bootstrap") == null) repository.putMeta("bootstrap", Bootstrap(serverId, UUID.randomUUID().toString()))
        var pages = 0
        while (true) {
            status("downloading", "Descargando catálogo y cambios…", ++pages)
            requireProtocol(pages <= 100000)
            val staging = repository.meta<Bootstrap>("bootstrap")
            if (staging != null) {
                requireProtocol(staging.serverId == serverId)
                val page = api.page(staging.phase == "bootstrap", staging.cursor)
                applyBootstrapPage(staging, page, reconcileIds)
                if (staging.phase == "changes" && !page.has_more) break
            } else {
                val meta = repository.meta<ReplicaMeta>("replica") ?: throw ProtocolException()
                requireProtocol(meta.serverId == serverId)
                val page = api.page(false, meta.cursor); applyDeltaPage(meta, page, reconcileIds)
                if (!page.has_more) break
            }
        }
    }
}
