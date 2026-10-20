import Dexie, { type Table } from 'dexie'
import type { ArchivedOutcome, BootstrapState, Lease, OutboxEntry, Preference, ReplicaMeta, ReplicaRecord, ReviewSession } from '../domain/models'
export const schemaV1 = {
  replicaRecords: '[generation+entity+id], generation, [generation+entity], [generation+courseId], [generation+groupId]',
  replicaMeta: 'id', bootstrapState: 'id', reviewSessions: 'id, state, serverId, updatedAt',
  reviewOutbox: 'id, state, serverId, questionId, [sessionId+questionId]',
  preferences: 'id', archivedOutcomes: 'id, serverId, questionId', leases: 'id'
}
export class BitacoraDB extends Dexie {
  replicaRecords!: Table<ReplicaRecord, [string, string, string]>
  replicaMeta!: Table<ReplicaMeta, string>
  bootstrapState!: Table<BootstrapState, string>
  reviewSessions!: Table<ReviewSession, string>
  reviewOutbox!: Table<OutboxEntry, string>
  archivedOutcomes!: Table<ArchivedOutcome, string>
  preferences!: Table<Preference, string>
  leases!: Table<Lease, string>
  constructor(name = 'bitacora-mobile') {
    super(name)
    this.version(1).stores(schemaV1)
    // Add indexes only. Existing payloads, UUIDs, sessions and pending work stay intact.
    this.version(2).stores({ archivedOutcomes: 'id, serverId, questionId, archivedAt, [serverId+countsInUsage]' })
    this.on('versionchange', () => this.close())
  }
}
export const db = new BitacoraDB()
