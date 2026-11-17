import { session } from '../utils/session'
export default defineEventHandler(async event => {
  let path: string
  try { path = decodeURIComponent(event.path.split('?')[0]).toLowerCase() } catch { throw createError({ statusCode: 400 }) }
  if (!/^\/dashboard(?:\/|$)/.test(path)) return
  try { await session(event) } catch { return sendRedirect(event, '/login', 302) }
})
