<script setup lang="ts">
import { useUI } from '../stores/ui'
import { data } from '../app/runtime'
const ui = useUI()
</script>
<template><RouterLink to="/sync-status" class="sync-badge"><span class="status-dot" :class="{ stale: ui.sync.phase === 'error' }"></span>{{ ui.sync.phase === 'sending' || ui.sync.phase === 'downloading' ? 'Sincronizando' : ui.sync.phase === 'error' ? 'Sin conexión con Core' : data?.meta ? 'Copia local disponible' : 'Sin catálogo local' }}<span v-if="data?.outbox.length"> · {{ data.outbox.length }} pendientes</span></RouterLink></template>
