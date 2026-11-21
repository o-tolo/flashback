package es.flashback.mobile.domain

import es.flashback.mobile.data.remote.*
import java.math.BigDecimal
import java.math.BigInteger
import java.security.MessageDigest
import java.text.Normalizer
import java.time.*
import java.util.Locale
import kotlin.math.pow
import kotlin.random.Random

data class Candidate(val id: String, val courseId: Long, val groupId: Long, val isNew: Boolean, val retrievability: Double?, val due: String?, val item: SessionItem? = null, val lastReview: Instant? = null)
const val SELECTION_V1 = "weighted-finish-v1"
const val SELECTION_V2 = "weighted-finish-v2"
/** v2 más el bloqueo por prerrequisitos y la propagación del fallo al padre inmediato (GRAFO.md §8). */
const val SELECTION_V3 = "weighted-finish-v3"
/** v3 más el enfriamiento: lo repasado hace menos de [COOLDOWN] solo rellena al final de la cola (un fallo vuelve a vencer a los 10 minutos). */
const val SELECTION_V4 = "weighted-finish-v4"
/** Versiones que aplican el bloqueo por prerrequisitos y la propagación del fallo (GRAFO.md §8). */
val GRAPH_SELECTIONS = listOf(SELECTION_V3, SELECTION_V4)
/** Tiempo mínimo entre dos respuestas de la misma pregunta antes de que vuelva con prioridad normal; ventana deslizante desde `last_review`. */
val COOLDOWN: Duration = Duration.ofHours(24)
/** Datos mínimos de una pregunta publicada para decidir su bloqueo y la propagación del fallo; los mismos que usa el Core. */
data class Gate(val id: String, val isNew: Boolean, val lastReview: Instant?, val unlocked: Boolean, val lastCorrect: Boolean?, val prerequisites: List<String>)
object Planning {
    /**
     * Preguntas NUEVAS bloqueadas: algún prerrequisito aún no se ha acertado nunca. Solo afecta a las nuevas (una contestada estuvo desbloqueada)
     * y un prerrequisito ausente del catálogo no bloquea. Reproduce `planning.blocked_new` del Core.
     */
    fun blockedNew(gates: Map<String, Gate>): Set<String> =
        gates.values.filter { it.isNew && it.prerequisites.any { p -> gates[p]?.unlocked == false } }.map { it.id }.toSet()
    /**
     * Padres inmediatos vencidos porque su hijo falló después de repasarlos: la última respuesta del hijo fue incorrecta y el padre
     * (no nuevo) no se repasó después; a igualdad de instante cuenta como repasado. Reproduce `planning.failure_due` del Core.
     */
    fun failureDue(gates: Map<String, Gate>): Set<String> {
        val due = mutableSetOf<String>()
        for (child in gates.values) {
            val answered = child.lastReview ?: continue
            if (child.lastCorrect != false) continue
            for (id in child.prerequisites) {
                val parent = gates[id] ?: continue
                if (!parent.isNew && (parent.lastReview == null || answered.isAfter(parent.lastReview))) due += id
            }
        }
        return due
    }
    /** Texto de la etiqueta «estate atento» según el origen del conocimiento de la pregunta. */
    fun attentionText(code: String): String = when (code) {
        "inferred" -> "Estate atento: deducido, no figura en tus apuntes"
        "external" -> "Estate atento: conocimiento general, no está en tus apuntes"
        "conflict" -> "Estate atento: contradice otro apunte"
        else -> "Estate atento"
    }
    /** SHA-256 hexadecimal del UUID textual (UTF-8): desempate v2 que mezcla asignaturas sin usar course_id. */
    fun idHash(id: String): String = MessageDigest.getInstance("SHA-256").digest(id.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    fun weightedGroupAt(weights: Map<Long, Double>, index: BigInteger): Long {
        require(index.signum() >= 0 && weights.isNotEmpty())
        val decimal = weights.mapValues { (_, v) -> require(v.isFinite() && v > 0); BigDecimal.valueOf(v) }
        return weightedGroupAtDecimal(decimal, index)
    }
    fun weightedGroupAtDecimal(decimal: Map<Long, BigDecimal>, index: BigInteger): Long {
        require(index.signum() >= 0 && decimal.isNotEmpty() && decimal.values.all { it.signum() > 0 })
        val scale = decimal.values.maxOf { it.scale() }
        val streams = decimal.mapValues { (_, v) -> v.movePointRight(scale).toBigIntegerExact() }
        val total = streams.values.fold(BigInteger.ZERO, BigInteger::add)
        val counts = streams.mapValues { (_, v) -> index * v / total }.toMutableMap()
        var remaining = index - counts.values.fold(BigInteger.ZERO, BigInteger::add) + BigInteger.ONE
        var chosen = streams.keys.first()
        while (remaining > BigInteger.ZERO) {
            chosen = streams.keys.minWith { a, b ->
                val cmp = ((counts.getValue(a) + BigInteger.ONE) * streams.getValue(b)).compareTo((counts.getValue(b) + BigInteger.ONE) * streams.getValue(a))
                if (cmp == 0) a.compareTo(b) else cmp
            }
            counts[chosen] = counts.getValue(chosen) + BigInteger.ONE
            remaining -= BigInteger.ONE
        }
        return chosen
    }
    fun localDate(now: Instant, timezone: String): String = now.atZone(ZoneId.of(timezone)).toLocalDate().toString()
    fun ordinal(date: String): Long = LocalDate.parse(date).also { require(it.year in 1..9999) }.toEpochDay() + 719163
    fun retrievability(stability: Double, elapsedDays: Double): Double = if (stability <= 0) 0.0 else (1 + (0.9.pow(-2) - 1) * elapsedDays / stability).pow(-0.5)
    /** Enfriada (v4): no es nueva y su último repaso fue hace menos de [COOLDOWN]. Reproduce `planning.is_cooled` del Core. */
    fun isCooled(c: Candidate, now: Instant): Boolean = !c.isNew && c.lastReview != null && Duration.between(c.lastReview, now) < COOLDOWN
    /**
     * Repasos, nuevas y, en v4, enfriadas (repasadas hace menos de [COOLDOWN]) que solo rellenan lo que queda de [budget]; dentro de cada
     * grupo salen de la repasada hace más tiempo a la más reciente. En v4 [now] es obligatorio. Reproduce `planning.select_candidates` del Core.
     */
    fun select(candidates: List<Candidate>, weights: Map<Long, Double>, budget: Int, newBudget: Long, absoluteSlot: BigInteger, exactWeights: Map<Long, BigDecimal>? = null, selectionVersion: String = SELECTION_V2, now: Instant? = null): List<Candidate> {
        val cooling = selectionVersion == SELECTION_V4
        require(!cooling || now != null) { "weighted-finish-v4 necesita now para calcular el enfriamiento" }
        val cooled = if (cooling) candidates.filter { isCooled(it, now!!) }.map { it.id }.toSet() else emptySet()
        val selected = mutableListOf<Candidate>(); val lastCourse = mutableMapOf<Long, Long>(); var fresh = newBudget
        val tiebreak = if (selectionVersion == SELECTION_V1) compareBy<Candidate> { it.courseId } else compareBy<Candidate> { idHash(it.id) }
        val comparator = compareBy<Candidate> { it.retrievability ?: 1.0 }
            .thenBy { it.due?.let(::candidateInstant) ?: Instant.parse("9999-12-31T23:59:59.999999Z") }
            .then(tiebreak).thenBy { it.id }
        val cooledComparator = compareBy<Candidate> { it.lastReview ?: Instant.MAX }.then(tiebreak).thenBy { it.id }
        for (phase in if (cooling) listOf("review", "new", "cooled") else listOf("review", "new")) {
            val isNew = phase == "new"
            val pools = candidates.filter { if (phase == "cooled") it.id in cooled else it.isNew == isNew && it.id !in cooled }.groupBy { it.groupId }.mapValues { it.value.toMutableList() }.toMutableMap()
            while (pools.isNotEmpty() && selected.size < budget && (!isNew || fresh > 0)) {
                val group = if (exactWeights != null) weightedGroupAtDecimal(pools.keys.associateWith { exactWeights.getValue(it) }, absoluteSlot + selected.size.toBigInteger()) else weightedGroupAt(pools.keys.associateWith { weights.getValue(it) }, absoluteSlot + selected.size.toBigInteger())
                val pool = pools.getValue(group)
                val alternatives = pool.filter { it.courseId != lastCourse[group] }
                val chosen = (alternatives.ifEmpty { pool }).minWith(if (phase == "cooled") cooledComparator else comparator)
                selected += chosen; pool.remove(chosen); lastCourse[group] = chosen.courseId
                if (pool.isEmpty()) pools.remove(group)
                if (isNew) fresh--
            }
        }
        return selected
    }
}
/** Valor de los cupos diarios del Core que equivale a no tener límite (el máximo que admite). */
const val NO_LIMIT = 10_000L
/** Cuántas preguntas tiene el catálogo local y cuántas se han estrenado ya (al menos una respuesta). */
data class CatalogCounts(val total: Int, val started: Int) { val unseen get() = total - started }
fun catalogCounts(questions: List<Question>): CatalogCounts = CatalogCounts(questions.size, questions.count { !(it.state.state == "new" && it.state.reps == 0L && it.state.last_review == null) })
object Mcq {
    fun normalize(text: String): String = Normalizer.normalize(text, Normalizer.Form.NFKC).lowercase(Locale.ROOT)
        .replace("ß", "ss").replace("ς", "σ").replace(Regex("\\p{Cf}"), "")
        .replace(Regex("[\\p{Z}\\s\\uFEFF]+"), " ").trim().trim(' ', '.', '!', '?', '¿', '¡')
    fun valid(q: Question, shown: Int): Boolean {
        val keys = q.payload.distractors.map(::normalize)
        return shown >= 1 && normalize(q.payload.statement).isNotEmpty() && normalize(q.payload.answer).isNotEmpty() && keys.size >= shown && keys.all { it.isNotEmpty() } && keys.distinct().size == keys.size && normalize(q.payload.answer) !in keys
    }
    fun options(q: Question, shown: Int, random: Random = Random.Default): List<Option> {
        require(valid(q, shown)) { "Pregunta MCQ inválida: opciones insuficientes o repetidas." }
        return (listOf(Option("correct", q.payload.answer)) + q.payload.distractors.shuffled(random).take(shown).mapIndexed { i, s -> Option("distractor-$i", s) }).shuffled(random)
    }
}
