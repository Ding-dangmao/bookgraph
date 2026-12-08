<template>
  <div class="page graph-page">
    <div class="toolbar panel-card page-head">
      <div>
        <h1 class="page-title">知识图谱</h1>
        <p class="page-desc">Cytoscape 可视化：筛选、搜索、邻接展开；与知识详情互跳。</p>
      </div>
      <div class="toolbar-actions">
        <el-select
          v-model="bookId"
          filterable
          clearable
          placeholder="选择书籍"
          style="width: 240px"
          @change="onBookChange"
        >
          <el-option
            v-for="b in books"
            :key="b.id"
            :label="`${b.title} (${b.graph_status})`"
            :value="b.id"
          />
        </el-select>
        <el-tag v-if="selectedBook" size="small">{{ selectedBook.graph_status }}</el-tag>
        <el-input
          v-model="searchQ"
          clearable
          placeholder="搜索实体"
          style="width: 160px"
          @keyup.enter="runSearch"
        />
        <el-button @click="runSearch">搜索</el-button>
        <el-select
          v-model="entityTypes"
          multiple
          collapse-tags
          clearable
          placeholder="实体类型"
          style="width: 180px"
          @change="reloadGraph"
        >
          <el-option v-for="t in ENTITY_TYPES" :key="t" :label="t" :value="t" />
        </el-select>
        <el-select
          v-model="relationTypes"
          multiple
          collapse-tags
          clearable
          placeholder="关系类型"
          style="width: 180px"
          @change="reloadGraph"
        >
          <el-option v-for="t in RELATION_TYPES" :key="t" :label="t" :value="t" />
        </el-select>
        <el-button :loading="loading" @click="reloadGraph">刷新</el-button>
      </div>
    </div>

    <el-empty v-if="!bookId" description="请选择一本书查看知识图谱" />
    <el-empty
      v-else-if="!loading && graph && graph.total_nodes === 0"
      description="暂无图谱数据。请先完成知识抽取。"
    />

    <div v-else class="graph-layout" v-loading="loading">
      <div ref="cyRef" class="cy-canvas" />
      <aside class="side-panel">
        <template v-if="selected">
          <h2>{{ selected.name }}</h2>
          <el-descriptions :column="1" border size="small">
            <el-descriptions-item label="类型">{{ selected.entity_type }}</el-descriptions-item>
            <el-descriptions-item label="领域">
              {{ selectedDetail?.domain || selected.domain || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="别名">
              {{ (selectedDetail?.aliases || selected.aliases || []).join('、') || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="来源">
              <el-tag size="small" :type="originTagType(selectedDetail?.origin || selected.origin)">
                {{ selectedDetail?.origin || selected.origin || 'source_based' }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="审核">
              {{ selectedDetail?.review_status || selected.review_status || 'pending' }}
            </el-descriptions-item>
            <el-descriptions-item label="定义">
              {{ selected.description || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="度数">{{ selectedDegree }}</el-descriptions-item>
            <el-descriptions-item label="证据">
              {{ selected.has_evidence ? '有' : '无' }}
            </el-descriptions-item>
          </el-descriptions>
          <div class="side-actions">
            <el-button size="small" type="primary" @click="expandNeighbors">展开邻接</el-button>
            <el-button size="small" @click="goEntityDetail">知识详情</el-button>
            <el-button
              size="small"
              type="success"
              :disabled="!firstEvidence"
              :loading="evidenceLoading"
              @click="goEvidence"
            >
              查看证据原文
            </el-button>
          </div>
          <div class="side-actions">
            <el-button size="small" type="warning" :loading="reviewLoading" @click="doReviewEntity('verified')">
              审核通过
            </el-button>
            <el-button size="small" :loading="reviewLoading" @click="doReviewEntity('rejected')">
              驳回
            </el-button>
          </div>
          <div v-if="(selectedDetail?.knowledge_units || []).length" class="units-block">
            <h3>知识单元</h3>
            <div
              v-for="u in selectedDetail?.knowledge_units || []"
              :key="u.id"
              class="unit-card"
            >
              <div class="unit-head">
                <strong>{{ u.unit_type }}</strong>
                <el-tag size="small" :type="originTagType(u.origin)">{{ u.origin }}</el-tag>
              </div>
              <div v-if="u.title" class="unit-title">{{ u.title }}</div>
              <p class="unit-content">{{ u.content }}</p>
            </div>
          </div>
          <div v-if="(selectedDetail?.learning_dependencies || []).length" class="units-block">
            <h3>教学依赖（待审）</h3>
            <div
              v-for="d in selectedDetail?.learning_dependencies || []"
              :key="d.id"
              class="unit-card"
            >
              <div class="unit-head">
                <span>{{ d.source_name }} → {{ d.target_name }}</span>
                <el-tag size="small">{{ d.review_status }}</el-tag>
              </div>
              <p class="unit-content">{{ d.dependency_type }} · {{ d.description || '—' }}</p>
              <div class="side-actions">
                <el-button size="small" @click="doReviewDep(d.id, 'verified')">通过</el-button>
                <el-button size="small" @click="doReviewDep(d.id, 'rejected')">驳回</el-button>
              </div>
            </div>
          </div>
          <p v-if="!firstEvidence && selectedDetailLoaded" class="muted tip">无可用原文证据</p>
        </template>
        <el-empty v-else description="点击节点查看详情" :image-size="64" />
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import cytoscape, { type Core, type ElementDefinition } from 'cytoscape'
import { ElMessage } from 'element-plus'
import { listBooks, type Book } from '../api/books'
import {
  fetchBookGraph,
  getEntity,
  reviewEntity,
  reviewLearningDependency,
  type BookGraph,
  type EntityDetail,
  type GraphEntity,
  type GraphEvidence,
} from '../api/graph'

const ENTITY_TYPES = [
  'Concept',
  'Algorithm',
  'DataStructure',
  'Technology',
  'Theory',
  'Formula',
  'Method',
  'Person',
]
const RELATION_TYPES = [
  'IS_A',
  'PART_OF',
  'DEPENDS_ON',
  'IMPLEMENTS',
  'USES',
  'CONTRASTS_WITH',
  'RELATED_TO',
  'DERIVED_FROM',
  'BELONGS_TO',
  'EXPLAINS',
  'CALLS_BEFORE',
]

const TYPE_COLORS: Record<string, string> = {
  Concept: '#3b82f6',
  Algorithm: '#8b5cf6',
  DataStructure: '#06b6d4',
  Technology: '#10b981',
  Theory: '#f59e0b',
  Formula: '#ef4444',
  Method: '#ec4899',
  Person: '#64748b',
}

const INITIAL_VISIBLE_CAP = 150

const route = useRoute()
const router = useRouter()

const books = ref<Book[]>([])
const bookId = ref('')
const searchQ = ref('')
const entityTypes = ref<string[]>([])
const relationTypes = ref<string[]>([])
const loading = ref(false)
const graph = ref<BookGraph | null>(null)
const selected = ref<GraphEntity | null>(null)
const selectedDetail = ref<EntityDetail | null>(null)
const selectedDetailLoaded = ref(false)
const evidenceLoading = ref(false)
const reviewLoading = ref(false)
const cyRef = ref<HTMLElement | null>(null)
const visibleIds = ref<Set<string>>(new Set())

let cy: Core | null = null

const selectedBook = computed(() => books.value.find((b) => b.id === bookId.value) || null)

const selectedDegree = computed(() => {
  if (!selected.value || !graph.value) return 0
  const id = selected.value.id
  return graph.value.edges.filter((e) => e.source_id === id || e.target_id === id).length
})

const firstEvidence = computed<GraphEvidence | null>(() => {
  const list = selectedDetail.value?.evidence || []
  return list.find((e) => e.block_id || e.page_number) || null
})

function nodeColor(type: string) {
  return TYPE_COLORS[type] || '#94a3b8'
}

function degreeMap(g: BookGraph): Map<string, number> {
  const m = new Map<string, number>()
  for (const n of g.nodes) m.set(n.id, 0)
  for (const e of g.edges) {
    m.set(e.source_id, (m.get(e.source_id) || 0) + 1)
    m.set(e.target_id, (m.get(e.target_id) || 0) + 1)
  }
  return m
}

function computeInitialVisible(g: BookGraph, focusId?: string): Set<string> {
  if (g.nodes.length <= INITIAL_VISIBLE_CAP) {
    return new Set(g.nodes.map((n) => n.id))
  }
  const ids = new Set<string>()
  if (focusId && g.nodes.some((n) => n.id === focusId)) {
    ids.add(focusId)
    for (const e of g.edges) {
      if (e.source_id === focusId) ids.add(e.target_id)
      if (e.target_id === focusId) ids.add(e.source_id)
    }
  }
  const deg = degreeMap(g)
  const ranked = [...g.nodes].sort((a, b) => (deg.get(b.id) || 0) - (deg.get(a.id) || 0))
  for (const n of ranked) {
    if (ids.size >= INITIAL_VISIBLE_CAP) break
    ids.add(n.id)
  }
  return ids
}

function toElements(g: BookGraph, visible: Set<string>): ElementDefinition[] {
  const nodes: ElementDefinition[] = g.nodes
    .filter((n) => visible.has(n.id))
    .map((n) => ({
      group: 'nodes',
      data: {
        id: n.id,
        label: n.name,
        entity_type: n.entity_type,
        description: n.description || '',
        has_evidence: n.has_evidence,
        raw: n,
      },
    }))
  const edges: ElementDefinition[] = g.edges
    .filter((e) => visible.has(e.source_id) && visible.has(e.target_id))
    .map((e) => ({
      group: 'edges',
      data: {
        id: e.id,
        source: e.source_id,
        target: e.target_id,
        label: e.relation_type,
      },
    }))
  return [...nodes, ...edges]
}

function destroyCy() {
  if (cy) {
    cy.destroy()
    cy = null
  }
}

function mountCy(elements: ElementDefinition[], focusId?: string) {
  destroyCy()
  if (!cyRef.value) return
  cy = cytoscape({
    container: cyRef.value,
    elements,
    style: [
      {
        selector: 'node',
        style: {
          label: 'data(label)',
          'background-color': '#94a3b8',
          color: '#0f172a',
          'font-size': 11,
          'text-valign': 'bottom',
          'text-margin-y': 6,
          width: 28,
          height: 28,
          'border-width': 2,
          'border-color': '#e2e8f0',
          'text-max-width': 90,
          'text-wrap': 'ellipsis',
        },
      },
      ...ENTITY_TYPES.map((t) => ({
        selector: `node[entity_type = "${t}"]`,
        style: { 'background-color': nodeColor(t) },
      })),
      {
        selector: 'node:selected',
        style: {
          'border-width': 4,
          'border-color': '#1d4ed8',
        },
      },
      {
        selector: 'node.search-hit',
        style: {
          'border-width': 4,
          'border-color': '#f59e0b',
          'background-color': '#fbbf24',
        },
      },
      {
        selector: 'node.neighbor-hl',
        style: {
          'border-width': 3,
          'border-color': '#059669',
        },
      },
      {
        selector: 'edge',
        style: {
          width: 1.5,
          'line-color': '#94a3b8',
          'target-arrow-color': '#94a3b8',
          'target-arrow-shape': 'triangle',
          'curve-style': 'bezier',
          label: 'data(label)',
          'font-size': 9,
          color: '#64748b',
          'text-rotation': 'autorotate',
        },
      },
      {
        selector: 'edge.neighbor-hl',
        style: {
          width: 3,
          'line-color': '#059669',
          'target-arrow-color': '#059669',
        },
      },
    ],
    layout: {
      name: 'cose',
      animate: false,
      padding: 30,
      nodeRepulsion: () => 6000,
      idealEdgeLength: () => 80,
    },
  })

  cy.on('tap', 'node', (evt) => {
    const data = evt.target.data('raw') as GraphEntity
    selectNode(data)
  })

  cy.on('tap', (evt) => {
    if (evt.target === cy) {
      selected.value = null
      selectedDetail.value = null
      selectedDetailLoaded.value = false
      cy?.elements().removeClass('neighbor-hl search-hit')
    }
  })

  // Container may not have final size on first paint (grid/drawer).
  requestAnimationFrame(() => {
    cy?.resize()
    if (focusId) {
      const node = cy?.getElementById(focusId)
      if (node && node.nonempty()) {
        const raw = node.data('raw') as GraphEntity
        selectNode(raw)
        cy?.animate({ center: { eles: node }, zoom: 1.3 }, { duration: 280 })
      } else {
        cy?.fit(undefined, 30)
      }
    } else {
      cy?.fit(undefined, 30)
    }
  })
}

async function selectNode(entity: GraphEntity) {
  selected.value = entity
  selectedDetail.value = null
  selectedDetailLoaded.value = false
  cy?.elements().unselect()
  cy?.getElementById(entity.id).select()
  try {
    selectedDetail.value = await getEntity(entity.id)
  } catch {
    selectedDetail.value = null
  } finally {
    selectedDetailLoaded.value = true
  }
}

async function loadBooks() {
  const data = await listBooks({ page: 1, page_size: 100 })
  books.value = data.items
}

async function reloadGraph() {
  if (!bookId.value) {
    graph.value = null
    destroyCy()
    return
  }
  loading.value = true
  selected.value = null
  selectedDetail.value = null
  try {
    const params: { entity_types?: string; relation_types?: string } = {}
    if (entityTypes.value.length) params.entity_types = entityTypes.value.join(',')
    if (relationTypes.value.length) params.relation_types = relationTypes.value.join(',')
    graph.value = await fetchBookGraph(bookId.value, params)
    const focusId =
      typeof route.query.entityId === 'string' ? route.query.entityId : undefined
    visibleIds.value = computeInitialVisible(graph.value, focusId)
    await nextTick()
    mountCy(toElements(graph.value, visibleIds.value), focusId)
    if (searchQ.value.trim()) runSearch()
  } catch (err) {
    graph.value = null
    destroyCy()
    ElMessage.error(err instanceof Error ? err.message : '加载图谱失败')
  } finally {
    loading.value = false
  }
}

function onBookChange(id: string | null) {
  const query: Record<string, string> = {}
  if (id) query.bookId = id
  router.replace({ name: 'graph', query })
  reloadGraph()
}

function runSearch() {
  if (!cy || !graph.value) return
  cy.elements().removeClass('search-hit')
  const q = searchQ.value.trim().toLowerCase()
  if (!q) {
    cy.fit(undefined, 30)
    return
  }
  const hits = cy.nodes().filter((n) => String(n.data('label') || '').toLowerCase().includes(q))
  if (hits.empty()) {
    ElMessage.warning('未找到匹配实体')
    return
  }
  hits.addClass('search-hit')
  cy.animate({ fit: { eles: hits, padding: 40 } }, { duration: 280 })
}

function expandNeighbors() {
  if (!selected.value || !graph.value || !cy) return
  const id = selected.value.id
  const neighborIds = new Set<string>([id])
  for (const e of graph.value.edges) {
    if (e.source_id === id) neighborIds.add(e.target_id)
    if (e.target_id === id) neighborIds.add(e.source_id)
  }
  let changed = false
  for (const nid of neighborIds) {
    if (!visibleIds.value.has(nid)) {
      visibleIds.value.add(nid)
      changed = true
    }
  }
  if (changed) {
    const focus = selected.value
    mountCy(toElements(graph.value, visibleIds.value), focus.id)
    selected.value = focus
  }
  cy.elements().removeClass('neighbor-hl')
  const center = cy.getElementById(id)
  const neighborhood = center.closedNeighborhood()
  neighborhood.addClass('neighbor-hl')
  cy.animate({ fit: { eles: neighborhood, padding: 50 } }, { duration: 280 })
}

function goEntityDetail() {
  if (!selected.value || !bookId.value) return
  router.push({
    name: 'entities',
    query: { bookId: bookId.value, entityId: selected.value.id },
  })
}

async function goEvidence() {
  if (!selected.value || !bookId.value) return
  evidenceLoading.value = true
  try {
    const detail = selectedDetail.value || (await getEntity(selected.value.id))
    selectedDetail.value = detail
    const ev = detail.evidence?.find((e) => e.block_id || e.page_number)
    if (!ev) {
      ElMessage.warning('无可用原文证据')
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
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载证据失败')
  } finally {
    evidenceLoading.value = false
  }
}

function originTagType(origin?: string | null) {
  if (origin === 'source_based' || origin === 'human_verified') return 'success'
  if (origin === 'llm_supplemented') return 'warning'
  if (origin === 'graph_inferred') return 'info'
  return ''
}

async function doReviewEntity(status: 'verified' | 'rejected') {
  if (!selected.value) return
  reviewLoading.value = true
  try {
    const updated = await reviewEntity(selected.value.id, status)
    selected.value = { ...selected.value, ...updated }
    if (selectedDetail.value) {
      selectedDetail.value = { ...selectedDetail.value, ...updated }
    }
    ElMessage.success(status === 'verified' ? '实体已审核通过' : '实体已驳回')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '审核失败')
  } finally {
    reviewLoading.value = false
  }
}

async function doReviewDep(depId: string, status: 'verified' | 'rejected') {
  try {
    await reviewLearningDependency(depId, status)
    if (selectedDetail.value?.learning_dependencies) {
      selectedDetail.value = {
        ...selectedDetail.value,
        learning_dependencies: selectedDetail.value.learning_dependencies.map((d) =>
          d.id === depId ? { ...d, review_status: status } : d,
        ),
      }
    }
    ElMessage.success('教学依赖已更新')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '审核失败')
  }
}

watch(
  () => [route.query.bookId, route.query.entityId],
  async ([b, e]) => {
    const bid = typeof b === 'string' ? b : ''
    if (bid && bid !== bookId.value) {
      bookId.value = bid
      await reloadGraph()
    } else if (typeof e === 'string' && cy && graph.value) {
      const node = cy.getElementById(e)
      if (node.nonempty()) {
        selectNode(node.data('raw') as GraphEntity)
        cy.animate({ center: { eles: node }, zoom: Math.max(cy.zoom(), 1.2) }, { duration: 280 })
      }
    }
  },
)

onMounted(async () => {
  await loadBooks()
  const bid = typeof route.query.bookId === 'string' ? route.query.bookId : ''
  if (bid) {
    bookId.value = bid
    await reloadGraph()
  } else {
    const completed = books.value.find((b) => b.graph_status === 'COMPLETED')
    if (completed) {
      bookId.value = completed.id
      router.replace({ name: 'graph', query: { bookId: completed.id } })
      await reloadGraph()
    }
  }
})

onBeforeUnmount(() => {
  destroyCy()
})
</script>

<style scoped>
.graph-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: calc(100vh - 96px);
}

.toolbar {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
  flex-wrap: wrap;
}

.page-head {
  padding: 16px 18px;
}

.page-head .page-desc {
  margin-bottom: 0;
}

.toolbar-actions {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.graph-layout {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 1fr 340px;
  gap: 12px;
}

.cy-canvas {
  background: var(--panel-solid);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  min-height: 420px;
  height: 100%;
  width: 100%;
  min-width: 0;
}

.side-panel {
  background: var(--panel-solid);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 14px;
  overflow: auto;
}

.side-panel h2 {
  margin: 0 0 12px;
  font-size: 16px;
}

.side-actions {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.muted {
  color: var(--muted);
}

.tip {
  font-size: 12px;
  margin-top: 8px;
}

.units-block {
  margin-top: 14px;
}

.units-block h3 {
  margin: 0 0 8px;
  font-size: 13px;
}

.unit-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px;
  margin-bottom: 8px;
  background: var(--bg, #fafafa);
}

.unit-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
  font-size: 12px;
}

.unit-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 4px;
}

.unit-content {
  margin: 0;
  font-size: 12px;
  color: var(--muted);
  white-space: pre-wrap;
}
</style>
