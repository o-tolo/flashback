import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { VitePWA } from 'vite-plugin-pwa'
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const base = env.VITE_BASE_PATH || '/'
  const proxy = { '/api': { target: env.CORE_PROXY_TARGET || 'http://127.0.0.1:8000', changeOrigin: true, rewrite: (path: string) => path.replace(/^\/api/, '') } }
  return {
    base,
    plugins: [vue(), VitePWA({
      registerType: 'prompt', injectRegister: false,
      includeAssets: ['icons/*.png', 'favicon.svg'],
      manifest: {
        id: base, name: 'Bitácora Mobile', short_name: 'Bitácora', lang: 'es',
        description: 'Tu conocimiento, contigo. Repaso sin conexión.',
        display: 'standalone', start_url: base, scope: base,
        theme_color: '#173f35', background_color: '#f6f7f2',
        icons: [
          { src: 'icons/icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: 'icons/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
          { src: 'icons/maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' }
        ]
      },
      workbox: {
        globPatterns: ['**/*.{js,css,html,svg,png,woff,woff2,webmanifest}'],
        navigateFallback: `${base}index.html`,
        navigateFallbackDenylist: [/\/api(?:\/|$)/, /\/(?:sync|reviews|stats|questions|courses|review-groups)(?:\/|$)/],
        runtimeCaching: [], cleanupOutdatedCaches: true, skipWaiting: false, clientsClaim: true
      }
    })],
    server: { proxy },
    preview: { port: 4173, strictPort: true, proxy, headers: {
      'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
      'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'
    } }
  }
})
