package es.flashback.mobile.domain

import java.time.Duration
import java.time.Instant
import kotlin.math.*

const val FSRS_VERSION = "flashback-fsrs-5-v1"
val DEFAULT_WEIGHTS = listOf(0.2121, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796, 1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912)
data class CardState(val state: String = "new", val due: Instant? = null, val stability: Double = 0.0, val difficulty: Double = 0.0, val reps: Long = 0, val lapses: Long = 0, val lastReview: Instant? = null)
interface Scheduler {
    val version: String
    fun retrievability(stability: Double, elapsedDays: Double): Double
    fun schedule(state: CardState, rating: Int, now: Instant): CardState
}
class FSRSScheduler(private val w: List<Double> = DEFAULT_WEIGHTS) : Scheduler {
    init { require(w.size == 19) }
    override val version = FSRS_VERSION
    private val decay = -0.5
    private val factor = 0.9.pow(1 / decay) - 1
    override fun retrievability(stability: Double, elapsedDays: Double) = if (stability <= 0) 0.0 else (1 + factor * elapsedDays / stability).pow(decay)
    fun intervalDays(stability: Double) = (stability / factor) * (0.9.pow(1 / decay) - 1)
    private fun initialDifficulty(rating: Int) = (w[4] - exp(w[5] * (rating - 1)) + 1).coerceIn(1.0, 10.0)
    override fun schedule(state: CardState, rating: Int, now: Instant): CardState {
        require(rating in 1..4)
        val difficulty: Double
        val stability: Double
        if (state.state == "new") {
            stability = w[rating - 1]; difficulty = initialDifficulty(rating)
        } else {
            val duration = Duration.between(state.lastReview ?: now, now)
            val elapsed = maxOf((duration.seconds + duration.nano / 1_000_000_000.0) / 86400.0, 0.0)
            val r = retrievability(state.stability, elapsed)
            val d = state.difficulty - w[6] * (rating - 3)
            difficulty = (w[7] * initialDifficulty(4) + (1 - w[7]) * d).coerceIn(1.0, 10.0)
            stability = when {
                state.state in listOf("learning", "relearning") -> state.stability * exp(w[17] * (rating - 3 + w[18]))
                rating == 1 -> minOf(w[11] * state.difficulty.pow(-w[12]) * ((state.stability + 1).pow(w[13]) - 1) * exp(w[14] * (1 - r)), state.stability)
                else -> state.stability * (1 + exp(w[8]) * (11 - state.difficulty) * state.stability.pow(-w[9]) * (exp(w[10] * (1 - r)) - 1) * (if (rating == 2) w[15] else 1.0) * (if (rating == 4) w[16] else 1.0))
            }
        }
        val due = if (rating == 1) now.plusSeconds(600) else now.plusSeconds(maxOf(1L, Math.rint(intervalDays(stability)).toLong()) * 86400)
        return CardState(if (rating == 1) { if (state.state == "new") "learning" else "relearning" } else "review", due, stability, difficulty, state.reps + 1, state.lapses + if (rating == 1) 1 else 0, now)
    }
}
// El Core aún no publica estos umbrales; son los valores de D23.
const val DEFAULT_FAST_MS = 4000L
const val DEFAULT_SLOW_MS = 12000L
fun rating(correct: Boolean, elapsedMs: Long, fastMs: Long = DEFAULT_FAST_MS, slowMs: Long = DEFAULT_SLOW_MS) = when { !correct -> 1; elapsedMs > slowMs -> 2; elapsedMs < fastMs -> 4; else -> 3 }
