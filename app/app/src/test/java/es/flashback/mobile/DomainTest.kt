package es.flashback.mobile

import es.flashback.mobile.data.remote.*
import es.flashback.mobile.domain.*
import es.flashback.mobile.session.VisibleTimer
import es.flashback.mobile.ui.compatibleMath
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.math.BigDecimal
import java.math.BigInteger
import java.time.Duration
import java.time.Instant
import kotlin.random.Random

fun fixture(name: String): JsonObject = wire.parseToJsonElement(DomainTest::class.java.classLoader!!.getResource(name)!!.readText()).jsonObject
fun samplePages(): List<SyncPage> = fixture("mobile-api-examples.json").getValue("bootstrap_pages").jsonArray.map { wire.decodeFromJsonElement(it) }
class DomainTest {
    @Test fun canonicalThreeTwoOneFromCore() {
        val c = fixture("core-weighted-3-2-1.json")
        val weights = c.getValue("weights").jsonObject.map { it.key.toLong() to it.value.jsonPrimitive.content.toBigDecimal() }.toMap()
        c.getValue("indices").jsonArray.forEachIndexed { i, slot ->
            assertEquals(c.getValue("expected_group_ids").jsonArray[i].jsonPrimitive.long,
                Planning.weightedGroupAtDecimal(weights, slot.jsonPrimitive.content.toBigInteger()))
        }
    }
    @Test fun canonicalWeightedStreams() {
        fixture("planning_v1.json").getValue("weighted_group_cases").jsonArray.forEach { element ->
            val c = element.jsonObject
            val weights = c.getValue("weights").jsonObject.map { it.key.toLong() to it.value.jsonPrimitive.content.toBigDecimal() }.toMap()
            c.getValue("indices").jsonArray.forEachIndexed { i, slot ->
                assertEquals(c.getValue("expected_group_ids").jsonArray[i].jsonPrimitive.long, Planning.weightedGroupAtDecimal(weights, slot.jsonPrimitive.content.toBigInteger()))
            }
        }
    }
    @Test fun canonicalAbsoluteSlots() {
        fixture("planning_v1.json").getValue("slot_cases").jsonArray.forEach { e ->
            val c = e.jsonObject
            val base = Planning.ordinal(c.getValue("local_date").jsonPrimitive.content) + c.getValue("reviews_today").jsonPrimitive.long
            c.getValue("positions").jsonArray.forEachIndexed { i, position -> assertEquals(c.getValue("absolute_slots").jsonArray[i].jsonPrimitive.long, base + position.jsonPrimitive.long) }
        }
    }
    @Test fun canonicalCandidateSelection() {
        fixture("planning_v1.json").getValue("selection_cases").jsonArray.forEach { e ->
            val c = e.jsonObject
            val courses = c.getValue("courses").jsonArray.associate { it.jsonObject.getValue("id").jsonPrimitive.long to it.jsonObject.getValue("review_group_id").jsonPrimitive.long }
            val weights = c.getValue("groups").jsonArray.associate { it.jsonObject.getValue("id").jsonPrimitive.long to it.jsonObject.getValue("weight").jsonPrimitive.double }
            val candidates = c.getValue("candidates").jsonArray.map { value ->
                val q = value.jsonObject; val course = q.getValue("course_id").jsonPrimitive.long
                Candidate(q.getValue("id").jsonPrimitive.content, course, courses.getValue(course), q.getValue("is_new").jsonPrimitive.boolean, q["retrievability"]?.jsonPrimitive?.doubleOrNull, q["due_unix"]?.jsonPrimitive?.longOrNull?.let { Instant.ofEpochSecond(it).toString() }, lastReview = q["last_review_unix"]?.jsonPrimitive?.longOrNull?.let { Instant.ofEpochSecond(it) })
            }
            assertEquals(c.getValue("expected_question_ids").jsonArray.map { it.jsonPrimitive.content }, Planning.select(candidates, weights, c.getValue("budget").jsonPrimitive.int, c.getValue("new_budget").jsonPrimitive.long, c.getValue("absolute_slot").jsonPrimitive.content.toBigInteger(), selectionVersion = c.getValue("selection_version").jsonPrimitive.content, now = c["now_unix"]?.jsonPrimitive?.longOrNull?.let { Instant.ofEpochSecond(it) }).map { it.id })
        }
    }
    @Test fun cooldownSendsRecentlyAnsweredQuestionsToTheEndOfTheQueue() {
        val now = Instant.parse("2026-03-29T12:00:00Z")
        fun q(id: String, fresh: Boolean, r: Double?, hoursAgo: Long?) = Candidate(id, 11, 2, fresh, r, if (fresh) null else "2026-03-29T00:00:00Z", lastReview = hoursAgo?.let { now.minus(Duration.ofHours(it)) })
        val failed = q("a", false, .98, 1); val review = q("b", false, .8, 72); val fresh = q("c", true, null, null)
        val weights = mapOf(2L to 1.0)
        assertEquals(listOf("b", "a", "c"), Planning.select(listOf(failed, review, fresh), weights, 10, 10, BigInteger.ZERO, selectionVersion = SELECTION_V3).map { it.id })
        assertEquals(listOf("b", "c", "a"), Planning.select(listOf(failed, review, fresh), weights, 10, 10, BigInteger.ZERO, selectionVersion = SELECTION_V4, now = now).map { it.id })
        // Rellenan lo que queda del presupuesto, de la más antigua a la más reciente, sin gastar el cupo de nuevas.
        val old = q("d", false, .99, 20); val recent = q("e", false, .99, 2)
        assertEquals(listOf("b", "d", "e"), Planning.select(listOf(recent, old, review), weights, 3, 0, BigInteger.ZERO, selectionVersion = SELECTION_V4, now = now).map { it.id })
        // Exactamente 24 h ya no está enfriada: compite por recuerdo.
        val edge = q("f", false, .1, 24)
        assertEquals(listOf("f", "b"), Planning.select(listOf(review, edge), weights, 2, 0, BigInteger.ZERO, selectionVersion = SELECTION_V4, now = now).map { it.id })
        assertThrows(IllegalArgumentException::class.java) { Planning.select(listOf(failed), weights, 1, 1, BigInteger.ZERO, selectionVersion = SELECTION_V4) }
    }
    @Test fun canonicalGateVectors() {
        fixture("planning_v1.json").getValue("gate_cases").jsonArray.forEach { e ->
            val c = e.jsonObject
            val gates = c.getValue("questions").jsonArray.associate { value ->
                val q = value.jsonObject; val id = q.getValue("id").jsonPrimitive.content
                id to Gate(id, q.getValue("is_new").jsonPrimitive.boolean, q["last_review_unix"]?.jsonPrimitive?.longOrNull?.let { Instant.ofEpochSecond(it) },
                    q.getValue("unlocked").jsonPrimitive.boolean, q["last_correct"]?.jsonPrimitive?.booleanOrNull, q.getValue("prerequisites").jsonArray.map { it.jsonPrimitive.content })
            }
            val name = c.getValue("name").jsonPrimitive.content
            assertEquals(name, c.getValue("expected_blocked_new").jsonArray.map { it.jsonPrimitive.content }, Planning.blockedNew(gates).sorted())
            assertEquals(name, c.getValue("expected_failure_due").jsonArray.map { it.jsonPrimitive.content }, Planning.failureDue(gates).sorted())
        }
    }
    @Test fun graphFieldsAreOptionalOnTheWireAndValidated() {
        val id = "00000000-0000-0000-0000-000000000001"; val parent = "00000000-0000-0000-0000-000000000002"
        val base = """{"id":"$id","course_id":1,"type":"mcq","status":"active","payload":{"statement":"s","answer":"a","distractors":["b","c","d"],"explanation":"e"},"state":{"stability":0.0,"difficulty":0.0,"due":null,"state":"new","reps":0,"lapses":0,"last_review":null}"""
        val old = decode<Question>("$base}")
        assertTrue(old.prerequisite_question_ids.isEmpty() && old.attention == null && old.state.unlocked_at == null && old.state.last_correct == null); old.validate()
        val full = decode<Question>(base.dropLast(1) + ""","unlocked_at":"2026-03-30T10:00:00Z","last_correct":false},"prerequisite_question_ids":["$parent"],"attention":"inferred"}""")
        full.validate(); assertEquals(listOf(parent), full.prerequisite_question_ids); assertEquals("inferred", full.attention); assertEquals(false, full.state.last_correct)
        listOf(full.copy(attention = "bogus"), full.copy(prerequisite_question_ids = listOf(id)), full.copy(prerequisite_question_ids = listOf(parent, parent)), full.copy(prerequisite_question_ids = listOf("no-uuid")),
            full.copy(state = full.state.copy(unlocked_at = "no-date"))).forEach { assertThrows(ProtocolException::class.java) { it.validate() } }
        assertEquals("Estate atento: contradice otro apunte", Planning.attentionText("conflict"))
    }
    @Test fun selectionVersionsThreeAndFourAreAcceptedAndUnknownOnesAreRejected() {
        val parameters = samplePages().first().parameters
        parameters.copy(selection_version = SELECTION_V3).validate()
        parameters.copy(selection_version = SELECTION_V4).validate()
        assertThrows(ProtocolException::class.java) { parameters.copy(selection_version = "weighted-finish-v5").validate() }
    }
    @Test fun idHashMatchesCoreReference() {
        // sha256 del UUID textual, calculado con hashlib en el Core.
        assertEquals("7ac1b8d7010bb6cd3a3e84e7f90136b880bbc899e428ece49333372911ab9052", Planning.idHash("00000000-0000-0000-0000-000000000001"))
    }
    @Test fun newQuestionsMixCoursesInV2AndStayOrderedInV1() {
        val pool = listOf(1L, 3L, 4L, 5L).flatMap { course -> (1..30).map { n -> Candidate("%08d-0000-0000-0000-%012d".format(course, n), course, 2, true, null, null) } }
        val v2 = Planning.select(pool, mapOf(2L to 1.0), 20, 20, BigInteger.ZERO).map { it.courseId }
        assertEquals(setOf(1L, 3L, 4L, 5L), v2.toSet())
        v2.zipWithNext().forEach { (a, b) -> assertTrue(a != b) }
        val v1 = Planning.select(pool, mapOf(2L to 1.0), 20, 20, BigInteger.ZERO, selectionVersion = SELECTION_V1).map { it.courseId }
        assertEquals(setOf(1L, 3L), v1.toSet())
    }
    @Test fun canonicalRecallCurve() {
        fixture("fsrs_v1.json").getValue("retrievability").jsonArray.forEach { e ->
            val c = e.jsonObject
            assertEquals(c.getValue("expected").jsonPrimitive.double, Planning.retrievability(c.getValue("stability").jsonPrimitive.double, c.getValue("elapsed_days").jsonPrimitive.double), 1e-14)
        }
    }
    @Test fun exactWireExponentAndHugeSlot() {
        assertEquals(1L, Planning.weightedGroupAtDecimal(mapOf(1L to BigDecimal("1e23"), 2L to BigDecimal("1e22")), BigInteger.valueOf(9)))
        val slot = BigInteger.TEN.pow(80)
        assertEquals(2L, Planning.weightedGroupAt(mapOf(2L to 1.0), slot))
        assertThrows(IllegalArgumentException::class.java) { Planning.weightedGroupAt(mapOf(1L to 0.0), BigInteger.ZERO) }
    }
    @Test fun madridMidnightAndBothDstChanges() {
        val cases = mapOf("2026-03-28T22:59:59Z" to "2026-03-28", "2026-03-28T23:00:00Z" to "2026-03-29", "2026-03-29T00:59:59Z" to "2026-03-29", "2026-03-29T01:00:00Z" to "2026-03-29", "2026-03-29T22:00:00Z" to "2026-03-30", "2026-10-24T22:00:00Z" to "2026-10-25", "2026-10-25T00:59:59Z" to "2026-10-25", "2026-10-25T01:00:00Z" to "2026-10-25", "2026-10-25T23:00:00Z" to "2026-10-26")
        cases.forEach { (now, expected) -> assertEquals(expected, Planning.localDate(Instant.parse(now), "Europe/Madrid")) }
        assertEquals(1L, Planning.ordinal("0001-01-01")); assertEquals(3652059L, Planning.ordinal("9999-12-31"))
    }
    @Test fun microsecondDueOrderingAndCourseAlternation() {
        val a = Candidate("z",11,2,false,.2,"2026-03-29T00:00:00.000001Z")
        val b = a.copy(id = "a", due = "2026-03-29T02:00:00.000002+02:00")
        assertEquals(listOf("z","a"), Planning.select(listOf(b,a), mapOf(2L to 1.0),2,0,BigInteger.ZERO).map { it.id })
        val fresh = a.copy(id="new-11",isNew=true,retrievability=null,due=null)
        val other = fresh.copy(id="new-12",courseId=12)
        assertEquals(listOf("z","new-12","new-11"), Planning.select(listOf(fresh,other,a),mapOf(2L to 1.0),3,2,BigInteger.ZERO).map { it.id })
    }
    @Test fun mcqNormalizationAndStableOptionIds() {
        assertEquals("strasse σ", Mcq.normalize(" ¡Ｓtraße\u200b  ς! "))
        val q = samplePages().flatMap { it.records }.first { it.entity == "question" && !it.deleted }.question()
        val options = Mcq.options(q,3,Random(1)); assertEquals(4,options.size); assertEquals(1,options.count { it.id == "correct" }); assertEquals(4,options.map { Mcq.normalize(it.text) }.distinct().size)
        assertFalse(Mcq.valid(q.copy(payload=q.payload.copy(distractors=listOf("a","A","b"))),3))
    }
    @Test fun protocolRejectsBeforeApplyingAnything() {
        samplePages().forEach { it.validate() }
        val p = samplePages().first()
        assertThrows(ProtocolException::class.java) { p.copy(protocol_version=2).validate() }
        assertThrows(ProtocolException::class.java) { p.copy(parameters=p.parameters.copy(selection_version="future")).validate() }
        p.copy(parameters=p.parameters.copy(offline_rescheduling=true)).validate() // H4: la capacidad puede anunciarse
        assertThrows(ProtocolException::class.java) { p.copy(parameters=p.parameters.copy(user_timezone="Unknown/Zone")).validate() }
        assertThrows(ProtocolException::class.java) { p.copy(records=listOf(p.records.first().copy(id="wrong"))).validate() }
    }
    @Test fun visibleTimeExcludesBackgroundAndFeedback() {
        var clock = 1000L; val timer = VisibleTimer(0) { clock }
        timer.resume(); clock += 50; timer.pause(); clock += 5000; assertEquals(50L,timer.value())
        timer.resume(); clock += 20; timer.pause(); assertEquals(70L,timer.value())
        val capped = VisibleTimer(86399999) { clock }; capped.resume(); clock += 100; assertEquals(86400000L,capped.value())
    }
    @Test fun markdownKeepsCodeAndConvertsDollarMathOffline() {
        assertEquals("E: \$\$x^2\$\$", compatibleMath("E: \$x^2\$"))
        assertEquals("`\$x\$`", compatibleMath("`\$x\$`"))
        assertFalse(compatibleMath("\$\\includegraphics{https://invalid/a}\$").contains("\\includegraphics"))
    }
    @Test fun catalogCountsSeparateStartedFromUnseen() {
        fun question(id: String, state: String, reps: Long, last: String?) = Question(id, 1, "mcq", "active", QuestionText("p", "r", listOf("a", "b", "c"), "e"), QuestionState(0.0, 5.0, null, state, reps, 0, last))
        val counts = catalogCounts(listOf(question("1", "new", 0, null), question("2", "new", 0, null), question("3", "review", 1, "2026-11-10T08:00:00Z"), question("4", "learning", 1, "2026-11-10T08:00:00Z")))
        assertEquals(CatalogCounts(4, 2), counts)
        assertEquals(2, counts.unseen)
    }
}
