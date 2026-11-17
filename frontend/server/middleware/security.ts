export default defineEventHandler(event => {
  setHeader(event, 'X-Content-Type-Options', 'nosniff')
  setHeader(event, 'Referrer-Policy', event.path.startsWith('/auth') ? 'no-referrer' : 'strict-origin-when-cross-origin')
  setHeader(event, 'X-Frame-Options', 'DENY')
  setHeader(event, 'Strict-Transport-Security', 'max-age=31536000')
  if (event.path.startsWith('/auth') || event.path.startsWith('/dashboard') || event.path.startsWith('/api/private')) setHeader(event, 'Cache-Control', 'private, no-store')
})
