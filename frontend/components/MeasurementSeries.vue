<script setup lang="ts">
import { computed, ref } from 'vue'
import { chartGeometry, seriesFromRows } from '../utils/evidence.mjs'
const props = defineProps<{ rows: any[], language?: string, loaded?: number, total?: number }>()
const metric = ref('end_to_end_ms')
const english = computed(() => props.language === 'en')
const series = computed(() => seriesFromRows(props.rows, metric.value).map((group: any) => ({ ...group, geometry: chartGeometry(group.points) })))
const date = (at: number | null) => at === null ? '—' : new Date(at).toISOString()
</script>
<template>
  <section aria-labelledby="series-title">
    <h3 id="series-title">{{ english ? 'Observed time series' : 'Series observadas' }}</h3>
    <label>{{ english ? 'Timing metric' : 'Métrica temporal' }}
      <select v-model="metric"><option value="end_to_end_ms">{{ english ? 'End-to-end, including DNS (ms)' : 'Total con DNS (ms)' }}</option><option value="total_ms">{{ english ? 'Transfer, excluding DNS (ms)' : 'Transferencia sin DNS (ms)' }}</option></select>
    </label>
    <p>{{ english ? 'Loaded rows' : 'Filas cargadas' }}: {{ loaded ?? rows.length }} / {{ total ?? rows.length }}. {{ english ? 'Null values remain unknown; lines stop at missing observations. Charts cover loaded rows only.' : 'Los nulos son desconocidos; la línea se corta en muestras ausentes. El gráfico solo cubre las filas cargadas.' }}</p>
    <p v-if="!series.length">{{ english ? 'No timestamped measurements in this snapshot.' : 'Sin mediciones con fecha en esta instantánea.' }}</p>
    <figure v-for="group in series" :key="group.key">
      <figcaption>{{ group.target }} <small>{{ group.vantage }} · {{ group.mode }} · {{ group.kind }}</small></figcaption>
      <svg viewBox="0 0 640 160" role="img" :aria-label="`${group.target} · ${group.kind} · ${metric}; ${group.geometry.dots.length} ${english ? 'known samples' : 'muestras conocidas'}`">
        <title>{{ group.target }} — {{ group.kind }} — {{ metric }}</title>
        <desc>{{ english ? 'Synthetic measurements from loaded evidence rows, in chronological order. Missing observations are not zero.' : 'Mediciones sintéticas de filas cargadas en orden cronológico. Las muestras ausentes no equivalen a cero.' }}</desc>
        <line x1="12" y1="148" x2="628" y2="148" stroke="currentColor" opacity=".35" />
        <polyline v-for="(segment, index) in group.geometry.segments" :key="index" :points="segment" fill="none" stroke="#087e6c" stroke-width="2" />
        <circle v-for="(point, index) in group.geometry.dots" :key="index" :cx="point.x" :cy="point.y" r="3" fill="#154d3e"><title>{{ point.observed_at }}: {{ point.value }} ms</title></circle>
      </svg>
      <p class="scale">0 → {{ group.geometry.max === null ? '—' : group.geometry.max.toFixed(1) }} ms · {{ english ? 'Unknown' : 'Desconocidas' }}: {{ group.geometry.missing }}<br>{{ date(group.geometry.first) }} → {{ date(group.geometry.latest) }}</p>
      <details><summary>{{ english ? 'Read accessible data table' : 'Leer tabla de datos accesible' }}</summary><div class="table"><table><thead><tr><th scope="col">UTC</th><th scope="col">{{ metric }}</th><th scope="col">ID</th></tr></thead><tbody><tr v-for="(point, index) in group.points" :key="index"><td>{{ point.observed_at }}</td><td>{{ point.value === null ? (english ? 'Unknown' : 'Desconocido') : point.value + ' ms' }}</td><td>{{ point.id }}</td></tr></tbody></table></div></details>
    </figure>
  </section>
</template>
<style scoped>
select{display:block;background:#fff;color:#172d2b;border:1px solid #b9ccc0;padding:10px;margin:8px 0}figure{margin:24px 0;padding:16px;border:1px solid #dbe6e1;border-radius:6px}figcaption{overflow-wrap:anywhere}small{display:block}svg{width:100%;max-height:220px;display:block;margin-top:12px}.scale{font-size:.85rem;overflow-wrap:anywhere}td{overflow-wrap:anywhere}
</style>
