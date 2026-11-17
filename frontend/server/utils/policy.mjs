import { randomBytes, createHash, timingSafeEqual } from 'node:crypto'
import { jwtVerify } from 'jose'
export const ORIGIN = 'https://connectivity.oscarbahamonde.com'
export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
export function transaction() {
  const verifier = randomBytes(48).toString('base64url')
  return { state: randomBytes(32).toString('base64url'), nonce: randomBytes(32).toString('base64url'), verifier,
    challenge: createHash('sha256').update(verifier).digest('base64url') }
}
export function sameState(actual, expected) {
  return typeof actual === 'string' && typeof expected === 'string' && actual.length === expected.length &&
    actual.length === 43 && timingSafeEqual(Buffer.from(actual), Buffer.from(expected))
}
export function csrf(method, origin) {
  if (!['GET', 'HEAD'].includes(method) && origin !== ORIGIN) throw new Error('Same-origin request required')
}
export function privatePath(path, method) {
  const allowed = {
    GET: [/^v1\/proxy\/namespaces$/, /^v1\/proxy\/namespaces\/([0-9a-f-]{36})\/tokens$/, /^v1\/proxy\/namespaces\/([0-9a-f-]{36})\/jobs\/[0-9a-f-]{36}(?:\/evidence)?$/, /^v1\/(me|hosts|overview|diagnosis|agent|measurements|openapi)$/, /^v1\/hosts\/([0-9a-f-]{36})$/, /^v1\/evidence\/([0-9a-f-]{36})$/],
    POST: [/^v1\/mcp$/, /^v1\/proxy\/namespaces$/, /^v1\/proxy\/namespaces\/([0-9a-f-]{36})\/tokens$/, /^v1\/(hosts|analysis|me\/pause|admin\/pause)$/, /^v1\/hosts\/([0-9a-f-]{36})\/verify$/],
    PATCH: [/^v1\/hosts\/([0-9a-f-]{36})$/],
    DELETE: [/^v1\/proxy\/namespaces\/([0-9a-f-]{36})\/tokens\/[0-9a-f-]{36}$/, /^v1\/me$/, /^v1\/hosts\/([0-9a-f-]{36})$/],
  }
  if (path.startsWith('v1/proxy/namespaces/') && path.split('/').some((part, index) => (index === 3 || index === 5) && !UUID.test(part))) return false
  return (allowed[method] || []).some(r => { const match = path.match(r); return match && (match[1]?.length !== 36 || UUID.test(match[1])) })
}
export async function verifyToken(token, kind, config, keys, nonce) {
  if (typeof token !== 'string' || token.length > 16384) throw new Error('Invalid token')
  const { payload } = await jwtVerify(token, keys, {
    issuer: config.issuer, algorithms: ['RS256'], requiredClaims: ['sub', 'exp', 'iat', 'token_use'], clockTolerance: 5,
    ...(kind === 'id' ? { audience: config.clientId } : {}),
  })
  if (payload.token_use !== kind || !UUID.test(payload.sub || '')) throw new Error('Invalid token identity')
  if (kind === 'access' && (payload.client_id !== config.clientId || (payload.aud && payload.aud !== config.clientId))) throw new Error('Invalid client')
  if (kind === 'id' && payload.email_verified !== true) throw new Error('Confirmed email required')
  if (nonce !== undefined && payload.nonce !== nonce) throw new Error('Invalid nonce')
  return payload
}
