package es.bitacora.mobile

import es.bitacora.mobile.data.remote.*
import es.bitacora.mobile.domain.*
import io.ktor.http.HttpMethod
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.time.Duration
import java.time.Instant
import java.util.UUID

class RealCoreTest {
    @Test fun nativeHttpAndSelectionMatchIsolatedCoreAndUuidIsAppliedOnce() = runBlocking {
        val url = System.getenv("CORE_TEST_URL")
        assumeTrue("Ejecutar mediante scripts/test-real-core.sh", !url.isNullOrEmpty())
        val now = Instant.parse(System.getenv("CORE_TEST_NOW") ?: "2026-03-29T12:00:00Z")
        val api = CoreApi(url!!,"app-test-review")
        val records = linkedMapOf<Pair<String,String>,SyncRecord>(); var cursor: String? = null; var watermark: String? = null
        var page: SyncPage
        do {
            page=api.page(true,cursor); page.records.forEach { records[it.entity to it.id] = it }; cursor=page.next_cursor; watermark=page.changes_cursor ?: watermark
        } while (page.has_more)
        assertNotNull(watermark)
        var deltaCursor=watermark!!
        do { val delta=api.page(false,deltaCursor); delta.records.forEach { records[it.entity to it.id]=it }; deltaCursor=delta.next_cursor; if (!delta.has_more) break } while (true)
        val courses=records.values.filter { it.entity=="course" && !it.deleted }.map { it.course() }.associateBy { it.id }
        val groups=records.values.filter { it.entity=="review_group" && !it.deleted }.map { it.group() }.associateBy { it.id }
        val candidates=records.values.filter { it.entity=="question" && !it.deleted }.mapNotNull { record ->
            val q=record.question(); val course=courses.getValue(q.course_id); val state=q.state
            if (!groups.getValue(course.review_group_id).enabled || !Mcq.valid(q,page.parameters.distractors_shown) || state.due?.let { instant(it)>now }==true) return@mapNotNull null
            val fresh=state.state=="new" && state.reps==0L && state.last_review==null
            if (!fresh && state.due==null) return@mapNotNull null
            val elapsed=state.last_review?.let { Duration.between(instant(it),now).toMillis().coerceAtLeast(0)/86400000.0 } ?: 0.0
            Candidate(q.id,q.course_id,course.review_group_id,fresh,if (fresh) null else Planning.retrievability(state.stability,elapsed),state.due)
        }
        val selected=Planning.select(candidates,groups.mapValues { it.value.weight },page.daily_usage.daily_budget_remaining.toInt(),page.daily_usage.new_budget_remaining,(Planning.ordinal(Planning.localDate(now,page.parameters.user_timezone))+page.daily_usage.reviews_today).toBigInteger())
        val due=api.request("/questions/due?limit=500").jsonObject.getValue("questions").jsonArray.map { it.jsonObject.getValue("id").jsonPrimitive.content }
        assertEquals(due,selected.map { it.id })
        val question=selected.first().id; val before=records.getValue("question" to question).question().state.reps
        val payload=ReviewPayload(UUID.randomUUID().toString(),question,true,1000,now.toString())
        assertEquals("applied",api.reviews(listOf(payload)).single().status)
        assertEquals("duplicate",api.reviews(listOf(payload)).single().status)
        assertEquals("conflict",api.reviews(listOf(payload.copy(correct=false))).single().status)
        val changes=mutableListOf<SyncRecord>()
        do { val delta=api.page(false,deltaCursor); changes+=delta.records; deltaCursor=delta.next_cursor; if (!delta.has_more) break } while (true)
        assertEquals(before+1,changes.last { it.entity=="question" && it.id==question }.question().state.reps)
        assertEquals(1L,api.overview().global.reviews_today)
        api.streak().validate()
        api.request("/courses/curso-11/review-group",HttpMethod.Put,buildJsonObject { put("group_id",2) },"app-test-admin")
        val moved=mutableListOf<SyncRecord>()
        do { val delta=api.page(false,deltaCursor); moved+=delta.records; deltaCursor=delta.next_cursor; if (!delta.has_more) break } while (true)
        assertEquals(2L,moved.last { it.entity=="course" && it.id=="11" }.course().review_group_id)
    }
}
