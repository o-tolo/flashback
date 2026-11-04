package es.flashback.mobile

import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import es.flashback.mobile.data.local.FlashbackDatabase
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.data.repository.Repository
import es.flashback.mobile.domain.Criteria
import es.flashback.mobile.security.*
import es.flashback.mobile.sync.*
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ProcessRecoveryTest {
    @Test fun durableAnswerSurvivesForceStop() = runBlocking {
        val args=InstrumentationRegistry.getArguments()
        val phase=args.getString("recoveryPhase")
        assumeTrue("Ejecutar scripts/test-process-recovery.sh",phase in listOf("prepare","resume"))
        val name=args.getString("recoveryDb")!!
        require(Regex("recovery-[a-zA-Z0-9-]+\\.db").matches(name))
        val context=InstrumentationRegistry.getInstrumentation().targetContext
        val db=Room.databaseBuilder(context,FlashbackDatabase::class.java,name).build()
        val preferences=Preferences(context); val vault=TokenVault(context)
        val repo=Repository(db,preferences,vault)
        try {
            if (phase=="prepare") {
                preferences.connection("","",false)
                repo.connect(args.getString("coreUrl")!!,"app-test-review",true,"")
                assertEquals(SyncResult.SUCCESS,SyncCoordinator(repo).sync(true))
                val connected=preferences.get()
                repo.putMeta("recoveryEndpoint",connected.endpoint)
                preferences.connection("http://127.0.0.1:1",connected.serverId,true)
                try { repo.api().overview(); fail("Core debe estar inaccesible antes de responder") }
                catch (error: ApiError) { assertEquals(0,error.status) }
                val session=repo.createSession(Criteria(limit=2))
                repo.answer(session.id,0,"correct",700)
                assertEquals(1,repo.store.outbox().size)
                assertNotNull(repo.session(session.id).items[0].reviewId)
            } else {
                val entry=repo.store.outbox().single()
                val session=repo.session(entry.sessionId)
                assertEquals(entry.id,session.items[0].reviewId)
                val payload=decode<ReviewPayload>(entry.payload)
                repo.connect(repo.meta<String>("recoveryEndpoint")!!,"app-test-review",true,"same")
                assertEquals(entry.serverId,preferences.get().serverId)
                assertEquals(SyncResult.SUCCESS,SyncCoordinator(repo).sync(true))
                assertTrue(repo.store.outbox().isEmpty()); assertNotNull(repo.store.archive(entry.id)!!.reconciledAt)
                assertEquals("duplicate",repo.api().reviews(listOf(payload)).single().status)
                assertEquals(1L,repo.api().overview().global.reviews_today)
                vault.forget(preferences.get().serverId)
            }
        } finally { db.close(); if (phase=="resume") context.deleteDatabase(name) }
    }
}
