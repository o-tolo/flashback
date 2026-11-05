package es.flashback.mobile

import android.app.Application
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import es.flashback.mobile.data.local.FlashbackDatabase
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.data.repository.*
import es.flashback.mobile.domain.*
import es.flashback.mobile.security.Preferences
import es.flashback.mobile.sync.*
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.net.HttpURLConnection
import java.net.ServerSocket
import java.net.URL
import java.nio.file.Files
import java.time.Instant
import java.time.temporal.ChronoUnit
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class RealCoreTest {
    @Test fun thirtyDaysReconcileWithRealCore() = runBlocking {
        val python = System.getenv("CORE_TEST_PYTHON")
        assumeTrue("CORE_TEST_PYTHON no está definido", !python.isNullOrBlank())
        val seed = listOf(File("scripts/seed-core.py"), File("../scripts/seed-core.py"))
            .firstOrNull { it.isFile } ?: error("No se encuentra scripts/seed-core.py")
        val data = Files.createTempDirectory("flashback-a2-").toFile()
        var server: Process? = null
        var db: FlashbackDatabase? = null
        try {
            fun process(vararg command: String): ProcessBuilder = ProcessBuilder(*command).apply {
                environment()["DATA_DIR"] = data.absolutePath
            }
            val seedProcess = process(python!!, seed.absolutePath, "--questions", "8").redirectErrorStream(true).start()
            val seedOutput = seedProcess.inputStream.bufferedReader().readText()
            assertEquals("Falló la preparación: $seedOutput", 0, seedProcess.waitFor())
            val ids = Json.parseToJsonElement(seedOutput).jsonObject.getValue("question_ids").jsonArray.map { it.jsonPrimitive.content }.toSet()
            assertEquals(8, ids.size)

            val port = ServerSocket(0).use { it.localPort }
            val endpoint = "http://127.0.0.1:$port"
            val serverLog = File(data, "uvicorn.log")
            server = process(python, "-m", "uvicorn", "flashback_core.main:app", "--host", "127.0.0.1", "--port", port.toString())
                .redirectErrorStream(true).redirectOutput(serverLog).start()
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(30)
            var ready = false
            while (System.nanoTime() < deadline && server.isAlive && !ready) {
                ready = try {
                    val connection = URL("$endpoint/health").openConnection() as HttpURLConnection
                    try { connection.connectTimeout = 300; connection.readTimeout = 300; connection.responseCode == 200 }
                    finally { connection.disconnect() }
                } catch (_: Exception) { false }
                if (!ready) Thread.sleep(100)
            }
            assertTrue("Core no arrancó: ${serverLog.readText()}", ready)

            val context = ApplicationProvider.getApplicationContext<Application>()
            db = Room.inMemoryDatabaseBuilder(context, FlashbackDatabase::class.java).allowMainThreadQueries().build()
            val preferences = Preferences(context).also { it.connection(endpoint, "a2-server", true) }
            val tokens = MemoryTokens().also { it.save("a2-server", "tok-review") }
            val api = CoreApi(endpoint, "tok-review")
            val repository = Repository(db, preferences, tokens, apiFactory = { _, _ -> api })
            val coordinator = SyncCoordinator(repository)
            repository.putMeta("binding", "a2-server")
            val bootstrapResult = coordinator.sync(true)
            assertEquals("Bootstrap: ${coordinator.status.value} control=${repository.meta<SyncControl>("syncControl")}", SyncResult.SUCCESS, bootstrapResult)
            val original = repository.meta<ReplicaMeta>("replica")!!
            assertTrue("Core debe habilitar FSRS local", original.parameters.offline_rescheduling)
            assertEquals(FSRS_VERSION, original.parameters.scheduler_version)
            val initial = repository.store.records(original.activeGeneration).filter { it.entity == "question" && !it.deleted }
                .associate { it.id to decode<Question>(it.json!!).state }
            assertEquals(ids, initial.keys)

            val start = Instant.now().minus(40, ChronoUnit.DAYS).truncatedTo(ChronoUnit.SECONDS)
            repeat(30) { day ->
                val at = start.plus(day.toLong(), ChronoUnit.DAYS)
                val session = repository.createSession(Criteria(limit = 1), at)
                val item = session.items.single()
                val chosen = if (day % 4 == 0) item.options.first { it.id != item.correctOptionId }.id else item.correctOptionId
                val elapsed = when (day % 3) { 0 -> 2000L; 1 -> 5000L; else -> 15000L }
                repository.answer(session.id, 0, chosen, elapsed, at)
                repository.advance(session.id, 0)
                assertTrue(repository.plan(Criteria(limit = 100), at).items.none { it.question.id == item.question.id })
            }
            val answers = repository.store.outbox()
            assertEquals(30, answers.size)
            val provisional = repository.store.provisionalStates().associateBy { it.questionId }
            assertTrue(provisional.isNotEmpty())
            assertTrue("Deben existir repasos repetidos", provisional.size < answers.size)
            val expected = initial.mapValues { (id, state) ->
                provisional[id]?.let { QuestionState(it.stability, it.difficulty, it.due, it.state, it.reps, it.lapses, it.lastReview) } ?: state
            }

            coordinator.upload(api, "a2-server")
            assertTrue(repository.store.outbox().isEmpty())
            val canonical = mutableMapOf<String, QuestionState>()
            var cursor = original.cursor
            do {
                val page = api.page(false, cursor)
                page.records.filter { it.entity == "question" && !it.deleted }.forEach { canonical[it.id] = it.question().state }
                cursor = page.next_cursor
            } while (page.has_more)
            assertEquals(provisional.keys, canonical.keys)
            val coreStates = initial + canonical
            assertEquals(ids, coreStates.keys)
            ids.forEach { assertStateEquals("provisional $it", expected.getValue(it), coreStates.getValue(it)) }

            assertEquals("Reconciliación: ${coordinator.status.value.message}", SyncResult.SUCCESS, coordinator.sync(true))
            val replica = repository.meta<ReplicaMeta>("replica")!!
            val reconciled = repository.store.records(replica.activeGeneration).filter { it.entity == "question" && !it.deleted }
                .associate { it.id to decode<Question>(it.json!!).state }
            assertEquals(ids, reconciled.keys)
            ids.forEach { assertStateEquals("réplica $it", coreStates.getValue(it), reconciled.getValue(it)) }
            assertTrue(repository.store.provisionalStates().none { it.questionId in ids })
            assertTrue(repository.store.outbox().isEmpty())
            val archives = repository.store.archives()
            assertEquals(answers.map { it.id }.toSet(), archives.map { it.id }.toSet())
            assertTrue(archives.all { it.reconciledAt != null && decode<Outcome>(it.outcome!!).status == "applied" })

            val query = "import json,sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(json.dumps([r[0] for r in c.execute('select id from review_logs')]))"
            val countProcess = process(python, "-c", query, File(data, "flashback.db").absolutePath).redirectErrorStream(true).start()
            val output = countProcess.inputStream.bufferedReader().readText()
            assertEquals(output, 0, countProcess.waitFor())
            val coreIds = Json.parseToJsonElement(output).jsonArray.map { it.jsonPrimitive.content }
            assertEquals(answers.size, coreIds.size)
            assertEquals(answers.map { it.id }.toSet(), coreIds.toSet())
        } finally {
            try { db?.close() } finally {
                try {
                    server?.let { it.destroy(); if (!it.waitFor(5, TimeUnit.SECONDS)) { it.destroyForcibly(); it.waitFor(5, TimeUnit.SECONDS) } }
                } finally { data.deleteRecursively() }
            }
        }
    }

    private fun assertStateEquals(label: String, expected: QuestionState, actual: QuestionState) {
        assertEquals("$label stability", expected.stability, actual.stability, 1e-9)
        assertEquals("$label difficulty", expected.difficulty, actual.difficulty, 1e-9)
        assertEquals("$label due", expected.due?.let(Instant::parse), actual.due?.let(Instant::parse))
        assertEquals("$label state", expected.state, actual.state)
        assertEquals("$label reps", expected.reps, actual.reps)
        assertEquals("$label lapses", expected.lapses, actual.lapses)
        assertEquals("$label last_review", expected.last_review?.let(Instant::parse), actual.last_review?.let(Instant::parse))
    }
}
