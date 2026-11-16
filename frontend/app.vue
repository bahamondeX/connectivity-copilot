<script setup lang="ts">
const config = useRuntimeConfig()
const { data, error, refresh, status } = await useFetch<any>(`${config.public.apiBase}/diagnosis`)
const { data: routing } = await useFetch<any>(`${config.public.apiBase}/routing-context`)
const facts = computed(() => data.value?.facts || [])
</script>
<template>
<main>
  <header><span class="brand">◉ CONNECTIVITY COPILOT</span><span class="badge">LOCAL MVP · NO CLOUD DEPLOYMENT</span></header>
  <section class="hero"><p class="eyebrow">OBSERVE / INVESTIGATE / EXPLAIN</p><h1>Find the evidence.<br><em>Understand the incident.</em></h1><p>Connectivity signals, explicit uncertainty, and a timeline you can verify.</p><button @click="refresh()" :disabled="status === 'pending'">Refresh evidence ↻</button></section>
  <p v-if="error" role="alert">Cannot reach the local API. Start FastAPI on port 8000. No sample measurements are substituted.</p>
  <section class="cards" v-if="data"><article><small>OBSERVATION GROUPS</small><h2>{{ facts.length }}</h2></article><article><small>DIAGNOSTIC ENGINE</small><h2>Evidence rules</h2><p>LangGraph · no LLM invocation</p></article><article><small>ROOT CAUSE</small><h2>Not established</h2><p>Correlation is not causation.</p></article></section>
  <h2>Observation windows</h2><p v-if="!facts.length">No measurements yet. Import the clearly labeled replay fixture or collect from an authorized target.</p>
  <div class="table"><table v-if="facts.length"><thead><tr><th>Target / vantage</th><th>Provenance</th><th>Samples / failed</th><th>Median HTTP</th><th>Freshness</th></tr></thead><tbody><tr v-for="f in facts" :key="f.target+f.vantage+f.mode"><td>{{ f.target }}<small>{{ f.vantage }}</small></td><td><span class="badge">{{ f.mode }}</span></td><td>{{ f.samples }} / {{ f.failed }}</td><td>{{ f.median_total_ms === null ? 'Unavailable' : f.median_total_ms.toFixed(1) + ' ms' }}</td><td>{{ f.stale ? 'STALE / historical' : 'Recent' }}<small>{{ f.latest }}</small></td></tr></tbody></table></div>
  <section v-if="data" class="evidence"><h2>Investigation brief</h2><p>{{ data.conclusion }}</p><ul><li v-for="item in data.limitations" :key="item">{{ item }}</li></ul><details><summary>Inspect evidence IDs and calculation output</summary><pre>{{ JSON.stringify(data, null, 2) }}</pre></details></section>
  <section class="evidence" v-if="routing?.payload"><h2>Public routing context · RIPEstat</h2><p>This is a separate public prefix snapshot, not evidence of a connection to the replay target.</p><p>Captured {{ routing.retrieved_at }} · Announced: {{ routing.payload.data.announced }}</p><details><summary>View public source and data</summary><pre>{{ JSON.stringify(routing, null, 2) }}</pre></details></section>
  <footer>HTTP timings are synthetic observations, not real-user metrics. No scans or changes run from this dashboard.</footer>
</main>
</template>
<style>
*{box-sizing:border-box}body{margin:0;background:#101719;color:#e7eeeb;font-family:Inter,system-ui,sans-serif}main{max-width:1200px;margin:auto;padding:36px}header{display:flex;justify-content:space-between;gap:20px;align-items:center}.brand{letter-spacing:2px;font-weight:700;color:#b6f2bc}.badge{font-size:11px;letter-spacing:1px;border:1px solid #3b5250;padding:7px;border-radius:4px}.hero{padding:68px 0 40px;max-width:800px}.eyebrow,small{color:#9caeaa;font-size:12px}h1{font-size:clamp(34px,5vw,58px);line-height:1.13;margin:20px 0}em{font-style:normal;color:#a4d8c6}p,li{line-height:1.7;color:#b3c2bd}button{background:#b6f2bc;border:0;padding:12px 20px;border-radius:4px;cursor:pointer;font-weight:700}.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin:15px 0 45px}article,.evidence{background:#182326;border:1px solid #30403e;border-radius:8px;padding:24px}article h2{font-size:26px}.table{overflow:auto}table{width:100%;border-collapse:collapse;text-align:left}td,th{padding:18px 12px;border-bottom:1px solid #30403e}th{font-size:12px;color:#93aba3}td small{display:block;margin-top:10px}.evidence{margin-top:32px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;color:#b6f2bc}footer{margin:34px 0;color:#8b9c97;font-size:12px}@media(max-width:700px){main{padding:20px}.cards{grid-template-columns:1fr}header{align-items:flex-start;flex-direction:column}}
</style>
