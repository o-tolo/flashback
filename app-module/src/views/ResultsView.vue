<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { data, sync } from '../app/runtime'
const route = useRoute()
const session = computed(() => data.value?.sessions.find(s => s.id === route.params.id))
const answered = computed(() => session.value?.items.filter(i => i.reviewId) || [])
const pending = computed(() => data.value?.outbox.filter(e => e.sessionId === session.value?.id).length || 0)
const correct = computed(() => answered.value.filter(i => i.correct).length)
const seconds = computed(() => Math.round(answered.value.reduce((sum, i) => sum + i.elapsedMs, 0) / 1000))
</script>
<template><section class="stack"><p class="eyebrow">CADA REPASO CUENTA</p><h1>Un paso más<br>hacia recordarlo.</h1><template v-if="session"><p class="lead">Sesión {{ session.state === 'completed' ? 'terminada' : 'guardada' }}. Estos son tus resultados locales.</p><div class="metric-grid"><article class="card"><strong class="metric">{{ correct }}</strong><p>aciertos de {{ answered.length }}</p></article><article class="card"><strong class="metric">{{ answered.length - correct }}</strong><p>errores · {{ seconds }} s efectivos</p></article></div><article class="card stack"><h2>Tu progreso está guardado</h2><p>{{ pending }} reseñas pendientes de Core.</p><p>Las correcciones locales no actualizan por sí solas FSRS ni la racha confirmada.</p><p>{{ [...new Set(session.items.map(i => i.courseName))].join(' · ') }}</p><p>{{ [...new Set(session.items.map(i => i.groupName))].join(' · ') }}</p><button @click="sync.sync(true)">Sincronizar resultados</button></article><div class="actions"><RouterLink class="button primary" :to="session.state === 'completed' ? '/prepare' : `/study/${session.id}`">Continuar</RouterLink><RouterLink class="button secondary" to="/">Volver al inicio</RouterLink></div></template><p v-else>No se encuentra esta sesión en el historial reciente.</p>
  <section class="stack"><h2>Historial local</h2><RouterLink v-for="s in data?.sessions" :key="s.id" class="card row history-item" :to="s.state === 'completed' ? `/results/${s.id}` : `/study/${s.id}`"><div><h3>{{ new Date(s.createdAt).toLocaleString('es') }}</h3><p>{{ s.items.filter(i => i.reviewId).length }} respuestas · {{ s.items.filter(i => i.correct).length }} aciertos</p></div><span class="pill">{{ s.state === 'completed' ? 'Terminada' : 'Continuar' }}</span></RouterLink></section></section></template>
