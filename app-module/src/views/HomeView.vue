<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowUpRight, BookOpen, Flame, CloudOff } from 'lucide-vue-next'
import { data, sync, attempt } from '../app/runtime'
import { db } from '../db/database'
import { planSession } from '../db/repository'
import type { ReviewSession } from '../domain/models'
const plan = ref<Awaited<ReturnType<typeof planSession>>>()
const active = computed<ReviewSession | undefined>(() => data.value?.sessions.find(s => s.state !== 'completed'))
watch(() => [data.value?.meta?.cursor, data.value?.outbox.length, data.value?.history.length, active.value?.id], async () => {
  if (data.value?.meta) { try { plan.value = await planSession(db, { mode: 'auto', courseSlugs: [], groupIds: [], limit: 500 }) } catch { plan.value = undefined } }
}, { immediate: true })
const date = computed(() => new Intl.DateTimeFormat('es', { weekday: 'long', day: 'numeric', month: 'long' }).format(new Date()))
</script>
<template><section v-if="data" class="stack">
  <template v-if="!data.connection"><p class="eyebrow">BIENVENIDO A BITÁCORA</p><h1>Haz sitio a lo que<br>quieres recordar.</h1><p class="lead">Repasos cortos. Conocimiento que permanece.</p><RouterLink class="button primary fit" to="/connect">Conectar a mi Core <ArrowUpRight aria-hidden="true"/></RouterLink></template>
  <template v-else>
    <div class="page-heading"><div><p class="eyebrow">{{ date }}</p><h1>Un poco cada día.<br>Mucho a largo plazo.</h1></div><BookOpen class="heading-icon" aria-hidden="true"/></div>
    <p class="subtle">Tu espacio de repaso. Sin ruido, a tu ritmo.</p>
    <article class="daily-card"><p class="eyebrow">TU SIGUIENTE PASO</p><h2>Repaso diario</h2><p>Recupera lo aprendido, una pregunta a la vez.</p><div class="daily-numbers"><strong>{{ plan?.items.length ?? '—' }}</strong><span>preguntas disponibles<br>{{ plan?.due ?? 0 }} vencidas · {{ plan?.fresh ?? 0 }} nuevas</span></div>
      <RouterLink class="button light" :to="active ? `/study/${active.id}` : '/prepare'">{{ active ? 'Continuar mi sesión' : 'Preparar repaso' }} <ArrowUpRight aria-hidden="true"/></RouterLink>
      <small>Según el último estado descargado. El repaso funciona sin Core.</small>
    </article>
    <div class="metric-grid"><article class="card"><p class="eyebrow">PRESUPUESTO</p><strong class="metric">{{ plan?.usage.dailyRemaining ?? '—' }}</strong><p>preguntas restantes · {{ plan?.usage.provisional ? 'provisional' : 'snapshot confirmado' }}</p></article><article class="card"><p class="eyebrow"><Flame aria-hidden="true"/> RACHA CONFIRMADA</p><strong class="metric">{{ data.streak?.streak ?? '—' }} <small>días</small></strong><p>{{ data.streak?.today_reviews ?? 0 }} / {{ data.streak?.goal ?? data.meta?.parameters.daily_review_goal ?? '—' }} reseñas en Core</p><progress :value="data.streak?.today_reviews || 0" :max="data.streak?.goal || 1" aria-label="Meta confirmada en Core"></progress></article></div>
    <div class="section-heading"><h2>Tus grupos</h2><RouterLink to="/library">Ver asignaturas</RouterLink></div>
    <article v-for="group in data.groups" :key="group.id" class="card row"><div><h3>{{ group.name }}</h3><p class="subtle">Peso {{ group.weight }} · {{ group.enabled ? 'Repaso diario activo' : 'Solo selección manual' }}</p></div><span class="pill">{{ data.courses.filter(c => c.review_group_id === group.id).length }} asignaturas</span></article>
    <div v-if="!data.meta" class="notice"><CloudOff aria-hidden="true"/>Todavía no hay un catálogo completo.<button @click="attempt(() => sync.sync(true))">Reintentar descarga</button></div>
    <div v-else class="local-note"><CloudOff aria-hidden="true"/><div>Copia local · última conciliación: {{ new Date(data.meta.syncedAt).toLocaleString('es') }}<br><span>El calendario y las estadísticas pueden haber cambiado. {{ data.outbox.length }} respuestas pendientes de Core.</span></div></div>
    <RouterLink class="button secondary fit" to="/prepare?mode=manual">Repaso por asignaturas</RouterLink>
    <section v-if="data.overview" class="card"><h2>Estado confirmado del Core</h2><p>{{ data.overview.global.questions_reviewed_today }} preguntas distintas · {{ data.overview.global.reviews_today }} reseñas hoy</p><p>{{ data.overview.global.due }} vencidas antes de cuotas · cobertura {{ Math.round(data.overview.global.coverage.ratio * 100) }}%</p><small>Calculado: {{ new Date(data.overview.calculated_at).toLocaleString('es') }}. No incluye correcciones locales sin confirmar.</small></section>
  </template>
</section><p v-else role="status">Abriendo tu espacio local…</p></template>
