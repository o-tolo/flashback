import { shallowRef, ref } from 'vue'
export interface InstallPrompt extends Event { prompt(): Promise<void>; userChoice: Promise<{ outcome: string }> }
export const installPrompt = shallowRef<InstallPrompt>()
export const installed = ref(window.matchMedia('(display-mode: standalone)').matches)
window.addEventListener('beforeinstallprompt', event => { event.preventDefault(); installPrompt.value = event as InstallPrompt })
window.addEventListener('appinstalled', () => { installed.value = true; installPrompt.value = undefined })
export async function installApp() {
  const prompt = installPrompt.value
  if (prompt) { await prompt.prompt(); installed.value = (await prompt.userChoice).outcome === 'accepted'; installPrompt.value = undefined }
}
