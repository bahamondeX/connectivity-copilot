import { QUERY_ID } from './evidence.mjs'

const PATH = '/api/private/v1/mcp'
const headers = { 'MCP-Protocol-Version': '2025-06-18' }

export async function readMarts(request, hostId) {
  if (typeof hostId !== 'string' || !QUERY_ID.test(hostId)) throw new Error('Invalid host')
  async function rpc(method, params = {}) {
    const id = crypto.randomUUID()
    const response = await request(PATH, { method: 'POST', headers, body: { jsonrpc: '2.0', id, method, params } })
    if (response?.jsonrpc !== '2.0' || response.id !== id || response.error) throw new Error('Tool response unavailable')
    return response.result
  }
  const initialized = await rpc('initialize', {
    protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'ConnectivityDashboard', version: '0.1.0' },
  })
  if (initialized?.protocolVersion !== '2025-06-18') throw new Error('Unsupported protocol')
  await request(PATH, { method: 'POST', headers, body: { jsonrpc: '2.0', method: 'notifications/initialized' } })
  const listed = await rpc('tools/list')
  if (!listed?.tools?.some(tool => tool.name === 'connectivity_marts')) throw new Error('Read tool unavailable')
  const result = await rpc('tools/call', { name: 'connectivity_marts', arguments: { host_id: hostId, hours: 24, limit: 20 } })
  if (result?.isError) throw new Error('Evidence unavailable')
  return result
}
