import { sameState } from '../../utils/policy.mjs'
import { cookie, clear, identity, callback, save, tokenRequest } from '../../utils/session'
export default defineEventHandler(async event => {
  setHeader(event, 'Cache-Control', 'private, no-store')
  setHeader(event, 'Referrer-Policy', 'no-referrer')
  const query = getQuery(event)
  try {
    const value = getCookie(event, '__Host-cc-flow') || ''
    if (value.length > 2048) throw new Error()
    const flow = JSON.parse(Buffer.from(value, 'base64url').toString())
    deleteCookie(event, '__Host-cc-flow', cookie)
    if (!sameState(query.state, flow.state) || typeof query.code !== 'string' || query.code.length > 2048) throw new Error()
    const tokens = await tokenRequest(new URLSearchParams({ grant_type: 'authorization_code', client_id: identity.clientId,
      redirect_uri: callback, code: query.code, code_verifier: flow.verifier }))
    await save(event, tokens, flow.nonce)
    return sendRedirect(event, '/dashboard')
  } catch {
    clear(event)
    return sendRedirect(event, '/login?error=authentication')
  }
})
