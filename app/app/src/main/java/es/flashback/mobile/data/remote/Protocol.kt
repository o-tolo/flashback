package es.flashback.mobile.data.remote

import es.flashback.mobile.domain.DEFAULT_FAST_MS
import es.flashback.mobile.domain.DEFAULT_SLOW_MS
import es.flashback.mobile.domain.SELECTION_V1
import es.flashback.mobile.domain.SELECTION_V2
import es.flashback.mobile.domain.SELECTION_V3
import es.flashback.mobile.domain.SELECTION_V4
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*
import java.time.*
import java.util.UUID

val wire = Json { ignoreUnknownKeys = true; encodeDefaults = true; explicitNulls = true }
const val MAX_SAFE = 9007199254740991L
fun requireProtocol(valid: Boolean) { if (!valid) throw ProtocolException() }
class ProtocolException : Exception("Versión o datos del Core incompatibles. La réplica y las respuestas se conservan.")
fun instant(value: String): Instant = try {
    OffsetDateTime.parse(value.replace(' ', 'T')).toInstant()
} catch (_: Exception) { throw ProtocolException() }
fun candidateInstant(value: String): Instant = try {
    val v = value.replace(' ', 'T')
    if (v.endsWith('Z') || Regex(".*[+-]\\d{2}:\\d{2}$").matches(v)) instant(v)
    else LocalDateTime.parse(v).toInstant(ZoneOffset.UTC)
} catch (_: Exception) { throw ProtocolException() }
fun uuid(value: String) { requireProtocol(Regex("[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}").matches(value)); UUID.fromString(value) }
fun canonicalUuid(value: String): String { uuid(value); return UUID.fromString(value).toString() }
fun count(value: Long) = requireProtocol(value in 0..MAX_SAFE)
fun identity(value: Long) = requireProtocol(value in 1..MAX_SAFE)
fun day(value: String) { requireProtocol(Regex("\\d{4}-\\d{2}-\\d{2}").matches(value) && runCatching { LocalDate.parse(value) }.isSuccess) }

@Serializable data class Course(val id: Long, val slug: String, val name: String, val description: String, val review_group_id: Long, val tags: List<String>, val created_at: String, val updated_at: String) {
    fun validate() { identity(id); identity(review_group_id); requireProtocol(slug.isNotEmpty()); instant(created_at); instant(updated_at) }
}
@Serializable data class Group(val id: Long, val name: String, val weight: Double, val enabled: Boolean, val created_at: String, val updated_at: String) {
    fun validate() { identity(id); requireProtocol(weight.isFinite() && weight > 0); instant(created_at); instant(updated_at) }
}
@Serializable data class QuestionText(val statement: String, val answer: String, val distractors: List<String>, val explanation: String)
/** `unlocked_at` (primer acierto, monótono) y `last_correct` (última respuesta) alimentan el bloqueo y la propagación del fallo (selección v3). */
@Serializable data class QuestionState(val stability: Double, val difficulty: Double, val due: String?, val state: String, val reps: Long, val lapses: Long, val last_review: String?, val unlocked_at: String? = null, val last_correct: Boolean? = null) {
    fun validate() {
        requireProtocol(stability.isFinite() && stability >= 0 && difficulty.isFinite() && difficulty in 0.0..10.0)
        requireProtocol(state in listOf("new", "learning", "review", "relearning")); count(reps); count(lapses); requireProtocol(lapses <= reps)
        due?.let(::instant); last_review?.let(::instant); unlocked_at?.let(::instant)
    }
}
/** La app no conoce el grafo: solo los prerrequisitos ya aplanados de cada pregunta y su etiqueta de atención (`inferred`, `external`, `conflict`). */
@Serializable data class Question(val id: String, val course_id: Long, val type: String, val status: String, val payload: QuestionText, val state: QuestionState, val prerequisite_question_ids: List<String> = emptyList(), val attention: String? = null) {
    fun validate() {
        uuid(id); identity(course_id); requireProtocol(type == "mcq" && status == "active"); state.validate()
        prerequisite_question_ids.forEach(::uuid); requireProtocol(prerequisite_question_ids.toSet().size == prerequisite_question_ids.size && id !in prerequisite_question_ids)
        requireProtocol(attention == null || attention in ATTENTION)
    }
}
val ATTENTION = listOf("inferred", "external", "conflict")
@Serializable data class Parameters(val scheduler_version: String, val weights: List<Double>, val desired_retention: Double, val user_timezone: String, val new_questions_per_day: Long, val daily_question_budget: Long, val daily_review_goal: Long, val distractors_shown: Int, val selection_version: String, val offline_rescheduling: Boolean, val fsrs_fast_ms: Long = DEFAULT_FAST_MS, val fsrs_slow_ms: Long = DEFAULT_SLOW_MS) {
    fun validate() {
        requireProtocol(scheduler_version.isNotEmpty() && selection_version in listOf(SELECTION_V1, SELECTION_V2, SELECTION_V3, SELECTION_V4))
        requireProtocol(weights.size == 19 && weights.all { it.isFinite() } && desired_retention.isFinite() && desired_retention in 0.0..1.0)
        requireProtocol(runCatching { ZoneId.of(user_timezone) }.isSuccess); count(new_questions_per_day); count(daily_question_budget); count(daily_review_goal); requireProtocol(distractors_shown in 1..100)
    }
}
@Serializable data class DailyUsage(val local_date: String, val reviews_today: Long, val new_answered_today: Long, val daily_budget_remaining: Long, val new_budget_remaining: Long) {
    fun validate() { day(local_date); listOf(reviews_today, new_answered_today, daily_budget_remaining, new_budget_remaining).forEach(::count) }
}
@Serializable data class SyncRecord(val entity: String, val id: String, val revision: Long, val deleted: Boolean, val data: JsonElement?) {
    fun course(): Course = wire.decodeFromJsonElement(data!!)
    fun group(): Group = wire.decodeFromJsonElement(data!!)
    fun question(): Question = wire.decodeFromJsonElement(data!!)
    fun validate() {
        count(revision); requireProtocol(id.isNotEmpty() && entity in listOf("course", "review_group", "question"))
        if (deleted) requireProtocol(data == null || data == JsonNull)
        else {
            requireProtocol(data != null && data != JsonNull)
            when(entity) {
                "course" -> course().also { it.validate(); requireProtocol(it.id.toString() == id) }
                "review_group" -> group().also { it.validate(); requireProtocol(it.id.toString() == id) }
                "question" -> question().also { it.validate(); requireProtocol(it.id == id) }
            }
        }
    }
}
@Serializable data class SyncPage(val protocol_version: Int, val records: List<SyncRecord>, val next_cursor: String, val has_more: Boolean, val changes_cursor: String? = null, val parameters: Parameters, val daily_usage: DailyUsage, val generated_at: String) {
    fun validate() {
        requireProtocol(protocol_version == 1 && records.size <= 500 && next_cursor.length in 1..2048)
        changes_cursor?.let { requireProtocol(it.length in 1..2048) }; parameters.validate(); daily_usage.validate(); instant(generated_at); records.forEach { it.validate() }
    }
}
@Serializable data class ReviewPayload(val id: String, val question_id: String, val correct: Boolean, val elapsed_ms: Long, val reviewed_at: String) {
    fun validate() { uuid(id); uuid(question_id); requireProtocol(elapsed_ms in 0..86400000 && instant(reviewed_at) >= Instant.parse("2000-01-01T00:00:00Z")) }
}
@Serializable data class ReviewBatch(val reviews: List<ReviewPayload>)
@Serializable data class Outcome(val review_id: String, val status: String, val acknowledged: Boolean, val retryable: Boolean, val reason: String?) {
    fun validate() { uuid(review_id); requireProtocol(status in listOf("applied", "duplicate", "unknown_question", "conflict") && acknowledged == (status != "conflict")) }
}
@Serializable data class Outcomes(val outcomes: List<Outcome>)
@Serializable data class Coverage(val total_chunks: Long, val covered_chunks: Long, val uncovered_chunks: Long, val ratio: Double)
@Serializable data class Counts(val active: Long, val suspended: Long, val stale: Long, val reviewable: Long, val new: Long, val due: Long, val reviews_today: Long, val questions_reviewed_today: Long, val states: Map<String, Long>, val coverage: Coverage) {
    fun validate() {
        listOf(active, suspended, stale, reviewable, new, due, reviews_today, questions_reviewed_today, coverage.total_chunks, coverage.covered_chunks, coverage.uncovered_chunks).forEach(::count)
        states.values.forEach(::count); requireProtocol(coverage.ratio.isFinite() && coverage.ratio in 0.0..1.0)
    }
}
@Serializable data class Overview(val calculated_at: String, val local_date: String, val timezone: String, val global: Counts, val courses: List<JsonObject>, val groups: List<JsonObject>, val daily_usage: DailyUsage) {
    fun validate() { instant(calculated_at); day(local_date); ZoneId.of(timezone); global.validate(); daily_usage.validate()
        (courses + groups).forEach { wire.decodeFromJsonElement<Counts>(it).validate(); identity(it.getValue("id").jsonPrimitive.long) }
        courses.forEach { requireProtocol(it["slug"]?.jsonPrimitive?.isString == true); identity(it.getValue("group_id").jsonPrimitive.long) }
        groups.forEach { requireProtocol(it["name"]?.jsonPrimitive?.isString == true && it["enabled"]?.jsonPrimitive?.booleanOrNull != null) }
    }
}
@Serializable data class Streak(val streak: Long, val active_days_streak: Long, val timezone: String, val goal: Long, val today_reviews: Long, val goal_met_today: Boolean, val local_date: String, val calculated_at: String) {
    fun validate() { listOf(streak, active_days_streak, goal, today_reviews).forEach(::count); day(local_date); instant(calculated_at); ZoneId.of(timezone) }
}
inline fun <reified T> decode(value: String): T = try { wire.decodeFromString<T>(value) } catch (_: Exception) { throw ProtocolException() }

@Serializable data class FlagPayload(val id: String, val question_id: String, val flagged_at: String, val kind: String = "wrong")
@Serializable data class FlagOutcome(val id: String, val status: String, val acknowledged: Boolean, val question_status: String? = null)
