<script setup lang="ts">
import { computed } from 'vue'
import { evidencePath } from '../utils/evidence.mjs'
const props = defineProps<{ report: any, language?: string }>()
const english = computed(() => props.language === 'en')
const path = computed(() => evidencePath(props.report.query_id))
const rejected = computed(() => props.report.verification?.status === 'fallback')
</script>
<template>
  <article aria-labelledby="verified-report-title">
    <h3 id="verified-report-title">{{ english ? 'Evidence-grounded report' : 'Informe ligado a evidencia' }}</h3>
    <p role="status">{{ rejected ? (english ? 'Model draft rejected. Showing a deterministic evidence-only fallback.' : 'Se rechazó el borrador del modelo. Se muestra una respuesta determinista basada en evidencia.') : (english ? 'Numeric claims matched by the server to this snapshot.' : 'El servidor comprobó las cifras contra esta instantánea.') }}</p>
    <p>{{ report.generated_at }}<br>{{ report.window_start || '—' }} → {{ report.window_end || '—' }}<br>Query ID: <a v-if="path" :href="path">{{ report.query_id }}</a></p>
    <h4>{{ english ? 'Observed facts' : 'Hechos observados' }}</h4>
    <p v-if="!report.observations.length">{{ english ? 'Insufficient evidence for numeric conclusions.' : 'Evidencia insuficiente para conclusiones numéricas.' }}</p>
    <div class="table"><table v-if="report.observations.length"><thead><tr><th scope="col">{{ english ? 'Target / measurement' : 'Objetivo / medición' }}</th><th scope="col">{{ english ? 'Metric' : 'Métrica' }}</th><th scope="col">{{ english ? 'Value' : 'Valor' }}</th><th scope="col">{{ english ? 'Evidence / latest UTC' : 'Evidencia / última UTC' }}</th></tr></thead><tbody><tr v-for="item in report.observations" :key="`${item.fact_index}-${item.metric}`"><td>{{ item.target }}<small>{{ item.vantage }} · {{ item.mode }} · {{ item.measurement_kind }}</small></td><td>{{ item.metric }}</td><td>{{ item.value }}</td><td><a v-if="path" :href="path">{{ item.evidence_id_count }} {{ english ? 'source rows' : 'filas fuente' }}</a><small>{{ item.latest || '—' }}</small><details v-if="item.evidence_ids?.length"><summary>{{ english ? 'Sample identifiers' : 'Identificadores de ejemplo' }}</summary><ul><li v-for="id in item.evidence_ids" :key="id"><code>{{ id }}</code></li></ul></details></td></tr></tbody></table></div>
    <h4>{{ english ? 'Unproven hypotheses / investigation' : 'Hipótesis no demostradas / investigación' }}</h4>
    <ul v-if="report.hypotheses?.length"><li v-for="item in report.hypotheses" :key="item">{{ item }}</li></ul><p v-else>{{ english ? 'No hypotheses proposed.' : 'Sin hipótesis propuestas.' }}</p>
    <h4>{{ english ? 'Coverage and limitations' : 'Cobertura y limitaciones' }}</h4>
    <p>{{ english ? 'Samples in snapshot' : 'Muestras en instantánea' }}: {{ report.coverage?.sample_count ?? '—' }} · {{ english ? 'Published metrics' : 'Métricas publicadas' }}: {{ report.coverage?.published_observation_count ?? '—' }} / {{ report.coverage?.eligible_observation_count ?? '—' }}</p>
    <p>{{ report.coverage?.scope }}<br>{{ report.coverage?.truncated_possible ? (english ? 'Incomplete window coverage.' : 'Cobertura de ventana incompleta.') : (english ? 'Snapshot coverage only; no application-wide availability claim.' : 'Solo cobertura de la instantánea; sin afirmar disponibilidad de toda la aplicación.') }}</p>
    <ul><li v-for="item in report.limitations || []" :key="item">{{ item }}</li></ul>
  </article>
</template>
<style scoped>small{display:block}td{vertical-align:top;overflow-wrap:anywhere}code{overflow-wrap:anywhere}h4{margin:24px 0 10px}</style>
