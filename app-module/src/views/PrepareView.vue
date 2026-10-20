<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { data, attempt } from '../app/runtime'
import { db } from '../db/database'
import { createSession, planSession, savePreferences } from '../db/repository'
import type { SessionCriteria } from '../domain/models'
const route = useRoute(), router = useRouter()
const mode = ref<'auto'|'manual'>(route.query.mode === 'manual' ? 'manual' : 'auto')
const courses = ref<string[]>([...(data.value?.preferences.courseSlugs || [])]), groups = ref<number[]>([...(data.value?.preferences.groupIds || [])])
const limit = ref(data.value?.preferences.sessionSize || 20), busy = ref(false)
const preview = ref<Awaited<ReturnType<typeof planSession>>>(), previewError = ref('')
function criteria(): SessionCriteria { return { mode: mode.value, courseSlugs: mode.value === 'manual' ? courses.value : [], groupIds: mode.value === 'manual' ? groups.value : [], limit: Math.max(1, Math.min(500, Number(limit.value) || 1)) } }
watch([mode, courses, groups, limit, () => data.value?.meta?.cursor], async () => {
  preview.value = undefined; previewError.value = ''
  try { preview.value = await planSession(db, criteria()) } catch (e) { previewError.value = e instanceof Error ? e.message : 'No disponible.' }
}, { deep: true, immediate: true })
async function start() {
  busy.value = true
  await attempt(async () => { if (data.value) await savePreferences(db, { ...data.value.preferences, sessionSize: criteria().limit, courseSlugs: courses.value, groupIds: groups.value }); const session = await createSession(db, criteria()); await router.push(`/study/${session.id}`) })
  busy.value = false
}
</script>
<template><section class="stack"><p class="eyebrow">A TU RITMO</p><h1>Prepara tu sesión</h1><p class="lead">Elige qué repasar. Tu progreso se guarda en cada respuesta.</p>
  <RouterLink v-if="data?.sessions.find(s => s.state !== 'completed')" class="notice" :to="`/study/${data.sessions.find(s => s.state !== 'completed')!.id}`">Tienes una sesión guardada. Retómala aquí.</RouterLink>
  <form class="stack" @submit.prevent="start"><fieldset class="segmented"><legend class="sr-only">Tipo de repaso</legend><label><input v-model="mode" type="radio" value="auto">Repaso diario</label><label><input v-model="mode" type="radio" value="manual">Por asignaturas</label></fieldset>
    <template v-if="mode === 'manual'"><fieldset class="card"><legend>Grupos</legend><label v-for="group in data?.groups" :key="group.id" class="check-row"><input v-model="groups" type="checkbox" :value="group.id">{{ group.name }} <span class="subtle">peso {{ group.weight }}{{ !group.enabled ? ' · deshabilitado en diario' : '' }}</span></label><button type="button" class="text-button" @click="groups = data?.groups.map(g => g.id) || []">Todos los grupos</button></fieldset>
    <fieldset class="card"><legend>Asignaturas</legend><p class="hint">Si seleccionas grupos y asignaturas, se aplican ambos filtros.</p><label v-for="course in data?.courses" :key="course.id" class="check-row"><input v-model="courses" type="checkbox" :value="course.slug">{{ course.name }} <span class="subtle">{{ data?.questionCounts[course.id] || 0 }} locales</span></label><button type="button" class="text-button" @click="courses = data?.courses.map(c => c.slug) || []">Todas las asignaturas</button></fieldset></template>
    <div class="card stack"><label>Preguntas en esta sesión<input v-model.number="limit" type="number" min="1" :max="Math.max(1, Math.min(500, preview?.usage.dailyRemaining ?? 500))" required></label><button type="button" class="text-button fit" @click="limit = Math.max(1, Math.min(500, preview?.usage.dailyRemaining ?? 500))">Todas las disponibles dentro del presupuesto</button><p v-if="preview">{{ preview.items.length }} disponibles · {{ preview.due }} vencidas · {{ preview.fresh }} nuevas. Cupo {{ preview.usage.provisional ? 'provisional' : 'del último snapshot' }}.</p><p v-if="preview?.usage.provisional" class="hint">Plan provisional y potencialmente desactualizado. No calculamos fechas FSRS sin Core.</p><p v-if="preview?.invalid" class="notice">{{ preview.invalid }} preguntas inválidas omitidas. Revisa el catálogo del Core.</p><p v-if="previewError" role="status">{{ previewError }}</p><p v-if="preview && !preview.items.length" role="status">No hay preguntas disponibles según el último estado. Comprueba la última sincronización.</p><button class="primary" :disabled="busy || !preview?.items.length">{{ busy ? 'Guardando sesión…' : 'Empezar repaso' }}</button></div>
  </form></section></template>
