<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ snapshot: any, language?: string }>()
const english = computed(() => props.language === 'en')
function number(value: any) { return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(1) : (english.value ? 'Unknown' : 'Desconocido') }
const rows = computed(() => (props.snapshot.groups || []).flatMap((group: any) => Object.entries(group.metrics || {}).map(([metric, values]: any) => ({ key: JSON.stringify([group.dimensions, metric]), dimensions: group.dimensions, metric, ...values }))))
</script>
<template>
  <section aria-labelledby="baseline-title">
    <h3 id="baseline-title">{{ english ? 'Historical baseline' : 'Referencia histórica' }}</h3>
    <p>{{ snapshot.window_start }} → {{ snapshot.split_at }} → {{ snapshot.window_end }}<br>Query ID: {{ snapshot.query_id || '—' }}</p>
    <p v-if="snapshot.status === 'partial_unavailable'" role="alert">{{ english ? 'Reference unavailable for one or more hosts. A query or quota failure does not establish insufficient history.' : 'Referencia no disponible para uno o más hosts. Un fallo de consulta o cuota no demuestra historia insuficiente.' }}</p>
    <details v-if="snapshot.host_statuses?.length || snapshot.query_ids?.length"><summary>{{ english ? 'Per-host status and query lineage' : 'Estado por host y consultas de origen' }}</summary><ul><li v-for="host in snapshot.host_statuses || []" :key="host.host_id">{{ host.host_id }} · {{ host.status }} · {{ host.query_id || '—' }}</li></ul><ul><li v-for="id in snapshot.query_ids || []" :key="id"><code>{{ id }}</code></li></ul></details>
    <p>{{ english ? 'Descriptive comparison only, without causal or probability confidence. Missing history does not imply an anomaly.' : 'Comparación descriptiva, sin confianza causal ni probabilística. La ausencia de historia no implica una anomalía.' }}</p>
    <p v-if="!rows.length && snapshot.status !== 'partial_unavailable'">{{ english ? 'Insufficient history: no comparable groups.' : 'Historia insuficiente: sin grupos comparables.' }}</p>
    <div class="table"><table v-if="rows.length"><thead><tr><th scope="col">{{ english ? 'Group / metric' : 'Grupo / métrica' }}</th><th scope="col">{{ english ? 'Historical / current samples' : 'Muestras históricas / actuales' }}</th><th scope="col">{{ english ? 'Median historical / current (ms)' : 'Mediana histórica / actual (ms)' }}</th><th scope="col">p95 (ms)</th><th scope="col">{{ english ? 'Evidence status' : 'Estado de evidencia' }}</th></tr></thead><tbody><tr v-for="row in rows" :key="row.key"><td>{{ row.dimensions.target || row.dimensions.route_id || '—' }}<small>{{ row.dimensions.vantage }} · {{ row.dimensions.mode }} · {{ row.dimensions.measurement_kind }} · {{ row.metric }}</small></td><td>{{ row.historical?.samples ?? '—' }} / {{ row.current?.samples ?? '—' }}</td><td>{{ number(row.historical?.median_ms) }} / {{ number(row.current?.median_ms) }}</td><td>{{ number(row.historical?.p95_ms) }} / {{ number(row.current?.p95_ms) }}</td><td>{{ row.baseline_status }}<small>{{ row.anomaly_status }}</small></td></tr></tbody></table></div>
    <ul><li v-for="item in snapshot.limitations || []" :key="item">{{ item }}</li></ul>
  </section>
</template>
<style scoped>small{display:block}td{vertical-align:top;overflow-wrap:anywhere}</style>
