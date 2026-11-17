import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { parse, compileScript } from '@vue/compiler-sfc'
import { createSSRApp } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { transformWithOxc } from 'vite'

async function render(name, query = {}, googleEnabled = true) {
  const filename = new URL(`../pages/${name}.vue`, import.meta.url)
  const { descriptor } = parse(await readFile(filename, 'utf8'), { filename: filename.pathname })
  let code = compileScript(descriptor, { id: name, inlineTemplate: true }).content
  const vue = JSON.stringify(import.meta.resolve('vue'))
  code = `import { computed } from ${vue};\nconst useRoute = () => (${JSON.stringify({ query })});\nconst useRuntimeConfig = () => (${JSON.stringify({ public: { googleEnabled } })});\nconst useSeoMeta = () => {};\n` + code.replace(/from ['"]vue['"]/g, `from ${vue}`)
  const transformed = await transformWithOxc(code, name + '.ts')
  const component = (await import('data:text/javascript;base64,' + Buffer.from(transformed.code).toString('base64'))).default
  const app = createSSRApp(component)
  app.component('NuxtLink', { props: ['to'], template: '<a :href="to"><slot /></a>' })
  return renderToString(app)
}
test('landing labels preview data and preserves a real signup destination', async () => {
  const html = await render('index')
  assert(html.includes('Datos ilustrativos'))
  assert(html.includes('no son mediciones reales'))
  assert(html.includes('href="/login?mode=signup"'))
  assert(html.includes('href="/demo"'))
  assert(html.includes('Hasta 3 hosts'))
})
test('signup and login use existing Cognito routes without collecting passwords', async () => {
  const signup = await render('login', { mode: 'signup' })
  assert(signup.includes('Crea tu cuenta.'))
  assert(signup.includes('href="/auth/login?register=1"'))
  assert(signup.includes('href="/auth/login?provider=Google"'))
  assert(!signup.includes('<input'))
  const login = await render('login')
  assert(login.includes('Bienvenido de nuevo.'))
  assert(login.includes('href="/auth/login"'))
  assert(!login.includes('href="/auth/login?register=1"'))
})
test('disabled Google stays unavailable and auth errors do not echo untrusted content', async () => {
  const html = await render('login', { error: '<script>unsafe</script>' }, false)
  assert(!html.includes('href="/auth/login?provider=Google"'))
  assert(html.includes('Google no está habilitado'))
  assert(html.includes('role="alert"'))
  assert(!html.includes('<script>unsafe'))
})
