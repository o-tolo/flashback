<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { db } from '../db/database'
import { answer, advance, observeSession, pauseSession, skipWithdrawn, updateTimer } from '../sessions/service'
import { VisibleTimer } from '../sessions/timer'
import { attempt, readableError, sync } from '../app/runtime'
import { useUI } from '../stores/ui'
import type { ReviewSession } from '../domain/models'
import MarkdownText from '../components/MarkdownText.vue'
import SyncBadge from '../components/SyncBadge.vue'
const route = useRoute(), router = useRouter(), ui = useUI()
const id = String(route.params.id), session = ref<ReviewSession>(), selected = ref(''), heading = ref<HTMLElement>()
const item = computed(() => session.value?.items[session.value.current])
let timer = new VisibleTimer(), currentKey = '', ticker: ReturnType<typeof setInterval>
const subscription = observeSession(db, id, { next: value => {
  session.value = value
  if (value?.state === 'completed') void router.replace(`/results/${id}`)
  else if (value) void attempt(() => skipWithdrawn(db, id))
}, error: error => { ui.error = readableError(error) } })
watch(() => `${session.value?.current}:${item.value?.reviewId}:${item.value?.skipped}`, async () => {
  const key = `${session.value?.current}:${item.value?.reviewId}`
  if (key !== currentKey) { timer.pause(); currentKey = key; timer = new VisibleTimer(item.value?.elapsedMs || 0); selected.value = item.value?.selectedOptionId || '' }
  if (item.value && !item.value.reviewId && !item.value.skipped && !document.hidden && document.hasFocus()) timer.resume()
  else timer.pause()
  await nextTick(); heading.value?.focus()
})
async function persistTime() {
  timer.pause()
  const value = session.value
  if (value && item.value && !item.value.reviewId && !item.value.skipped) await attempt(() => updateTimer(db, id, value.current, timer.value()))
}
function resumeTime() { if (!document.hidden && !item.value?.reviewId && !item.value?.skipped && !ui.saving) timer.resume() }
function visibility() { if (document.hidden) void persistTime(); else resumeTime() }
async function confirm() {
  if (ui.saving || !session.value || !item.value || item.value.reviewId || !selected.value) return
  timer.pause(); ui.saving = true
  const updated = await attempt(() => answer(db, id, session.value!.current, selected.value, timer.value()))
  if (updated) { session.value = updated; void sync.sync() }
  ui.saving = false
  if (!updated) resumeTime()
}
async function next() { if (session.value && !ui.saving) { const result = await attempt(() => advance(db, id, session.value!.current)); if (result) session.value = result } }
async function pause() { await persistTime(); await attempt(() => pauseSession(db, id)); await router.push('/') }
function keyboard(event: KeyboardEvent) {
  if (event.altKey || event.ctrlKey || event.metaKey || (event.target instanceof HTMLElement && event.target.closest('input,textarea,select,button,a'))) return
  if (event.key === 'Escape') { event.preventDefault(); void pause() }
  if (!item.value) return
  const position = Number(event.key) - 1
  if (/^[1-9]$/.test(event.key) && !item.value.reviewId && item.value.options[position]) { selected.value = item.value.options[position].id; event.preventDefault() }
  if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); if (item.value.reviewId || item.value.skipped) void next(); else void confirm() }
}
onMounted(() => {
  window.addEventListener('blur', persistTime); window.addEventListener('focus', resumeTime); document.addEventListener('visibilitychange', visibility); window.addEventListener('keydown', keyboard)
  ticker = setInterval(() => { if (!document.hidden && document.hasFocus() && session.value && !item.value?.reviewId) void attempt(() => updateTimer(db, id, session.value!.current, timer.value())) }, 5000)
})
onUnmounted(() => { timer.pause(); void persistTime(); subscription.unsubscribe(); clearInterval(ticker); window.removeEventListener('blur', persistTime); window.removeEventListener('focus', resumeTime); document.removeEventListener('visibilitychange', visibility); window.removeEventListener('keydown', keyboard) })
</script>
<template><section v-if="session && item" class="study stack"><div class="row"><button class="text-button" @click="pause">Guardar y salir</button><SyncBadge/></div><div class="row"><p class="eyebrow">{{ item.courseName }} · {{ item.groupName }}</p><span>{{ session.current + 1 }} / {{ session.items.length }}</span></div><progress :value="session.current" :max="session.items.length" aria-label="Progreso de la sesión"></progress>
  <h1 ref="heading" tabindex="-1" class="question-title">{{ item.isNew ? 'Una idea nueva' : 'Vamos a recordarlo' }}</h1>
  <div v-if="item.skipped" class="notice" role="status"><p>{{ item.skipped }} Su respuesta pendiente, si existía, se conserva.</p><button class="primary" @click="next">Siguiente</button></div>
  <template v-else><article class="question card"><MarkdownText :text="item.question.payload.statement"/></article>
    <fieldset class="options" :disabled="!!item.reviewId || ui.saving"><legend class="sr-only">Elige una respuesta</legend><label v-for="(option, index) in item.options" :key="option.id" class="option" :class="{ selected: selected === option.id, correct: item.reviewId && option.id === item.correctOptionId, incorrect: item.reviewId && option.id === item.selectedOptionId && !item.correct }"><input v-model="selected" type="radio" name="answer" :value="option.id"><span class="option-index">{{ index + 1 }}</span><MarkdownText :text="option.text"/><span v-if="item.reviewId && option.id === item.correctOptionId">✓ Correcta</span></label></fieldset>
    <button v-if="!item.reviewId" class="primary" :disabled="!selected || ui.saving" @click="confirm">{{ ui.saving ? 'Guardando…' : 'Confirmar respuesta' }}</button>
    <article v-else class="feedback card stack" role="status"><h2>{{ item.correct ? '✓ Respuesta correcta' : 'Esta vez no. Seguimos aprendiendo.' }}</h2><p v-if="!item.correct">Respuesta correcta: <strong>{{ item.question.payload.answer }}</strong></p><MarkdownText :text="item.question.payload.explanation"/><p class="hint">Respuesta guardada en este dispositivo. La planificación se confirma al conciliar con Core.</p><button class="primary" @click="next">{{ session.current + 1 === session.items.length ? 'Ver resultados' : 'Siguiente' }}</button></article>
    <p class="hint keyboard-hint">Teclado: 1–{{ item.options.length }} elegir · Enter confirmar o continuar · Escape guardar y salir.</p>
  </template></section><section v-else class="stack"><h1>Sesión guardada</h1><p>Buscando sesión en el almacenamiento local…</p><RouterLink to="/">Volver al inicio</RouterLink></section></template>
