import test from 'node:test'
import assert from 'node:assert/strict'
import { generateKeyPair, SignJWT } from 'jose'
import { transaction, sameState, csrf, privatePath, ORIGIN, verifyToken } from '../server/utils/policy.mjs'
test('PKCE uses independent cryptographic state, nonce and verifier', () => {
  const a = transaction(), b = transaction()
  assert.notEqual(a.state, b.state); assert.notEqual(a.nonce, a.state); assert.equal(a.challenge.length, 43)
  assert(sameState(a.state, a.state)); assert(!sameState(a.state, b.state)); assert(!sameState('', ''))
})
test('BFF rejects CSRF and arbitrary upstream paths', () => {
  for (const origin of [undefined, 'null', 'https://evil.invalid', ORIGIN + '.evil.invalid']) assert.throws(() => csrf('POST', origin))
  csrf('POST', ORIGIN); csrf('GET', undefined)
  assert(privatePath('v1/hosts', 'POST')); assert(!privatePath('https://evil.invalid', 'GET'))
  assert(!privatePath('v1/../overview', 'GET')); assert(!privatePath('v1/hosts/../../me', 'DELETE'))
  assert(!privatePath('v1/evidence/------------------------------------', 'GET'))
})
test('signed tokens require exact client, issuer, use, expiration, nonce and verified email', async () => {
  const { publicKey, privateKey } = await generateKeyPair('RS256')
  const config = { issuer: 'https://issuer.invalid', clientId: 'our-app' }
  const claims = { sub: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', token_use: 'id', email_verified: true, nonce: 'ours' }
  const sign = (values = {}, issuer = config.issuer, audience = config.clientId) => new SignJWT({ ...claims, ...values }).setProtectedHeader({ alg: 'RS256' }).setIssuer(issuer).setAudience(audience).setIssuedAt().setExpirationTime(values.exp ?? '5m').sign(privateKey)
  assert.equal((await verifyToken(await sign(), 'id', config, publicKey, 'ours')).sub, claims.sub)
  for (const token of [await sign({ email_verified: false }), await sign({ nonce: 'attacker' }), await sign({ token_use: 'access' }), await sign({}, 'https://evil.invalid'), await sign({}, config.issuer, 'other-app'), await sign({ exp: 1 })]) await assert.rejects(() => verifyToken(token, 'id', config, publicKey, 'ours'))
  const access = await sign({ token_use: 'access', client_id: 'other-app' })
  await assert.rejects(() => verifyToken(access, 'access', config, publicKey))
})
test('proxy BFF allows only exact owner API routes with canonical identifiers', () => {
  const ns = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
  for (const [path, method] of [
    ['v1/proxy/namespaces', 'GET'], ['v1/proxy/namespaces', 'POST'],
    [`v1/proxy/namespaces/${ns}/tokens`, 'GET'], [`v1/proxy/namespaces/${ns}/tokens`, 'POST'],
    [`v1/proxy/namespaces/${ns}/tokens/${id}`, 'DELETE'], [`v1/proxy/namespaces/${ns}/jobs/${id}`, 'GET'],
    [`v1/proxy/namespaces/${ns}/jobs/${id}/evidence`, 'GET'],
  ]) assert(privatePath(path, method))
  for (const [path, method] of [
    [`v1/proxy/namespaces/${ns}`, 'DELETE'], [`v1/proxy/namespaces/${ns}/jobs/${id}`, 'POST'],
    [`v1/proxy/namespaces/${ns}/tokens/${id}`, 'GET'], ['v1/proxy/ingest', 'POST'],
    [`v1/proxy/namespaces/${ns}/jobs/------------------------------------`, 'GET'],
    [`v1/proxy/namespaces/------------------------------------/tokens`, 'POST'],
    [`v1/proxy/namespaces/${ns}/tokens/------------------------------------`, 'DELETE'],
    [`v1/proxy/namespaces/${ns}/jobs/${id}/../../tokens`, 'GET'],
  ]) assert(!privatePath(path, method))
})

test('MCP BFF allows only the exact authenticated POST transport', () => {
  assert(privatePath('v1/mcp', 'POST'))
  for (const method of ['GET', 'DELETE', 'PATCH']) assert(!privatePath('v1/mcp', method))
  for (const path of ['v1/mcp/other', 'v1/mcp?endpoint=evil', 'v1/mcp/../me']) assert(!privatePath(path, 'POST'))
})
