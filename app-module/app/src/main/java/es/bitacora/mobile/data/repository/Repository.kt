package es.bitacora.mobile.data.repository

import androidx.room.withTransaction
import es.bitacora.mobile.data.local.*
import es.bitacora.mobile.data.remote.*
import es.bitacora.mobile.domain.*
import es.bitacora.mobile.security.*
import io.ktor.http.*
import kotlinx.coroutines.flow.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.*
import java.time.*
import java.util.UUID

data class Dashboard(val settings: Settings = Settings(), val meta: ReplicaMeta? = null, val bootstrap: Bootstrap? = null, val records: List<ReplicaRow> = emptyList(), val sessions: List<ReviewSession> = emptyList(), val outbox: List<OutboxRow> = emptyList(), val history: List<ArchiveRow> = emptyList(), val overview: Overview? = null, val streak: Streak? = null) {
    val courses get() = records.filter { it.entity == "course" && !it.deleted }.map { decode<Course>(it.json!!) }.sortedBy { it.id }
    val groups get() = records.filter { it.entity == "review_group" && !it.deleted }.map { decode<Group>(it.json!!) }.sortedBy { it.id }
    val currentSession get() = sessions.firstOrNull { it.serverId == settings.serverId && it.state != "completed" }
}
class Repository(val db: BitacoraDatabase, val preferences: Preferences, val vault: TokenStore, val mutex: Mutex = Mutex(), private val apiFactory: (String, String) -> CoreApi = { url, token -> CoreApi(url, token) }) {
    val store = db.store()
    private val content = combine(store.watchRecords(), store.watchMeta(), store.watchSessions(), store.watchOutbox(), store.watchArchives()) { records, metadata, sessions, outbox, history ->
        val meta = metadata.firstOrNull { it.key == "replica" }?.let { decode<ReplicaMeta>(it.json) }
        Dashboard(meta = meta, bootstrap = metadata.firstOrNull { it.key == "bootstrap" }?.let { decode(it.json) }, records = records.filter { it.generation == meta?.activeGeneration }, sessions = sessions.map { decode(it.json) }, outbox = outbox, history = history, overview = metadata.firstOrNull { it.key == "overview" }?.let { decode(it.json) }, streak = metadata.firstOrNull { it.key == "streak" }?.let { decode(it.json) })
    }
    val dashboard: Flow<Dashboard> = combine(content, preferences.flow) { data, settings -> data.copy(settings = settings, sessions = data.sessions.filter { it.serverId == settings.serverId }, outbox = data.outbox.filter { it.serverId == settings.serverId }, history = data.history.filter { it.serverId == settings.serverId }) }
    suspend inline fun <reified T> meta(key: String): T? = store.meta(key)?.let { decode<T>(it.json) }
    suspend inline fun <reified T> putMeta(key: String, value: T) = store.putMeta(MetaRow(key, wire.encodeToString(value)))
    suspend fun api(): CoreApi {
        val config = preferences.get(); require(config.endpoint.isNotEmpty()) { "Configura primero la conexión al Core." }
        val token = vault.read(config.serverId) ?: throw IllegalStateException("Introduce tu token review para sincronizar.")
        return apiFactory(normalizeEndpoint(config.endpoint, config.debugHttp), token)
    }
    suspend fun connect(endpoint: String, token: String, allowHttp: Boolean, identityChoice: String) = mutex.withLock {
        val normalized = normalizeEndpoint(endpoint, allowHttp); require(token.trim().isNotEmpty()) { "Introduce el token review." }
        apiFactory(normalized, token.trim()).overview()
        val old = preferences.get()
        val changed = old.endpoint.isNotEmpty() && old.endpoint != normalized
        if (changed) require(identityChoice in listOf("same", "new")) { "Confirma si las dos direcciones corresponden al mismo Core." }
        val id = if (old.serverId.isNotEmpty() && (!changed || identityChoice == "same")) old.serverId else UUID.randomUUID().toString()
        db.withTransaction {
            if (changed && identityChoice == "new") {
                require(store.outbox().none { it.serverId == old.serverId }) { "Hay respuestas pendientes o conflictos. Exporta y resuélvelos antes de cambiar de Core." }
                store.clearRecords(); listOf("replica", "bootstrap", "overview", "streak", "syncControl").forEach { store.deleteMeta(it) }
            }
            putMeta("binding", id)
        }
        vault.save(id, token.trim()); preferences.connection(normalized, id, allowHttp); store.deleteMeta("syncControl")
    }
    suspend fun disconnect() = mutex.withLock {
        val config = preferences.get()
        db.withTransaction {
            require(store.outbox().none { it.serverId == config.serverId }) { "Exporta y resuelve los pendientes antes de olvidar el token." }
            vault.forget(config.serverId)
        }
    }
    suspend fun resetCatalog() = mutex.withLock {
        val config = preferences.get(); require(config.serverId.isNotEmpty())
        putMeta("bootstrap", Bootstrap(config.serverId, UUID.randomUUID().toString()))
    }
    suspend fun archiveConflict(id: String) = mutex.withLock {
        db.withTransaction {
            val row = store.entry(id) ?: error("No se encuentra la respuesta.")
            require(row.state == "needs_attention")
            store.putArchive(ArchiveRow(row.id, row.serverId, row.sessionId, row.questionId, row.payload, row.wasNew, "archived", null, row.error, Instant.now().toString()))
            store.deleteEntry(id)
        }
    }
    suspend fun discardPending(confirmation: String) = mutex.withLock {
        require(confirmation == "BORRAR RESPUESTAS") { "Escribe BORRAR RESPUESTAS para confirmar la pérdida irreversible." }
        db.withTransaction { store.discardOutbox() }
    }
    suspend fun admin(path: String, method: HttpMethod, body: JsonElement?, temporaryToken: String) = mutex.withLock {
        require(temporaryToken.isNotEmpty())
        api().request(path, method, body, temporaryToken)
    }
    suspend fun plan(criteria: Criteria, now: Instant = Instant.now()): Plan = db.withTransaction { planInTransaction(criteria, now) }
    suspend fun planInTransaction(criteria: Criteria, now: Instant): Plan {
        val meta = meta<ReplicaMeta>("replica") ?: error("Descarga primero un catálogo completo del Core.")
        require(meta.serverId == preferences.get().serverId)
        require(meta<String>("binding")?.let { it == meta.serverId } != false) { "La conexión cambió. Vuelve a abrir la sesión con el Core correcto." }
        require(criteria.mode == "auto" || criteria.mode == "manual")
        require(criteria.mode != "manual" || criteria.courseSlugs.isNotEmpty() || criteria.groupIds.isNotEmpty()) { "Selecciona al menos una asignatura o grupo." }
        val records = store.records(meta.activeGeneration)
        val courses = records.filter { it.entity == "course" && !it.deleted }.map { decode<Course>(it.json!!) }
        val groups = records.filter { it.entity == "review_group" && !it.deleted }.map { decode<Group>(it.json!!) }.associateBy { it.id }
        val exactWeights = records.filter { it.entity == "review_group" && !it.deleted }.associate { it.id.toLong() to wire.parseToJsonElement(it.json!!).jsonObject.getValue("weight").jsonPrimitive.content.toBigDecimal() }
        val eligible = courses.filter { (criteria.mode == "manual" || groups[it.review_group_id]?.enabled == true) && (criteria.courseSlugs.isEmpty() || it.slug in criteria.courseSlugs) && (criteria.groupIds.isEmpty() || it.review_group_id in criteria.groupIds) }.associateBy { it.id }
        val pending = store.outbox().filter { it.serverId == meta.serverId }
        val history = store.archives().filter { it.serverId == meta.serverId }
        val blocked = (pending.map { it.questionId } + history.filter { it.reconciledAt == null }.map { it.questionId }).toMutableSet()
        store.sessions().filter { it.serverId == meta.serverId && it.state != "completed" }.forEach { row -> decode<ReviewSession>(row.json).items.filter { it.skipped == null }.forEach { blocked += it.question.id } }
        var invalid = 0
        val candidates = records.mapNotNull { row ->
            if (row.entity != "question" || row.deleted || row.id in blocked) return@mapNotNull null
            val q = decode<Question>(row.json!!); val course = eligible[q.course_id] ?: return@mapNotNull null
            if (!Mcq.valid(q, meta.parameters.distractors_shown)) { invalid++; return@mapNotNull null }
            val state = q.state; val fresh = state.state == "new" && state.reps == 0L && state.last_review == null
            if (state.due?.let { instant(it) > now } == true || (!fresh && state.due == null)) return@mapNotNull null
            val elapsed = state.last_review?.let { Duration.between(instant(it), now).toMillis().coerceAtLeast(0) / 86400000.0 } ?: 0.0
            Candidate(q.id, q.course_id, course.review_group_id, fresh, if (fresh) null else Planning.retrievability(state.stability, elapsed), state.due,
                SessionItem(q, row.revision, course.name, groups[course.review_group_id]?.name ?: "", course.review_group_id, emptyList(), isNew = fresh))
        }
        val usage = effectiveUsage(meta, pending, history, now)
        val selected = Planning.select(candidates, groups.mapValues { it.value.weight }, minOf(criteria.limit.coerceIn(1,500).toLong(), usage.dailyRemaining).toInt(), usage.newRemaining, (Planning.ordinal(usage.today) + usage.reviews).toBigInteger(), exactWeights)
        return Plan(selected.map { it.item!!.copy(options = Mcq.options(it.item.question, meta.parameters.distractors_shown)) }, usage, invalid, selected.count { !it.isNew }, selected.count { it.isNew })
    }
    suspend fun createSession(criteria: Criteria): ReviewSession = db.withTransaction {
        val server = preferences.get().serverId
        require(meta<String>("binding")?.let { it == server } != false) { "La conexión está cambiando. Reintenta." }
        store.sessions().firstOrNull { it.serverId == server && it.state != "completed" }?.let { return@withTransaction decode<ReviewSession>(it.json) }
        val plan = planInTransaction(criteria, Instant.now()); require(plan.items.isNotEmpty()) { "No hay preguntas disponibles según el último estado. Sincroniza para actualizar el catálogo." }
        val now = Instant.now().toString()
        ReviewSession(UUID.randomUUID().toString(), server, criteria, plan.items, createdAt = now, updatedAt = now).also { saveSession(it) }
    }
    suspend fun session(id: String): ReviewSession = store.session(id)?.let { decode(it.json) } ?: error("No se encuentra la sesión local.")
    suspend fun saveSession(session: ReviewSession) = store.putSession(SessionRow(session.id, session.serverId, session.state, session.updatedAt, wire.encodeToString(session)))
    suspend fun answer(id: String, expected: Int, selected: String, elapsedMs: Long): ReviewSession = db.withTransaction {
        val session = session(id); require(session.serverId == preferences.get().serverId) { "Esta sesión pertenece a otro Core." }
        require(meta<String>("binding")?.let { it == session.serverId } != false) { "Esta sesión pertenece a otro Core." }
        if (session.current != expected) return@withTransaction session
        val item = session.items[expected]
        if (item.reviewId != null) return@withTransaction session
        require(item.skipped == null && item.options.any { it.id == selected })
        val meta = meta<ReplicaMeta>("replica") ?: error("No hay catálogo activo.")
        require(meta.serverId == session.serverId) { "Esta sesión pertenece a otro Core." }
        require(store.record(meta.activeGeneration, "question", item.question.id)?.deleted == false) { "Esta pregunta se ha retirado. Su respuesta no se ha guardado; continúa con la siguiente." }
        val payload = ReviewPayload(UUID.randomUUID().toString(), item.question.id, selected == item.correctOptionId, maxOf(item.elapsedMs, elapsedMs).coerceIn(0,86400000), Instant.now().toString())
        store.insertEntry(OutboxRow(payload.id, session.serverId, session.id, payload.question_id, wire.encodeToString(payload), payload.reviewed_at, item.isNew))
        val items = session.items.toMutableList(); items[expected] = item.copy(selectedOptionId = selected, reviewId = payload.id, correct = payload.correct, elapsedMs = payload.elapsed_ms)
        session.copy(items = items, state = "active", updatedAt = payload.reviewed_at).also { saveSession(it) }
    }
    suspend fun timer(id: String, expected: Int, elapsedMs: Long) = db.withTransaction {
        val session = session(id); val item = session.items.getOrNull(expected)
        if (session.current == expected && item != null && item.reviewId == null && item.skipped == null) {
            val items = session.items.toMutableList(); items[expected] = item.copy(elapsedMs = maxOf(item.elapsedMs, elapsedMs).coerceIn(0,86400000))
            saveSession(session.copy(items = items))
        }
    }
    suspend fun pause(id: String) = db.withTransaction { val session = session(id); if (session.state != "completed") saveSession(session.copy(state = "paused", updatedAt = Instant.now().toString())) }
    suspend fun advance(id: String, expected: Int): ReviewSession = db.withTransaction {
        val session = session(id)
        if (session.current != expected || session.state == "completed") return@withTransaction session
        val item = session.items[expected]; require(item.reviewId != null || item.skipped != null) { "Confirma la respuesta antes de avanzar." }
        val last = expected + 1 >= session.items.size
        session.copy(current = if (last) expected else expected + 1, state = if (last) "completed" else "active", updatedAt = Instant.now().toString()).also { saveSession(it) }
    }
    suspend fun skipWithdrawn(id: String) = db.withTransaction {
        val session = session(id); val meta = meta<ReplicaMeta>("replica") ?: return@withTransaction
        if (meta.serverId != session.serverId) return@withTransaction
        val items = session.items.map { item ->
            if (item.reviewId == null && item.skipped == null && store.record(meta.activeGeneration, "question", item.question.id)?.deleted != false) item.copy(skipped = "Esta pregunta ya no está disponible en el Core.") else item
        }
        if (items != session.items) saveSession(session.copy(items = items))
    }
}

fun effectiveUsage(meta: ReplicaMeta, pending: List<OutboxRow>, history: List<ArchiveRow>, now: Instant): Usage {
    val today = Planning.localDate(now, meta.parameters.user_timezone); val sameDay = today == meta.daily_usage.local_date
    data class Local(val question: String, val payload: ReviewPayload, val wasNew: Boolean)
    val local = (pending.filter { it.serverId == meta.serverId }.map { Local(it.questionId, decode(it.payload), it.wasNew) } +
        history.filter { it.serverId == meta.serverId && it.outcome?.let { v -> decode<Outcome>(v).status } != "unknown_question" && (!it.countsInUsage || !sameDay) }.map { Local(it.questionId, decode(it.payload), it.wasNew) })
        .filter { Planning.localDate(instant(it.payload.reviewed_at), meta.parameters.user_timezone) == today }
    val reviews = (if (sameDay) meta.daily_usage.reviews_today else 0) + local.size
    val fresh = (if (sameDay) meta.daily_usage.new_answered_today else 0) + local.filter { it.wasNew }.map { it.question }.distinct().size
    return Usage(today, reviews, fresh, maxOf(0, minOf(if (sameDay) meta.daily_usage.daily_budget_remaining else Long.MAX_VALUE, meta.parameters.daily_question_budget - reviews)), maxOf(0, minOf(if (sameDay) meta.daily_usage.new_budget_remaining else Long.MAX_VALUE, meta.parameters.new_questions_per_day - fresh)), !sameDay || local.isNotEmpty(), local.size)
}
