package es.bitacora.mobile.migration

import androidx.room.withTransaction
import es.bitacora.mobile.data.local.*
import es.bitacora.mobile.data.remote.*
import es.bitacora.mobile.data.repository.Repository
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.*
import java.net.URI
import java.time.Instant

const val MAX_BACKUP_BYTES = 10 * 1024 * 1024
@Serializable data class BackupReview(val server: String, val payload: ReviewPayload, val state: String, val error: String? = null, val was_new: Boolean, val session_id: String)
@Serializable data class BackupArchive(val payload: ReviewPayload, val outcome: Outcome?, val archived_at: String)
@Serializable data class Backup(val format: String, val exported_at: String, val reviews: List<BackupReview>, val archived: List<BackupArchive>)
data class ImportSummary(val valid: Int, val duplicate: Int, val conflicts: Int, val rejected: Int, val sources: Set<String>) {
    override fun toString() = "$valid respuestas · $duplicate duplicadas · $conflicts conflictos · $rejected rechazos archivados"
}
object PwaBackup {
    fun parse(text: String): Backup {
        require(text.toByteArray(Charsets.UTF_8).size <= MAX_BACKUP_BYTES) { "El respaldo supera 10 MiB." }
        val strict = Json { ignoreUnknownKeys = false }
        val backup = try { strict.decodeFromString<Backup>(text) } catch (_: Exception) { throw IllegalArgumentException("JSON de respaldo v1 inválido. No se ha importado nada.") }
        require(backup.format == "bitacora-review-backup-v1") { "Formato de respaldo incompatible." }
        instant(backup.exported_at); require(backup.reviews.size + backup.archived.size <= 20000)
        backup.reviews.forEach {
            it.payload.validate(); uuid(it.session_id)
            val source = URI(it.server)
            require(source.scheme in listOf("http", "https") && !source.host.isNullOrEmpty() && source.userInfo == null && source.rawQuery == null && source.rawFragment == null) { "Origen del respaldo inválido." }
            require(it.state in listOf("pending", "sending", "needs_attention"))
            require((it.error?.length ?: 0) <= 2000)
        }
        backup.archived.forEach { it.payload.validate(); instant(it.archived_at); it.outcome?.let { o -> o.validate(); require(canonicalUuid(o.review_id) == canonicalUuid(it.payload.id)) } }
        val payloads = (backup.reviews.map { it.payload } + backup.archived.map { it.payload }).groupBy { canonicalUuid(it.id) }
        require(payloads.values.none { it.distinct().size > 1 }) { "El respaldo contiene un UUID con payloads distintos. Conserva el archivo para investigar." }
        return backup
    }
    suspend fun summary(repository: Repository, backup: Backup): ImportSummary {
        var duplicate = 0; var conflict = backup.reviews.count { it.state == "needs_attention" }
        for (payload in backup.reviews.map { it.payload } + backup.archived.map { it.payload }) {
            val existing = repository.store.entry(canonicalUuid(payload.id))?.payload ?: repository.store.archive(canonicalUuid(payload.id))?.payload
            if (existing != null) { if (decode<ReviewPayload>(existing) == payload) duplicate++ else conflict++ }
        }
        return ImportSummary(backup.reviews.size, duplicate, conflict, backup.archived.count { it.outcome?.status == "unknown_question" }, backup.reviews.map { it.server }.toSet())
    }
    suspend fun import(repository: Repository, backup: Backup, confirmedSameCore: Boolean): ImportSummary = repository.mutex.withLock {
        require(confirmedSameCore) { "Confirma que el origen del archivo y la dirección Android son el mismo Core." }
        val config = repository.preferences.get(); require(config.serverId.isNotEmpty())
        repository.api().overview()
        repository.db.withTransaction {
            for (payload in backup.reviews.map { it.payload } + backup.archived.map { it.payload }) {
                val existing = repository.store.entry(canonicalUuid(payload.id))?.payload ?: repository.store.archive(canonicalUuid(payload.id))?.payload
                require(existing == null || decode<ReviewPayload>(existing) == payload) { "UUID con payload distinto en este dispositivo. Importación cancelada íntegramente; exporta ambos respaldos para investigar." }
            }
            val result = summary(repository, backup)
            val archivedIds = backup.archived.map { canonicalUuid(it.payload.id) }.toSet()
            for (item in backup.archived) {
                if (repository.store.archive(canonicalUuid(item.payload.id)) != null) continue
                val local = repository.store.entry(canonicalUuid(item.payload.id))
                repository.store.putArchive(ArchiveRow(canonicalUuid(item.payload.id), config.serverId, local?.sessionId ?: "imported-audit", canonicalUuid(item.payload.question_id), wire.encodeToString(item.payload), local?.wasNew ?: false, "archived", item.outcome?.let { wire.encodeToString(it) }, "Importado como auditoría; no se reenvía", item.archived_at))
                repository.store.deleteEntry(canonicalUuid(item.payload.id))
            }
            for (item in backup.reviews) {
                if (canonicalUuid(item.payload.id) in archivedIds || repository.store.archive(canonicalUuid(item.payload.id)) != null) continue
                val existing = repository.store.entry(canonicalUuid(item.payload.id))
                if (existing != null) {
                    if (item.state == "needs_attention" && existing.state != "needs_attention") repository.store.updateEntry(existing.copy(state = "needs_attention", error = item.error))
                    continue
                }
                repository.store.insertEntry(OutboxRow(canonicalUuid(item.payload.id), config.serverId, item.session_id, canonicalUuid(item.payload.question_id), wire.encodeToString(item.payload), item.payload.reviewed_at, item.was_new, if (item.state == "needs_attention") "needs_attention" else "pending", error = item.error))
            }
            result
        }
    }
    suspend fun export(repository: Repository): String = repository.db.withTransaction {
        val config = repository.preferences.get()
        val reviews = repository.store.outbox().filter { it.serverId == config.serverId }.map { BackupReview(config.endpoint, decode(it.payload), it.state, it.error, it.wasNew, it.sessionId) }
        val archived = repository.store.archives().filter { it.serverId == config.serverId && (it.state == "archived" || it.outcome?.let { p -> decode<Outcome>(p).status } == "unknown_question") }.map { BackupArchive(decode(it.payload), it.outcome?.let { p -> decode(p) }, it.archivedAt) }
        wire.encodeToString(Backup("bitacora-review-backup-v1", Instant.now().toString(), reviews, archived))
    }
}
