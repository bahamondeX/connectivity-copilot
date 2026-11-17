// Display only pinned evidence. These helpers never fetch URLs supplied by data.
export const QUERY_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
export function evidencePath(queryId, offset = 0) {
  if (typeof queryId !== 'string' || !QUERY_ID.test(queryId) || !Number.isInteger(offset) || offset < 0 || offset > 10000) return null
  return `/api/private/v1/evidence/${queryId}?limit=200&offset=${offset}`
}
export function typedReport(agent, queryId) {
  const report = agent?.report
  if (!QUERY_ID.test(queryId || '') || report?.schema_version !== 1 || report.query_id !== queryId || agent.evidence_query_id !== queryId || !['verified', 'fallback'].includes(report.verification?.status) || !Array.isArray(report.observations) || report.observations.length > 120) return null
  if (!report.observations.every(item => item.query_id === queryId && typeof item.value === 'number' && Number.isFinite(item.value) && typeof item.metric === 'string' && typeof item.target === 'string')) return null
  return report
}
export function analysisBody(language, supported = false) {
  const selected = language === 'en' ? 'en' : 'es'
  return { question: selected === 'en' ? 'Summarize the observed evidence and its limitations in English.' : 'Resume la evidencia observada y sus limitaciones en español.', ...(supported ? { language: selected } : {}) }
}
export function seriesFromRows(rows, metric = 'end_to_end_ms') {
  if (!['end_to_end_ms', 'total_ms'].includes(metric)) return []
  const groups = new Map()
  for (const row of Array.isArray(rows) ? rows : []) {
    const at = typeof row.observed_at === 'string' ? Date.parse(row.observed_at) : NaN
    if (!Number.isFinite(at)) continue
    const kind = row.measurement_kind || 'first_hop'
    const dimensions = [row.host_id || '', row.target || '', row.vantage || '', row.mode || '', kind]
    const key = JSON.stringify(dimensions)
    if (!groups.has(key)) groups.set(key, { key, target: row.target || '', vantage: row.vantage || '', mode: row.mode || '', kind, points: [] })
    const value = row[metric]
    groups.get(key).points.push({ id: row.id, at, observed_at: row.observed_at, value: typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null })
  }
  return [...groups.values()].map(group => {
    group.points.sort((a, b) => a.at - b.at || String(a.id).localeCompare(String(b.id)))
    return group
  })
}
export function chartGeometry(points, width = 640, height = 160) {
  const usable = points.filter(point => point.value !== null)
  if (!points.length) return { segments: [], dots: [], missing: 0, max: 0, first: null, latest: null }
  const first = points[0].at, latest = points.at(-1).at
  const max = usable.length ? Math.max(1, ...usable.map(point => point.value)) : null
  const x = point => latest === first ? width / 2 : 12 + (point.at - first) / (latest - first) * (width - 24)
  const y = point => height - 12 - point.value / (max || 1) * (height - 24)
  const segments = [], dots = []
  let segment = []
  for (const point of points) {
    if (point.value === null) { if (segment.length) segments.push(segment.join(' ')); segment = []; continue }
    const dot = { ...point, x: Number(x(point).toFixed(2)), y: Number(y(point).toFixed(2)) }
    dots.push(dot); segment.push(`${dot.x},${dot.y}`)
  }
  if (segment.length) segments.push(segment.join(' '))
  return { segments, dots, missing: points.length - usable.length, max, first, latest }
}
