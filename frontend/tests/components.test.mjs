import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { parse, compileScript } from '@vue/compiler-sfc'
import { createSSRApp } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { transformWithOxc } from 'vite'

async function component(name) {
  const filename = new URL(`../components/${name}.vue`, import.meta.url)
  const { descriptor } = parse(await readFile(filename, 'utf8'), { filename: filename.pathname })
  let code = compileScript(descriptor, { id: name, inlineTemplate: true }).content
  code = code.replace(/from ['"]vue['"]/g, `from ${JSON.stringify(import.meta.resolve('vue'))}`)
    .replace(/from ['"]\.\.\/utils\/mcp.mjs['"]/g, `from ${JSON.stringify(new URL('../utils/mcp.mjs', import.meta.url).href)}`)
    .replace(/from ['"]\.\.\/utils\/evidence.mjs['"]/g, `from ${JSON.stringify(new URL('../utils/evidence.mjs', import.meta.url).href)}`)
  const transformed = await transformWithOxc(code, name + '.ts')
  return (await import('data:text/javascript;base64,' + Buffer.from(transformed.code).toString('base64'))).default
}
const query = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
test('MCP inspector waits for manual action and escapes host labels', async () => {
  const Tools = await component('ReadonlyTools')
  const dormant = await renderToString(createSSRApp(Tools, { enabled: false, hosts: [] }))
  assert(dormant.includes('aún no está activado'))
  assert(!dormant.includes('Consultar agregados mediante MCP'))
  const active = await renderToString(createSSRApp(Tools, { enabled: true, hosts: [{ host_id: query, url: '<script>unsafe-host</script>' }] }))
  assert(active.includes('&lt;script&gt;unsafe-host&lt;/script&gt;'))
  assert(!active.includes('<script>unsafe-host'))
  assert(active.includes('no ejecuta sondas, modelos ni SQL nuevo'))
})
test('typed report SSR escapes source text, links pinned evidence and distinguishes fallback/hypotheses', async () => {
  const Report = await component('VerifiedAgentReport')
  const report = { query_id: query, generated_at: '2026-11-17T12:00:00Z', verification: { status: 'fallback' },
    observations: [{ fact_index: 0, metric: 'samples', value: 2, target: '<script>untrusted-source</script>', evidence_ids: ['row'], evidence_id_count: 2 }],
    hypotheses: ['Contribution is unproven.'], limitations: ['First hop does not prove the destination.'], coverage: { sample_count: 2, eligible_observation_count: 2, published_observation_count: 1 } }
  const html = await renderToString(createSSRApp(Report, { report, language: 'en' }))
  assert(html.includes('Model draft rejected'))
  assert(html.includes('Unproven hypotheses'))
  assert(html.includes('&lt;script&gt;untrusted-source&lt;/script&gt;'))
  assert(!html.includes('<script>untrusted-source'))
  assert(html.includes(`/api/private/v1/evidence/${query}?limit=200&amp;offset=0`))
  assert(html.includes('1 / 2'))
})
test('chart SSR renders separate redirect series and an accessible unknown-value table', async () => {
  const Series = await component('MeasurementSeries')
  const row = { target: 'https://example.invalid/', vantage: 'us-east-1', mode: 'live' }
  const rows = [
    { ...row, id: 'first', measurement_kind: 'first_hop', observed_at: '2026-11-17T12:00:00Z', end_to_end_ms: null },
    { ...row, id: 'follow', measurement_kind: 'follow_redirects', observed_at: '2026-11-17T12:00:00Z', end_to_end_ms: 50 },
  ]
  const html = await renderToString(createSSRApp(Series, { rows, language: 'en', loaded: 2, total: 9 }))
  assert.equal((html.match(/<figure/g) || []).length, 2)
  assert.equal((html.match(/role="img"/g) || []).length, 2)
  assert(html.includes('first_hop') && html.includes('follow_redirects'))
  assert(html.includes('Unknown'))
  assert(html.includes('2 / 9'))
  assert(html.includes('Read accessible data table'))
})
test('proxy SSR starts dormant and never requests or renders a secret', async () => {
  const Proxy = await component('ProxyNamespaces')
  const html = await renderToString(createSSRApp(Proxy, { hosts: [], language: 'en' }))
  assert(html.includes('Load my namespaces'))
  assert(!html.includes('Machine token'))
  assert(!html.includes('Create token'))
  const source = await readFile(new URL('../components/ProxyNamespaces.vue', import.meta.url), 'utf8')
  assert(!/localStorage|sessionStorage|console\./.test(source))
  assert(source.includes("document.hidden"))
  assert(source.includes("secret.value = ''"))
})


test('baseline SSR shows missing history honestly without replacing null with zero', async () => {
  const Baseline = await component('BaselineSummary')
  const metric = { samples: 0, median_ms: null, p95_ms: null }
  const snapshot = { groups: [{ dimensions: { target: 'https://example.invalid/', measurement_kind: 'first_hop' }, metrics: { end_to_end_ms: { historical: metric, current: metric, baseline_status: 'insufficient_history', anomaly_status: 'insufficient_history' } } }] }
  const html = await renderToString(createSSRApp(Baseline, { snapshot, language: 'en' }))
  assert(html.includes('insufficient_history'))
  assert(html.includes('Unknown / Unknown'))
  assert(html.includes('Missing history does not imply an anomaly'))
  assert(!html.includes('0.0 / 0.0'))
})


test('baseline failures remain unavailable, rather than implying insufficient history', async () => {
  const Baseline = await component('BaselineSummary')
  const snapshot = { status: 'partial_unavailable', groups: [], host_statuses: [{ host_id: 'fixture-host', status: 'query_unavailable' }], query_ids: ['fixture-query'] }
  const html = await renderToString(createSSRApp(Baseline, { snapshot, language: 'en' }))
  assert(html.includes('Reference unavailable for one or more hosts'))
  assert(html.includes('query_unavailable'))
  assert(html.includes('fixture-query'))
  assert(!html.includes('Insufficient history: no comparable groups'))
})
