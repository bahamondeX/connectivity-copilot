import { createRemoteJWKSet } from 'jose'
import { getCookie, setCookie, deleteCookie, createError } from 'h3'
import { ORIGIN, verifyToken } from './policy.mjs'
export const identity = {
  issuer: 'https://cognito-idp.us-east-1.amazonaws.com/us-east-1_2qsSljHrN',
  clientId: '10fh6ou4al64f1p25qsp93rf2h',
  domain: 'https://connectivity-copilot-414135856271.auth.us-east-1.amazoncognito.com',
}
export const keys = createRemoteJWKSet(new URL(identity.issuer + '/.well-known/jwks.json'), { timeoutDuration: 3000 })
export const cookie = { httpOnly: true, secure: true, sameSite: 'lax' as const, path: '/' }
export function clear(event: any) {
  for (const name of ['__Host-cc-access', '__Host-cc-refresh', '__Host-cc-flow']) deleteCookie(event, name, cookie)
}
export async function tokenRequest(params: URLSearchParams) {
  const response = await fetch(identity.domain + '/oauth2/token', {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: params,
    signal: AbortSignal.timeout(6000), redirect: 'error',
  })
  if (!response.ok) throw new Error('Authentication exchange failed')
  return response.json()
}
export async function save(event: any, tokens: any, nonce?: string) {
  await verifyToken(tokens.id_token, 'id', identity, keys, nonce)
  await verifyToken(tokens.access_token, 'access', identity, keys)
  setCookie(event, '__Host-cc-access', tokens.access_token, { ...cookie, maxAge: 300 })
  if (tokens.refresh_token) setCookie(event, '__Host-cc-refresh', tokens.refresh_token, { ...cookie, maxAge: 86400 })
}
export async function session(event: any) {
  const token = getCookie(event, '__Host-cc-access')
  try { if (token) { await verifyToken(token, 'access', identity, keys); return token } } catch {}
  const refresh = getCookie(event, '__Host-cc-refresh')
  if (refresh) {
    try {
      const tokens = await tokenRequest(new URLSearchParams({ grant_type: 'refresh_token', client_id: identity.clientId, refresh_token: refresh }))
      await save(event, tokens)
      return tokens.access_token
    } catch {}
  }
  clear(event)
  throw createError({ statusCode: 401, statusMessage: 'Sign-in required' })
}
export const callback = ORIGIN + '/auth/callback'
