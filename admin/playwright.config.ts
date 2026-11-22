import { defineConfig } from '@playwright/test'

const baseURL = process.env.HYZMAT_E2E_UI_URL ?? 'https://localhost:4173'
const server = new URL(baseURL)
const loopback = ['localhost', '127.0.0.1', '[::1]']
if (server.protocol !== 'https:' || !loopback.includes(server.hostname) || server.origin !== baseURL) {
  throw new Error('HYZMAT_E2E_UI_URL must be a loopback HTTPS origin.')
}

const chromium = process.env.HYZMAT_E2E_CHROMIUM
const browserHome = process.env.HYZMAT_E2E_BROWSER_HOME

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: 'list',
  use: {
    baseURL,
    browserName: 'chromium',
    viewport: { width: 1440, height: 1000 },
    launchOptions: {
      executablePath: chromium,
      ...(browserHome && { env: { ...process.env, HOME: browserHome } }),
    },
    trace: 'off',
    screenshot: 'off',
    video: 'off',
  },
  ...(process.env.HYZMAT_E2E_START_UI === '1' && {
    webServer: {
      command: `npm run dev -- --host ${server.hostname} --port ${Number(server.port || 443)} --strictPort`,
      url: server.origin,
      timeout: 45_000,
    },
  }),
})
