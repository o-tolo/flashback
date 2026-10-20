import { createRouter, createWebHistory } from 'vue-router'
export const router = createRouter({ history: createWebHistory(import.meta.env.BASE_URL), routes: [
  { path: '/', component: () => import('../views/HomeView.vue') },
  { path: '/connect', component: () => import('../views/ConnectView.vue') },
  { path: '/prepare', component: () => import('../views/PrepareView.vue') },
  { path: '/study/:id', component: () => import('../views/ReviewView.vue') },
  { path: '/results/:id', component: () => import('../views/ResultsView.vue') },
  { path: '/library', component: () => import('../views/LibraryView.vue') },
  { path: '/sync-status', component: () => import('../views/SyncView.vue') },
  { path: '/settings', component: () => import('../views/SettingsView.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/' }
], scrollBehavior: () => ({ top: 0 }) })
router.afterEach(() => { requestAnimationFrame(() => { document.querySelector<HTMLElement>('main')?.focus() }) })
