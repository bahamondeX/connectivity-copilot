import { transaction, ORIGIN } from '../../utils/policy.mjs'
import { identity, callback, cookie } from '../../utils/session'
export default defineEventHandler(event => {
  const query = getQuery(event)
  const flow = transaction()
  setCookie(event, '__Host-cc-flow', Buffer.from(JSON.stringify(flow)).toString('base64url'), { ...cookie, maxAge: 600 })
  const params = new URLSearchParams({ client_id: identity.clientId, response_type: 'code', redirect_uri: callback,
    scope: 'openid email profile aws.cognito.signin.user.admin', state: flow.state, nonce: flow.nonce,
    code_challenge: flow.challenge, code_challenge_method: 'S256' })
  if (query.provider === 'Google') {
    // Google remains explicitly off until its provider and real sign-in are verified.
    if (!useRuntimeConfig(event).public.googleEnabled) throw createError({ statusCode: 503, statusMessage: 'Google sign-in is not enabled yet' })
    params.set('identity_provider', 'Google')
  } else if (query.provider && query.provider !== 'COGNITO') throw createError({ statusCode: 400 })
  const path = query.register === '1' ? '/signup' : '/oauth2/authorize'
  return sendRedirect(event, identity.domain + path + '?' + params)
})
