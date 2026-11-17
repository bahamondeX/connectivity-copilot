<script setup lang="ts">
const config = useRuntimeConfig()
useSeoMeta({ title: 'Connectivity Copilot · De la señal a la evidencia', description: 'Observa tus endpoints, investiga cambios y explica cada hallazgo con evidencia verificable. Un espacio privado para entender tu conectividad.' })
const steps = [
  { number: '01', title: 'Conecta tus hosts', text: 'Añade una URL pública y verifica su propiedad. Tú decides qué observar y cuándo pausar la colección.' },
  { number: '02', title: 'Encuentra la señal', text: 'Explora latencia, errores y redirecciones en una misma ventana de evidencia, sin confundir métricas distintas.' },
  { number: '03', title: 'Explica con contexto', text: 'Solicita un análisis del agente. Contrasta sus observaciones, hipótesis y límites con las filas que lo respaldan.' },
]
</script>
<template>
<div class="marketing">
  <a class="skip-link" href="#contenido">Ir al contenido</a>
  <header class="site-nav wrap">
    <a class="wordmark" href="/" aria-label="Connectivity Copilot, inicio"><span class="logo-mark" aria-hidden="true">c<span>•</span></span><span>connectivity<span class="wordmark-sub">copilot</span></span></a>
    <nav aria-label="Navegación principal"><a href="#producto">Producto</a><a href="#como-funciona">Cómo funciona</a><a class="nav-login" href="/login">Iniciar sesión</a><a class="button primary small-button" href="/login?mode=signup">Crear cuenta <span aria-hidden="true">↗</span></a></nav>
  </header>
  <main id="contenido" class="landing-main">
    <section class="landing-hero wrap">
      <div class="hero-copy"><p class="overline"><span class="signal-dot" /> OBSERVABILIDAD CON EVIDENCIA</p><h1>Menos ruido.<br>Más <span>claridad.</span></h1><p class="hero-description">Tu conectividad cuenta una historia.<br>Observa tus endpoints y entiende qué está pasando con un copiloto que muestra sus fuentes.</p><div class="hero-actions"><a class="button primary" href="/login?mode=signup">Crea tu espacio <span aria-hidden="true">↗</span></a><a class="button secondary" href="/demo">Explorar la demo <span aria-hidden="true">→</span></a></div><p class="hero-note">Correo y contraseña<span v-if="config.public.googleEnabled"> o Google</span> · Acceso con Amazon Cognito</p></div>
      <div class="product-preview" aria-label="Vista ilustrativa del producto, no son mediciones reales">
        <div class="preview-top"><span class="preview-dots" aria-hidden="true">● ● ●</span><span>Tu espacio de observabilidad</span><span class="sample-label">EJEMPLO</span></div>
        <div class="preview-body"><div class="preview-heading"><div><p class="overline">VISTA GENERAL</p><h2>Todo empieza con una señal.</h2></div><span class="preview-badge">Datos ilustrativos</span></div>
          <div class="preview-metrics"><div><span>Latencia mediana</span><strong>84<span> ms</span></strong><small>Ventana de ejemplo</small></div><div><span>Muestras</span><strong>288</strong><small>Un host ilustrativo</small></div><div><span>Fuente</span><strong class="metric-source">Athena <span>↗</span></strong><small>Evidencia consultable</small></div></div>
          <div class="chart-header"><span>Tiempo de respuesta</span><span>Últimas 24 horas · ejemplo</span></div>
          <svg class="signal-chart" viewBox="0 0 560 140" role="img" aria-label="Gráfico ilustrativo de latencia con un pico y recuperación, no es evidencia real"><defs><linearGradient id="chartFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#24b79b" stop-opacity=".22"/><stop offset="100%" stop-color="#24b79b" stop-opacity="0"/></linearGradient></defs><path d="M0 35H560M0 75H560M0 115H560" stroke="#dce6e2" stroke-dasharray="3 5"/><path d="M0 104L20 100L40 105L60 95L80 101L100 97L120 102L140 94L160 99L180 88L200 90L220 98L240 94L260 100L280 85L300 25L320 47L340 87L360 94L380 91L400 97L420 88L440 94L460 85L480 91L500 87L520 90L540 82L560 88V140H0Z" fill="url(#chartFill)"/><path d="M0 104L20 100L40 105L60 95L80 101L100 97L120 102L140 94L160 99L180 88L200 90L220 98L240 94L260 100L280 85L300 25L320 47L340 87L360 94L380 91L400 97L420 88L440 94L460 85L480 91L500 87L520 90L540 82L560 88" fill="none" stroke="#087e6c" stroke-width="2.5" stroke-linejoin="round"/><circle cx="300" cy="25" r="5" fill="#e6a94b" stroke="white" stroke-width="3"/></svg>
          <div class="preview-insight"><span class="insight-icon" aria-hidden="true">✳</span><div><strong>Una observación no es una causa.</strong><p>El agente separa los hechos de las hipótesis y enlaza su evidencia.</p></div><span aria-hidden="true">↗</span></div>
        </div>
      </div>
    </section>
    <section class="stack-strip wrap" aria-label="Tecnologías"><span>UNA BASE ABIERTA Y VERIFICABLE</span><div>Amazon Athena</div><div>Apache Iceberg</div><div>LangGraph</div><div>Bedrock AgentCore</div></section>
    <section id="producto" class="feature-section wrap"><div class="section-heading"><p class="overline">DE LA SEÑAL A LA DECISIÓN</p><h2>No solo un gráfico.<br>El contexto para entenderlo.</h2><p>Un flujo de investigación que mantiene los datos, sus límites y tus decisiones en el mismo lugar.</p></div><div class="feature-grid"><article class="feature-card feature-large"><span class="feature-symbol" aria-hidden="true">⌁</span><p class="overline">OBSERVA</p><h3>La evidencia primero.</h3><p>Consulta latencia, errores y redirecciones por host. Sigue la ventana de Athena hasta las filas originales.</p><div class="evidence-path"><span>Host</span><i aria-hidden="true">→</i><span>Medición</span><i aria-hidden="true">→</i><span>Evidencia</span></div></article><article class="feature-card"><span class="feature-symbol" aria-hidden="true">✳</span><p class="overline">INVESTIGA</p><h3>IA que explica sus límites.</h3><p>Observaciones respaldadas por datos. Hipótesis identificadas como hipótesis. Sin promesas de causalidad automática.</p></article><article class="feature-card"><span class="feature-symbol" aria-hidden="true">◇</span><p class="overline">CONTROLA</p><h3>Tu espacio. Tus hosts.</h3><p>Acceso autenticado, datos por cuenta y controles para pausar la colección. Sondas HTTPS pasivas, sin escaneos activos.</p></article></div></section>
    <section id="como-funciona" class="workflow-section wrap"><div class="section-heading"><p class="overline">SIMPLE POR FUERA. RIGUROSO POR DENTRO.</p><h2>De una URL a una explicación.</h2></div><div class="workflow-grid"><article v-for="step in steps" :key="step.number"><span class="step-number">{{ step.number }}</span><h3>{{ step.title }}</h3><p>{{ step.text }}</p></article></div></section>
    <section class="closing-panel wrap"><div><p class="overline">TU PRÓXIMA INVESTIGACIÓN EMPIEZA AQUÍ</p><h2>Entiende la conexión.<br>Confía en la evidencia.</h2><p>Hasta 3 hosts por cuenta, sondas desde cada 5 minutos y 2 análisis al día, sujetos al presupuesto global.</p></div><a class="button primary" href="/login?mode=signup">Crear mi cuenta <span aria-hidden="true">↗</span></a></section>
  </main>
  <footer class="site-footer wrap"><span>Connectivity Copilot <span class="footer-muted">/ Observa. Investiga. Explica.</span></span><div><a href="/privacy">Privacidad y datos</a><a href="/demo">Demo ilustrativa</a><a href="/login">Acceder</a></div></footer>
</div>
</template>
