import { defineConfig, devices } from '@playwright/test'
export default defineConfig({ testDir: './tests/e2e', fullyParallel: false, workers: 1, timeout: 40000,
  testMatch: process.env.CORE_E2E ? 'real-core.spec.ts' : 'mobile.spec.ts',
  reporter: [['list'], ['junit', { outputFile: process.env.CORE_E2E ? 'docs/test-results/playwright-core.xml' : 'docs/test-results/playwright.xml' }]],
  use: { baseURL: 'http://127.0.0.1:4173', ...devices['Pixel 7'], defaultBrowserType: 'chromium', launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || '/usr/bin/chromium', args: ['--no-sandbox'] }, serviceWorkers: 'allow', trace: 'off', screenshot: 'off', video: 'off' },
  webServer: [
    { command: process.env.CORE_E2E ? 'node scripts/core-browser-server.mjs' : 'node tests/e2e/server.mjs', url: process.env.CORE_E2E ? 'http://127.0.0.1:8100/health' : 'http://127.0.0.1:4174/health', reuseExistingServer: false },
    { command: `CORE_PROXY_TARGET=http://127.0.0.1:${process.env.CORE_E2E ? 8100 : 4174} npm run preview`, url: 'http://127.0.0.1:4173', reuseExistingServer: false }
  ]
})
