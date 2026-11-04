package es.flashback.mobile

import android.content.Context
import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import es.flashback.mobile.data.local.*
import es.flashback.mobile.data.remote.*
import es.flashback.mobile.data.repository.Repository
import es.flashback.mobile.domain.*
import es.flashback.mobile.security.*
import es.flashback.mobile.sync.SyncCoordinator
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import org.junit.*
import org.junit.Assert.*
import org.junit.runner.RunWith
import java.util.UUID

@RunWith(AndroidJUnit4::class)
class NativePersistenceTest {
    @Test fun realRoomReopenPreservesImmutableSnapshotAndOutbox() = runBlocking {
        val instrumentation=InstrumentationRegistry.getInstrumentation()
        val context=instrumentation.targetContext
        val name="instrumented-${UUID.randomUUID()}.db"
        val preferences=Preferences(context); val previous=preferences.get()
        preferences.connection("https://instrumented.invalid","instrumented",false)
        fun open()=Room.databaseBuilder(context,FlashbackDatabase::class.java,name).build()
        var db=open()
        val repo=Repository(db,preferences,TokenVault(context)); repo.putMeta("binding","instrumented")
        val coordinator=SyncCoordinator(repo)
        val examples=wire.parseToJsonElement(instrumentation.context.assets.open("mobile-api-examples.json").bufferedReader().use { it.readText() }).jsonObject
        val pages=examples.getValue("bootstrap_pages").jsonArray.map { wire.decodeFromJsonElement<SyncPage>(it) }
        repo.putMeta("bootstrap",Bootstrap("instrumented","generation"))
        pages.forEach { coordinator.applyBootstrapPage(repo.meta<Bootstrap>("bootstrap")!!,it,emptySet()) }
        coordinator.applyBootstrapPage(repo.meta<Bootstrap>("bootstrap")!!,pages.last().copy(records=emptyList(),has_more=false,next_cursor="end"),emptySet())
        val session=repo.createSession(Criteria(limit=2))
        val answered=repo.answer(session.id,0,"correct",500)
        val original=repo.store.outbox().single()
        db.close(); db=open()
        try {
            val restored=Repository(db,preferences,TokenVault(context))
            assertEquals(original,restored.store.outbox().single())
            assertEquals(answered,restored.session(session.id))
            db.openHelper.writableDatabase.execSQL("CREATE TRIGGER full_disk BEFORE INSERT ON outbox BEGIN SELECT RAISE(ABORT, 'disk failure'); END")
            restored.advance(session.id,0)
            try { restored.answer(session.id,1,"correct",20); fail("must fail") } catch (_: android.database.sqlite.SQLiteException) { }
            assertNull(restored.session(session.id).items[1].reviewId)
        } finally {
            db.close(); context.deleteDatabase(name)
            preferences.connection(previous.endpoint,previous.serverId,previous.debugHttp)
        }
    }
    @Test fun keystoreCiphertextContainsNoTokenAndCanBeReopened() {
        val context=InstrumentationRegistry.getInstrumentation().targetContext
        val id=UUID.randomUUID().toString(); val vault=TokenVault(context)
        try {
            vault.save(id,"instrumented-only-review")
            val bytes=java.io.File(context.noBackupFilesDir,"review-$id.enc").readBytes()
            assertFalse(bytes.toString(Charsets.UTF_8).contains("instrumented-only-review"))
            assertEquals("instrumented-only-review",TokenVault(context).read(id))
        } finally { vault.forget(id) }
    }
}
