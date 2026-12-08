<template>
  <div class="page image-search-page">
    <div class="panel-card hero">
      <div class="hero-copy">
        <h1 class="page-title">全库搜图</h1>
        <p class="page-desc">
          词义搜图：自然语言拆成多路查询，用 embedding + 关键词混合检索全库教材插图（含 vision 摘要）。
        </p>
      </div>
      <div class="hero-search">
        <el-input
          v-model="query"
          size="large"
          clearable
          placeholder="例如：为什么服务器要先 listen 再 accept？画出调用关系"
          @keyup.enter="runSearch"
        >
          <template #append>
            <el-button type="primary" :loading="loading" @click="runSearch">搜图</el-button>
          </template>
        </el-input>
        <el-input
          v-model="contextText"
          class="context-input"
          type="textarea"
          :rows="2"
          clearable
          placeholder="可选上下文（逗号/换行分隔）：TCP, Socket, 三次握手…"
        />
        <div class="meta-row">
          <el-tag size="small" type="info">全库已索引插图</el-tag>
          <el-tag size="small">拆句 + 混合检索</el-tag>
          <el-switch v-model="splitQuery" inline-prompt active-text="拆句" inactive-text="整句" />
          <el-tag v-if="modes.length" size="small" effect="plain">
            modes: {{ modes.slice(0, 4).join(' · ') }}{{ modes.length > 4 ? '…' : '' }}
          </el-tag>
        </div>
        <div v-if="queriesUsed.length" class="split-row">
          <span class="muted">拆出的查询：</span>
          <el-tag
            v-for="sq in queriesUsed"
            :key="sq"
            size="small"
            type="success"
            effect="plain"
            class="split-tag"
          >
            {{ sq }}
          </el-tag>
        </div>
        <div class="chips">
          <button
            v-for="ex in EXAMPLE_QUERIES"
            :key="ex"
            type="button"
            class="chip"
            @click="runExample(ex)"
          >
            {{ ex }}
          </button>
        </div>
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

    <div v-loading="loading" class="results panel-card">
      <div class="results-head">
        <h2>检索结果</h2>
        <span v-if="searched" class="muted">
          「{{ lastQuery }}」命中 {{ total }} 张
        </span>
      </div>

      <el-empty
        v-if="!searched && !loading"
        description="输入关键词或点击示例，检索全库图片"
      />
      <el-empty
        v-else-if="searched && !items.length && !loading"
        description="没有匹配的图。可换关键词，或确认该书已视觉批注并重建 embedding 索引"
      />

      <div v-else class="grid">
        <figure
          v-for="item in items"
          :key="item.id"
          class="card"
          role="button"
          tabindex="0"
          @click="openDetail(item)"
          @keydown.enter="openDetail(item)"
        >
          <div class="thumb-wrap">
            <img
              :src="gallerySrc(item)"
              :alt="item.caption || item.content || item.id"
              loading="lazy"
            />
          </div>
          <figcaption>
            <div class="cap-top">
              <el-tag size="small" effect="plain">{{ item.book_title || shortId(item.book_id) }}</el-tag>
              <span v-if="item.page_number" class="muted">p.{{ item.page_number }}</span>
              <span v-if="item.score != null" class="muted score">{{ item.score.toFixed(3) }}</span>
            </div>
            <div class="cap-title">
              {{ item.caption || item.object_identity || item.content || item.id }}
            </div>
            <div v-if="item.vision_summary || item.teaching_point" class="cap-snip">
              {{ item.vision_summary || item.teaching_point }}
            </div>
            <div class="cap-tags">
              <el-tag v-if="item.vision_summary" size="small" type="success">已理解</el-tag>
              <el-tag v-else-if="item.vision_skipped" size="small" type="warning">已忽略</el-tag>
              <el-tag v-else size="small" type="info">待批注</el-tag>
            </div>
          </figcaption>
        </figure>
      </div>
    </div>

    <el-dialog
      v-model="detailVisible"
      :title="detail?.caption || detail?.object_identity || '图片详情'"
      width="720px"
      destroy-on-close
    >
      <div v-if="detail" class="detail">
        <img :src="gallerySrc(detail)" :alt="detail.caption || ''" class="detail-img" />
        <p class="muted">
          {{ detail.book_title || detail.book_id }}
          <template v-if="detail.page_number"> · p.{{ detail.page_number }}</template>
        </p>
        <p v-if="detail.object_identity"><strong>对象：</strong>{{ detail.object_identity }}</p>
        <p v-if="detail.teaching_point"><strong>教学点：</strong>{{ detail.teaching_point }}</p>
        <p v-if="detail.vision_summary"><strong>图意：</strong>{{ detail.vision_summary }}</p>
        <div class="detail-actions">
          <el-button type="primary" @click="goReader(detail)">在阅读器中打开</el-button>
          <el-button type="danger" plain :loading="deleting" @click="discardImage(detail)">
            删除废图
          </el-button>
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  deleteBookImage,
  getBlockImageUrl,
  searchGlobalImages,
  type BookImageItem,
} from '../api/document'

const EXAMPLE_QUERIES = [
  '为什么要先 listen 再 accept？',
  'TCP 三次握手示意图',
  '均线多头排列',
  '决策树分裂过程',
  'ROC 曲线',
]

const route = useRoute()
const router = useRouter()

const query = ref('')
const contextText = ref('')
const splitQuery = ref(true)
const loading = ref(false)
const searched = ref(false)
const lastQuery = ref('')
const queriesUsed = ref<string[]>([])
const items = ref<BookImageItem[]>([])
const total = ref(0)
const modes = ref<string[]>([])
const errorMsg = ref('')
const detailVisible = ref(false)
const detail = ref<BookImageItem | null>(null)
const deleting = ref(false)

function parseContext(): string[] {
  return contextText.value
    .split(/[\n,，;；]+/)
    .map((s) => s.trim())
    .filter(Boolean)
    .slice(0, 8)
}

function shortId(id: string) {
  return (id || '').slice(0, 8)
}

function gallerySrc(item: BookImageItem) {
  return getBlockImageUrl(item.book_id, item.id, item.image_url)
}

async function runSearch() {
  const q = query.value.trim()
  if (!q) {
    ElMessage.warning('请输入搜图关键词')
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await searchGlobalImages(q, {
      limit: 48,
      context: parseContext(),
      splitQuery: splitQuery.value,
    })
    items.value = res.items
    total.value = res.total
    modes.value = res.modes
    lastQuery.value = res.query
    queriesUsed.value = res.queries_used || []
    searched.value = true
    router.replace({ path: '/images', query: { q: res.query } })
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '全库搜图失败'
    items.value = []
    total.value = 0
    modes.value = []
    queriesUsed.value = []
    searched.value = true
  } finally {
    loading.value = false
  }
}

function runExample(ex: string) {
  query.value = ex
  void runSearch()
}

function openDetail(item: BookImageItem) {
  detail.value = item
  detailVisible.value = true
}

function goReader(item: BookImageItem) {
  detailVisible.value = false
  router.push({
    path: `/reader/${item.book_id}`,
    query: item.page_number ? { page: String(item.page_number) } : {},
  })
}

async function discardImage(item: BookImageItem) {
  if (!item?.book_id || !item?.id) return
  try {
    await ElMessageBox.confirm(
      '删除后该图不再参与搜图、embedding、视觉批注与教程创作，确认是废图？',
      '删除废图',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  deleting.value = true
  try {
    await deleteBookImage(item.book_id, item.id, 'frontend_discard')
    items.value = items.value.filter((x) => x.id !== item.id)
    total.value = Math.max(0, total.value - 1)
    detailVisible.value = false
    detail.value = null
    ElMessage.success('已删除，后续创作不会再用此图')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '删除失败')
  } finally {
    deleting.value = false
  }
}

onMounted(() => {
  const q = typeof route.query.q === 'string' ? route.query.q.trim() : ''
  if (q) {
    query.value = q
    void runSearch()
  }
})
</script>

<style scoped>
.image-search-page {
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
}

.page-title {
  margin: 0;
  font-family: var(--font-display);
  font-size: 28px;
  letter-spacing: -0.03em;
}

.page-desc {
  margin: 6px 0 0;
  color: var(--muted);
  font-size: 14px;
}

.hero-search {
  margin-top: 16px;
}

.context-input {
  margin-top: 10px;
}

.split-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
}

.split-tag {
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.meta-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}

.chip {
  border: 1px solid var(--border);
  background: #f8fafc;
  color: #334155;
  border-radius: 999px;
  padding: 6px 12px;
  font-size: 12px;
  cursor: pointer;
}

.chip:hover {
  border-color: #93c5fd;
  background: #eff6ff;
  color: #1d4ed8;
}

.state-alert {
  border-radius: 12px;
}

.results {
  padding: 18px 20px 22px;
  min-height: 280px;
}

.results-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.results-head h2 {
  margin: 0;
  font-size: 16px;
}

.muted {
  color: var(--muted);
  font-size: 12px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 14px;
}

.card {
  margin: 0;
  border: 1px solid var(--border);
  border-radius: 14px;
  overflow: hidden;
  background: #fff;
  cursor: pointer;
  transition: box-shadow 0.15s ease, transform 0.15s ease;
}

.card:hover {
  box-shadow: 0 12px 28px rgba(37, 99, 235, 0.12);
  transform: translateY(-1px);
}

.thumb-wrap {
  aspect-ratio: 4 / 3;
  background: #f1f5f9;
  display: grid;
  place-items: center;
  overflow: hidden;
}

.thumb-wrap img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.card figcaption {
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
  font-weight: 600;
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.cap-snip {
  font-size: 12px;
  color: var(--muted);
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.cap-tags {
  display: flex;
  gap: 6px;
}

.score {
  margin-left: auto;
}

.detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.detail-img {
  width: 100%;
  max-height: 420px;
  object-fit: contain;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: #f8fafc;
}

.detail-actions {
  margin-top: 8px;
}
</style>
