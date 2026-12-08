<template>
  <div class="pdf-viewer">
    <div class="toolbar">
      <el-button size="small" :disabled="page <= 1" @click="go(page - 1)">上一页</el-button>
      <span>第 {{ page }} / {{ totalPages || '?' }} 页</span>
      <el-button size="small" :disabled="totalPages > 0 && page >= totalPages" @click="go(page + 1)">
        下一页
      </el-button>
    </div>
    <div v-loading="loading" class="canvas-wrap">
      <div class="page-stage" :style="stageStyle">
        <canvas ref="canvasRef" />
        <div
          v-if="overlayStyle"
          class="bbox-overlay"
          :style="overlayStyle"
          title="证据区域"
        />
      </div>
      <el-empty v-if="error" :description="error" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import * as pdfjs from 'pdfjs-dist'
import pdfWorker from 'pdfjs-dist/build/pdf.worker.min.mjs?url'

pdfjs.GlobalWorkerOptions.workerSrc = pdfWorker

const props = defineProps<{
  url: string
  initialPage?: number
  highlightBbox?: unknown
  coordSystem?: string | null
}>()

const canvasRef = ref<HTMLCanvasElement | null>(null)
const loading = ref(false)
const error = ref('')
const page = ref(props.initialPage || 1)
const totalPages = ref(0)
const canvasSize = ref({ width: 0, height: 0 })
const pageSize = ref({ width: 0, height: 0 })
let pdfDoc: pdfjs.PDFDocumentProxy | null = null

const stageStyle = computed(() => {
  if (!canvasSize.value.width) return undefined
  return {
    width: `${canvasSize.value.width}px`,
    height: `${canvasSize.value.height}px`,
  }
})

function normalizeBbox(
  raw: unknown,
): { x0: number; y0: number; x1: number; y1: number } | null {
  if (!raw) return null
  if (Array.isArray(raw) && raw.length >= 4) {
    const nums = raw.slice(0, 4).map(Number)
    if (nums.every((n) => Number.isFinite(n))) {
      return { x0: nums[0], y0: nums[1], x1: nums[2], y1: nums[3] }
    }
  }
  if (typeof raw === 'object') {
    const o = raw as Record<string, unknown>
    const keys = ['x0', 'y0', 'x1', 'y1'] as const
    if (keys.every((k) => Number.isFinite(Number(o[k])))) {
      return {
        x0: Number(o.x0),
        y0: Number(o.y0),
        x1: Number(o.x1),
        y1: Number(o.y1),
      }
    }
    if (
      Number.isFinite(Number(o.x)) &&
      Number.isFinite(Number(o.y)) &&
      Number.isFinite(Number(o.w)) &&
      Number.isFinite(Number(o.h))
    ) {
      const x = Number(o.x)
      const y = Number(o.y)
      return { x0: x, y0: y, x1: x + Number(o.w), y1: y + Number(o.h) }
    }
  }
  return null
}

const overlayStyle = computed(() => {
  const box = normalizeBbox(props.highlightBbox)
  if (!box || !canvasSize.value.width || !pageSize.value.width) return null

  const cw = canvasSize.value.width
  const ch = canvasSize.value.height
  const pw = pageSize.value.width
  const ph = pageSize.value.height
  if (pw <= 0 || ph <= 0) return null

  // MinerU / PDF-like coords: treat as page-space points when magnitude > 1,
  // otherwise as normalized 0..1 ratios.
  const looksNormalized =
    Math.max(Math.abs(box.x0), Math.abs(box.y0), Math.abs(box.x1), Math.abs(box.y1)) <= 1.5

  let left: number
  let top: number
  let width: number
  let height: number

  if (looksNormalized) {
    left = Math.min(box.x0, box.x1) * cw
    top = Math.min(box.y0, box.y1) * ch
    width = Math.abs(box.x1 - box.x0) * cw
    height = Math.abs(box.y1 - box.y0) * ch
  } else {
    const sx = cw / pw
    const sy = ch / ph
    // PDF user space often has origin bottom-left; MinerU commonly top-left.
    // Prefer top-left (mineru); if coord looks bottom-origin (y0 > page/2 and y1 < y0), flip.
    const coord = (props.coordSystem || '').toLowerCase()
    const flipY = coord.includes('pdf') || (box.y0 > ph / 2 && box.y1 < box.y0)
    const x0 = Math.min(box.x0, box.x1) * sx
    const x1 = Math.max(box.x0, box.x1) * sx
    let y0 = Math.min(box.y0, box.y1)
    let y1 = Math.max(box.y0, box.y1)
    if (flipY) {
      const t0 = ph - y1
      const t1 = ph - y0
      y0 = t0
      y1 = t1
    }
    left = x0
    top = y0 * sy
    width = x1 - x0
    height = (y1 - y0) * sy
  }

  if (width < 2 || height < 2) return null
  return {
    left: `${left}px`,
    top: `${top}px`,
    width: `${width}px`,
    height: `${height}px`,
  }
})

async function loadDoc() {
  loading.value = true
  error.value = ''
  try {
    const task = pdfjs.getDocument({ url: props.url, withCredentials: false })
    pdfDoc = await task.promise
    totalPages.value = pdfDoc.numPages
    await renderPage(page.value)
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'PDF 加载失败'
  } finally {
    loading.value = false
  }
}

async function renderPage(num: number) {
  if (!pdfDoc || !canvasRef.value) return
  loading.value = true
  try {
    const target = Math.min(Math.max(num, 1), pdfDoc.numPages)
    page.value = target
    const pdfPage = await pdfDoc.getPage(target)
    const base = pdfPage.getViewport({ scale: 1 })
    pageSize.value = { width: base.width, height: base.height }
    const viewport = pdfPage.getViewport({ scale: 1.2 })
    const canvas = canvasRef.value
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    canvas.height = viewport.height
    canvas.width = viewport.width
    canvasSize.value = { width: viewport.width, height: viewport.height }
    await pdfPage.render({ canvasContext: ctx, viewport, canvas }).promise
  } catch (err) {
    error.value = err instanceof Error ? err.message : '渲染失败'
  } finally {
    loading.value = false
  }
}

function go(num: number) {
  renderPage(num)
}

watch(
  () => props.initialPage,
  (val) => {
    if (val && val !== page.value) renderPage(val)
  },
)

watch(
  () => props.url,
  () => {
    page.value = props.initialPage || 1
    loadDoc()
  },
)

watch(
  () => [props.highlightBbox, props.coordSystem],
  () => {
    /* overlay recomputes via computed */
  },
)

onMounted(loadDoc)

defineExpose({ go })
</script>

<style scoped>
.pdf-viewer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 100%;
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
}

.canvas-wrap {
  overflow: auto;
  flex: 1;
  min-height: 360px;
  background: #f3f4f6;
  border-radius: 8px;
  padding: 12px;
  text-align: center;
}

.page-stage {
  position: relative;
  display: inline-block;
  max-width: 100%;
}

canvas {
  display: block;
  max-width: 100%;
  height: auto;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.12);
  background: #fff;
}

.bbox-overlay {
  position: absolute;
  pointer-events: none;
  border: 2px solid #2563eb;
  background: rgba(37, 99, 235, 0.18);
  border-radius: 2px;
  box-sizing: border-box;
}
</style>
