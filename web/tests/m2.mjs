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
  for (const [name, question, target, snippet] of [
    ['word', 'P6 对应什么档位', '第二节 职级映射 / 第 2 段', '二档'],
    ['excel', '2026-05-01 上海二档住宿限额', '限额!C4', '500'],
    ['scan', '报销时须附住宿发票和入住明细吗', '第 2 页 / 2', '入住明细'],
  ]) {
    await page.goto('http://127.0.0.1:5173')
    if (name === 'word') await login('A-001')
    await page.getByText('新会话', { exact: true }).click()
    await page.locator('textarea').fill(question)
    await page.getByLabel('发送问题').click()
    const citation = page
      .locator('.turn')
      .filter({ hasText: question })
      .last()
      .locator('.citation')
    await citation.waitFor()
    assert.ok((await citation.innerText()).includes(snippet))
    await citation.click()
    await page.locator('aside').filter({ hasText: target }).waitFor()
    if (name === 'scan') await page.locator('canvas[data-ready=true]').waitFor()
    else
      assert.ok(
        (await page.locator('aside mark').innerText()).includes(snippet),
      )
    await page.screenshot({ path: output + '/T04-' + name + '.png' })
  }
} catch (e) {
  await page.screenshot({ path: output + '/T04-error.png' })
  throw e
} finally {
  await browser.close()
}
