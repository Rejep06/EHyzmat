import { readFileSync } from 'node:fs'
import { Agent } from 'node:https'
import react from '@vitejs/plugin-react'
import { loadEnv, type ProxyOptions } from 'vite'
import { defineConfig } from 'vitest/config'

export default defineConfig(({ command, mode, isPreview }) => {
  const env = { ...loadEnv(mode, process.cwd(), ['ADMIN_', 'VITE_HYZMAT_']), ...process.env }
  const upstream = new URL(env.ADMIN_API_TARGET || 'http://127.0.0.1:8000')
  if (!['http:', 'https:'].includes(upstream.protocol) || upstream.username || upstream.password ||
      upstream.pathname !== '/' || upstream.search || upstream.hash) {
    throw new Error('ADMIN_API_TARGET must be an HTTP(S) origin without credentials or a path.')
  }
  const localTestUpstream = command === 'serve' && !isPreview && mode === 'development' &&
    ['localhost', '127.0.0.1', '[::1]'].includes(upstream.hostname)
  const syntheticWrites = ['VITE_HYZMAT_SYNTHETIC_BILLING', 'VITE_HYZMAT_SYNTHETIC_FINANCE', 'VITE_HYZMAT_INSURANCE_TEST_WRITES']
  if (command === 'serve' && syntheticWrites.some(name => env[name] === '1') && !localTestUpstream) {
    throw new Error('Synthetic write flags require Vite development mode and a loopback API origin.')
  }
  const cert = env.ADMIN_TLS_CERT
  const key = env.ADMIN_TLS_KEY
  if (Boolean(cert) !== Boolean(key)) {
    throw new Error('Set ADMIN_TLS_CERT and ADMIN_TLS_KEY together.')
  }
  const https = cert && key ? { cert: readFileSync(cert), key: readFileSync(key) } : undefined
  const upstreamCa = env.ADMIN_API_CA
  const cookieProxy: ProxyOptions = {
    target: upstream.origin,
    changeOrigin: false,
    secure: true,
    ...(upstreamCa && { agent: new Agent({ ca: readFileSync(upstreamCa) }) }),
  }
  const mapTarget = new URL(env.ADMIN_MAP_TARGET || 'http://127.0.0.1:8089')
  if (!['http:', 'https:'].includes(mapTarget.protocol) || !['localhost', '127.0.0.1', '[::1]'].includes(mapTarget.hostname)) {
    throw new Error('ADMIN_MAP_TARGET must be a loopback origin for local map testing.')
  }
  const proxy = {
    '/maps/tiles/': { target: mapTarget.origin, changeOrigin: false, rewrite: (path: string) => path.replace(/^\/maps\/tiles/, '') },
    '/api/v1/admin/': cookieProxy,
    '/api/v1/auth/': cookieProxy,
    '/api/v1/launch-config': cookieProxy,
    '^/api/v1/(app-config|regions|cities|categories|plans)(\\?|$)': cookieProxy,
    '^/health/(live|ready)$': cookieProxy,
  }
  const headers = {
    'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
  }
  return {
    plugins: [react()],
    define: { __HYZMAT_LOCAL_TEST_UPSTREAM__: JSON.stringify(localTestUpstream) },
    server: { https, proxy, headers, strictPort: true },
    preview: { https, proxy, headers, strictPort: true },
    test: {
      environment: 'jsdom',
      include: ['src/**/*.test.{ts,tsx}'],
      setupFiles: ['./tests/setup.ts'],
    },
  }
})
