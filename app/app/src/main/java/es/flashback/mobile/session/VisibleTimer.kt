package es.flashback.mobile.session

class VisibleTimer(initialMs: Long = 0, private val clock: () -> Long) {
    private var accumulated = initialMs.coerceIn(0,86400000)
    private var started: Long? = null
    @Synchronized fun resume() { if (started == null) started = clock() }
    @Synchronized fun pause(): Long { accumulated = value(); started = null; return accumulated }
    @Synchronized fun value(): Long = (accumulated + (started?.let { (clock() - it).coerceAtLeast(0) } ?: 0)).coerceIn(0,86400000)
}
