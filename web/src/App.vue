<script setup lang="ts">
import {
  ref,
  computed,
  onMounted,
  onUnmounted,
  defineAsyncComponent,
  nextTick,
} from 'vue'
import { ElIcon } from 'element-plus'
import {
  Reading,
  ChatLineRound,
  Document,
  Plus,
  UploadFilled,
  Right,
  SwitchButton,
  Promotion,
  ArrowRight,
} from '@element-plus/icons-vue'
import 'element-plus/es/components/icon/style/css'
import { api } from './network'
import './style.css'
const Preview = defineAsyncComponent(() => import('./Preview.vue'))
type User = { tenantId: string; memberId: string; role: string }
type Doc = {
  title: string
  stage: string
  progress: number
  documentId: string
  jobId: string
  retryable?: boolean
  reason?: string
  publishedVersion?: string
}
type Evidence = {
  evidenceId: string
  title: string
  summary: string
  location: { heading: string; page: number; kind?: string }
}
type Frame = {
  seq: number
  type: string
  data: {
    reason?: string
    evidenceId: string
    text: string
    message: string
    stage: string
    at: string
    record: {
      trip: string
      reimbursed: number
      claims: { claim_id: string }[]
      nights: {
        dayOfStay: string
        city: string
        paid: number
        cap?: number
        allowed?: number
      }[]
    }
  }
}
type Turn = {
  runId: string
  question: string
  restricted?: boolean
  events: Frame[]
  sources?: Record<string, Evidence>
}
const who = ref<User>(),
  login = ref(''),
  password = ref(''),
  notice = ref(''),
  healthy = ref(false)
const validFrom = ref(''),
  validUntil = ref(''),
  revision = ref(1)
const reviewOnly = ref(false)
const area = ref('chat'),
  docs = ref<Doc[]>([]),
  audience = ref('standard'),
  drag = ref(false),
  uploading = ref(false)
const turns = ref<Turn[]>([]),
  question = ref(''),
  conversation = ref(''),
  history = ref<string[]>([])
const viewer = ref<Evidence>(),
  asking = ref(false),
  thread = ref<HTMLElement>(),
  picker = ref<HTMLInputElement>()
const admin = computed(() => who.value?.role === 'admin')
const published = computed(
  () => docs.value.filter((d) => d.publishedVersion).length,
)
const runStages: Record<string, string> = {
  route: '正在识别问题',
  plan: '正在规划查询',
  parallel: '正在并行核对制度和本人记录',
  records: '正在查询本人差旅记录',
  estimate: '正在按入住日期逐晚试算',
}
const stages: Record<string, string> = {
  QUEUED: '排队中',
  PARSING: '解析中',
  CHUNKING: '切分中',
  VALIDATING: '校验中',
  INDEXING: '索引中',
  PUBLISHED: '已发布',
  NEEDS_REVIEW: '待复核',
  FAILED: '失败',
}
let timer: number,
  stream: EventSource | undefined,
  epoch = 0
function showError(e: unknown) {
  notice.value = e instanceof Error ? e.message : '服务暂不可用'
}
function reset() {
  epoch++
  stream?.close()
  viewer.value = undefined
  turns.value = []
  history.value = []
  who.value = undefined
  docs.value = []
  asking.value = false
  question.value = ''
  conversation.value = ''
  reviewOnly.value = false
  validFrom.value = validUntil.value = ''
  revision.value = 1
}
async function refresh() {
  const token = epoch
  const result = await api('/documents')
  if (token === epoch) docs.value = result.documents
}
async function enter(user: User) {
  reset()
  who.value = user
  area.value = user.role === 'admin' ? 'docs' : 'chat'
  await refresh()
  history.value = (await api('/conversations')).map(
    (v: { conversationId: string }) => v.conversationId,
  )
  await open(history.value[0] || '')
}
async function submit() {
  notice.value = ''
  try {
    await enter(
      await api('/auth/login', {
        username: login.value,
        password: password.value,
      }),
    )
  } catch (e) {
    showError(e)
  } finally {
    password.value = ''
  }
}
async function logout() {
  reset()
  notice.value = ''
  await api('/auth/logout', {})
}
async function retryJob(job: string) {
  try {
    await api('/jobs/' + job + '/retry', {})
    await refresh()
  } catch (e) {
    showError(e)
  }
}
async function upload(file?: File, doc?: string) {
  drag.value = false
  if (!admin.value || !file || uploading.value) return
  uploading.value = true
  notice.value = ''
  try {
    const form = new FormData()
    form.append('file', file)
    form.append('audience', audience.value)
    form.append('validFrom', validFrom.value)
    form.append('validUntil', validUntil.value)
    form.append('revision', String(revision.value))
    if (doc) form.append('documentId', doc)
    await api('/documents', form, crypto.randomUUID())
    await refresh()
  } catch (e) {
    showError(e)
  } finally {
    uploading.value = false
    if (picker.value) picker.value.value = ''
  }
}
function navigate(target: 'chat' | 'docs') {
  area.value = target
  notice.value = ''
  viewer.value = undefined
  if (target === 'docs') void refresh().catch(showError)
  else scroll()
}
function scroll() {
  nextTick(() => thread.value?.scrollTo({ top: thread.value.scrollHeight }))
}
async function source(turn: Turn, id: string) {
  try {
    const item = await api('/evidence/' + id)
    ;(turn.sources ??= {})[id] = item
  } catch {
    turn.restricted = true
    turn.sources = undefined
    viewer.value = undefined
  }
}
function listen(turn: Turn) {
  asking.value = true
  const es = new EventSource('/api/runs/' + turn.runId + '/events')
  stream = es
  for (const type of [
    'progress',
    'citation',
    'business',
    'answer',
    'degraded',
    'done',
    'error',
  ]) {
    es.addEventListener(type, (event) => {
      if (!(event instanceof MessageEvent)) return
      const frame = JSON.parse(event.data) as Frame
      if (turn.events.some((f) => f.seq === frame.seq)) return
      turn.events.push(frame)
      if (type === 'citation') void source(turn, frame.data.evidenceId)
      if (type === 'done' || type === 'error') {
        es.close()
        asking.value = false
      }
      scroll()
    })
  }
  es.onerror = (e) => {
    if (e instanceof MessageEvent) return
    if (es.readyState === EventSource.CLOSED) {
      asking.value = false
      turn.restricted = true
    }
  }
}
async function open(id: string) {
  stream?.close()
  asking.value = false
  viewer.value = undefined
  conversation.value = id
  turns.value = []
  if (!id) return
  const rows = await api('/conversations/' + id)
  if (id !== conversation.value) return
  turns.value = rows
  for (const turn of turns.value) {
    if (turn.restricted) continue
    for (const f of turn.events)
      if (f.type === 'citation') await source(turn, f.data.evidenceId)
    if (!turn.events.some((e) => ['done', 'error'].includes(e.type)))
      listen(turn)
  }
  scroll()
}
async function ask() {
  if (asking.value || !question.value.trim()) return
  asking.value = true
  notice.value = ''
  viewer.value = undefined
  try {
    if (!conversation.value) {
      conversation.value = (await api('/conversations', {})).conversationId
      history.value.unshift(conversation.value)
    }
    const q = question.value.trim()
    const run = await api(
      '/conversations/' + conversation.value + '/runs',
      { question: q },
      crypto.randomUUID(),
    )
    turns.value.push({ runId: run.runId, question: q, events: [] })
    question.value = ''
    listen(turns.value.at(-1)!)
    scroll()
  } catch (e) {
    asking.value = false
    showError(e)
  }
}
async function cancel(turn: Turn) {
  try {
    await api('/runs/' + turn.runId + '/cancel', {})
  } catch (e) {
    showError(e)
  }
}
async function preview(turn: Turn, id: string) {
  await source(turn, id)
  viewer.value = turn.sources?.[id]
}
async function poll() {
  if (!who.value) return
  try {
    if (area.value === 'docs') await refresh()
    else
      for (const turn of turns.value) {
        if (turn.restricted) continue
        if (turn.events.some((f) => f.type === 'business')) {
          try {
            await api('/runs/' + turn.runId + '/access')
          } catch {
            turn.restricted = true
            turn.sources = undefined
            turn.events = []
            viewer.value = undefined
            continue
          }
        }
        for (const id of Object.keys(turn.sources || {})) await source(turn, id)
      }
  } catch (e) {
    showError(e)
  }
}
onMounted(async () => {
  window.addEventListener('expired', reset)
  timer = window.setInterval(poll, 3000)
  try {
    healthy.value = (await api('/health')).python === 'UP'
    await enter(await api('/me'))
  } catch {}
})
onUnmounted(() => {
  clearInterval(timer)
  stream?.close()
  window.removeEventListener('expired', reset)
})
</script>

<template>
  <div v-if="!who" class="gate">
    <form class="login" @submit.prevent="submit">
      <div class="brand">
        <i
          ><el-icon><Reading /></el-icon
        ></i>
        DocForge
      </div>
      <h1>登录知识库</h1>
      <p>使用企业账号访问已授权的文档和问答记录。</p>
      <label
        >账号<input
          v-model.trim="login"
          autocomplete="username"
          required
          placeholder="成员账号"
      /></label>
      <label
        >密码<input
          type="password"
          v-model="password"
          autocomplete="current-password"
          required
          placeholder="输入密码"
      /></label>
      <p role="alert" v-if="notice">{{ notice }}</p>
      <button class="primary">
        登录 <el-icon><Right /></el-icon>
      </button>
      <small>{{ healthy ? '服务在线' : '正在检查服务' }}</small>
    </form>
  </div>
  <div v-else class="shell">
    <nav>
      <div class="brand">
        <i
          ><el-icon><Reading /></el-icon></i
        >DocForge
      </div>
      <button :class="{ on: area === 'chat' }" @click="navigate('chat')">
        <el-icon><ChatLineRound /></el-icon>知识问答
      </button>
      <button :class="{ on: area === 'docs' }" @click="navigate('docs')">
        <el-icon><Document /></el-icon>文档库
      </button>
      <section v-if="area === 'chat'">
        <small>最近会话</small>
        <button
          v-for="(id, n) in history"
          :key="id"
          :class="{ chosen: id === conversation }"
          @click="open(id)"
        >
          会话 {{ history.length - n }}
        </button>
      </section>
      <footer>
        <span
          >{{ who.memberId
          }}<small
            >租户 {{ who.tenantId }} · {{ admin ? '管理员' : '员工' }}</small
          ></span
        >
        <button aria-label="退出登录" @click="logout">
          <el-icon><SwitchButton /></el-icon>
        </button>
      </footer>
    </nav>
    <main>
      <header>
        <strong>{{ area === 'docs' ? '文档库' : '知识问答' }}</strong>
        <small>默认知识库 · {{ published }} 份已发布</small>
        <button v-if="area === 'chat'" @click="open('')">
          <el-icon><Plus /></el-icon>新会话
        </button>
      </header>
      <p role="alert" v-if="notice">{{ notice }}</p>
      <article v-if="area === 'docs'">
        <h1>知识文档</h1>
        <template v-if="admin">
          <details>
            <summary>生效区间与修订号</summary>
            <p>适用于本次上传或修订，日期留空表示不限。</p>
            <p>
              生效日
              <input aria-label="生效日" type="date" v-model="validFrom" />
            </p>
            <p>
              失效日（不含）
              <input aria-label="失效日" type="date" v-model="validUntil" />
            </p>
            <p>
              修订号
              <input
                aria-label="修订号"
                type="number"
                min="1"
                v-model="revision"
              />
            </p>
          </details>
          <div class="audience">
            新文档可见范围
            <select v-model="audience">
              <option value="standard">标准成员</option>
              <option value="all">全体成员</option>
            </select>
          </div>
          <input
            ref="picker"
            type="file"
            hidden
            accept=".pdf,.docx,.xlsx"
            @change="upload(picker?.files?.[0])"
          />
          <button
            class="drop"
            :class="{ drag }"
            :disabled="uploading"
            @dragover.prevent="drag = true"
            @dragleave="drag = false"
            @drop.prevent="upload($event.dataTransfer?.files[0])"
            @click="picker?.click()"
          >
            <el-icon><UploadFilled /></el-icon
            ><b>{{
              uploading ? '正在上传…' : '拖入 PDF、DOCX、XLSX 或点击上传'
            }}</b>
            <small>单份最大 25 MiB · 扫描页自动识别</small>
          </button>
        </template>
        <p v-if="!docs.length">暂时没有可查看的文档。</p>
        <p v-if="admin && docs.length">
          <label
            ><input type="checkbox" v-model="reviewOnly" /> 仅看待复核（{{
              docs.filter((d) => d.stage === 'NEEDS_REVIEW').length
            }}）</label
          >
        </p>
        <details
          v-for="d in docs.filter(
            (d) => !reviewOnly || d.stage === 'NEEDS_REVIEW',
          )"
          :key="d.jobId"
        >
          <summary>
            <em>{{ d.title.split('.').pop()?.toUpperCase() }}</em
            ><span>{{ d.title }}</span
            ><b :class="{ green: d.stage === 'PUBLISHED' }">{{
              stages[d.stage]
            }}</b
            ><el-icon><ArrowRight /></el-icon>
          </summary>
          <p>建库进度 {{ d.progress }}% · 任务 {{ d.jobId }}</p>
          <p v-if="d.reason" role="alert">{{ d.reason }}</p>
          <p v-if="d.publishedVersion && d.stage !== 'PUBLISHED'">
            问答仍使用上个已发布版本。
          </p>
          <p v-if="admin && d.publishedVersion">
            发布版本 {{ d.publishedVersion }}
          </p>
          <button v-if="admin && d.retryable" @click="retryJob(d.jobId)">
            重新处理
          </button>
          <label v-if="admin"
            >上传修订版<input
              type="file"
              accept=".pdf,.docx,.xlsx"
              @change="
                upload(
                  ($event.target as HTMLInputElement).files?.[0],
                  d.documentId,
                )
              "
          /></label>
        </details>
      </article>
      <template v-else>
        <div ref="thread" class="thread">
          <div class="empty" v-if="!turns.length">
            <i
              ><el-icon><Reading /></el-icon
            ></i>
            <h1>想查哪条规定？</h1>
            <p>回答仅依据你能查看的文档，可点击出处核对原文。</p>
          </div>
          <div v-for="turn in turns" :key="turn.runId" class="turn">
            <p role="alert" v-if="turn.restricted">
              访问权限已变更，无法查看此回答。
            </p>
            <template v-else>
              <div class="question">{{ turn.question }}</div>
              <strong class="byline"
                ><i
                  ><el-icon><Reading /></el-icon></i
                >DocForge</strong
              >
              <button v-if="asking && !turn.events.some(e => ['done','error'].includes(e.type))"
                type="button" @click="cancel(turn)">停止回答</button>
              <small v-if="!turn.events.some((e) => e.type === 'error')">
                {{
                  turn.events
                    .filter((e) => e.type === 'progress')
                    .map((e) => runStages[e.data.stage])
                    .filter(Boolean)
                    .join(' · ')
                    .replaceAll(
                      '正在',
                      turn.events.some((e) => e.type === 'done') ? '' : '正在',
                    )
                }}
              </small>
              <template v-for="f in turn.events" :key="f.seq">
                <details v-if="f.type === 'business'" class="receipt" open>
                  <summary>
                    本人行程 {{ f.data.record.trip }} · 住宿明细
                  </summary>
                  <table>
                    <thead>
                      <tr>
                        <th>入住夜</th>
                        <th>实付</th>
                        <th>限额</th>
                        <th>可计入</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="n in f.data.record.nights" :key="n.dayOfStay">
                        <td>{{ n.city }} {{ n.dayOfStay }}</td>
                        <td>{{ n.paid }}</td>
                        <td>{{ n.cap ?? '—' }}</td>
                        <td>{{ n.allowed ?? '—' }}</td>
                      </tr>
                    </tbody>
                  </table>
                  <div>
                    住宿已报 {{ f.data.record.reimbursed }} 元 ·
                    {{ f.data.record.claims.map((c) => c.claim_id).join('、') }}
                  </div>
                  <small
                    >查询于 {{ new Date(f.data.at).toLocaleString() }} ·
                    金额单位为元</small
                  >
                </details>
                <p v-if="f.type === 'answer'" class="answer">
                  {{ f.data.text }}
                </p>
                <p role="alert" v-if="f.type === 'error'">
                  {{ f.data.message }}
                </p>
                <small v-if="f.type === 'degraded'">{{
                  f.data.reason === 'VECTOR_UNAVAILABLE' ? '向量检索不可用，已使用关键词检索' :
                  f.data.reason === 'RERANK_UNAVAILABLE' ? '重排不可用，已保留融合顺序' :
                  f.data.reason === 'LOCAL_MODEL' ? '主模型暂不可用，已切换至本地 Qwen3-4B' :
                  f.data.reason === 'TOOL_UNAVAILABLE' ? '个人记录暂不可用' : '生成服务暂不可用'
                }}</small>
              </template>
              <button
                v-for="doc in turn.sources"
                :key="doc.evidenceId"
                class="citation"
                @click="preview(turn, doc.evidenceId)"
              >
                <strong
                  ><el-icon><Document /></el-icon>{{ doc.title }}</strong
                >
                <span>{{ doc.summary }}</span>
                <b
                  v-if="
                    ['xlsx', 'docx', 'office'].includes(doc.location.kind || '')
                  "
                  >{{ doc.location.heading }}</b
                >
                <b v-else>查看原文 · 第 {{ doc.location.page }} 页 ↗</b>
              </button>
            </template>
          </div>
        </div>
        <form class="composer" @submit.prevent="ask">
          <textarea
            v-model="question"
            rows="2"
            maxlength="1500"
            placeholder="向知识库提问…"
            @keydown.enter.exact.prevent="ask"
          ></textarea>
          <button
            class="primary"
            aria-label="发送问题"
            :disabled="asking || !question.trim()"
          >
            <el-icon><Promotion /></el-icon>
          </button>
        </form>
      </template>
    </main>
    <Preview
      v-if="viewer"
      :key="viewer.evidenceId"
      :source="viewer"
      @close="viewer = undefined"
    />
  </div>
</template>
