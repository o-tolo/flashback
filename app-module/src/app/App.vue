<script setup lang="ts">
import { computed, watchEffect } from 'vue'
import { BookOpen, House, Library, RefreshCw, Settings } from 'lucide-vue-next'
import { registerUpdates } from './updates'
import { data } from './runtime'
import { useUI } from '../stores/ui'
import SyncBadge from '../components/SyncBadge.vue'
const ui = useUI()
const safeToUpdate = computed(() => !ui.saving && !['sending','downloading'].includes(ui.sync.phase))
const update = registerUpdates({ available() { ui.updateAvailable = true }, ready() { ui.offlineReady = true }, canReload: () => safeToUpdate.value, error() { ui.error = 'No se pudo preparar el inicio sin conexión o su actualización. Abre la aplicación mediante HTTPS o localhost y reintenta.' } })
async function activateUpdate() { if (safeToUpdate.value) await update() }
watchEffect(() => { document.documentElement.dataset.theme = data.value?.preferences.theme || 'system'; document.documentElement.dataset.motion = data.value?.preferences.reducedMotion ? 'reduced' : 'system' })
</script>
<template>
  <a class="skip-link" href="#main">Saltar al contenido</a>
  <header class="topbar"><RouterLink class="brand" to="/"><BookOpen aria-hidden="true"/><span>bitácora<span class="brand-sub">TU CONOCIMIENTO, CONTIGO</span></span></RouterLink><SyncBadge/></header>
  <div class="layout"><nav class="navigation" aria-label="Navegación principal">
    <RouterLink to="/"><House aria-hidden="true"/><span>Inicio</span></RouterLink>
    <RouterLink to="/library"><Library aria-hidden="true"/><span>Asignaturas</span></RouterLink>
    <RouterLink to="/sync-status"><RefreshCw aria-hidden="true"/><span>Sincronización</span></RouterLink>
    <RouterLink to="/settings"><Settings aria-hidden="true"/><span>Ajustes</span></RouterLink>
  </nav><main id="main" tabindex="-1">
    <div v-if="ui.error" role="alert" class="notice error"><span>{{ ui.error }}</span><button class="text-button" @click="ui.error = ''">Cerrar aviso</button></div>
    <div v-if="ui.updateAvailable" class="notice" role="status">Hay una versión nueva. El progreso guardado se conserva.<button :disabled="!safeToUpdate" @click="activateUpdate">Actualizar y reabrir</button></div>
    <RouterView :key="$route.path"/>
  </main></div>
</template>
