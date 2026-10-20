import { defineStore } from 'pinia'
import type { SyncStatus } from '../sync/coordinator'
export const useUI = defineStore('ui', { state: () => ({ sync: { phase: 'idle', message: '', pages: 0 } as SyncStatus, error: '', saving: false, updateAvailable: false, offlineReady: false }) })
