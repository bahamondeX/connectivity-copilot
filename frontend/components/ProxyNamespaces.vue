<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { QUERY_ID } from '../utils/evidence.mjs'
const props = defineProps<{ hosts: any[], language?: string }>()
const english = computed(() => props.language === 'en')
const namespaces = ref<any[]>([]), tokens = ref<any[]>([]), selected = ref(''), hostId = ref('')
const route = ref(''), upstream = ref(''), transport = ref('unknown'), ttl = ref(86400)
const secret = ref(''), notice = ref(''), busy = ref(false), loaded = ref(false)
const jobId = ref(''), job = ref<any>(null), evidence = ref<any>(null)
const verifiedHosts = computed(() => props.hosts.filter(host => host.verification?.status === 'verified'))
const namespacePath = computed(() => QUERY_ID.test(selected.value) ? `proxy/namespaces/${selected.value}` : null)
function hideSecret() { secret.value = '' }
function onVisibility() { if (document.hidden) hideSecret() }
onMounted(() => document.addEventListener('visibilitychange', onVisibility))
onBeforeUnmount(() => { hideSecret(); document.removeEventListener('visibilitychange', onVisibility) })
async function request(path: string, method = 'GET', body?: any) {
  if (busy.value) return
  busy.value = true; notice.value = ''; hideSecret()
  try {
    return await $fetch('/api/private/v1/' + path, { method: method as any, ...(body ? { body } : {}), ...(method === 'POST' ? { headers: { 'Idempotency-Key': crypto.randomUUID() } } : {}) })
  } catch (error: any) {
    notice.value = error.statusCode === 404 ? (english.value ? 'Proxy API unavailable on this deployment.' : 'La API del proxy no está disponible en este despliegue.') : (english.value ? 'Request failed. Check ownership, quotas and token status.' : 'La solicitud falló. Revisa propiedad, cuotas y estado del token.')
  } finally { busy.value = false }
}
async function load() { const result: any = await request('proxy/namespaces'); if (Array.isArray(result)) { namespaces.value = result; loaded.value = true } }
async function createNamespace() {
  const result: any = await request('proxy/namespaces', 'POST', { host_id: hostId.value, route_id: route.value, upstream_id: upstream.value || null, transport: transport.value })
  if (result?.namespace_id) { selected.value = result.namespace_id; await load() }
}
async function loadTokens() { tokens.value = []; if (namespacePath.value) { const result = await request(namespacePath.value + '/tokens'); if (Array.isArray(result)) tokens.value = result } }
async function createToken() {
  if (!namespacePath.value || !Number.isInteger(ttl.value) || ttl.value < 3600 || ttl.value > 604800) return
  const result: any = await request(namespacePath.value + '/tokens', 'POST', { ttl_seconds: ttl.value })
  if (result?.secret_returned_once === true && typeof result.token === 'string') {
    secret.value = result.token
    notice.value = english.value ? 'Copy now. This secret cannot be retrieved again.' : 'Copia ahora. Este secreto no se puede recuperar después.'
    // Never place this response in Nuxt async state, storage, logs or a URL.
  }
}
async function revoke(id: string) { if (namespacePath.value && QUERY_ID.test(id)) { await request(namespacePath.value + '/tokens/' + id, 'DELETE'); await loadTokens() } }
async function inspectJob() {
  job.value = null; evidence.value = null
  if (!namespacePath.value || !QUERY_ID.test(jobId.value)) return
  const path = namespacePath.value + '/jobs/' + jobId.value
  const result: any = await request(path)
  if (result) job.value = result
  if (result?.status === 'done') evidence.value = await request(path + '/evidence')
}
</script>
<template>
  <section class="evidence" aria-labelledby="proxy-title">
    <h2 id="proxy-title">Cauce · {{ english ? 'Proxy namespaces' : 'Espacios del proxy' }}</h2>
    <p>{{ english ? 'Manual management for your verified hosts. Availability depends on the deployed proxy API; no collector compatibility is assumed.' : 'Gestión manual para tus hosts verificados. Depende de la API del proxy desplegada; no se presupone compatibilidad con el colector.' }}</p>
    <p role="status" aria-live="polite">{{ notice }}</p>
    <button @click="load" :disabled="busy">{{ english ? 'Load my namespaces' : 'Cargar mis espacios' }}</button>
    <template v-if="loaded">
      <p v-if="!namespaces.length">{{ english ? 'No namespaces registered.' : 'Sin espacios registrados.' }}</p>
      <form @submit.prevent="createNamespace"><h3>{{ english ? 'Register verified host mapping' : 'Registrar asociación de host verificado' }}</h3>
        <label>Host <select v-model="hostId" required><option value="" disabled>{{ english ? 'Select verified host' : 'Selecciona host verificado' }}</option><option v-for="host in verifiedHosts" :key="host.host_id" :value="host.host_id">{{ host.label || host.url }}</option></select></label>
        <label>Route ID <input v-model="route" required maxlength="64" pattern="[A-Za-z0-9_.:\-]{1,64}" /></label>
        <label>Upstream ID ({{ english ? 'optional' : 'opcional' }}) <input v-model="upstream" maxlength="64" pattern="[A-Za-z0-9_.:\-]{1,64}" /></label>
        <label>{{ english ? 'Transport' : 'Transporte' }} <select v-model="transport"><option>unknown</option><option>tcp</option><option>tls</option><option>unix</option></select></label>
        <button :disabled="busy || !verifiedHosts.length">{{ english ? 'Register mapping' : 'Registrar asociación' }}</button>
      </form>
      <label>{{ english ? 'Namespace' : 'Espacio' }} <select v-model="selected" @change="tokens = []; hideSecret(); job = null; evidence = null"><option value="" disabled>{{ english ? 'Select namespace' : 'Selecciona espacio' }}</option><option v-for="ns in namespaces" :key="ns.namespace_id" :value="ns.namespace_id">{{ ns.route_id }} · {{ ns.namespace_id }}</option></select></label>
      <div v-if="namespacePath"><h3>{{ english ? 'Machine tokens' : 'Tokens de máquina' }}</h3>
        <button @click="loadTokens" :disabled="busy">{{ english ? 'List token metadata' : 'Listar metadatos de tokens' }}</button>
        <ul><li v-for="token in tokens" :key="token.token_id"><code>{{ token.token_id }}</code> · {{ token.status }} · {{ token.expires_at }} <button @click="revoke(token.token_id)" :disabled="busy || token.status !== 'active'">{{ english ? 'Revoke' : 'Revocar' }}</button></li></ul>
        <form @submit.prevent="createToken"><label>{{ english ? 'Lifetime in seconds (1 hour–7 days)' : 'Vigencia en segundos (1 hora–7 días)' }} <input v-model.number="ttl" type="number" min="3600" max="604800" step="1" required /></label><button :disabled="busy">{{ english ? 'Create token · shown once' : 'Crear token · se muestra una vez' }}</button></form>
        <div v-if="secret" class="secret"><p>{{ english ? 'Save securely now. Hidden on the next request, tab hide or navigation. Not saved in the browser.' : 'Guárdalo de forma segura ahora. Se oculta en la siguiente solicitud, al ocultar la pestaña o navegar. No se guarda en el navegador.' }}</p><pre aria-label="Machine token">{{ secret }}</pre><button @click="hideSecret">{{ english ? 'Hide permanently' : 'Ocultar definitivamente' }}</button></div>
        <form @submit.prevent="inspectJob"><h3>{{ english ? 'Look up an ingestion job' : 'Consultar trabajo de ingesta' }}</h3><label>Job ID <input v-model="jobId" required maxlength="36" :pattern="QUERY_ID.source" /></label><button :disabled="busy || !QUERY_ID.test(jobId)">{{ english ? 'Read status / available evidence' : 'Leer estado / evidencia disponible' }}</button></form>
        <details v-if="job"><summary>{{ english ? 'Job status' : 'Estado del trabajo' }}</summary><pre>{{ JSON.stringify(job, null, 2) }}</pre></details>
        <details v-if="evidence"><summary>{{ english ? 'Owner-scoped job evidence' : 'Evidencia del trabajo restringida al propietario' }}</summary><pre>{{ JSON.stringify(evidence, null, 2) }}</pre></details>
      </div>
    </template>
  </section>
</template>
<style scoped>label{display:block;margin:12px 0}input,select{display:block;max-width:100%;background:#fff;color:#172d2b;border:1px solid #b9ccc0;padding:10px;margin:8px 0}button{margin:6px 0}.secret{padding:16px;border:2px solid #087e6c}pre{overflow-wrap:anywhere;white-space:pre-wrap}button:disabled{opacity:.5}</style>
