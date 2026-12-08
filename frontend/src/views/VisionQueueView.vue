<template>
  <div class="page vision-queue-page">
    <div class="panel-card hero">
      <div class="hero-copy">
        <h1 class="page-title">Vision 待处理队列</h1>
        <p class="page-desc">
          展示尚未批注完成的插图，以及 Redis <code>vision</code> 队列真实状态。下方按钮是操作，不是当前状态。
        </p>
      </div>
      <div class="hero-actions">
        <el-tag v-if="progress" type="success" effect="plain">
          进度 {{ progress.visioned }}/{{ progress.images }}（{{ progress.pct }}%）
        </el-tag>
        <el-tag type="warning" effect="plain">待处理 {{ total }}</el-tag>
        <el-tag type="info" effect="plain">
          Redis 队列 {{ queueDepth == null ? '—' : queueDepth }}
        </el-tag>
        <el-tag v-if="queueSummary.batch" size="small" type="success" effect="plain">
          队列中 9B × {{ queueSummary.batch }}
        </el-tag>
        <el-tag v-if="queueSummary.complex" size="small" type="warning" effect="plain">
          队列中 27B × {{ queueSummary.complex }}
        </el-tag>
        <el-button type="primary" :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="errorMsg"
      :title="errorMsg"
      type="error"
      show-icon
      :closable="false"
      class="state-alert"
    />

    <div v-if="queuedJobs.length" class="panel-card queue-box">
      <div class="queue-head">
        <h2>当前 Redis 任务</h2>
        <span class="muted">自动补队默认是 9B（batch）；点卡片按钮才会入 27B</span>
      </div>
      <div class="job-list">
        <div v-for="job in queuedJobs" :key="job.celery_task_id || job.task + job.book_id + job.block_id" class="job-row">
          <el-tag size="small" :type="job.tier === 'complex' ? 'warning' : 'success'">
            {{ job.tier === 'complex' ? '27B' : '9B' }}
          </el-tag>
          <span class="job-task">{{ job.task || 'task' }}</span>
          <span class="muted">{{ shortId(job.book_id || '') }}</span>
          <span v-if="job.block_id" class="muted">/ {{ shortId(job.block_id) }}</span>
          <span class="muted">{{ job.model }}</span>
        </div>
      </div>
    </div>

    <div v-loading="loading" class="results panel-card">
      <el-empty v-if="!loading && !items.length" description="队列已清空，没有待批注图片" />

      <div v-else class="grid">
        <figure v-for="item in items" :key="item.id" class="card">
          <div class="thumb-wrap" role="button" tabindex="0" @click="openDetail(item)" @keydown.enter="openDetail(item)">
            <img :src="gallerySrc(item)" :alt="item.caption || item.id" loading="lazy" />
          </div>
          <figcaption>
            <div class="cap-top">
              <el-tag size="small" effect="plain">{{ item.book_title || shortId(item.book_id) }}</el-tag>
              <span v-if="item.page_number" class="muted">p.{{ item.page_number }}</span>
              <el-tag
                size="small"
                :type="statusTagType(item)"
                effect="light"
              >
                {{ statusLabel(item) }}
              </el-tag>
              <el-tag
                size="small"
                :type="retryTagType(item.retry_count)"
                effect="plain"
              >
                重试 {{ item.retry_count ?? 0 }}
              </el-tag>
            </div>
            <div class="cap-title">{{ item.caption || '（无题注）' }}</div>
            <div v-if="item.last_error" class="cap-error muted" :title="item.last_error">
              {{ shortError(item.last_error) }}
            </div>
            <div class="ops-label muted">操作</div>
            <div class="ops">
              <el-button
                size="small"
                plain
                :loading="busyId === item.id + ':batch'"
                @click="retry(item, 'batch')"
              >
                入队 9B
              </el-button>
              <el-button
                size="small"
                plain
                :loading="busyId === item.id + ':complex'"
                @click="retry(item, 'complex')"
              >
                入队 27B
              </el-button>
              <el-button
                size="small"
                type="danger"
                plain
                :loading="busyId === item.id + ':discard'"
                @click="discard(item)"
              >
                废图
              </el-button>
            </div>
          </figcaption>
        </figure>
      </div>
    </div>

    <el-dialog
      v-model="detailVisible"
      :title="detail?.caption || detail?.book_title || '图片详情'"
      width="760px"
      destroy-on-close
    >
      <div v-if="detail" class="detail">
        <img :src="gallerySrc(detail)" :alt="detail.caption || ''" class="detail-img" />
        <p class="muted">
          {{ detail.book_title || detail.book_id }}
          <template v-if="detail.page_number"> · p.{{ detail.page_number }}</template>
          · {{ statusLabel(detail) }}
          · 重试 {{ detail.retry_count ?? 0 }}
        </p>
        <p v-if="detail.caption"><strong>题注：</strong>{{ detail.caption }}</p>
        <p v-if="detail.last_error" class="detail-error">
          <strong>最近失败：</strong>{{ detail.last_error }}
          <span v-if="detail.last_fail_at" class="muted"> · {{ detail.last_fail_at }}</span>
        </p>
        <div class="detail-actions">
          <el-button @click="goReader(detail)">阅读器打开</el-button>
          <el-button plain :loading="busyId === detail.id + ':batch'" @click="retry(detail, 'batch')">
            入队 9B
          </el-button>
          <el-button plain :loading="busyId === detail.id + ':complex'" @click="retry(detail, 'complex')">
            入队 27B
          </el-button>
          <el-button type="danger" plain :loading="busyId === detail.id + ':discard'" @click="discard(detail)">
            删除废图
          </el-button>
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  annotateVisionBlock,
  deleteBookImage,
  fetchVisionMissing,
  getBlockImageUrl,
  type VisionMissingItem,
  type VisionQueuedJob,
} from '../api/document'

const router = useRouter()
const loading = ref(false)
const items = ref<VisionMissingItem[]>([])
const total = ref(0)
const queueDepth = ref<number | null>(null)
const queuedJobs = ref<VisionQueuedJob[]>([])
const progress = ref<{ images: number; visioned: number; missing: number; pct: number } | null>(null)
const errorMsg = ref('')
const busyId = ref<string | null>(null)
const detailVisible = ref(false)
const detail = ref<VisionMissingItem | null>(null)
let timer: number | null = null

const queueSummary = computed(() => {
  let batch = 0
  let complex = 0
  for (const j of queuedJobs.value) {
    if (j.tier === 'complex') complex += 1
    else batch += 1
  }
  return { batch, complex }
})

function shortId(id: string) {
  return (id || '').slice(0, 8)
}

function gallerySrc(item: VisionMissingItem) {
  return getBlockImageUrl(item.book_id, item.id, item.image_url)
}

function statusLabel(item: VisionMissingItem) {
  if (item.queue_tier === 'complex') return '队列中 · 27B'
  if (item.queue_tier === 'batch') return '队列中 · 9B'
  return '待批注'
}

function statusTagType(item: VisionMissingItem) {
  if (item.queue_tier === 'complex') return 'warning'
  if (item.queue_tier === 'batch') return 'success'
  return 'info'
}

function retryTagType(count?: number) {
  const n = count ?? 0
  if (n >= 5) return 'danger'
  if (n >= 2) return 'warning'
  return 'info'
}

function shortError(msg: string) {
  const s = (msg || '').replace(/\s+/g, ' ').trim()
  return s.length > 72 ? `${s.slice(0, 72)}…` : s
}

async function load() {
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await fetchVisionMissing({ limit: 200 })
    items.value = res.items
    total.value = res.total
    queueDepth.value = res.queue_depth
    queuedJobs.value = res.queued_jobs || []
    progress.value = res.progress
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '加载失败'
  } finally {
    loading.value = false
  }
}

function openDetail(item: VisionMissingItem) {
  detail.value = item
  detailVisible.value = true
}

function goReader(item: VisionMissingItem) {
  detailVisible.value = false
  router.push({
    path: `/reader/${item.book_id}`,
    query: item.page_number ? { page: String(item.page_number) } : {},
  })
}

async function retry(item: VisionMissingItem, tier: 'batch' | 'complex') {
  busyId.value = `${item.id}:${tier}`
  try {
    const out = await annotateVisionBlock(item.book_id, item.id, {
      tier,
      force: true,
      asyncMode: true,
    })
    ElMessage.success(
      `已入队 ${tier === 'complex' ? '27B' : '9B'}${out.celery_task_id ? ` · ${out.celery_task_id.slice(0, 8)}` : ''}`,
    )
    await load()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '入队失败')
  } finally {
    busyId.value = null
  }
}

async function discard(item: VisionMissingItem) {
  try {
    await ElMessageBox.confirm(
      '删除后该图不再参与搜图、embedding、视觉批注与教程创作，确认是废图？',
      '删除废图',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  busyId.value = `${item.id}:discard`
  try {
    await deleteBookImage(item.book_id, item.id, 'vision_queue_discard')
    items.value = items.value.filter((x) => x.id !== item.id)
    total.value = Math.max(0, total.value - 1)
    if (progress.value) {
      progress.value = {
        ...progress.value,
        images: Math.max(0, progress.value.images - 1),
        missing: Math.max(0, progress.value.missing - 1),
      }
    }
    if (detail.value?.id === item.id) {
      detailVisible.value = false
      detail.value = null
    }
    ElMessage.success('已标为废图并移出队列')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '删除失败')
  } finally {
    busyId.value = null
  }
}

onMounted(() => {
  void load()
  timer = window.setInterval(() => {
    void load()
  }, 15000)
})

onUnmounted(() => {
  if (timer != null) window.clearInterval(timer)
})
</script>

<style scoped>
.vision-queue-page {
  padding: 20px 24px 32px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.panel-card {
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid var(--border);
  border-radius: 18px;
  box-shadow: 0 10px 30px rgba(15, 23, 42, 0.04);
}

.hero {
  padding: 22px 24px 18px;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 12px 20px;
}

.page-title {
  margin: 0;
  font-family: var(--font-display);
  font-size: 28px;
  letter-spacing: -0.03em;
}

.page-desc {
  margin: 8px 0 0;
  color: var(--muted);
  max-width: 52rem;
  line-height: 1.55;
}

.hero-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.state-alert {
  border-radius: 12px;
}

.queue-box {
  padding: 16px 20px;
}

.queue-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
}

.queue-head h2 {
  margin: 0;
  font-size: 16px;
}

.job-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.job-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.job-task {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}

.results {
  padding: 18px 20px 22px;
  min-height: 220px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 14px;
}

.card {
  margin: 0;
  border: 1px solid var(--border);
  border-radius: 14px;
  overflow: hidden;
  background: #fff;
}

.thumb-wrap {
  aspect-ratio: 4 / 3;
  background: #f8fafc;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
}

.thumb-wrap img {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
}

figcaption {
  padding: 10px 12px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cap-top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cap-title {
  font-size: 13px;
  line-height: 1.45;
  color: #0f172a;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 2.9em;
}

.cap-error {
  font-size: 11px;
  line-height: 1.35;
  color: #b45309;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.detail-error {
  font-size: 13px;
  line-height: 1.45;
  color: #9a3412;
  word-break: break-word;
}

.ops-label {
  font-size: 11px;
}

.ops {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.muted {
  color: var(--muted);
  font-size: 12px;
}

.detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.detail-img {
  max-width: 100%;
  max-height: 420px;
  object-fit: contain;
  margin: 0 auto;
  display: block;
  background: #f8fafc;
  border-radius: 10px;
}

.detail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
</style>
