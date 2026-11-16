package es.flashback.mobile.data.local

import androidx.room.*
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase
import kotlinx.coroutines.flow.Flow

@Entity(tableName = "replica", primaryKeys = ["generation", "entity", "id"], indices = [Index("generation", "entity", "courseId"), Index("generation", "entity", "groupId")])
data class ReplicaRow(val generation: String, val entity: String, val id: String, val revision: Long, val deleted: Boolean, val courseId: Long, val groupId: Long, val json: String?)
@Entity(tableName = "metadata") data class MetaRow(@PrimaryKey val key: String, val json: String)
@Entity(tableName = "sessions", indices = [Index("serverId", "state"), Index("updatedAt")])
data class SessionRow(@PrimaryKey val id: String, val serverId: String, val state: String, val updatedAt: String, val json: String)
@Entity(tableName = "outbox", indices = [Index("serverId", "state", "reviewedAt"), Index("questionId"), Index("sessionId")])
data class OutboxRow(@PrimaryKey val id: String, val serverId: String, val sessionId: String, val questionId: String, val payload: String, val reviewedAt: String, val wasNew: Boolean, val state: String = "pending", val attempts: Int = 0, val lastAttempt: String? = null, val error: String? = null)
@Entity(tableName = "outcomes", indices = [Index("serverId", "reconciledAt"), Index("questionId"), Index("sessionId")])
data class ArchiveRow(@PrimaryKey val id: String, val serverId: String, val sessionId: String, val questionId: String, val payload: String, val wasNew: Boolean, val state: String, val outcome: String?, val error: String?, val archivedAt: String, val reconciledAt: String? = null, val countsInUsage: Boolean = false)
@Entity(tableName = "provisional_state")
data class ProvisionalRow(@PrimaryKey @ColumnInfo(name = "question_id") val questionId: String, val state: String, val due: String?, val stability: Double, val difficulty: Double, val reps: Long, val lapses: Long, @ColumnInfo(name = "last_review") val lastReview: String?, @ColumnInfo(name = "applied_through_log_id") val appliedThroughLogId: String)
/** Desbloqueo y último resultado locales de una pregunta respondida sin sincronizar: se sustituyen por los del Core al reconciliar. */
@Entity(tableName = "provisional_progress")
data class ProgressRow(@PrimaryKey @ColumnInfo(name = "question_id") val questionId: String, @ColumnInfo(name = "unlocked_at") val unlockedAt: String?, @ColumnInfo(name = "last_correct") val lastCorrect: Boolean, @ColumnInfo(name = "last_answer_at") val lastAnswerAt: String, @ColumnInfo(name = "applied_through_log_id") val appliedThroughLogId: String)
@Entity(tableName = "pending_flags")
data class FlagRow(@PrimaryKey val id: String, @ColumnInfo(name = "question_id") val questionId: String, @ColumnInfo(name = "flagged_at") val flaggedAt: String, @ColumnInfo(name = "sent_at") val sentAt: String? = null, @ColumnInfo(name = "kind", defaultValue = "wrong") val kind: String = "wrong")
@Dao interface Store {
    @Query("SELECT * FROM provisional_state") suspend fun provisionalStates(): List<ProvisionalRow>
    @Query("SELECT * FROM provisional_state WHERE question_id=:id") suspend fun provisional(id: String): ProvisionalRow?
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun putProvisional(row: ProvisionalRow)
    @Query("DELETE FROM provisional_state WHERE question_id=:id") suspend fun deleteProvisional(id: String)
    @Query("SELECT * FROM provisional_progress") suspend fun provisionalProgress(): List<ProgressRow>
    @Query("SELECT * FROM provisional_progress WHERE question_id=:id") suspend fun progress(id: String): ProgressRow?
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun putProgress(row: ProgressRow)
    @Query("DELETE FROM provisional_progress WHERE question_id=:id") suspend fun deleteProgress(id: String)
    @Query("SELECT * FROM pending_flags") suspend fun flags(): List<FlagRow>
    @Query("DELETE FROM pending_flags WHERE id=:id") suspend fun deleteFlag(id: String)
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun putFlag(row: FlagRow)

    @Query("SELECT * FROM replica") fun watchRecords(): Flow<List<ReplicaRow>>
    @Query("SELECT * FROM metadata") fun watchMeta(): Flow<List<MetaRow>>
    @Query("SELECT * FROM sessions ORDER BY updatedAt DESC") fun watchSessions(): Flow<List<SessionRow>>
    @Query("SELECT * FROM outbox ORDER BY reviewedAt, id") fun watchOutbox(): Flow<List<OutboxRow>>
    @Query("SELECT * FROM outcomes ORDER BY archivedAt DESC") fun watchArchives(): Flow<List<ArchiveRow>>
    @Query("SELECT * FROM replica WHERE generation=:generation") suspend fun records(generation: String): List<ReplicaRow>
    @Query("SELECT * FROM replica WHERE generation=:generation AND entity=:entity AND id=:id") suspend fun record(generation: String, entity: String, id: String): ReplicaRow?
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun putRecord(row: ReplicaRow)
    @Query("DELETE FROM replica WHERE generation != :active AND generation != :staging") suspend fun cleanRecords(active: String, staging: String)
    @Query("DELETE FROM replica") suspend fun clearRecords()
    @Query("SELECT * FROM metadata WHERE `key`=:key") suspend fun meta(key: String): MetaRow?
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun putMeta(row: MetaRow)
    @Query("DELETE FROM metadata WHERE `key`=:key") suspend fun deleteMeta(key: String)
    @Query("SELECT * FROM sessions ORDER BY updatedAt DESC") suspend fun sessions(): List<SessionRow>
    @Query("SELECT * FROM sessions WHERE id=:id") suspend fun session(id: String): SessionRow?
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun putSession(row: SessionRow)
    @Query("SELECT * FROM outbox ORDER BY reviewedAt, id") suspend fun outbox(): List<OutboxRow>
    @Query("SELECT * FROM outbox WHERE id=:id") suspend fun entry(id: String): OutboxRow?
    @Insert(onConflict = OnConflictStrategy.ABORT) suspend fun insertEntry(row: OutboxRow)
    @Update suspend fun updateEntry(row: OutboxRow)
    @Query("DELETE FROM outbox WHERE id=:id") suspend fun deleteEntry(id: String)
    @Query("DELETE FROM outbox") suspend fun discardOutbox()
    @Query("UPDATE outbox SET state='pending' WHERE serverId=:serverId AND state='sending'") suspend fun recoverSending(serverId: String)
    @Query("SELECT * FROM outcomes") suspend fun archives(): List<ArchiveRow>
    @Query("SELECT * FROM outcomes WHERE id=:id") suspend fun archive(id: String): ArchiveRow?
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun putArchive(row: ArchiveRow)
}
@Database(entities = [ReplicaRow::class, MetaRow::class, SessionRow::class, OutboxRow::class, ArchiveRow::class, ProvisionalRow::class, ProgressRow::class, FlagRow::class], version = 4, exportSchema = true)
abstract class FlashbackDatabase : RoomDatabase() { abstract fun store(): Store }

val MIGRATION_1_2 = object : Migration(1, 2) {
    override fun migrate(db: SupportSQLiteDatabase) {
        db.execSQL("CREATE TABLE IF NOT EXISTS `provisional_state` (`question_id` TEXT NOT NULL, `state` TEXT NOT NULL, `due` TEXT, `stability` REAL NOT NULL, `difficulty` REAL NOT NULL, `reps` INTEGER NOT NULL, `lapses` INTEGER NOT NULL, `last_review` TEXT, `applied_through_log_id` TEXT NOT NULL, PRIMARY KEY(`question_id`))")
        db.execSQL("CREATE TABLE IF NOT EXISTS `pending_flags` (`id` TEXT NOT NULL, `question_id` TEXT NOT NULL, `flagged_at` TEXT NOT NULL, `sent_at` TEXT, PRIMARY KEY(`id`))")
    }
}

/** Marcas con tipo: `wrong` (pregunta errónea, la oculta) o `explanation` (pide mejorar la explicación). */
val MIGRATION_2_3 = object : Migration(2, 3) {
    override fun migrate(db: SupportSQLiteDatabase) {
        db.execSQL("ALTER TABLE `pending_flags` ADD COLUMN `kind` TEXT NOT NULL DEFAULT 'wrong'")
    }
}

/** Estado provisional del desbloqueo (G8): permite que un acierto en el padre habilite a sus hijos sin conexión. */
val MIGRATION_3_4 = object : Migration(3, 4) {
    override fun migrate(db: SupportSQLiteDatabase) {
        db.execSQL("CREATE TABLE IF NOT EXISTS `provisional_progress` (`question_id` TEXT NOT NULL, `unlocked_at` TEXT, `last_correct` INTEGER NOT NULL, `last_answer_at` TEXT NOT NULL, `applied_through_log_id` TEXT NOT NULL, PRIMARY KEY(`question_id`))")
    }
}
