import { chromium } from 'playwright-core'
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
async function login(name) {
  await page.getByPlaceholder('成员账号').fill(name)
  await page.getByPlaceholder('输入密码').fill(users[name])
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await page.locator('footer').waitFor()
}
try {
  await page.goto('http://127.0.0.1:5173')
  await login('A-001')
  await page.getByText('新会话', { exact: true }).click()
  for (const q of ['上海二档住宿限额', '那我上个月去上海的两晚还能报多少']) {
    await page.locator('textarea').fill(q)
    await page.getByLabel('发送问题').click()
    await page
      .locator('.turn')
      .filter({ hasText: q })
      .last()
      .locator('.answer')
      .waitFor()
  }
  const turn = page.locator('.turn').last()
  await turn.getByText(/预计还可报 620 元/).waitFor()
  await turn.locator('.citation').nth(2).waitFor()
  assert.match(await turn.innerText(), /CL-01/)
  assert.doesNotMatch(await turn.innerText(), /TR-02|grantRef|Bearer/)
  await turn.locator('summary').click()
  await turn.locator('summary').click()
  await page.screenshot({ path: output + '/T07.png' })
  await turn.locator('.citation').filter({ hasText: '限额!C4' }).click()
  await page.locator('aside mark').waitFor()
} finally {
  await browser.close()
}
