import test from 'node:test'
import assert from 'node:assert/strict'
import { evidencePath, typedReport, analysisBody, seriesFromRows, chartGeometry } from '../utils/evidence.mjs'
const query = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
test('evidence links accept only pinned UUIDs and bounded integer pagination', () => {
  assert.equal(evidencePath(query, 200), `/api/private/v1/evidence/${query}?limit=200&offset=200`)
  for (const value of ['https://evil.invalid', '../admin', query + '?secret=1', undefined]) assert.equal(evidencePath(value), null)
  for (const value of [-1, 10001, 0.5, '200']) assert.equal(evidencePath(query, value), null)
})
test('language is bounded and forwarded only with backend capability', () => {
  assert(!('language' in analysisBody('en')))
  assert.deepEqual(analysisBody('en', true), { question: 'Summarize the observed evidence and its limitations in English.', language: 'en' })
  assert.equal(analysisBody('invented', true).language, 'es')
})
test('series preserve nulls and zero, group vantage/mode/host/redirect kind and sort real timestamps', () => {
  const row = { host_id: 'host', target: 'https://example.invalid/', vantage: 'us-east-1', mode: 'live', measurement_kind: 'first_hop' }
  const rows = [
    { ...row, id: 'later', observed_at: '2026-11-17T12:02:00Z', end_to_end_ms: 5 },
    { ...row, id: 'unknown', observed_at: '2026-11-17T12:01:00Z', end_to_end_ms: null },
    { ...row, id: 'zero', observed_at: '2026-11-17T12:00:00Z', end_to_end_ms: 0 },
    { ...row, id: 'invalid', observed_at: 'not a timestamp', end_to_end_ms: 99 },
    { ...row, id: 'follow', observed_at: '2026-11-17T12:00:00Z', measurement_kind: 'follow_redirects', end_to_end_ms: 100 },
    { ...row, id: 'replay', observed_at: '2026-11-17T12:00:00Z', mode: 'replay', end_to_end_ms: 50 },
    { ...row, id: 'other-vantage', observed_at: '2026-11-17T12:00:00Z', vantage: 'other', end_to_end_ms: 50 },
  ]
  const series = seriesFromRows(rows)
  assert.equal(series.length, 4)
  assert.deepEqual(series[0].points.map(point => point.value), [0, null, 5])
  const geometry = chartGeometry(series[0].points)
  assert.equal(geometry.segments.length, 2) // no line over a missing measurement
  assert.equal(geometry.missing, 1)
  assert.equal(geometry.dots.length, 2)
  assert.equal(geometry.dots[0].y, 148)
  assert.deepEqual(seriesFromRows(rows, 'packet_loss'), [])
  assert.equal(rows[0].id, 'later') // input never reordered
})
test('invalid numeric samples stay unknown; no interpolation or all-null zero series', () => {
  const rows = [NaN, Infinity, -1, '12', undefined].map((value, i) => ({ observed_at: `2026-11-17T12:0${i}:00Z`, end_to_end_ms: value }))
  const points = seriesFromRows(rows)[0].points
  assert(points.every(point => point.value === null))
  assert.equal(chartGeometry(points).dots.length, 0)
  assert.equal(chartGeometry([]).first, null)
})
test('typed reports cannot mix query IDs or fabricate numeric display values', () => {
  const report = { schema_version: 1, query_id: query, verification: { status: 'verified' }, observations: [{ query_id: query, value: 10, metric: 'samples', target: '<script>untrusted</script>' }] }
  const agent = { evidence_query_id: query, report }
  assert.equal(typedReport(agent, query), report)
  assert.equal(typedReport(agent, 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'), null)
  assert.equal(typedReport({ ...agent, evidence_query_id: 'other' }, query), null)
  for (const value of [null, NaN, Infinity, '10']) assert.equal(typedReport({ ...agent, report: { ...report, observations: [{ ...report.observations[0], value }] } }, query), null)
  assert.equal(typedReport({ report: { ...report, schema_version: 2 } }, query), null)
})
