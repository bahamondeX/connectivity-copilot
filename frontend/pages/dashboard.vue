<script setup lang="ts">
import { analysisBody, evidencePath, typedReport } from '../utils/evidence.mjs'
const { data: me, error: meError } = await useFetch<any>('/api/private/v1/me')
if (meError.value?.statusCode === 401) await navigateTo('/login', { replace: true })
const { data: hosts, refresh: refreshHosts } = await useFetch<any>('/api/private/v1/hosts')
const { data: overview, refresh: refreshOverview } = await useFetch<any>('/api/private/v1/overview')
const url = ref(''), label = ref(''), notice = ref(''), busy = ref(false)
const facts = computed(() => overview.value?.diagnosis?.facts || [])
const languagePreference = useCookie<string>('connectivity-language', { sameSite: 'lax', secure: true, maxAge: 31536000 })
const language = computed({ get: () => languagePreference.value === 'en' ? 'en' : 'es', set: value => { languagePreference.value = value === 'en' ? 'en' : 'es' } })
const evidenceQuery = computed(() => overview.value?.diagnosis?.query_id)
const requestFetch = useRequestFetch()
const report = computed(() => typedReport(overview.value?.agent, evidenceQuery.value))
const analysisLanguageSupported = computed(() => me.value?.capabilities?.analysis_language === true || overview.value?.capabilities?.analysis_language === true)
const { data: evidencePage, error: evidenceError, status: evidenceStatus, refresh: refreshEvidence } = await useAsyncData('dashboard-evidence', async () => {
  const query = evidenceQuery.value, path = evidencePath(query)
  if (!path) return null
  const result: any = await requestFetch(path)
  if (result.query_id !== query) throw new Error('Evidence query mismatch')
  return result
}, { watch: [evidenceQuery] })
const additionalRows = ref<any[]>([]), loadingMore = ref(false)
watch(evidenceQuery, () => { additionalRows.value = [] })
const rows = computed(() => [...(evidencePage.value?.query_id === evidenceQuery.value ? evidencePage.value?.items || [] : []), ...additionalRows.value])
async function loadMore() {
  const query = evidenceQuery.value, path = evidencePath(query, rows.value.length)
  if (!path || loadingMore.value) return
  loadingMore.value = true
  try {
    const page: any = await $fetch(path)
    if (query === evidenceQuery.value && page.query_id === query) additionalRows.value.push(...(page.items || []))
  } catch { notice.value = language.value === 'en' ? 'Evidence could not be loaded.' : 'No se pudo cargar la evidencia.' }
  finally { loadingMore.value = false }
}
async function refreshView() { additionalRows.value = []; await refreshOverview(); await refreshEvidence() }
async function action(path: string, method = 'POST', body?: any) {
  if (busy.value) return
  busy.value = true; notice.value = ''
  try { const result: any = await $fetch('/api/private/v1/' + path, { method: method as any, ...(body ? { body } : {}) });
    notice.value = result.verified === false ? 'Token no encontrado. Comprueba su publicación.' : 'Solicitud procesada.'
    if (method === 'DELETE') { additionalRows.value = []; evidencePage.value = null; overview.value = null }
    await refreshHosts(); await refreshOverview(); return result
  } catch (error: any) { notice.value = error.data?.detail || 'No se pudo procesar la solicitud. Revisa sesión, permisos y cuotas.' }
  finally { busy.value = false }
}
async function create() { if (await action('hosts', 'POST', { url: url.value, label: label.value, interval_seconds: 300 })) { url.value = ''; label.value = '' } }
async function toggleCollection() { const result = await action('me/pause', 'POST', { paused: me.value.enabled }); if (result) me.value.enabled = !me.value.enabled }
async function analyze() { await action('analysis', 'POST', analysisBody(language.value, analysisLanguageSupported.value)) }
function hostname(value: string) { try { return new URL(value).hostname } catch { return '' } }
</script>
<template><main><header><a href="/" class="brand">◉ CONNECTIVITY COPILOT</a><form method="post" action="/auth/logout"><button>Cerrar sesión</button></form></header><section class="hero"><p class="eyebrow">TU ESPACIO PRIVADO</p><h1>Mis hosts.</h1><p v-if="me">{{ me.email }} · {{ hosts?.items?.length ?? '—' }} de {{ me.host_limit }} hosts · {{ me.enabled ? 'Colección habilitada' : 'Colección pausada' }}</p><p v-if="meError" role="alert">No se pudo comprobar la sesión. <a href="/login">Vuelve a entrar</a>.</p><label class="language">{{ language === 'en' ? 'Report language' : 'Idioma del informe' }} <select v-model="language"><option value="es">Español</option><option value="en">English</option></select></label><p role="status" aria-live="polite">{{ notice }}</p><button v-if="me" @click="toggleCollection()" :disabled="busy">{{ me.enabled ? 'Pausar mis sondas' : 'Reanudar mis sondas' }}</button></section>
<section class="evidence"><h2>Añadir host</h2><form @submit.prevent="create"><label>URL pública <input v-model="url" type="url" required maxlength="2048" placeholder="https://tu-dominio.com/" /></label><label>Etiqueta <input v-model="label" maxlength="80" /></label><button :disabled="busy || !me">Añadir · cada 5 minutos</button></form><p>Sin verificar: una petición pasiva por intervalo. No se guardan cuerpos ni cabeceras de respuesta. No se ejecutan Nmap, Nuclei ni otros escáneres.</p></section>
<section v-for="host in hosts?.items || []" :key="host.host_id" class="evidence"><h2>{{ host.label || host.url }}</h2><p>{{ host.url }} · {{ host.enabled ? 'Habilitado' : 'Pausado' }} · {{ host.verification.status === 'verified' ? 'Propiedad verificada' : 'Sin verificar' }}</p><details><summary>Verificar propiedad</summary><p>Publica exactamente este token en un registro TXT <code>_connectivity-verify.{{ hostname(host.url) }}</code>, o como único contenido (sin salto de línea) de <code>/.well-known/connectivity-copilot.txt</code>.</p><pre>{{ host.verification.token }}</pre><button @click="action(`hosts/${host.host_id}/verify`, 'POST', { method: 'dns_txt' })" :disabled="busy">Verificar TXT</button> <button @click="action(`hosts/${host.host_id}/verify`, 'POST', { method: 'http_file' })" :disabled="busy">Verificar archivo</button><p>Una comprobación cada cinco minutos. La prueba expira tras 30 días; las redirecciones verificadas solo pueden ir al mismo host.</p></details><p><button @click="action(`hosts/${host.host_id}`, 'PATCH', { enabled: !host.enabled })" :disabled="busy">{{ host.enabled ? 'Pausar' : 'Reanudar' }}</button> <button @click="action(`hosts/${host.host_id}`, 'DELETE')" :disabled="busy">Eliminar host y sus datos</button></p></section>
<section class="evidence"><h2>Evidencia de las últimas 24 horas</h2><button @click="refreshView()" :disabled="busy">Actualizar vista</button><p v-if="!facts.length">Todavía no hay mediciones para tus hosts. El despachador comprueba los intervalos cada cinco minutos.</p><p v-if="overview?.diagnosis">Consulta Athena: {{ overview.diagnosis.query_id }}<br>{{ overview.diagnosis.window_start }} → {{ overview.diagnosis.window_end }}</p><div class="table"><table v-if="facts.length"><thead><tr><th>Objetivo / medición</th><th>Muestras / errores</th><th>Redirecciones</th><th>Mediana total con DNS</th><th>Última muestra UTC</th></tr></thead><tbody><tr v-for="f in facts" :key="f.host_id+f.measurement_kind"><td>{{ f.target }}<small>{{ f.vantage }} · {{ f.measurement_kind }}</small></td><td>{{ f.samples }} / {{ f.failed }}</td><td>{{ f.redirect_responses }}</td><td>{{ f.median_end_to_end_ms == null ? 'No disponible' : f.median_end_to_end_ms.toFixed(1) + ' ms' }}</td><td>{{ f.latest }}</td></tr></tbody></table></div><p>Un 3xx de primer salto no confirma el destino. Una sonda HTTP no demuestra disponibilidad de todos los flujos de la aplicación.</p><details v-if="overview?.diagnosis"><summary>Limitaciones del informe</summary><ul><li v-for="item in overview.diagnosis.limitations" :key="item">{{ item }}</li></ul><a :href="`/api/private/v1/evidence/${overview.diagnosis.query_id}?limit=100`">Abrir filas de evidencia (100 por página)</a></details></section>
<section class="evidence"><h2>{{ language === 'en' ? 'Measured series' : 'Series medidas' }}</h2><p v-if="evidenceStatus === 'pending'" role="status">{{ language === 'en' ? 'Loading pinned evidence…' : 'Cargando evidencia de la consulta…' }}</p><p v-if="evidenceError" role="alert">{{ language === 'en' ? 'Evidence is unavailable. Charts do not substitute another snapshot.' : 'La evidencia no está disponible. El gráfico no sustituye otra instantánea.' }}</p><MeasurementSeries :rows="rows" :language="language" :loaded="rows.length" :total="evidencePage?.total" /><button v-if="evidencePage?.query_id === evidenceQuery && rows.length < evidencePage.total && rows.length < 10000" @click="loadMore" :disabled="loadingMore">{{ language === 'en' ? 'Load 200 more rows' : 'Cargar 200 filas más' }}</button></section>
<section class="evidence"><h2>Análisis del agente</h2><button @click="analyze" :disabled="busy || !facts.length">Solicitar análisis · máximo 2 al día</button><p v-if="!analysisLanguageSupported">{{ language === 'en' ? 'Display preference saved. Strict analysis language selection awaits server support.' : 'Preferencia de visualización guardada. La selección estricta de idioma del análisis espera soporte del servidor.' }}</p><p>La petición se procesa en cola; actualiza la vista para consultar el resultado. El modelo puede equivocarse: consulta los hechos y sus límites.</p><VerifiedAgentReport v-if="report" :report="report" :language="language" /><p class="answer" v-else-if="overview?.agent">{{ overview.agent.answer }}</p><p v-else>No hay análisis para la ventana actual.</p></section>
<section v-if="overview?.diagnosis?.baselines?.schema_version === 'baseline-1'" class="evidence"><BaselineSummary :snapshot="overview.diagnosis.baselines" :language="language" /></section>
<ProxyNamespaces :hosts="hosts?.items || []" :language="language" />
<section class="evidence"><ReadonlyTools :hosts="hosts?.items || []" :enabled="me?.capabilities?.mcp_readonly === true" /></section>
<section v-if="me?.admin" class="evidence"><h2>Administración</h2><button @click="action('admin/pause', 'POST', { paused: true })" :disabled="busy">Pausar colección global</button> <button @click="action('admin/pause', 'POST', { paused: false })" :disabled="busy">Reanudar colección global</button></section>
<footer><a href="/privacy">Retención y borrado</a> · Las mediciones son sondas sintéticas, no métricas de usuarios reales.</footer></main></template>
<style scoped>select{background:#fff;color:#172d2b;padding:10px;border:1px solid #6d8780}.language{margin:16px 0}input{display:block;width:100%;max-width:640px;margin:8px 0 20px;padding:12px;background:#fff;color:#172d2b;border:1px solid #b9ccc0;border-radius:4px}label{display:block}button{margin:4px 0}button:disabled{opacity:.5;cursor:wait}</style>
