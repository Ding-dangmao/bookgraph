<template>
  <div class="page">
    <div class="toolbar panel-card page-head">
      <div>
        <h1 class="page-title">知识详情</h1>
        <p class="page-desc">点证据「查看原文」可跳转阅读页定位块；有 bbox 时 PDF 对照高亮。</p>
      </div>
      <el-select
        v-model="bookId"
        filterable
        clearable
        placeholder="选择书籍"
        style="width: 280px"
        @change="onBookChange"
      >
        <el-option
          v-for="b in books"
          :key="b.id"
          :label="`${b.title} (${b.graph_status})`"
          :value="b.id"
        />
      </el-select>
    </div>

    <el-empty v-if="!bookId" description="请选择一本书查看抽取结果" />
    <el-empty
      v-else-if="!loading && !entities.length"
      description="暂无实体。请先在书籍管理页完成解析并点击「知识抽取」。"
    />

    <div v-else class="layout-grid" v-loading="loading">
      <el-table
        :data="entities"
        highlight-current-row
        style="width: 100%"
        @current-change="onSelectEntity"
      >
        <el-table-column prop="name" label="名称" min-width="140" />
        <el-table-column prop="entity_type" label="类型" width="120" />
        <el-table-column label="置信度" width="90">
          <template #default="{ row }">
            {{ row.confidence == null ? '—' : row.confidence.toFixed(2) }}
          </template>
        </el-table-column>
        <el-table-column label="证据" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.has_evidence ? 'success' : 'info'">
              {{ row.has_evidence ? '有' : '无' }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>

      <div class="detail" v-if="detail">
        <div class="detail-head">
          <h2>{{ detail.name }}</h2>
          <el-button size="small" type="primary" @click="openInGraph">在图谱中查看</el-button>
        </div>
        <el-descriptions :column="1" border>
          <el-descriptions-item label="类型">{{ detail.entity_type }}</el-descriptions-item>
          <el-descriptions-item label="定义">
            {{ detail.description || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="证据条数">
            {{ detail.evidence?.length || 0 }}
          </el-descriptions-item>
        </el-descriptions>

        <h3 class="sub">关系</h3>
        <el-empty v-if="!detail.relations?.length" description="无关系" :image-size="48" />
        <ul v-else class="rel-list">
          <li v-for="r in detail.relations" :key="r.id">
            <strong>{{ r.source_name }}</strong>
            —{{ r.relation_type }}→
            <strong>{{ r.target_name }}</strong>
          </li>
        </ul>

        <h3 class="sub">证据摘录</h3>
        <el-empty
          v-if="!detail.evidence?.length"
          description="无（禁止伪造出处）"
          :image-size="48"
        />
        <div v-for="ev in detail.evidence" :key="ev.id" class="evidence-card">
          <blockquote class="quote">
            {{ ev.quote }}
            <span v-if="ev.page_number" class="muted"> p.{{ ev.page_number }}</span>
          </blockquote>
          <div class="evidence-actions">
            <el-tag v-if="ev.block_id" size="small" type="info">已关联块</el-tag>
            <el-tag v-if="ev.bbox" size="small">有 bbox</el-tag>
            <el-button
              size="small"
              type="primary"
              :disabled="!canJump(ev)"
              @click="jumpToEvidence(ev)"
            >
              查看原文
            </el-button>
            <span v-if="!canJump(ev)" class="muted tip">无定位信息</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { listBooks, type Book } from '../api/books'
import {
  getEntity,
  listEntities,
  type EntityDetail,
  type GraphEntity,
  type GraphEvidence,
} from '../api/graph'

const route = useRoute()
const router = useRouter()
const books = ref<Book[]>([])
const bookId = ref('')
const loading = ref(false)
const entities = ref<GraphEntity[]>([])
const detail = ref<EntityDetail | null>(null)
const pendingEntityId = ref('')

async function loadBooks() {
  const data = await listBooks({ page: 1, page_size: 100 })
  books.value = data.items
}

async function loadEntities(preferEntityId?: string) {
  if (!bookId.value) {
    entities.value = []
    detail.value = null
    return
  }
  loading.value = true
  try {
    const data = await listEntities(bookId.value)
    entities.value = data.items
    detail.value = null
    const prefer = preferEntityId || pendingEntityId.value
    const target = prefer
      ? data.items.find((i) => i.id === prefer) || data.items[0]
      : data.items[0]
    pendingEntityId.value = ''
    if (target) await onSelectEntity(target)
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载失败')
  } finally {
    loading.value = false
  }
}

function onBookChange() {
  const query: Record<string, string> = {}
  if (bookId.value) query.bookId = bookId.value
  router.replace({ name: 'entities', query })
  loadEntities()
}

function openInGraph() {
  if (!bookId.value || !detail.value) return
  router.push({
    name: 'graph',
    query: { bookId: bookId.value, entityId: detail.value.id },
  })
}

async function onSelectEntity(row: GraphEntity | null) {
  if (!row) {
    detail.value = null
    return
  }
  try {
    detail.value = await getEntity(row.id)
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载详情失败')
  }
}

function canJump(ev: GraphEvidence) {
  return Boolean(ev.block_id || ev.page_number)
}

function jumpToEvidence(ev: GraphEvidence) {
  if (!bookId.value) return
  if (!canJump(ev)) {
    ElMessage.warning('无定位信息')
    return
  }
  const query: Record<string, string> = {}
  if (ev.block_id) query.blockId = ev.block_id
  if (ev.page_number) query.page = String(ev.page_number)
  if (ev.quote) query.quote = ev.quote.slice(0, 200)
  if (ev.bbox != null) {
    try {
      query.bbox = JSON.stringify(ev.bbox)
    } catch {
      /* ignore */
    }
  }
  if (ev.coord_system) query.coord = ev.coord_system
  router.push({
    name: 'reader-book',
    params: { bookId: bookId.value },
    query,
  })
}

watch(
  () => [route.query.bookId, route.query.entityId],
  async ([b, e]) => {
    const bid = typeof b === 'string' ? b : ''
    const eid = typeof e === 'string' ? e : ''
    if (bid && bid !== bookId.value) {
      bookId.value = bid
      pendingEntityId.value = eid
      await loadEntities(eid)
    } else if (eid && entities.value.length) {
      const row = entities.value.find((i) => i.id === eid)
      if (row) await onSelectEntity(row)
    }
  },
)

onMounted(async () => {
  await loadBooks()
  const bid = typeof route.query.bookId === 'string' ? route.query.bookId : ''
  const eid = typeof route.query.entityId === 'string' ? route.query.entityId : ''
  if (bid) {
    bookId.value = bid
    pendingEntityId.value = eid
    await loadEntities(eid)
  }
})
</script>

<style scoped>
.toolbar {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  margin-bottom: 16px;
}

.page-head {
  padding: 16px 18px;
}

.page-head .page-desc {
  margin-bottom: 0;
}

.layout-grid {
  display: grid;
  grid-template-columns: 1.2fr 1fr;
  gap: 16px;
}

.detail {
  background: var(--panel-solid);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 16px;
}

.detail-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  align-items: center;
  margin-bottom: 12px;
}

.detail h2 {
  margin: 0;
  font-size: 18px;
}

.sub {
  margin: 16px 0 8px;
  font-size: 14px;
}

.rel-list {
  margin: 0;
  padding-left: 18px;
  line-height: 1.7;
}

.evidence-card {
  margin-bottom: 12px;
}

.quote {
  margin: 0 0 8px;
  padding: 8px 12px;
  background: #f8fafc;
  border-left: 3px solid #93c5fd;
  font-size: 13px;
}

.evidence-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.muted {
  color: var(--muted);
}

.tip {
  font-size: 12px;
}
</style>
