package es.flashback.mobile.data.local

import androidx.room.*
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
@Dao interface Store {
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
@Database(entities = [ReplicaRow::class, MetaRow::class, SessionRow::class, OutboxRow::class, ArchiveRow::class], version = 1, exportSchema = true)
abstract class FlashbackDatabase : RoomDatabase() { abstract fun store(): Store }
