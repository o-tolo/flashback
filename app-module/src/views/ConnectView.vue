<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { db } from '../db/database'
import { connect, hasActiveCatalog } from '../db/repository'
import { attempt, data, sync } from '../app/runtime'
const router = useRouter()
const endpoint = ref(data.value?.connection?.endpoint || import.meta.env.VITE_API_BASE || '/api')
const token = ref(''), busy = ref(false), message = ref('')
async function submit() {
  busy.value = true
  await attempt(async () => { const latency = await connect(db, endpoint.value, token.value); token.value = ''; message.value = `Autorización verificada en ${latency} ms. Descargando catálogo…`; await sync.sync(true); if (await hasActiveCatalog(db)) await router.push('/') })
  busy.value = false
}
</script>
<template><section class="connection-page"><p class="eyebrow">BITÁCORA MOBILE</p><h1>Tu próximo repaso<br>empieza aquí.</h1><p class="lead">Conecta una vez. Lleva tus preguntas contigo, incluso sin conexión.</p>
  <form class="card stack" @submit.prevent="submit"><h2>Conectar a Bitácora</h2>
    <label>URL de la API<input v-model="endpoint" required placeholder="/api" autocomplete="url" spellcheck="false"></label>
    <p class="hint">Recomendado: /api en el mismo origen HTTPS. Otra IP requiere un proxy o CORS configurado en el servidor.</p>
    <label>Token review<input v-model="token" required type="password" autocomplete="off" autocapitalize="off" spellcheck="false"></label>
    <p class="hint">El token se guarda en este navegador. JavaScript puede leerlo; no es una caja fuerte. Puedes revocarlo en el Core y borrarlo en Ajustes.</p>
    <p v-if="data?.outbox.length" class="notice">Hay respuestas sin confirmar. No cambies de servidor hasta exportarlas y resolverlas.</p>
    <button class="primary" :disabled="busy">{{ busy ? 'Conectando y descargando…' : 'Conectar y descargar preguntas' }}</button>
    <p v-if="message" role="status">{{ message }}</p>
    <p v-if="data?.bootstrap" role="status">Descarga recuperable: {{ data.bootstrap.pages }} páginas · {{ data.bootstrap.records }} registros. Reintenta para continuar.</p>
  </form><p class="hint">Usa HTTPS fuera de localhost, también desde Android. El worker GPU puede permanecer apagado.</p></section></template>
