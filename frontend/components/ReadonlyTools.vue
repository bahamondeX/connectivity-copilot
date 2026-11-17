<script setup lang="ts">
import { ref, watch } from 'vue'
import { readMarts } from '../utils/mcp.mjs'
const props = defineProps<{ hosts: any[], enabled: boolean }>()
const hostId = ref(''), busy = ref(false), notice = ref(''), output = ref<any>(null)
async function inspect() {
  if (!props.enabled || busy.value || !props.hosts.some(host => host.host_id === hostId.value)) return
  busy.value = true; notice.value = ''; output.value = null
  try {
    const result = await readMarts((path: string, options: any) => $fetch(path, options), hostId.value)
    const display = JSON.stringify(result, null, 2)
    if (display.length > 32768) throw new Error('Response exceeds display limit')
    output.value = display
    notice.value = 'Lectura completada. El resultado cubre una muestra acotada de evidencia publicada.'
  } catch { notice.value = 'La herramienta no pudo devolver evidencia. Revisa sesión, permisos, disponibilidad y cuotas.' }
  finally { busy.value = false }
}
watch(hostId, () => { output.value = null; notice.value = '' })
</script>
<template><section aria-label="Herramientas de lectura MCP"><h2>Herramientas de lectura MCP</h2>
<p>Consulta agregados de tus snapshots. Esta operación no ejecuta sondas, modelos ni SQL nuevo.</p>
<p v-if="!enabled">El transporte MCP aún no está activado en este servidor.</p>
<template v-else><label>Host para la consulta <select v-model="hostId"><option value="">Selecciona un host</option><option v-for="host in hosts" :key="host.host_id" :value="host.host_id">{{ host.url }}</option></select></label>
<button @click="inspect" :disabled="busy || !hostId">{{ busy ? 'Consultando…' : 'Consultar agregados mediante MCP' }}</button></template>
<p role="status">{{ notice }}</p><pre v-if="output" tabindex="0" aria-label="Respuesta de la herramienta">{{ output }}</pre></section></template>
<style scoped>select{max-width:100%;padding:.5rem}button{margin:.5rem}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:28rem;overflow:auto;font-size:.8rem}</style>
