// Real browser test, restricted to the disposable start-scenarios fixture.
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { preview } from '../frontend/node_modules/vite/dist/node/index.js'

const [playwright, scope, dist, output] = process.argv.slice(2)
if (!output || !/^knowops-task08-[a-z0-9-]+$/.test(scope)) {
  throw Error('Expected playwright-core/index.mjs, isolated scope, build directory and screenshot directory')
}
const { chromium } = await import(pathToFileURL(resolve(playwright)).href)
const host = process.env.DEMO_SSH_HOST
if (!host || !/^[a-zA-Z0-9][a-zA-Z0-9.-]*$/.test(host)) throw Error('Set DEMO_SSH_HOST to an SSH alias')
const ssh = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5']
function fixture(command) {
  return execFileSync('ssh', [...ssh, host,
    'cd ~/projects/' + scope + ' && ' + command], { encoding: 'utf8' }).trim()
}
const ip = fixture('bash scripts/validate_task08_vm.sh address')
assert.match(ip, /^\d+\.\d+\.\d+\.\d+$/)
await mkdir(output, { recursive: true })
const tunnel = spawn('ssh', [...ssh, '-o', 'ExitOnForwardFailure=yes', '-N', '-L',
  '127.0.0.1:18491:' + ip + ':8000', host], { windowsHide: true })
let server, browser
const button = (page, name) => page.getByRole('button', { name, exact: true })
const base = 'http://127.0.0.1:18492'
async function login(role, name, route) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1040 } })
  page.setDefaultTimeout(90000)
  page.on('dialog', dialog => dialog.accept())
  page.on('response', response => {
    if (response.status() >= 400) console.log(response.status(), new URL(response.url()).pathname)
  })
  await page.goto(base + '/#/' + route)
  assert.equal(tunnel.exitCode, null)
  await page.getByLabel('用户名').fill(name)
  // The two generated test passwords never enter reports, source files or command arguments.
  await page.getByLabel('密码', { exact: true }).fill(fixture('cat .local/task08/' + role + '-password'))
  await button(page, '登录').click()
  await page.locator('.account').waitFor()
  return page
}
async function shot(page, name) {
  await page.screenshot({ path: resolve(output, name + '.png'), fullPage: true })
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
}
try {
  server = await preview({
    configFile: false, root: resolve('frontend'), build: { outDir: resolve(dist) },
    preview: { host: '127.0.0.1', port: 18492, strictPort: true, proxy: { '/api': 'http://127.0.0.1:18491' } },
  })
  browser = await chromium.launch({ channel: 'msedge', headless: true })
  const page = await login('operator', 'task08_demo', 'dashboard')
  const demo = page.locator('.demo').filter({ hasText: 'S03' })
  await demo.waitFor()
  await shot(page, 'dashboard')
  await demo.getByRole('button').click()
  await button(page, '开始处理').waitFor()
  const ticket = page.url()
  await page.locator('textarea').fill('核对合成故障的健康探针')
  await button(page, '开始处理').click()
  await button(page, '记录验证未通过').waitFor()
  assert(await button(page, '验证通过并解决').isDisabled())
  await button(page, '发起诊断').click()
  await page.getByPlaceholder('请填写审核意见，例如证据是否充分。').fill('日志与探针超时一致')
  await button(page, '审核通过').click()
  await button(page, '提交操作申请').waitFor()
  await page.locator('textarea').fill('模拟重启并核对健康探针')
  await shot(page, 'request')
  const submission = page.waitForResponse(r => r.url().endsWith('/operations') && r.request().method() === 'POST')
  await button(page, '提交操作申请').click()
  const op = await (await submission).json()
  assert.equal(op.approval, 'PENDING')
  const reviewer = await login('reviewer', 'scenario_reviewer', 'approvals')
  const card = reviewer.locator('article').filter({ hasText: op.target })
  await card.locator('textarea').fill('已核对操作参数与目标，仅限本工单')
  await reviewer.setViewportSize({ width: 390, height: 940 })
  await shot(reviewer, 'review-mobile')
  await button(card, '批准模拟操作').click()
  await card.getByText('执行 · 已成功').waitFor()
  await page.goto(ticket)
  await page.getByText('服务正常', { exact: true }).waitFor()
  await page.locator('textarea').fill('健康探针超时归零，人工验证通过')
  await button(page, '验证通过并解决').click()
  await button(page, '关闭工单').waitFor()
  await page.locator('textarea').fill('复核模拟操作和验证记录，关闭演练工单')
  await button(page, '关闭工单').click()
  await button(page, '关闭工单').waitFor({ state: 'detached' })
  await page.reload()
  await page.locator('.heading-actions').getByText('已关闭', { exact: true }).waitFor()
  await page.getByText('执行 · 已成功').waitFor()
  await shot(page, 'closed')
  console.log('PASS Edge: S03 request, independent mobile approval, repair, verification, closed after reload')
} finally {
  await browser?.close()
  await server?.close()
  tunnel.kill()
}
