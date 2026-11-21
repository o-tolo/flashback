package es.flashback.mobile.data.repository

import androidx.room.withTransaction
import es.flashback.mobile.data.local.*
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.domain.*
import es.flashback.mobile.security.*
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
    val catalog: CatalogCounts get() = catalogCounts(records.filter { it.entity == "question" && !it.deleted }.map { decode<Question>(it.json!!) })
    val localStreak: Long get() {
        val m = meta ?: return 0
        return localStreak(m, outbox, history, streak, Instant.now())
    }
    val currentSession get() = sessions.firstOrNull { it.serverId == settings.serverId && it.state != "completed" }
}
class Repository(val db: FlashbackDatabase, val preferences: Preferences, val vault: TokenStore, val mutex: Mutex = Mutex(), private val apiFactory: (String, String) -> CoreApi = { url, token -> CoreApi(url, token) }) {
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
                require(store.outbox().none { it.serverId == old.serverId } && store.flags().none { it.sentAt == null }) { "Hay respuestas pendientes o conflictos. Exporta y resuélvelos antes de cambiar de Core." }
                store.clearRecords(); store.provisionalStates().forEach { store.deleteProvisional(it.questionId) }; store.provisionalProgress().forEach { store.deleteProgress(it.questionId) }; store.flags().forEach { store.deleteFlag(it.id) }; listOf("replica", "bootstrap", "overview", "streak", "syncControl").forEach { store.deleteMeta(it) }
            }
            putMeta("binding", id)
        }
        vault.save(id, token.trim()); preferences.connection(normalized, id, allowHttp); store.deleteMeta("syncControl")
    }
    suspend fun disconnect() = mutex.withLock {
        val config = preferences.get()
        db.withTransaction {
            require(store.outbox().none { it.serverId == config.serverId } && store.flags().none { it.sentAt == null }) { "Exporta y resuelve los pendientes antes de olvidar el token." }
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
        val canSchedule = meta.parameters.offline_rescheduling && meta.parameters.scheduler_version == FSRS_VERSION
        val provisional = store.provisionalStates().associateBy { it.questionId }
        val progress = store.provisionalProgress().associateBy { it.questionId }
        val blocked = store.flags().filter { it.kind == "wrong" }.map { it.questionId }.toMutableSet()
        if (!canSchedule) blocked += pending.map { it.questionId } + history.filter { it.reconciledAt == null }.map { it.questionId }
        store.sessions().filter { it.serverId == meta.serverId && it.state != "completed" }.forEach { row -> decode<ReviewSession>(row.json).items.filter { it.skipped == null }.forEach { blocked += it.question.id } }
        var invalid = 0
        // Estado efectivo de cada pregunta: el del Core con lo contestado sin sincronizar encima (FSRS y desbloqueo provisionales).
        val live = records.filter { it.entity == "question" && !it.deleted }.associate { it.id to (it to effectiveQuestion(decode<Question>(it.json!!), provisional[it.id], progress[it.id])) }
        // v3: bloqueo por prerrequisitos y propagación del fallo, sobre TODAS las preguntas publicadas (no solo las de las asignaturas elegidas).
        val v3 = meta.parameters.selection_version in GRAPH_SELECTIONS
        val gates = if (v3) live.values.map { it.second }.filter { Mcq.valid(it, meta.parameters.distractors_shown) }.associate { it.id to gateOf(it) } else emptyMap()
        val locked = Planning.blockedNew(gates); val propagated = Planning.failureDue(gates)
        val candidates = live.values.mapNotNull { (row, q) ->
            if (row.id in blocked) return@mapNotNull null
            val course = eligible[q.course_id] ?: return@mapNotNull null
            if (!Mcq.valid(q, meta.parameters.distractors_shown)) { invalid++; return@mapNotNull null }
            val state = q.state; val fresh = isNewState(state)
            if (row.id in locked) return@mapNotNull null
            // Un padre vencido por propagación del fallo es elegible aunque su due sea futuro; una nueva con due futuro no.
            if (state.due?.let { instant(it) > now } == true && (fresh || row.id !in propagated)) return@mapNotNull null
            if (!fresh && state.due == null) return@mapNotNull null
            val elapsed = state.last_review?.let { Duration.between(instant(it), now).toMillis().coerceAtLeast(0) / 86400000.0 } ?: 0.0
            Candidate(q.id, q.course_id, course.review_group_id, fresh, if (fresh) null else Planning.retrievability(state.stability, elapsed), state.due,
                SessionItem(q, row.revision, course.name, groups[course.review_group_id]?.name ?: "", course.review_group_id, emptyList(), isNew = fresh), state.last_review?.let { instant(it) })
        }
        val usage = effectiveUsage(meta, pending, history, now)
        val selected = Planning.select(candidates, groups.mapValues { it.value.weight }, minOf(criteria.limit.coerceIn(1,500).toLong(), usage.dailyRemaining).toInt(), usage.newRemaining, (Planning.ordinal(usage.today) + usage.reviews).toBigInteger(), exactWeights, meta.parameters.selection_version, now)
        return Plan(selected.map { it.item!!.copy(options = Mcq.options(it.item.question, meta.parameters.distractors_shown)) }, usage, invalid, selected.count { !it.isNew }, selected.count { it.isNew })
    }
    suspend fun createSession(criteria: Criteria, now: Instant = Instant.now()): ReviewSession = db.withTransaction {
        val server = preferences.get().serverId
        require(meta<String>("binding")?.let { it == server } != false) { "La conexión está cambiando. Reintenta." }
        store.sessions().firstOrNull { it.serverId == server && it.state != "completed" }?.let { return@withTransaction decode<ReviewSession>(it.json) }
        val plan = planInTransaction(criteria, now); require(plan.items.isNotEmpty()) { "No hay preguntas disponibles según el último estado. Sincroniza para actualizar el catálogo." }
        val timestamp = now.toString()
        ReviewSession(UUID.randomUUID().toString(), server, criteria, plan.items, createdAt = timestamp, updatedAt = timestamp).also { saveSession(it) }
    }
    suspend fun session(id: String): ReviewSession = store.session(id)?.let { decode(it.json) } ?: error("No se encuentra la sesión local.")
    suspend fun saveSession(session: ReviewSession) = store.putSession(SessionRow(session.id, session.serverId, session.state, session.updatedAt, wire.encodeToString(session)))
    suspend fun answer(id: String, expected: Int, selected: String, elapsedMs: Long, now: Instant = Instant.now()): ReviewSession = db.withTransaction {
        val session = session(id); require(session.serverId == preferences.get().serverId) { "Esta sesión pertenece a otro Core." }
        require(meta<String>("binding")?.let { it == session.serverId } != false) { "Esta sesión pertenece a otro Core." }
        if (session.current != expected) return@withTransaction session
        val item = session.items[expected]
        if (item.reviewId != null) return@withTransaction session
        require(item.skipped == null && item.options.any { it.id == selected } && store.flags().none { it.questionId == item.question.id && it.kind == "wrong" })
        val meta = meta<ReplicaMeta>("replica") ?: error("No hay catálogo activo.")
        require(meta.serverId == session.serverId) { "Esta sesión pertenece a otro Core." }
        require(store.record(meta.activeGeneration, "question", item.question.id)?.deleted == false) { "Esta pregunta se ha retirado. Su respuesta no se ha guardado; continúa con la siguiente." }
        val payload = ReviewPayload(UUID.randomUUID().toString(), item.question.id, selected == item.correctOptionId, maxOf(item.elapsedMs, elapsedMs).coerceIn(0,86400000), now.toString())
        store.insertEntry(OutboxRow(payload.id, session.serverId, session.id, payload.question_id, wire.encodeToString(payload), payload.reviewed_at, item.isNew))
        // Desbloqueo local inmediato (GRAFO.md §8.3): un acierto habilita a los hijos en la siguiente planificación, sin conexión ni FSRS.
        val canonical = decode<Question>(store.record(meta.activeGeneration, "question", item.question.id)!!.json!!).state
        val unlocked = listOfNotNull(canonical.unlocked_at, store.progress(item.question.id)?.unlockedAt).minByOrNull { instant(it) } ?: if (payload.correct) payload.reviewed_at else null
        store.putProgress(ProgressRow(item.question.id, unlocked, payload.correct, payload.reviewed_at, payload.id))
        if (meta.parameters.offline_rescheduling && meta.parameters.scheduler_version == FSRS_VERSION) {
            val local = store.provisional(item.question.id)
            val source = decode<Question>(store.record(meta.activeGeneration, "question", item.question.id)!!.json!!).state
            val previous = if (local != null) CardState(local.state, local.due?.let(::instant), local.stability, local.difficulty, local.reps, local.lapses, local.lastReview?.let(::instant)) else CardState(source.state, source.due?.let(::instant), source.stability, source.difficulty, source.reps, source.lapses, source.last_review?.let(::instant))
            val next = FSRSScheduler(meta.parameters.weights).schedule(previous, rating(payload.correct, payload.elapsed_ms, meta.parameters.fsrs_fast_ms, meta.parameters.fsrs_slow_ms), now)
            store.putProvisional(ProvisionalRow(item.question.id, next.state, next.due?.toString(), next.stability, next.difficulty, next.reps, next.lapses, next.lastReview?.toString(), payload.id))
        }
        val items = session.items.toMutableList(); items[expected] = item.copy(selectedOptionId = selected, reviewId = payload.id, correct = payload.correct, elapsedMs = payload.elapsed_ms)
        session.copy(items = items, state = "active", updatedAt = payload.reviewed_at).also { saveSession(it) }
    }
    suspend fun flag(id: String, expected: Int, kind: String = "wrong", now: Instant = Instant.now()) = db.withTransaction {
        require(kind == "wrong" || kind == "explanation") { "Tipo de marca desconocido." }
        val session = session(id)
        require(session.current == expected && session.serverId == preferences.get().serverId)
        val item = session.items[expected]
        require(item.reviewId != null)
        if (store.flags().none { it.questionId == item.question.id && it.kind == kind }) store.putFlag(FlagRow(UUID.randomUUID().toString(), item.question.id, now.toString(), kind = kind))
        val next = expected + 1
        saveSession(session.copy(current = if (next < session.items.size) next else expected, state = if (next < session.items.size) "active" else "completed", updatedAt = now.toString()))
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

/** Una pregunta nueva no tiene repasos: state=new, reps=0 y sin last_review (la misma regla del Core). */
fun isNewState(state: QuestionState) = state.state == "new" && state.reps == 0L && state.last_review == null
fun gateOf(q: Question) = Gate(q.id, isNewState(q.state), q.state.last_review?.let(::instant), q.state.unlocked_at != null, q.state.last_correct, q.prerequisite_question_ids)
/**
 * La pregunta del Core con lo contestado sin sincronizar encima: el FSRS provisional y el desbloqueo local. El desbloqueo es el mínimo de ambos
 * (monótono); el último resultado y el último repaso son los locales si son posteriores al del Core.
 */
fun effectiveQuestion(original: Question, fsrs: ProvisionalRow?, progress: ProgressRow?): Question {
    var state = original.state
    if (fsrs != null) state = state.copy(stability = fsrs.stability, difficulty = fsrs.difficulty, due = fsrs.due, state = fsrs.state, reps = fsrs.reps, lapses = fsrs.lapses, last_review = fsrs.lastReview)
    if (progress != null) {
        val newer = state.last_review?.let { instant(it) <= instant(progress.lastAnswerAt) } != false
        state = state.copy(unlocked_at = listOfNotNull(state.unlocked_at, progress.unlockedAt).minByOrNull { instant(it) },
            last_correct = if (newer) progress.lastCorrect else state.last_correct, last_review = if (newer) progress.lastAnswerAt else state.last_review)
    }
    return original.copy(state = state)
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

fun localStreak(meta: ReplicaMeta, pending: List<OutboxRow>, history: List<ArchiveRow>, canonical: Streak?, now: Instant): Long {
    val today = LocalDate.parse(Planning.localDate(now, meta.parameters.user_timezone))
    val local = (pending.map { decode<ReviewPayload>(it.payload).reviewed_at } + history.filter { !it.countsInUsage }.map { decode<ReviewPayload>(it.payload).reviewed_at })
        .groupingBy { LocalDate.parse(Planning.localDate(instant(it), meta.parameters.user_timezone)) }.eachCount()
    val baseDate = canonical?.local_date?.let(LocalDate::parse)
    fun count(day: LocalDate): Long = (local[day]?.toLong() ?: 0) + if (day == baseDate) canonical?.today_reviews ?: 0 else 0
    var day = if (count(today) >= meta.parameters.daily_review_goal) today else today.minusDays(1)
    var result = 0L
    while (true) {
        if (canonical != null && day == baseDate) {
            if (count(day) >= meta.parameters.daily_review_goal) result += canonical.streak + if (canonical.goal_met_today) 0 else 1
            else if (day == today.minusDays(1)) result += canonical.streak
            break
        }
        if (canonical != null && baseDate != null && day == baseDate.minusDays(1) && !canonical.goal_met_today) {
            result += canonical.streak
            break
        }
        if (count(day) < meta.parameters.daily_review_goal) break
        result++; day = day.minusDays(1)
    }
    return result
}
