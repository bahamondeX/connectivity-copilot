import { csrf, privatePath, UUID } from '../../utils/policy.mjs'
import { session } from '../../utils/session'
export default defineEventHandler(async event => {
  setHeader(event, 'Cache-Control', 'private, no-store')
  const path = getRouterParam(event, 'path') || ''
  if (!privatePath(path, event.method)) throw createError({ statusCode: 404 })
  try { csrf(event.method, getHeader(event, 'origin')) } catch { throw createError({ statusCode: 403 }) }
  const token = await session(event)
  const query = getQuery(event)
  const url = new URL('https://vlmj7ea8uh.execute-api.us-east-1.amazonaws.com/' + path)
  for (const [key, value] of Object.entries(query)) {
    if (!['limit', 'offset'].includes(key) || typeof value !== 'string' || !/^\d{1,5}$/.test(value)) throw createError({ statusCode: 400 })
    url.searchParams.set(key, value)
  }
  const headers: Record<string, string> = { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' }
  if (path === 'v1/mcp') {
    const version = getHeader(event, 'mcp-protocol-version')
    if (version && !['2025-03-26', '2025-06-18'].includes(version)) throw createError({ statusCode: 400 })
    if (version) headers['MCP-Protocol-Version'] = version
    headers.Accept = 'application/json, text/event-stream'
  }
  const id = getHeader(event, 'idempotency-key')
  if (id) { if (!UUID.test(id)) throw createError({ statusCode: 400 }); headers['Idempotency-Key'] = id }
  let body: string | undefined
  if (['POST', 'PATCH'].includes(event.method)) {
    const chunks = []
    let length = 0
    for await (const chunk of event.node.req) {
      length += chunk.length
      if (length > 8192) throw createError({ statusCode: 413 })
      chunks.push(chunk)
    }
    body = Buffer.concat(chunks).toString('utf8') || '{}'
    try { JSON.parse(body) } catch { throw createError({ statusCode: 400 }) }
  }
  const response = await fetch(url, { method: event.method, headers, body, redirect: 'error', signal: AbortSignal.timeout(28000) })
  setResponseStatus(event, response.status)
  if (path === 'v1/mcp' && response.status === 202) {
    if ((await response.text()) !== '') throw createError({ statusCode: 502 })
    return sendNoContent(event, 202)
  }
  return await response.json()
})
