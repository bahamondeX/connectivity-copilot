export default defineNuxtConfig({
  compatibilityDate: '2025-01-01',
  devtools: { enabled: false },
  runtimeConfig: { public: { apiBase: 'https://vlmj7ea8uh.execute-api.us-east-1.amazonaws.com' } },
  app: { head: { title: 'Connectivity Copilot' } }
})
