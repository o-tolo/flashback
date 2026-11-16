package es.flashback.mobile

import android.app.Application
import android.database.sqlite.SQLiteDatabase
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import es.flashback.mobile.data.local.*
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class MigrationTest {
    @Test fun preservesVersionOneRows() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Application>()
        val name = "migration-h4.db"
        context.deleteDatabase(name)
        val schema = javaClass.classLoader!!.getResource("es.flashback.mobile.data.local.FlashbackDatabase/1.json")!!.readText()
        val database = Json.parseToJsonElement(schema).jsonObject.getValue("database").jsonObject
        val file = context.getDatabasePath(name)
        file.parentFile!!.mkdirs()
        SQLiteDatabase.openOrCreateDatabase(file, null).use { old ->
            database.getValue("entities").jsonArray.forEach { e ->
                val entity = e.jsonObject
                val table = entity.getValue("tableName").jsonPrimitive.content
                old.execSQL(entity.getValue("createSql").jsonPrimitive.content.replace("\u0024{TABLE_NAME}", table))
                (entity["indices"]?.jsonArray ?: kotlinx.serialization.json.JsonArray(emptyList())).forEach { index -> old.execSQL(index.jsonObject.getValue("createSql").jsonPrimitive.content.replace("\u0024{TABLE_NAME}", table)) }
            }
            old.execSQL("CREATE TABLE IF NOT EXISTS room_master_table (id INTEGER PRIMARY KEY,identity_hash TEXT)")
            old.execSQL("INSERT INTO room_master_table (id,identity_hash) VALUES(42,?)", arrayOf(database.getValue("identityHash").jsonPrimitive.content))
            old.execSQL("INSERT INTO metadata (`key`,json) VALUES ('example','preserved')")
            old.version = 1
        }
        val migrated = Room.databaseBuilder(context, FlashbackDatabase::class.java, name).addMigrations(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4).allowMainThreadQueries().build()
        try {
            assertEquals("preserved", migrated.store().meta("example")!!.json)
            migrated.store().putFlag(FlagRow("flag", "question", "time"))
            assertEquals(1, migrated.store().flags().size)
            assertEquals("wrong", migrated.store().flags().single().kind)
            migrated.store().putProgress(ProgressRow("question", null, false, "2026-03-30T10:00:00Z", "log"))
            assertEquals(false, migrated.store().progress("question")!!.lastCorrect)
        } finally { migrated.close(); context.deleteDatabase(name) }
    }
}
