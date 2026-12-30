import { chromium } from 'playwright-core'
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import assert from 'node:assert/strict'

const output = process.argv[2]
const users = JSON.parse(process.env.DF_TEST_ACCOUNTS)
delete process.env.DF_TEST_ACCOUNTS
const browser = await chromium.launch({
  channel: process.env.DF_BROWSER || 'chrome',
  headless: true,
})
const page = await browser.newPage({
  viewport: { width: 1440, height: 960 },
  locale: 'zh-CN',
})
page.setDefaultTimeout(65000)
page.on('pageerror', (e) => console.error('browser', e.message.slice(0, 120)))
page.on('response', (r) => {
  if (r.status() >= 400) console.log(r.status(), new URL(r.url()).pathname)
})
const byText = (text) => page.getByText(text, { exact: true })
async function login(name) {
  await page.getByPlaceholder('成员账号').fill(name)
  await page.getByPlaceholder('输入密码').fill(users[name])
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.locator('footer').waitFor()
}
try {
  await page.goto('http://127.0.0.1:5173')
  await login('A-admin')
  const files = JSON.parse(
    readFileSync('fixtures/generated/manifest.json'),
  ).files
  const file = files.find((f) => f.fixtureId === 'D01').path
  const upload = page.waitForResponse(
    (r) =>
      r.url().endsWith('/api/documents') && r.request().method() === 'POST',
  )
  await page.locator('.drop').evaluate(
    (element, { bytes, name }) => {
      const dataTransfer = new DataTransfer()
      dataTransfer.items.add(
        new File([Uint8Array.from(atob(bytes), (v) => v.charCodeAt(0))], name, {
          type: 'application/pdf',
        }),
      )
      element.dispatchEvent(
        new DragEvent('drop', { bubbles: true, dataTransfer }),
      )
    },
    {
      bytes: readFileSync(resolve('fixtures/generated', file)).toString(
        'base64',
      ),
      name: file,
    },
  )
  const response = await upload
  assert.equal(response.status(), 202)
  const job = await response.json()
  await page.reload()
  await byText('已发布').waitFor()
  await page.locator('summary').filter({ hasText: job.title }).click()
  await page.getByText(job.jobId, { exact: false }).waitFor()
  await page.getByLabel('退出登录').click()
  await login('A-001')
  await byText('文档库').click()
  assert.equal(await page.locator('input[type=file]').count(), 0)
  await byText('知识问答').click()
  const runResult = page.waitForResponse((r) => r.url().endsWith('/runs'))
  await page.locator('textarea').fill('住宿费按什么规则报销')
  await page.getByLabel('发送问题').click()
  const run = await (await runResult).json()
  await page.locator('.answer,[role=alert]').first().waitFor()
  const answer = await page.locator('.thread').innerText()
  assert.match(answer, /超额部分不跨晚冲抵/)
  assert.match(await page.locator('.answer').innerText(), /限额/)
  await page.locator('.citation').click()
  await page.locator('canvas[data-ready=true]').waitFor()
  assert.match(await page.locator('.pager').innerText(), /第 3 页 \/ 4/)
  assert.ok(
    await page.locator('canvas').evaluate((c) => {
      const data = c.getContext('2d').getImageData(0, 0, c.width, c.height).data
      return data.filter((x, i) => i % 4 === 0 && x < 100).length > 1000
    }),
  )
  await page.screenshot({ path: output + '/T01-page3.png' })
  await page.reload()
  await page.locator('.citation').waitFor()
  const history = await page.request.get(
    'http://127.0.0.1:5173/api/conversations',
  )
  const conversation = (await history.json())[0].conversationId
  writeFileSync(
    output + '/browser.json',
    JSON.stringify({ job, run, conversation, page: 3, history: true }, null, 2),
  )
} catch (error) {
  if (await page.locator('.shell').count())
    await page.screenshot({ path: output + '/browser-error.png' })
  throw error
} finally {
  await browser.close()
}
