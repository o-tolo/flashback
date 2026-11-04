package es.flashback.mobile

import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import es.flashback.mobile.data.local.FlashbackDatabase
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.data.repository.Repository
import es.flashback.mobile.domain.*
import es.flashback.mobile.security.*
import es.flashback.mobile.sync.*
import org.junit.*
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.runner.RunWith
import kotlinx.coroutines.runBlocking
import java.util.UUID

@RunWith(AndroidJUnit4::class)
class NativeCoreTest {
    @Test fun bootstrapOfflineResponseReopenAndReconcileAgainstDisposableCore() = runBlocking {
        val instrumentation=InstrumentationRegistry.getInstrumentation()
        val url=InstrumentationRegistry.getArguments().getString("coreUrl")
        assumeTrue("Requiere Core aislado y argumento coreUrl",url!=null)
        val context=instrumentation.targetContext
        val name="native-core-${UUID.randomUUID()}.db"
        val tokens=object : TokenStore {
            private val map=mutableMapOf<String,String>()
            override fun save(server: String,token: String) { map[server]=token }
            override fun read(server: String)=map[server]
            override fun forget(server: String) { map.remove(server) }
        }
        val preferences=Preferences(context)
        val previous=preferences.get()
        preferences.connection("","",false)
        fun open()=Room.databaseBuilder(context,FlashbackDatabase::class.java,name).build()
        var db=open()
        try {
            var repo=Repository(db,preferences,tokens)
            repo.connect(url!!,"app-test-review",true,"")
            assertEquals(SyncResult.SUCCESS,SyncCoordinator(repo).sync(true))
            val session=repo.createSession(Criteria(limit=2))
            val answered=repo.answer(session.id,0,"correct",600)
            val original=repo.store.outbox().single()
            db.close(); db=open(); repo=Repository(db,preferences,tokens)
            assertEquals(answered,repo.session(session.id)); assertEquals(original,repo.store.outbox().single())
            assertEquals(SyncResult.SUCCESS,SyncCoordinator(repo).sync(true))
            assertTrue(repo.store.outbox().isEmpty())
            val archive=repo.store.archive(original.id)!!
            assertNotNull(archive.reconciledAt)
            assertEquals("duplicate",repo.api().reviews(listOf(decode(original.payload))).single().status)
            val meta=repo.meta<ReplicaMeta>("replica")!!
            val question=repo.store.record(meta.activeGeneration,"question",original.questionId)!!
            assertEquals(session.items[0].question.state.reps+1,decode<Question>(question.json!!).state.reps)
            repo.disconnect()
            assertNull(tokens.read(preferences.get().serverId))
        } finally {
            db.close(); context.deleteDatabase(name)
            preferences.connection(previous.endpoint,previous.serverId,previous.debugHttp)
        }
    }
}
