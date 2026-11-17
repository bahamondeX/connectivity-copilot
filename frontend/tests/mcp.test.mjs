import test from 'node:test'
import assert from 'node:assert/strict'
import { readMarts } from '../utils/mcp.mjs'

const host = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
test('MCP client completes initialization and notification before a bounded read', async () => {
  const seen = []
  const result = await readMarts(async (path, options) => {
    const message = options.body
    seen.push(message)
    assert.equal(path, '/api/private/v1/mcp')
    assert.deepEqual(options.headers, { 'MCP-Protocol-Version': '2025-06-18' })
    if (message.method === 'notifications/initialized') {
      assert(!('id' in message)); return undefined
    }
    const result = message.method === 'initialize' ? { protocolVersion: '2025-06-18' }
      : message.method === 'tools/list' ? { tools: [{ name: 'connectivity_marts' }] }
      : { content: [{ type: 'text', text: 'bounded fixture response' }] }
    return { jsonrpc: '2.0', id: message.id, result }
  }, host)
  assert.equal(result.content[0].text, 'bounded fixture response')
  assert.deepEqual(seen.map(v => v.method), ['initialize', 'notifications/initialized', 'tools/list', 'tools/call'])
  assert.deepEqual(seen.at(-1).params, { name: 'connectivity_marts', arguments: { host_id: host, hours: 24, limit: 20 } })
})
test('MCP client rejects a mismatched response before listing or calling tools', async () => {
  let calls = 0
  await assert.rejects(readMarts(async () => { calls++; return { jsonrpc: '2.0', id: 'foreign' } }, host))
  assert.equal(calls, 1)
  await assert.rejects(readMarts(() => { throw new Error('must not fetch') }, 'not-a-host'))
})
