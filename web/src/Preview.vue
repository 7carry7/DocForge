<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { getDocument, GlobalWorkerOptions } from 'pdfjs-dist'
import worker from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
GlobalWorkerOptions.workerSrc = worker
const props = defineProps<{
  source: {
    evidenceId: string
    title: string
    summary: string
    location: {
      page: number
      heading: string
      kind?: string
      parentText?: string
      rowGroup?: string
      cell?: string
      unit?: string
      cells?: { cell: string; value: string; headers: string[] }[]
      boxes?: { polygon: number[][] }[]
    }
  }
}>()
defineEmits(['close'])
const canvas = ref<HTMLCanvasElement>()
const loc = props.source.location
const office = ['docx', 'xlsx', 'office'].includes(loc.kind || '')
const page = ref(props.source.location.page),
  total = ref(0),
  error = ref(''),
  pending = ref(false)
let task: ReturnType<typeof getDocument> | undefined
async function draw(n: number) {
  pending.value = true
  try {
    // Fetch again on every page change to recheck access.
    await task?.destroy()
    task = getDocument({
      url: '/api/evidence/' + props.source.evidenceId + '/pdf',
      cMapUrl: '/cmaps/',
      cMapPacked: true,
      isEvalSupported: false,
      useSystemFonts: true,
    })
    const pdf = await task.promise
    total.value = pdf.numPages
    const target = await pdf.getPage(n)
    const viewport = target.getViewport({ scale: 1.8 })
    if (!canvas.value) return
    canvas.value.width = viewport.width
    canvas.value.height = viewport.height
    await target.render({ canvas: canvas.value, viewport }).promise
    if (n === loc.page && loc.boxes) {
      const ctx = canvas.value.getContext('2d')!
      ctx.fillStyle = 'rgba(255,196,0,0.24)'
      for (const { polygon } of loc.boxes) {
        ctx.beginPath()
        for (const [x, y] of polygon)
          ctx.lineTo(
            (x * viewport.width) / 10000,
            (y * viewport.height) / 10000,
          )
        ctx.fill()
      }
    }
    page.value = n
  } catch {
    error.value = '无法查看原文，资料或权限可能已变更。'
  } finally {
    pending.value = false
  }
}
onMounted(() => {
  if (!office) void draw(page.value)
})
onUnmounted(() => task?.destroy())
</script>
<template>
  <aside>
    <header>
      <strong>原文预览</strong
      ><button @click="$emit('close')" aria-label="关闭预览">✕</button>
    </header>
    <p>{{ source.title }}</p>
    <section
      v-if="office"
      style="padding: 24px; overflow: auto; white-space: pre-wrap"
    >
      <h3>{{ loc.heading }}</h3>
      <p v-if="loc.rowGroup">行范围 {{ loc.rowGroup }}</p>
      <template v-if="loc.cells">
        <table>
          <caption>
            {{
              loc.unit
            }}
          </caption>
          <thead>
            <tr>
              <th v-for="c in loc.cells" :key="c.cell">
                {{ c.headers.at(-1) || c.cell }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td v-for="c in loc.cells" :key="c.cell">
                <mark v-if="c.cell === loc.cell">{{ c.value }}</mark
                ><template v-else>{{ c.value }}</template>
              </td>
            </tr>
          </tbody>
        </table>
      </template>
      <template v-else>
        <mark>{{ source.summary }}</mark>
        <p v-if="loc.parentText">{{ loc.parentText }}</p>
      </template>
    </section>
    <div v-else class="pager">
      <button :disabled="pending || page === 1" @click="draw(page - 1)">
        上一页
      </button>
      <b>第 {{ page }} 页 / {{ total }}</b>
      <button :disabled="pending || page >= total" @click="draw(page + 1)">
        下一页
      </button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <canvas
      v-else-if="!office"
      ref="canvas"
      :data-ready="!pending && total > 0"
    ></canvas>
  </aside>
</template>
<style scoped>
table {
  border-collapse: collapse;
  width: 100%;
  background: white;
}
caption {
  text-align: right;
  padding: 8px;
  color: #456;
}
td,
th {
  border: 1px solid #c4d7d8;
  padding: 12px;
  text-align: center;
}
th {
  background: #e3efef;
}
mark {
  background: #ffed94;
  padding: 3px;
}
</style>
