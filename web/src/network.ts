export async function api(
  path: string,
  body?: object,
  key?: string,
  method?: string,
) {
  const form = body instanceof FormData
  const response = await fetch('/api' + path, {
    method: method || (body ? 'POST' : 'GET'),
    headers: {
      'X-DocForge': '1',
      ...(body && !form ? { 'Content-Type': 'application/json' } : {}),
      ...(key ? { 'Idempotency-Key': key } : {}),
    },
    body: form ? body : body ? JSON.stringify(body) : undefined,
  })
  if (!response.ok) {
    if (response.status === 401 && path != '/auth/login')
      window.dispatchEvent(new Event('expired'))
    const messages: Record<number, string> = {
      400: '请选择有效的 PDF、DOCX 或 XLSX 文件或检查输入',
      401: '账号或密码错误',
      403: '无操作权限',
      404: '资料已更新或访问权限已变更',
      409: '请求冲突，请刷新后再试',
      429: '同时运行的问题过多，请稍后重试',
      413: '文件不能超过 25 MiB',
    }
    throw new Error(messages[response.status] || '服务暂不可用，请稍后重试')
  }
  const raw = await response.text()
  return raw ? JSON.parse(raw) : null
}
