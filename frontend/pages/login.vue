<script setup lang="ts">
const route = useRoute()
const config = useRuntimeConfig()
const registering = computed(() => route.query.mode === 'signup')
useSeoMeta({ title: () => registering.value ? 'Crear cuenta · Connectivity Copilot' : 'Iniciar sesión · Connectivity Copilot', robots: 'noindex, follow' })
</script>
<template>
<div class="marketing auth-page">
  <a class="skip-link" href="#acceso">Ir al acceso</a>
  <header class="site-nav wrap"><a class="wordmark" href="/" aria-label="Connectivity Copilot, inicio"><span class="logo-mark" aria-hidden="true">c<span>•</span></span><span>connectivity<span class="wordmark-sub">copilot</span></span></a><a class="back-link" href="/">← Volver al inicio</a></header>
  <main id="acceso" class="auth-layout wrap">
    <section class="auth-intro"><p class="overline">TU ESPACIO DE OBSERVABILIDAD</p><h1>La siguiente señal.<br>Una mejor <span>decisión.</span></h1><p>Conecta tus hosts. Investiga con contexto.<br>Vuelve a la evidencia cuando lo necesites.</p><ul class="auth-benefits"><li><span aria-hidden="true">✓</span> Mediciones y análisis en tu espacio privado</li><li><span aria-hidden="true">✓</span> Fuentes verificables, no conclusiones a ciegas</li><li><span aria-hidden="true">✓</span> Control para pausar y administrar tus hosts</li></ul><a href="/demo">Primero quiero explorar la demo →</a></section>
    <section class="auth-card" aria-labelledby="auth-title"><span class="auth-emblem" aria-hidden="true">↗</span><p class="overline">CONNECTIVITY COPILOT</p><h2 id="auth-title">{{ registering ? 'Crea tu cuenta.' : 'Bienvenido de nuevo.' }}</h2><p>{{ registering ? 'Elige cómo quieres empezar.' : 'Accede a tu espacio de trabajo.' }}</p>
      <div v-if="route.query.error" class="auth-alert" role="alert">No pudimos confirmar el acceso. Vuelve a intentarlo con una de las opciones de esta página. Tu contraseña no se guarda aquí.</div>
      <a v-if="config.public.googleEnabled" class="button google-button" href="/auth/login?provider=Google"><svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true"><path fill="currentColor" d="M21.6 12.2c0-.7-.1-1.5-.2-2.2H12v4h5.4a4.6 4.6 0 0 1-2 3v2.5h3.3c1.9-1.7 2.9-4.2 2.9-7.3ZM12 22c2.7 0 5-1 6.7-2.5L15.4 17c-.9.6-2 1-3.4 1-2.6 0-4.8-1.8-5.6-4.1H3v2.6A10 10 0 0 0 12 22ZM6.4 13.9a6 6 0 0 1 0-3.8V7.5H3a10 10 0 0 0 0 9l3.4-2.6ZM12 6c1.5 0 2.8.5 3.8 1.5l2.9-2.9A9.6 9.6 0 0 0 12 2a10 10 0 0 0-9 5.5l3.4 2.6C7.2 7.8 9.4 6 12 6Z"/></svg>{{ registering ? 'Registrarme con Google' : 'Continuar con Google' }}</a>
      <p v-else class="auth-provider-note">Google no está habilitado en este entorno. Puedes continuar con correo y contraseña.</p>
      <div class="auth-divider"><span>o con tu correo</span></div>
      <a class="button primary auth-email" :href="registering ? '/auth/login?register=1' : '/auth/login'">{{ registering ? 'Crear cuenta con contraseña' : 'Entrar con correo y contraseña' }} <span aria-hidden="true">→</span></a>
      <p class="auth-security">Continuarás en Amazon Cognito para {{ registering ? 'elegir tu contraseña y verificar tu correo' : 'iniciar sesión o recuperar tu contraseña' }}. Nunca te pediremos tu contraseña en esta página.</p>
      <p class="auth-switch">{{ registering ? '¿Ya tienes una cuenta?' : '¿Es tu primera vez?' }} <NuxtLink :to="registering ? '/login' : '/login?mode=signup'">{{ registering ? 'Inicia sesión' : 'Crea tu cuenta' }}</NuxtLink></p>
      <a class="privacy-link" href="/privacy">Privacidad, retención y borrado de datos</a>
    </section>
  </main>
</div>
</template>
