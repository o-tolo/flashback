import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './app/App.vue'
import { router } from './app/router'
import { startRuntime } from './app/runtime'
import './styles/main.css'
import './app/pwa'
const app = createApp(App)
app.use(createPinia()).use(router)
startRuntime()
app.mount('#app')
