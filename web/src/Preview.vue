<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { getDocument, GlobalWorkerOptions } from 'pdfjs-dist'
import worker from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
GlobalWorkerOptions.workerSrc = worker
const props = defineProps<{
  source: {
    evidenceId: string
    title: string
    location: { page: number; heading: string }
  }
}>()
defineEmits(['close'])
const canvas = ref<HTMLCanvasElement>()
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
    page.value = n
  } catch {
    error.value = '无法查看原文，资料或权限可能已变更。'
  } finally {
    pending.value = false
  }
}
onMounted(() => draw(page.value))
onUnmounted(() => task?.destroy())
</script>
<template>
  <aside>
    <header>
      <strong>原文预览</strong
      ><button @click="$emit('close')" aria-label="关闭预览">✕</button>
    </header>
    <p>{{ source.title }}</p>
    <div class="pager">
      <button :disabled="pending || page === 1" @click="draw(page - 1)">
        上一页
      </button>
      <b>第 {{ page }} 页 / {{ total }}</b>
      <button :disabled="pending || page >= total" @click="draw(page + 1)">
        下一页
      </button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <canvas v-else ref="canvas" :data-ready="!pending && total > 0"></canvas>
  </aside>
</template>
