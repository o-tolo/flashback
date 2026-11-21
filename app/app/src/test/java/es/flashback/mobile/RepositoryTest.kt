package es.flashback.mobile

import android.app.Application
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import es.flashback.mobile.data.local.*
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.data.repository.*
import es.flashback.mobile.domain.*
import es.flashback.mobile.security.*
import es.flashback.mobile.sync.*
import io.ktor.client.*
import io.ktor.client.engine.mock.*
import io.ktor.http.*
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.*
import org.junit.*
import org.junit.Assert.*
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.time.Instant
import java.util.UUID

class MemoryTokens : TokenStore {
    private val values = mutableMapOf<String,String>()
    override fun save(server: String, token: String) { values[server] = token }
    override fun read(server: String): String? = values[server]
    override fun forget(server: String) { values.remove(server) }
}
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class RepositoryTest {
    lateinit var db: FlashbackDatabase
    lateinit var repository: Repository
    lateinit var coordinator: SyncCoordinator
    val now: Instant = Instant.parse("2026-03-30T10:00:00Z")
    @Before fun setup() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Application>()
        db = Room.inMemoryDatabaseBuilder(context, FlashbackDatabase::class.java).allowMainThreadQueries().build()
        val preferences = Preferences(context); preferences.connection("https://test.invalid", "server", false)
        val token = MemoryTokens().also { it.save("server", "test") }
        val api = CoreApi("https://test.invalid", "test", HttpClient(MockEngine { respond(fixture("mobile-api-examples.json").getValue("overview").toString(), HttpStatusCode.OK, headersOf(HttpHeaders.ContentType,"application/json")) }))
        repository = Repository(db,preferences,token, apiFactory = { _, _ -> api })
        coordinator = SyncCoordinator(repository)
        repository.putMeta("binding", "server")
        seed()
    }
    @After fun close() { db.close() }
    private suspend fun seed() {
        repository.putMeta("bootstrap", Bootstrap("server", "generation"))
        samplePages().forEach { page -> coordinator.applyBootstrapPage(repository.meta<Bootstrap>("bootstrap")!!,page,emptySet()) }
        val stage = repository.meta<Bootstrap>("bootstrap")!!
        coordinator.applyBootstrapPage(stage,samplePages().last().copy(records=emptyList(),next_cursor="terminal",has_more=false),emptySet())
    }
    @Test fun responseAndSnapshotAreAtomicAndIdempotent() = runBlocking {
        val session = repository.createSession(Criteria(limit=2))
        val updated = repository.answer(session.id,0,"correct",100)
        val again = repository.answer(session.id,0,"correct",1000)
        assertEquals(updated.items[0].reviewId,again.items[0].reviewId)
        assertEquals(1,repository.store.outbox().size)
        assertEquals(100L,decode<ReviewPayload>(repository.store.outbox().single().payload).elapsed_ms)
        assertEquals(session.items[0].options,repository.session(session.id).items[0].options)
        repository.timer(session.id,0,99999)
        assertEquals(100L,repository.session(session.id).items[0].elapsedMs)
    }
    @Test fun diskFailureDoesNotConfirmOrAdvance() = runBlocking {
        val session = repository.createSession(Criteria(limit=2))
        db.openHelper.writableDatabase.execSQL("CREATE TRIGGER fail_outbox BEFORE INSERT ON outbox BEGIN SELECT RAISE(ABORT, 'disk failure'); END")
        try { repository.answer(session.id,0,"correct",100); fail("write must fail") } catch (_: android.database.sqlite.SQLiteException) { }
        assertNull(repository.session(session.id).items[0].reviewId)
        assertEquals(0,repository.store.outbox().size)
        try { repository.advance(session.id,0); fail("cannot advance") } catch (_: IllegalArgumentException) { }
        assertEquals(0,repository.session(session.id).current)
    }
    @Test fun cursorAndRecordsRollbackTogether() = runBlocking {
        val meta = repository.meta<ReplicaMeta>("replica")!!
        val question = samplePages().flatMap { it.records }.first { it.entity=="question" && !it.deleted }
        db.openHelper.writableDatabase.execSQL("CREATE TRIGGER fail_meta BEFORE INSERT ON metadata WHEN NEW.key='replica' BEGIN SELECT RAISE(ABORT, 'disk failure'); END")
        val delta = samplePages().last().copy(records=listOf(question.copy(revision=question.revision+100,deleted=true,data=null)),next_cursor="new-cursor",has_more=false)
        try { coordinator.applyDeltaPage(meta,delta,emptySet()); fail("transaction must fail") } catch (_: android.database.sqlite.SQLiteException) { }
        assertEquals(meta,repository.meta<ReplicaMeta>("replica"))
        assertFalse(repository.store.record(meta.activeGeneration,"question",question.id)!!.deleted)
    }
    @Test fun stagingIsInvisibleAndResumable() = runBlocking {
        val old = repository.meta<ReplicaMeta>("replica")!!
        val staging = Bootstrap("server","new-generation")
        repository.putMeta("bootstrap",staging)
        coordinator.applyBootstrapPage(staging,samplePages().first(),emptySet())
        assertEquals(old,repository.meta<ReplicaMeta>("replica"))
        val recovered = SyncCoordinator(repository)
        val checkpoint = repository.meta<Bootstrap>("bootstrap")!!
        assertEquals(1,checkpoint.pages)
        val invalid = samplePages().last().copy(protocol_version=2)
        try { recovered.applyBootstrapPage(checkpoint,invalid,emptySet()); fail("must reject") } catch (_: ProtocolException) { }
        assertEquals(checkpoint,repository.meta<Bootstrap>("bootstrap")); assertEquals(old,repository.meta<ReplicaMeta>("replica"))
    }
    @Test fun ackStaysBlockedUntilFinalDelta() = runBlocking {
        val session=repository.createSession(Criteria(limit=1)); val answer=repository.answer(session.id,0,"correct",20)
        repository.advance(session.id,0)
        val id=answer.items[0].reviewId!!
        val api=CoreApi("https://test.invalid","test",HttpClient(MockEngine { respond(wire.encodeToString(Outcomes(listOf(Outcome(id,"applied",true,false,null)))),HttpStatusCode.OK,headersOf(HttpHeaders.ContentType,"application/json")) }))
        coordinator.upload(api,"server")
        assertTrue(repository.store.outbox().isEmpty()); assertNull(repository.store.archive(id)!!.reconciledAt)
        assertTrue(repository.plan(Criteria(limit=500),now).items.none { it.question.id==session.items[0].question.id })
        val meta=repository.meta<ReplicaMeta>("replica")!!
        coordinator.applyDeltaPage(meta,samplePages().last().copy(records=emptyList(),next_cursor="more",has_more=true),setOf(id))
        assertNull(repository.store.archive(id)!!.reconciledAt)
        val question = samplePages().flatMap { it.records }.first { it.entity == "question" && it.id == session.items[0].question.id }
        coordinator.applyDeltaPage(repository.meta<ReplicaMeta>("replica")!!,samplePages().last().copy(records=listOf(question.copy(revision=question.revision + 100)),next_cursor="done",has_more=false),setOf(id))
        assertNotNull(repository.store.archive(id)!!.reconciledAt); assertTrue(repository.store.archive(id)!!.countsInUsage)
        assertNull(repository.store.progress(session.items[0].question.id))  // el estado provisional del desbloqueo se sustituye por el canónico
    }
    @Test fun thirtyDaysWithoutCore() = runBlocking {
        val original = repository.meta<ReplicaMeta>("replica")!!
        val parameters = original.parameters.copy(offline_rescheduling = true, daily_review_goal = 1, daily_question_budget = 500, new_questions_per_day = 500)
        val start = Instant.parse("2027-01-01T12:00:00Z")
        val usage = DailyUsage("2027-01-01", 0, 0, 500, 500)
        repository.putMeta("replica", original.copy(parameters = parameters, daily_usage = usage))
        val source = repository.store.records(original.activeGeneration).first { it.entity == "question" && !it.deleted }
        val template = decode<Question>(source.json!!)
        repeat(100) {
            val id = UUID.randomUUID().toString()
            val q = template.copy(id = id, state = QuestionState(0.0, 0.0, null, "new", 0, 0, null))
            repository.store.putRecord(source.copy(id = id, json = wire.encodeToString(q)))
        }
        repeat(30) { day ->
            val at = start.plusSeconds(day * 86400L)
            val session = repository.createSession(Criteria(limit = 1), at)
            val item = session.items.single()
            val chosen = if (day % 4 == 0) item.options.first { it.id != item.correctOptionId }.id else item.correctOptionId
            repository.answer(session.id, 0, chosen, if (day % 3 == 0) 15000 else 5000, at)
            repository.advance(session.id, 0)
            assertTrue(repository.plan(Criteria(limit = 500), at).items.none { it.question.id == item.question.id })
            assertEquals((day + 1).toLong(), localStreak(repository.meta("replica")!!, repository.store.outbox(), emptyList(), null, at))
            assertEquals(1L, effectiveUsage(repository.meta("replica")!!, repository.store.outbox(), emptyList(), at).reviews)
        }
        assertEquals(30, repository.store.outbox().size)
    }
    @Test fun flagSurvivesRestartAndIsSentOnce() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Application>()
        val name = "flags-restart.db"
        context.deleteDatabase(name)
        var disk = Room.databaseBuilder(context, FlashbackDatabase::class.java, name).allowMainThreadQueries().build()
        val meta = repository.meta<ReplicaMeta>("replica")!!
        val first = Repository(disk, repository.preferences, repository.vault)
        first.putMeta("replica", meta)
        first.putMeta("binding", "server")
        repository.store.records(meta.activeGeneration).forEach { first.store.putRecord(it) }
        val session = first.createSession(Criteria(limit = 1))
        first.answer(session.id, 0, "correct", 5000)
        first.flag(session.id, 0)
        val flag = first.store.flags().single()
        disk.close()
        disk = Room.databaseBuilder(context, FlashbackDatabase::class.java, name).addMigrations(MIGRATION_1_2).allowMainThreadQueries().build()
        try {
            val reopened = Repository(disk, repository.preferences, repository.vault)
            assertEquals(flag, reopened.store.flags().single())
            assertTrue(reopened.plan(Criteria(limit = 500)).items.none { it.question.id == flag.questionId })
            var calls = 0
            val api = CoreApi("https://test.invalid", "test", HttpClient(MockEngine { request ->
                calls++
                val payload = decode<FlagPayload>((request.body as io.ktor.http.content.TextContent).text)
                assertEquals(flag.id, payload.id)
                respond(wire.encodeToString(FlagOutcome(flag.id, "recorded", true, "flagged")), HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
            }))
            val sync = SyncCoordinator(reopened)
            sync.uploadFlags(api); sync.uploadFlags(api)
            assertEquals(1, calls)
            assertNotNull(reopened.store.flags().single().sentAt)
        } finally { disk.close(); context.deleteDatabase(name) }
    }
    @Test fun explanationFlagIsSentWithItsKindAndThenForgotten() = runBlocking {
        val session = repository.createSession(Criteria(limit = 1))
        repository.answer(session.id, 0, "correct", 5000)
        repository.flag(session.id, 0, "explanation")
        val flag = repository.store.flags().single()
        assertEquals("explanation", flag.kind)
        assertEquals("wrong", FlagRow("x", "q", "t").kind)  // por defecto, la marca clásica
        var sent: FlagPayload? = null
        val api = CoreApi("https://test.invalid", "test", HttpClient(MockEngine { request ->
            sent = decode<FlagPayload>((request.body as io.ktor.http.content.TextContent).text)
            respond(wire.encodeToString(FlagOutcome(flag.id, "recorded", true, "active")), HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
        }))
        SyncCoordinator(repository).uploadFlags(api)
        assertEquals("explanation", sent!!.kind)
        assertTrue(repository.store.flags().isEmpty())  // no oculta nada: no hace falta conservarla
    }
    @Test fun explanationFlagDoesNotBlockTheQuestionButWrongFlagDoes() = runBlocking {
        val session = repository.createSession(Criteria(limit = 1))
        val questionId = session.items[0].question.id
        repository.store.putFlag(FlagRow("e", questionId, "t", kind = "explanation"))
        assertFalse(repository.store.flags().any { it.kind == "wrong" })
        repository.store.putFlag(FlagRow("w", questionId, "t", kind = "wrong"))
        assertEquals(setOf("e", "w"), repository.store.flags().map { it.id }.toSet())
        assertTrue(repository.plan(Criteria(limit = 500)).items.none { it.question.id == questionId })  // la errónea sí la oculta
    }
    @Test fun differentSchedulerVersionQueuesWithoutRescheduling() = runBlocking {
        val meta = repository.meta<ReplicaMeta>("replica")!!
        repository.putMeta("replica", meta.copy(parameters = meta.parameters.copy(scheduler_version = "other", offline_rescheduling = true)))
        val session = repository.createSession(Criteria(limit = 1))
        repository.answer(session.id, 0, "correct", 5000)
        assertEquals(1, repository.store.outbox().size)
        assertNull(repository.store.provisional(session.items[0].question.id))
    }
    @Test fun tombstoneSkipsUnansweredButPreservesAnsweredSnapshot() = runBlocking {
        val s=repository.createSession(Criteria(limit=2)); repository.answer(s.id,0,"correct",20)
        val meta=repository.meta<ReplicaMeta>("replica")!!
        val records=s.items.map { SyncRecord("question",it.question.id,it.revision+100,true,null) }
        coordinator.applyDeltaPage(meta,samplePages().last().copy(records=records,next_cursor="removed",has_more=false),emptySet())
        repository.skipWithdrawn(s.id)
        assertNotNull(repository.session(s.id).items[0].reviewId); assertNull(repository.session(s.id).items[0].skipped)
        assertNotNull(repository.session(s.id).items[1].skipped); assertEquals(1,repository.store.outbox().size)
        repository.resetCatalog(); assertEquals(1,repository.store.outbox().size); assertNotNull(repository.store.session(s.id))
    }
    @Test fun serverSwitchCannotHideAnswersAndBindingRejectsStaleSession() = runBlocking {
        val s=repository.createSession(Criteria(limit=1)); repository.answer(s.id,0,"correct",20)
        try { repository.connect("https://other.invalid","test",false,"new"); fail("pending must block switch") } catch (_: IllegalArgumentException) { }
        assertEquals("server",repository.preferences.get().serverId); assertEquals(1,repository.store.outbox().size)
        repository.putMeta("binding","different")
        val first=repository.session(s.id)
        try { repository.answer(first.id,0,"correct",30); fail("identity mismatch must reject") } catch (_: IllegalArgumentException) { }
    }
    @Test fun provisionalUsageCountsUniqueNewAndNoDoubleCountAfterReconcile() = runBlocking {
        val meta=repository.meta<ReplicaMeta>("replica")!!
        val p=ReviewPayload(UUID.randomUUID().toString(),UUID.randomUUID().toString(),true,20,now.toString())
        val row=OutboxRow(p.id,"server","s",p.question_id,wire.encodeToString(p),p.reviewed_at,true)
        val row2=row.copy(id=UUID.randomUUID().toString())
        val usage=effectiveUsage(meta,listOf(row,row2),emptyList(),now)
        assertEquals(meta.daily_usage.reviews_today+2,usage.reviews); assertEquals(meta.daily_usage.new_answered_today+1,usage.newQuestions)
        val archived=ArchiveRow(p.id,"server","s",p.question_id,row.payload,true,"acknowledged",wire.encodeToString(Outcome(p.id,"applied",true,false,null)),null,now.toString(),now.toString(),true)
        assertEquals(meta.daily_usage.reviews_today,effectiveUsage(meta,emptyList(),listOf(archived),now).reviews)
    }
    @Test fun lostAckRetriesIdenticalPayloadAndRecoversSending() = runBlocking {
        val s=repository.createSession(Criteria(limit=1)); repository.answer(s.id,0,"correct",20)
        val original=repository.store.outbox().single(); repository.store.updateEntry(original.copy(state="sending"))
        val bodies=mutableListOf<String>(); var call=0
        val api=CoreApi("https://test.invalid","test",HttpClient(MockEngine { request ->
            bodies += (request.body as io.ktor.http.content.TextContent).text
            if (call++==0) throw java.net.SocketTimeoutException("lost ACK")
            respond(wire.encodeToString(Outcomes(listOf(Outcome(original.id,"duplicate",true,false,null)))),HttpStatusCode.OK,headersOf(HttpHeaders.ContentType,"application/json"))
        }))
        try { coordinator.upload(api,"server"); fail("timeout must fail") } catch (_: ApiError) { }
        assertEquals("pending",repository.store.entry(original.id)!!.state)
        assertEquals(original.payload,repository.store.entry(original.id)!!.payload)
        coordinator.upload(api,"server")
        assertEquals(bodies[0],bodies[1]); assertNull(repository.store.entry(original.id)); assertEquals("duplicate",decode<Outcome>(repository.store.archive(original.id)!!.outcome!!).status)
    }
    @Test fun incompleteOutcomeSetCannotPartiallyAcknowledge() = runBlocking {
        val s=repository.createSession(Criteria(limit=2)); repository.answer(s.id,0,"correct",20); repository.advance(s.id,0); repository.answer(s.id,1,"correct",30)
        val originals=repository.store.outbox()
        val api=CoreApi("https://test.invalid","test",HttpClient(MockEngine { respond(wire.encodeToString(Outcomes(listOf(Outcome(originals.first().id,"applied",true,false,null)))),HttpStatusCode.OK,headersOf(HttpHeaders.ContentType,"application/json")) }))
        try { coordinator.upload(api,"server"); fail("incomplete outcomes must fail") } catch (_: ProtocolException) { }
        assertEquals(2,repository.store.outbox().size); assertTrue(repository.store.archives().isEmpty()); assertTrue(repository.store.outbox().all { it.state=="pending" })
    }
    @Test fun reorderedOutcomesAreMatchedByUuidAndConflictsAreNotRetried() = runBlocking {
        val s=repository.createSession(Criteria(limit=2)); repository.answer(s.id,0,"correct",20); repository.advance(s.id,0); repository.answer(s.id,1,"correct",30)
        val rows=repository.store.outbox(); var posts=0
        val api=CoreApi("https://test.invalid","test",HttpClient(MockEngine {
            posts++; respond(wire.encodeToString(Outcomes(listOf(Outcome(rows[1].id,"conflict",false,false,"uuid_payload_mismatch"),Outcome(rows[0].id,"applied",true,false,null)))),HttpStatusCode.OK,headersOf(HttpHeaders.ContentType,"application/json"))
        }))
        coordinator.upload(api,"server"); coordinator.upload(api,"server")
        assertEquals(1,posts); assertNotNull(repository.store.archive(rows[0].id)); assertEquals("needs_attention",repository.store.entry(rows[1].id)!!.state)
    }
    @Test fun httpFailuresPreservePayloadAnd422OnlyMarksAffectedIndex() = runBlocking {
        val s=repository.createSession(Criteria(limit=2)); repository.answer(s.id,0,"correct",20); repository.advance(s.id,0); repository.answer(s.id,1,"correct",30)
        val originals=repository.store.outbox()
        for (status in listOf(401,403,409,503,429)) {
            val api=CoreApi("https://test.invalid","test",HttpClient(MockEngine { respond("{\"detail\":{\"code\":\"scheduler_version_unavailable\"}}",HttpStatusCode.fromValue(status)) }))
            try { coordinator.upload(api,"server"); fail("must fail") } catch (_: ApiError) { }
            assertEquals(originals.map { it.payload },repository.store.outbox().map { it.payload }); assertTrue(repository.store.outbox().all { it.state=="pending" })
        }
        val invalid=CoreApi("https://test.invalid","test",HttpClient(MockEngine { respond("{\"detail\":[{\"loc\":[\"body\",\"reviews\",1,\"reviewed_at\"]}]}",HttpStatusCode.UnprocessableEntity) }))
        try { coordinator.upload(invalid,"server"); fail("must fail") } catch (_: ApiError) { }
        assertEquals("pending",repository.store.entry(originals[0].id)!!.state); assertEquals("needs_attention",repository.store.entry(originals[1].id)!!.state)
    }
    @Test fun outboxBatchesAt500AndNeverSendsOtherServer() = runBlocking {
        val question=samplePages().flatMap { it.records }.first { it.entity=="question" && !it.deleted }.id
        repeat(501) { i ->
            val p=ReviewPayload(UUID.randomUUID().toString(),question,true,10,now.plusMillis(i.toLong()).toString())
            repository.store.insertEntry(OutboxRow(p.id,"server","session",question,wire.encodeToString(p),p.reviewed_at,false))
        }
        val foreign=repository.store.outbox().first().copy(id=UUID.randomUUID().toString(),serverId="other-server")
        repository.store.insertEntry(foreign)
        val sizes=mutableListOf<Int>()
        val api=CoreApi("https://test.invalid","test",HttpClient(MockEngine { request ->
            val reviews=decode<ReviewBatch>((request.body as io.ktor.http.content.TextContent).text).reviews; sizes+=reviews.size
            respond(wire.encodeToString(Outcomes(reviews.reversed().map { Outcome(it.id,"duplicate",true,false,null) })),HttpStatusCode.OK,headersOf(HttpHeaders.ContentType,"application/json"))
        }))
        coordinator.upload(api,"server")
        assertEquals(listOf(500,1),sizes); assertEquals(listOf(foreign),repository.store.outbox()); assertEquals(501,repository.store.archives().size)
    }
    @Test fun simultaneousForegroundAndWorkerUseOneSender() = runBlocking {
        val s=repository.createSession(Criteria(limit=1)); repository.answer(s.id,0,"correct",20)
        var posts=0
        val api=CoreApi("https://test.invalid","test",HttpClient(MockEngine { request ->
            val body=when(request.url.encodedPath) {
                "/reviews" -> {
                    posts++; delay(25)
                    val reviews=decode<ReviewBatch>((request.body as io.ktor.http.content.TextContent).text).reviews
                    wire.encodeToString(Outcomes(reviews.map { Outcome(it.id,"applied",true,false,null) }))
                }
                "/sync/changes" -> wire.encodeToString(samplePages().last().copy(records=emptyList(),next_cursor="terminal",has_more=false))
                "/stats/overview" -> fixture("mobile-api-examples.json").getValue("overview").toString()
                "/stats/streak" -> fixture("mobile-api-examples.json").getValue("streak").toString()
                else -> error("unexpected route")
            }
            respond(body,HttpStatusCode.OK,headersOf(HttpHeaders.ContentType,"application/json"))
        }))
        val repo=Repository(db,repository.preferences,repository.vault,apiFactory={ _,_->api })
        val foreground=async { SyncCoordinator(repo).sync(true) }; val worker=async { SyncCoordinator(repo).sync(true) }
        assertEquals(SyncResult.SUCCESS,foreground.await()); assertEquals(SyncResult.SUCCESS,worker.await()); assertEquals(1,posts)
    }
    @Test fun obsoleteCursorRebuildsStagingWithoutDroppingSessionsOrConflicts() = runBlocking {
        val s=repository.createSession(Criteria(limit=1)); repository.answer(s.id,0,"correct",20)
        val row=repository.store.outbox().single().copy(state="needs_attention",error="conflict"); repository.store.updateEntry(row)
        val old=repository.meta<ReplicaMeta>("replica")!!
        val pages=samplePages(); var obsolete=true
        val api=CoreApi("https://test.invalid","test",HttpClient(MockEngine { request ->
            if (request.url.encodedPath=="/sync/changes" && obsolete) {
                obsolete=false; respond("{\"detail\":{\"code\":\"cursor_obsolete\"}}",HttpStatusCode.Gone)
            } else {
                val body=when(request.url.encodedPath) {
                    "/sync/bootstrap" -> {
                        val cursor=request.url.parameters["cursor"]
                        val index=if (cursor==null) 0 else pages.indexOfFirst { it.next_cursor==cursor }+1
                        wire.encodeToString(pages[index])
                    }
                    "/sync/changes" -> wire.encodeToString(pages.last().copy(records=emptyList(),next_cursor="recovered",has_more=false))
                    "/stats/overview" -> fixture("mobile-api-examples.json").getValue("overview").toString()
                    "/stats/streak" -> fixture("mobile-api-examples.json").getValue("streak").toString()
                    else -> error("unexpected route")
                }
                respond(body,HttpStatusCode.OK,headersOf(HttpHeaders.ContentType,"application/json"))
            }
        }))
        val repo=Repository(db,repository.preferences,repository.vault,apiFactory={ _,_->api })
        assertEquals(SyncResult.SUCCESS,SyncCoordinator(repo).sync(true))
        assertNotEquals(old.activeGeneration,repo.meta<ReplicaMeta>("replica")!!.activeGeneration)
        assertEquals(row,repo.store.entry(row.id)); assertEquals(s.items,repo.session(s.id).items.mapIndexed { i,item -> if (i==0) item.copy(reviewId=null,correct=null,selectedOptionId=null,elapsedMs=0) else item })
    }

    // ---- G8: bloqueo por prerrequisitos, desbloqueo local y propagación del fallo (selección v3) ----
    private val later = now.plusSeconds(86400)
    private val graphCriteria = Criteria(mode = "manual", courseSlugs = listOf("graph"), limit = 10)
    private fun graphState(state: String = "new", due: Instant? = null, lastReview: Instant? = null, reps: Long = 0, unlocked: Instant? = null, lastCorrect: Boolean? = null) =
        QuestionState(if (state == "new") 0.0 else 10.0, if (state == "new") 0.0 else 5.0, due?.toString(), state, reps, 0, lastReview?.toString(), unlocked?.toString(), lastCorrect)
    /** Catálogo mínimo: un curso «graph» con las preguntas dadas, clonadas de una del ejemplo. Devuelve sus ids en el mismo orden. */
    private suspend fun graph(version: String, vararg specs: Pair<QuestionState, (List<String>) -> List<String>>): List<String> {
        val original = repository.meta<ReplicaMeta>("replica")!!
        repository.putMeta("replica", original.copy(parameters = original.parameters.copy(selection_version = version, offline_rescheduling = true, daily_review_goal = 1,
            daily_question_budget = 500, new_questions_per_day = 500), daily_usage = DailyUsage("2026-03-30", 0, 0, 500, 500)))
        val source = repository.store.records(original.activeGeneration).first { it.entity == "question" && !it.deleted }
        val template = decode<Question>(source.json!!)
        val course = Course(99, "graph", "Grafo", "", 1, emptyList(), "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z")
        repository.store.putRecord(ReplicaRow(original.activeGeneration, "course", "99", 1000, false, 0, 1, wire.encodeToString(course)))
        val ids = specs.map { UUID.randomUUID().toString() }
        specs.forEachIndexed { i, (state, parents) ->
            val q = template.copy(id = ids[i], course_id = 99, state = state, prerequisite_question_ids = parents(ids))
            repository.store.putRecord(source.copy(id = ids[i], revision = 1001L + i, courseId = 99, json = wire.encodeToString(q)))
        }
        return ids
    }
    private suspend fun planIds(at: Instant = now) = repository.plan(graphCriteria, at).items.map { it.question.id }
    private suspend fun answerFirst(correct: Boolean, at: Instant = now) {
        val session = repository.createSession(graphCriteria, at); val item = session.items[0]
        repository.answer(session.id, 0, if (correct) item.correctOptionId else item.options.first { it.id != item.correctOptionId }.id, 5000, at)
        repository.advance(session.id, 0)
    }
    @Test fun aNewQuestionIsBlockedUntilItsParentIsAnsweredCorrectlyEvenOffline() = runBlocking {
        val (parent, child) = graph(SELECTION_V3, graphState() to { _ -> emptyList() }, graphState() to { ids -> listOf(ids[0]) })
        assertEquals(listOf(parent), planIds())
        answerFirst(correct = true)
        assertNotNull(repository.store.progress(parent)!!.unlockedAt)
        assertEquals(listOf(child), planIds())  // sin sincronizar ni conexión: el acierto local habilita al hijo en la siguiente planificación
    }
    @Test fun aWrongAnswerDoesNotUnlockAndLaterCorrectOneDoes() = runBlocking {
        val (parent, child) = graph(SELECTION_V3, graphState() to { _ -> emptyList() }, graphState() to { ids -> listOf(ids[0]) })
        answerFirst(correct = false)
        assertNull(repository.store.progress(parent)!!.unlockedAt); assertFalse(repository.store.progress(parent)!!.lastCorrect)
        assertTrue(planIds().isEmpty())  // el padre aún no vence y el hijo sigue bloqueado
        assertEquals(listOf(parent), planIds(later))
        answerFirst(correct = true, at = later)
        assertEquals(later.toString(), repository.store.progress(parent)!!.unlockedAt)
        assertEquals(listOf(child), planIds(later))
    }
    @Test fun unlockingIsMonotoneAndAMissingPrerequisiteDoesNotBlock() = runBlocking {
        val (_, child, orphan) = graph(SELECTION_V3,
            graphState("review", due = later.plusSeconds(86400), lastReview = now.minusSeconds(3600), reps = 3, unlocked = now.minusSeconds(86400), lastCorrect = false) to { _ -> emptyList() },
            graphState() to { ids -> listOf(ids[0]) },
            graphState() to { _ -> listOf(UUID.randomUUID().toString()) })
        assertEquals(setOf(child, orphan), planIds().toSet())  // olvidar al padre no vuelve a bloquear; un id ausente del catálogo no bloquea
    }
    @Test fun aFailedChildMakesItsImmediateParentDueUntilReviewed() = runBlocking {
        val (parent, child) = graph(SELECTION_V3,
            graphState("review", due = now.plusSeconds(5 * 86400), lastReview = now.minusSeconds(3 * 86400), reps = 3, unlocked = now.minusSeconds(9 * 86400), lastCorrect = true) to { _ -> emptyList() },
            graphState("review", due = now.plusSeconds(86400), lastReview = now.minusSeconds(3600), reps = 2, unlocked = now.minusSeconds(86400), lastCorrect = false) to { ids -> listOf(ids[0]) })
        assertEquals(listOf(parent), planIds())  // el padre vence por el fallo del hijo; el hijo aún no vence
        answerFirst(correct = true)
        assertTrue(child !in planIds() && parent !in planIds())  // el padre se repasó después del fallo: deja de estar vencido
    }
    private fun recentFailureSpecs() = arrayOf(
        graphState("review", due = now.minusSeconds(3000), lastReview = now.minusSeconds(3600), reps = 2, unlocked = now.minusSeconds(86400), lastCorrect = false) to { _: List<String> -> emptyList<String>() },
        graphState("review", due = now.minusSeconds(86400), lastReview = now.minusSeconds(3 * 86400), reps = 3, unlocked = now.minusSeconds(9 * 86400), lastCorrect = true) to { _: List<String> -> emptyList<String>() },
        graphState() to { _: List<String> -> emptyList<String>() })
    @Test fun versionThreePutsAQuestionFailedAnHourAgoBeforeAnyNewOne() = runBlocking {
        val (failed, due, fresh) = graph(SELECTION_V3, *recentFailureSpecs())
        assertEquals(listOf(due, failed, fresh), planIds())  // lo vencido, aunque se haya repasado hace una hora, va antes que cualquier nueva
    }
    @Test fun versionFourSendsAQuestionFailedAnHourAgoAfterTheRestOfThePlan() = runBlocking {
        val (failed, due, fresh) = graph(SELECTION_V4, *recentFailureSpecs())
        assertEquals(listOf(due, fresh, failed), planIds())  // enfriada: solo rellena al final de la cola
    }
    @Test fun olderSelectionVersionsIgnoreTheGraph() = runBlocking {
        val (parent, child) = graph(SELECTION_V2, graphState() to { _ -> emptyList() }, graphState() to { ids -> listOf(ids[0]) })
        assertEquals(setOf(parent, child), planIds().toSet())
    }
    @Test fun effectiveQuestionKeepsTheEarliestUnlockAndTheNewestResult() {
        val source = samplePages().flatMap { it.records }.first { it.entity == "question" && !it.deleted }.question()
        val canonical = source.copy(state = source.state.copy(unlocked_at = "2026-03-01T10:00:00Z", last_correct = true, last_review = "2026-03-20T10:00:00Z"))
        val newer = effectiveQuestion(canonical, null, ProgressRow(source.id, "2026-03-30T10:00:00Z", false, "2026-03-30T10:00:00Z", "log"))
        assertEquals("2026-03-01T10:00:00Z", newer.state.unlocked_at); assertEquals(false, newer.state.last_correct); assertEquals("2026-03-30T10:00:00Z", newer.state.last_review)
        val older = effectiveQuestion(canonical, null, ProgressRow(source.id, null, false, "2026-03-10T10:00:00Z", "log"))
        assertEquals(true, older.state.last_correct); assertEquals("2026-03-20T10:00:00Z", older.state.last_review)  // lo canónico es posterior: manda
    }
}
