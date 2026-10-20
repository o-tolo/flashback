<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { data, attempt, sync } from '../app/runtime'
import { ApiClient } from '../api/client'
import type { Group } from '../api/dto'
const filter = ref(''), adminToken = ref(''), adminActive = ref(false), busy = ref(false)
const name = ref(''), weight = ref(1), enabled = ref(true), editingId = ref<number>(), reassign = ref(1)
const courses = computed(() => data.value?.courses.filter(c => `${c.name} ${c.tags.join(' ')}`.toLocaleLowerCase('es').includes(filter.value.toLocaleLowerCase('es'))) || [])
function edit(group: Group) { editingId.value = group.id; name.value = group.name; weight.value = group.weight; enabled.value = group.enabled }
function clear() { editingId.value = undefined; name.value = ''; weight.value = 1; enabled.value = true }
async function mutate(path: string, method: string, body?: unknown) {
  if (!data.value?.connection || !adminActive.value || !adminToken.value) return
  busy.value = true
  await attempt(async () => { await new ApiClient(data.value!.connection!).request(path, { method, body, token: adminToken.value }); await sync.sync(true); clear() })
  busy.value = false
}
function assign(slug: string, event: Event) { const value = Number((event.target as HTMLSelectElement).value); void mutate(`/courses/${encodeURIComponent(slug)}/review-group`, 'PUT', { group_id: value }) }
function closeAdmin() { adminToken.value = ''; adminActive.value = false; clear() }
onUnmounted(closeAdmin)
</script>
<template><section class="stack"><p class="eyebrow">TU BIBLIOTECA</p><h1>Ideas bien organizadas.</h1><p class="lead">Asignaturas y grupos de tu catálogo local.</p><label>Buscar por nombre o etiqueta<input v-model="filter" type="search" placeholder="Buscar asignatura…"></label>
  <article v-for="course in courses" :key="course.id" class="card stack"><div class="row"><h2>{{ course.name }}</h2><span class="pill">{{ data?.questionCounts[course.id] || 0 }} preguntas</span></div><p>{{ course.description }}</p><p class="subtle">{{ data?.groups.find(g => g.id === course.review_group_id)?.name }} · {{ course.tags.join(' · ') || 'Sin etiquetas' }}</p><label v-if="adminActive">Asignar grupo<select :value="course.review_group_id" :disabled="busy" @change="assign(course.slug, $event)"><option v-for="group in data?.groups" :key="group.id" :value="group.id">{{ group.name }}</option></select></label></article><p v-if="!courses.length">No hay asignaturas que coincidan en la última descarga.</p>
  <h2>Grupos de repaso</h2><article v-for="group in data?.groups" :key="group.id" class="card row"><div><h3>{{ group.name }}</h3><p>Peso {{ group.weight }} · {{ group.enabled ? 'Habilitado' : 'Deshabilitado en diario' }}</p></div><button v-if="adminActive" :disabled="busy" @click="edit(group)">Editar</button></article>
  <section class="card stack"><h2>Administración ligera</h2><p>Editar requiere un token admin. El token review sigue siendo independiente.</p><template v-if="!adminActive"><label>Token admin temporal<input v-model="adminToken" type="password" autocomplete="off" spellcheck="false"></label><button :disabled="!adminToken" @click="adminActive = true">Abrir sesión de administración</button><p class="hint">Permisos comprobados por Core en cada escritura. El token solo permanece en memoria mientras esta pantalla esté abierta.</p></template>
  <template v-else><button class="secondary" @click="closeAdmin">Cerrar administración y olvidar token</button><form class="stack" @submit.prevent="mutate(editingId ? `/review-groups/${editingId}` : '/review-groups', editingId ? 'PUT' : 'POST', { name, weight: Number(weight), enabled })"><h3>{{ editingId ? 'Editar grupo' : 'Crear grupo' }}</h3><label>Nombre<input v-model="name" required maxlength="120"></label><label>Peso<input v-model.number="weight" type="number" min="0.000001" step="any" required></label><label class="check-row"><input v-model="enabled" type="checkbox">Habilitado para repaso diario</label><button class="primary" :disabled="busy">Guardar grupo</button><button v-if="editingId" type="button" @click="clear">Cancelar edición</button></form><form v-if="editingId && editingId !== 1" class="stack danger-zone" @submit.prevent="mutate(`/review-groups/${editingId}?reassign_to=${reassign}`, 'DELETE')"><label>Reasignar asignaturas antes de borrar<select v-model.number="reassign"><option v-for="g in data?.groups.filter(g => g.id !== editingId)" :key="g.id" :value="g.id">{{ g.name }}</option></select></label><p>El grupo se elimina y sus asignaturas pasan al destino elegido. Core conserva preguntas e historial.</p><button class="danger" :disabled="busy">Borrar grupo y reasignar</button></form></template></section>
  <p class="hint">Última conciliación: {{ data?.meta ? new Date(data.meta.syncedAt).toLocaleString('es') : 'pendiente' }}. Los cambios admin requieren conexión y se descargan mediante deltas.</p>
</section></template>
