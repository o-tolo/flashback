package es.flashback.mobile

import es.flashback.mobile.domain.*
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant

class FsrsGoldenTest {
    @Test fun allGoldenSchedules() {
        val root = fixture("fsrs_v1.json")
        val scheduler = FSRSScheduler(root.getValue("weights").jsonArray.map { it.jsonPrimitive.double })
        val now = Instant.parse(root.getValue("now").jsonPrimitive.content + "Z")
        for (entry in root.getValue("schedule").jsonArray) {
            val c = entry.jsonObject; val b = c.getValue("before").jsonObject; val e = c.getValue("expected").jsonObject
            val last = if ("last_review" in b && b["last_review"] == JsonNull) null else now.minusMillis((c.getValue("elapsed_days").jsonPrimitive.double * 86400000).toLong())
            val state = CardState(state = b["state"]?.jsonPrimitive?.content ?: "new", stability = b["stability"]?.jsonPrimitive?.double ?: 0.0, difficulty = b["difficulty"]?.jsonPrimitive?.double ?: 0.0, reps = b["reps"]?.jsonPrimitive?.long ?: 0, lapses = b["lapses"]?.jsonPrimitive?.long ?: 0, lastReview = last)
            val result = scheduler.schedule(state, c.getValue("rating").jsonPrimitive.int, now)
            val name = c.getValue("name").jsonPrimitive.content
            assertEquals(name, e.getValue("stability").jsonPrimitive.double, result.stability, 1e-9)
            assertEquals(name, e.getValue("difficulty").jsonPrimitive.double, result.difficulty, 1e-9)
            assertEquals(name, e.getValue("reps").jsonPrimitive.long, result.reps)
            assertEquals(name, e.getValue("lapses").jsonPrimitive.long, result.lapses)
            assertEquals(name, e.getValue("state").jsonPrimitive.content, result.state)
            assertEquals(name, now.plusSeconds(e.getValue("due_seconds").jsonPrimitive.long), result.due)
            assertEquals(now, result.lastReview)
        }
    }
}
