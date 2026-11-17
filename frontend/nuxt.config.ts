export default defineNuxtConfig({
  srcDir: '.',
  compatibilityDate: '2025-01-01',
  devtools: { enabled: false },
  runtimeConfig: { public: { googleEnabled: false } },
  routeRules: { '/dashboard/**': { headers: { 'Cache-Control': 'private, no-store' } }, '/api/private/**': { headers: { 'Cache-Control': 'private, no-store' } } },
  app: { head: { title: 'Connectivity Copilot', htmlAttrs: { lang: 'es' } } }
})
