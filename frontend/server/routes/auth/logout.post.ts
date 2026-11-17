import { csrf, ORIGIN } from '../../utils/policy.mjs'
import { clear, identity } from '../../utils/session'
export default defineEventHandler(async event => {
  try { csrf(event.method, getHeader(event, 'origin')) } catch { throw createError({ statusCode: 403 }) }
  const refresh = getCookie(event, '__Host-cc-refresh')
  clear(event)
  if (refresh) {
    try { await fetch(identity.domain + '/oauth2/revoke', { method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({ token: refresh, client_id: identity.clientId }), signal: AbortSignal.timeout(5000), redirect: 'error' }) } catch {}
  }
  return sendRedirect(event, identity.domain + '/logout?' + new URLSearchParams({ client_id: identity.clientId, logout_uri: ORIGIN + '/' }), 303)
})
