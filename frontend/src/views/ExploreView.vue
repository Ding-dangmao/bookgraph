<template>
  <div class="page explore-page">
    <div class="panel-card explore-hero">
      <div class="hero-copy">
        <h1 class="page-title">Knowledge Explorer</h1>
        <p class="page-desc">自然语言问题 → 真实知识库检索 → 关系扩展 → 证据溯源</p>
      </div>
      <div class="hero-search">
        <el-input
          v-model="query"
          size="large"
          clearable
          placeholder="例如：什么是 TCP？为什么要先 listen 再 accept？"
          @keyup.enter="runExplore"
        >
          <template #append>
            <el-button type="primary" :loading="loading" @click="runExplore">探索</el-button>
          </template>
        </el-input>
        <div class="meta-row">
          <el-tag size="small" type="info">搜索范围：全部已抽取教材</el-tag>
          <el-tag size="small">混合检索</el-tag>
          <el-tag v-if="result" size="small" :type="statusTagType">{{ result.status }}</el-tag>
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

    <el-empty
      v-if="!result && !loading && !errorMsg"
      description="输入问题或点击示例，检索知识库"
    />

    <div v-else-if="result" class="explore-layout" v-loading="loading">
      <aside class="col left panel-card">
        <div class="col-head">
          <h2>相关知识</h2>
          <el-tag size="small" effect="plain">
            {{ result.query.intent.focus }} · {{ result.query.intent.subject || '—' }}
          </el-tag>
        </div>
        <el-radio-group v-model="roleFilter" size="small" class="role-filter">
          <el-radio-button label="all">全部</el-radio-button>
          <el-radio-button label="core">核心</el-radio-button>
          <el-radio-button label="upstream">上游</el-radio-button>
          <el-radio-button label="downstream">下游</el-radio-button>
          <el-radio-button label="related">关联</el-radio-button>
        </el-radio-group>
        <el-alert
          v-if="result.notice"
          :title="result.notice"
          :type="result.status === 'empty' ? 'warning' : 'info'"
          :closable="false"
          show-icon
          class="notice"
        />
        <p v-if="result.retrieval" class="muted tip">
          modes: {{ (result.retrieval.modes || []).join(', ') || '—' }}
        </p>
        <p v-if="result.retrieval" class="muted tip">
          hits: 实体 {{ result.retrieval.entity_hits }} · 单元
          {{ result.retrieval.unit_hits }} · 原文块 {{ result.retrieval.block_hits }} · 展开
          {{ result.retrieval.expanded_nodes }}
        </p>
        <ul class="related-list">
          <li
            v-for="item in filteredRelated"
            :key="item.id"
            :class="{ active: selectedId === item.id }"
            @click="selectNode(item.id)"
          >
            <div class="rel-name">{{ item.name }}</div>
            <div class="rel-meta">
              <el-tag size="small" effect="plain">{{ roleLabel(item.role) }}</el-tag>
              <span>{{ item.short || item.entity_type || '' }}</span>
            </div>
          </li>
        </ul>
        <el-empty v-if="!filteredRelated.length" description="无匹配项" :image-size="48" />
      </aside>

      <section class="col center panel-card">
        <el-tabs v-model="centerTab">
          <el-tab-pane label="核心答案" name="answer">
            <div v-if="result.answer" class="answer-block">
              <h3>核心答案</h3>
              <p class="summary">{{ result.answer.summary }}</p>
              <ul class="bullets">
                <li v-for="(b, i) in result.answer.bullets" :key="i">{{ b }}</li>
              </ul>
            </div>
            <el-empty v-else description="无答案可展示" :image-size="48" />

            <div v-if="flowSteps.length" class="flow-block">
              <h3>关系提示（来自图谱边）</h3>
              <div class="flow-steps">
                <template v-for="(step, i) in flowSteps" :key="step + i">
                  <span class="flow-step">{{ step }}</span>
                  <span v-if="i < flowSteps.length - 1" class="flow-arrow">→</span>
                </template>
              </div>
            </div>
          </el-tab-pane>
          <el-tab-pane label="关系探索" name="graph">
            <div ref="cyRef" class="cy-canvas" />
            <p class="muted tip">局部子图来自真实 relations · 点击节点查看右侧详情</p>
          </el-tab-pane>
          <el-tab-pane label="继续探索" name="followups">
            <div class="followups">
              <button
                v-for="fq in result.related_questions || []"
                :key="fq"
                type="button"
                class="chip follow"
                @click="runExample(fq)"
              >
                {{ fq }}
              </button>
              <el-empty
                v-if="!(result.related_questions || []).length"
                description="暂无后续问题"
                :image-size="48"
              />
            </div>
          </el-tab-pane>
        </el-tabs>
      </section>

      <aside class="col right panel-card">
        <template v-if="selectedDetail">
          <h2>{{ selectedDetail.name }}</h2>
          <el-descriptions :column="1" border size="small">
            <el-descriptions-item label="类型">{{ selectedDetail.entity_type }}</el-descriptions-item>
            <el-descriptions-item label="领域">
              {{ selectedDetail.domain || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="别名">
              {{ (selectedDetail.aliases || []).join('、') || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="来源">
              <el-tag size="small" :type="originTagType(selectedDetail.origin)">
                {{ selectedDetail.origin || '—' }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="定义">
              {{ selectedDetail.description || '—' }}
            </el-descriptions-item>
          </el-descriptions>

          <div v-if="(selectedDetail.knowledge_units || []).length" class="units-block">
            <h3>知识单元</h3>
            <div
              v-for="u in selectedDetail.knowledge_units"
              :key="u.id"
              class="unit-card"
            >
              <div class="unit-head">
                <strong>{{ u.unit_type }}</strong>
                <el-tag size="small" :type="originTagType(u.origin)">{{ u.origin }}</el-tag>
              </div>
              <p>{{ u.content }}</p>
            </div>
          </div>

          <h3 class="sub">关系</h3>
          <ul v-if="(selectedDetail.relations || []).length" class="rel-list">
            <li v-for="r in selectedDetail.relations" :key="r.id">
              {{ r.source_name }} —{{ r.relation_type }}→ {{ r.target_name }}
              <el-tag size="small" effect="plain">{{ r.origin }}</el-tag>
            </li>
          </ul>
          <el-empty v-else description="无关系" :image-size="40" />

          <h3 class="sub">教材依据</h3>
          <el-empty
            v-if="!selectedEvidence.length"
            description="暂无原文证据"
            :image-size="48"
          />
          <div v-for="ev in selectedEvidence" :key="ev.id" class="evidence-card">
            <div class="ev-head">
              <el-tag size="small" type="success">有依据</el-tag>
              <span v-if="ev.page_number">页 {{ ev.page_number }}</span>
            </div>
            <p class="quote">{{ ev.quote || '—' }}</p>
            <el-button
              size="small"
              type="primary"
              :disabled="!canJumpEvidence(ev)"
              @click="jumpEvidence(ev)"
            >
              查看证据原文
            </el-button>
          </div>
        </template>
        <el-empty v-else description="选择左侧或图中节点" :image-size="64" />
      </aside>
    </div>

  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import cytoscape, { type Core, type ElementDefinition } from 'cytoscape'
import { ElMessage } from 'element-plus'
import {
  EXAMPLE_QUERIES,
  exploreQuery,
  type ExploreRelatedItem,
  type ExploreResponse,
} from '../api/explore'
import { getEntity, type EntityDetail, type GraphEvidence } from '../api/graph'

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

const route = useRoute()
const router = useRouter()

const query = ref('')
const loading = ref(false)
const errorMsg = ref('')
const result = ref<ExploreResponse | null>(null)
const selectedId = ref<string | null>(null)
const selectedDetail = ref<EntityDetail | null>(null)
const centerTab = ref('answer')
const roleFilter = ref<'all' | 'core' | 'upstream' | 'downstream' | 'related'>('all')
const cyRef = ref<HTMLElement | null>(null)
let cy: Core | null = null

const statusTagType = computed(() => {
  const s = result.value?.status
  if (s === 'ok') return 'success'
  if (s === 'partial') return 'warning'
  if (s === 'insufficient' || s === 'empty') return 'danger'
  return 'info'
})

const filteredRelated = computed(() => {
  const list = result.value?.related || []
  if (roleFilter.value === 'all') return list
  return list.filter((r) => r.role === roleFilter.value)
})

const selectedEvidence = computed<GraphEvidence[]>(() => {
  if (selectedDetail.value?.evidence?.length) return selectedDetail.value.evidence
  if (!result.value || !selectedId.value) return []
  return (result.value.evidence || []).filter((e) => e.entity_id === selectedId.value)
})

const flowSteps = computed(() => {
  const edges = result.value?.graph?.edges || []
  const calls = edges.filter((e) => e.relation_type === 'CALLS_BEFORE')
  if (!calls.length) return []
  const steps: string[] = []
  for (const e of calls.slice(0, 6)) {
    if (e.source_name) steps.push(e.source_name)
    if (e.target_name) steps.push(e.target_name)
  }
  return [...new Set(steps)]
})

function roleLabel(role: string) {
  const map: Record<string, string> = {
    core: '核心',
    upstream: '上游',
    downstream: '下游',
    related: '关联',
    peer: '同类',
    implements: '实现',
  }
  return map[role] || role
}

function originTagType(origin?: string | null) {
  if (origin === 'source_based' || origin === 'human_verified') return 'success'
  if (origin === 'llm_supplemented') return 'warning'
  if (origin === 'graph_inferred') return 'info'
  return ''
}

function canJumpEvidence(ev: GraphEvidence) {
  return Boolean(ev.book_id && (ev.block_id || ev.page_number))
}

function jumpEvidence(ev: GraphEvidence) {
  if (!canJumpEvidence(ev)) {
    ElMessage.warning('该证据缺少 block/页码，无法定位')
    return
  }
  const q: Record<string, string> = {}
  if (ev.block_id) q.blockId = ev.block_id
  if (ev.page_number) q.page = String(ev.page_number)
  if (ev.quote) q.quote = ev.quote.slice(0, 200)
  if (ev.bbox != null) {
    try {
      q.bbox = JSON.stringify(ev.bbox)
    } catch {
      /* ignore */
    }
  }
  if (ev.coord_system) q.coord = ev.coord_system
  router.push({
    name: 'reader-book',
    params: { bookId: ev.book_id },
    query: q,
  })
}

async function loadDetail(id: string) {
  if (result.value?.entities?.[id]) {
    selectedDetail.value = result.value.entities[id]
    return
  }
  const fromKnowledge = result.value?.knowledge?.find((k) => k.entity.id === id)
  try {
    selectedDetail.value = await getEntity(id)
  } catch {
    if (fromKnowledge) {
      selectedDetail.value = {
        ...fromKnowledge.entity,
        relations: (result.value?.graph?.edges || []).filter(
          (e) => e.source_id === id || e.target_id === id,
        ),
        evidence: (result.value?.evidence || []).filter((e) => e.entity_id === id),
        knowledge_units: fromKnowledge.knowledge_units || [],
        learning_dependencies: [],
      }
    } else {
      selectedDetail.value = null
    }
  }
}

async function selectNode(id: string) {
  selectedId.value = id
  await loadDetail(id)
  if (cy) {
    cy.elements().removeClass('selected neighbor-hl')
    const el = cy.getElementById(id)
    if (el.nonempty()) {
      el.addClass('selected')
      el.closedNeighborhood().addClass('neighbor-hl')
    }
  }
}

function toElements(res: ExploreResponse): ElementDefinition[] {
  const nodes: ElementDefinition[] = (res.graph?.nodes || []).map((n) => ({
    group: 'nodes',
    data: {
      id: n.id,
      label: n.name,
      entity_type: n.entity_type,
      color: TYPE_COLORS[n.entity_type] || '#94a3b8',
    },
  }))
  const edges: ElementDefinition[] = (res.graph?.edges || []).map((e) => ({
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

function mountCy(res: ExploreResponse) {
  destroyCy()
  if (!cyRef.value || !(res.graph?.nodes || []).length) return
  cy = cytoscape({
    container: cyRef.value,
    elements: toElements(res),
    style: [
      {
        selector: 'node',
        style: {
          label: 'data(label)',
          'background-color': 'data(color)',
          color: '#0f172a',
          'font-size': 11,
          'text-valign': 'bottom',
          'text-margin-y': 6,
          width: 28,
          height: 28,
          'border-width': 2,
          'border-color': '#fff',
        },
      },
      {
        selector: 'edge',
        style: {
          width: 1.5,
          'line-color': '#cbd5e1',
          'target-arrow-color': '#cbd5e1',
          'target-arrow-shape': 'triangle',
          'curve-style': 'bezier',
          label: 'data(label)',
          'font-size': 8,
          color: '#64748b',
          'text-rotation': 'autorotate',
        },
      },
      {
        selector: '.selected',
        style: { 'border-color': '#f59e0b', 'border-width': 3, width: 34, height: 34 },
      },
      {
        selector: '.neighbor-hl',
        style: { 'line-color': '#94a3b8', 'target-arrow-color': '#94a3b8', opacity: 1 },
      },
    ],
    layout: { name: 'cose', animate: false, padding: 24 },
  })
  cy.on('tap', 'node', (evt) => {
    void selectNode(evt.target.id())
  })
  if (selectedId.value) void selectNode(selectedId.value)
}

async function runExplore() {
  const q = query.value.trim()
  if (!q) {
    ElMessage.info('请输入问题')
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    if (route.query.q !== q) {
      await router.replace({ path: '/explore', query: { q } })
    }
    const res = await exploreQuery(q)
    result.value = res
    if (res && (res.related || []).length) {
      const core = res.related!.find((r) => r.role === 'core')
      selectedId.value = core?.id || res.related![0].id
      centerTab.value = res.status === 'empty' ? 'followups' : 'answer'
      await loadDetail(selectedId.value)
    } else {
      selectedId.value = null
      selectedDetail.value = null
    }
    await nextTick()
    if (centerTab.value === 'graph' && res) mountCy(res)
  } catch (err) {
    result.value = null
    errorMsg.value = err instanceof Error ? err.message : '探索失败'
    ElMessage.error(errorMsg.value)
  } finally {
    loading.value = false
  }
}

function runExample(ex: string) {
  query.value = ex
  void runExplore()
}

watch(centerTab, async (tab) => {
  if (tab === 'graph' && result.value) {
    await nextTick()
    mountCy(result.value)
  }
})

watch(
  () => route.query.q,
  (q) => {
    if (typeof q === 'string' && q && q !== query.value) {
      query.value = q
      void runExplore()
    }
  },
)

onMounted(() => {
  const q = typeof route.query.q === 'string' ? route.query.q : ''
  if (q) {
    query.value = q
    void runExplore()
  }
})

onBeforeUnmount(() => {
  destroyCy()
})
</script>

<style scoped>
.explore-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: calc(100vh - 120px);
}
.explore-hero {
  padding: 20px 22px;
}
.hero-copy {
  margin-bottom: 14px;
}
.hero-search {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 960px;
}
.meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.chip {
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  color: #334155;
  border-radius: 999px;
  padding: 6px 12px;
  font-size: 12px;
  cursor: pointer;
  text-align: left;
  max-width: 100%;
}
.chip:hover {
  border-color: #94a3b8;
  background: #fff;
}
.chip.follow {
  display: block;
  width: 100%;
  border-radius: 10px;
  margin-bottom: 8px;
}
.state-alert {
  margin-bottom: 4px;
}
.explore-layout {
  display: grid;
  grid-template-columns: minmax(220px, 0.95fr) minmax(360px, 1.7fr) minmax(260px, 1.05fr);
  gap: 14px;
  min-height: 600px;
  align-items: stretch;
}
.col {
  padding: 16px 18px;
  overflow: auto;
  min-height: 560px;
}
.col.center {
  display: flex;
  flex-direction: column;
}
.col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}
.col-head h2,
.right h2 {
  margin: 0;
  font-size: 16px;
}
.role-filter {
  margin-bottom: 10px;
}
.notice {
  margin-bottom: 10px;
}
.related-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.related-list li {
  padding: 10px;
  border-radius: 10px;
  cursor: pointer;
  border: 1px solid transparent;
}
.related-list li:hover {
  background: #f8fafc;
}
.related-list li.active {
  background: #eff6ff;
  border-color: #bfdbfe;
}
.rel-name {
  font-weight: 600;
  color: #0f172a;
  margin-bottom: 4px;
}
.rel-meta {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: 12px;
  color: #64748b;
}
.answer-block h3,
.flow-block h3,
.images-block h3,
.sub,
.units-block h3 {
  margin: 0 0 10px;
  font-size: 14px;
}
.images-block {
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid #e2e8f0;
}
.answer-tag {
  margin-left: 8px;
  vertical-align: middle;
}

.figure-refs {
  margin-top: 10px;
  font-size: 12px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.image-queries {
  margin: 8px 0 4px;
}

.images-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}
.images-head h3 {
  margin: 0;
}
.images-rail {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(160px, 200px);
  gap: 10px;
  overflow-x: auto;
  padding-bottom: 6px;
}
.image-tile,
.image-card {
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
  padding: 0;
  text-align: left;
  cursor: pointer;
  overflow: hidden;
  color: inherit;
}
.image-tile:hover,
.image-card:hover {
  border-color: #93c5fd;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.06);
}
.image-tile img,
.image-card img {
  display: block;
  width: 100%;
  height: 120px;
  object-fit: contain;
  background: #f8fafc;
}
.image-tile-meta,
.image-card-body {
  padding: 8px 10px 10px;
}
.image-tile-title,
.image-card-body strong {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: 13px;
  line-height: 1.4;
  color: #0f172a;
}
.image-tile-sub {
  margin-top: 4px;
}
.images-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}
.image-card img {
  height: 140px;
}
.image-card-summary {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: #475569;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.image-detail-img {
  display: block;
  width: 100%;
  max-height: 420px;
  object-fit: contain;
  background: #f8fafc;
  border-radius: 10px;
  margin-bottom: 12px;
}
.image-detail p {
  margin: 0 0 10px;
  line-height: 1.6;
  color: #334155;
}
.image-detail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
}
.summary {
  font-size: 15px;
  line-height: 1.65;
  color: #0f172a;
  margin: 0 0 12px;
}
.bullets {
  margin: 0;
  padding-left: 18px;
  color: #334155;
  line-height: 1.7;
}
.flow-block {
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid #e2e8f0;
}
.flow-steps {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.flow-step {
  background: #f1f5f9;
  border-radius: 8px;
  padding: 8px 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
}
.flow-arrow {
  color: #94a3b8;
}
.cy-canvas {
  width: 100%;
  height: 420px;
  background: #f8fafc;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
}
.muted {
  color: #94a3b8;
  font-size: 12px;
}
.tip {
  margin: 8px 0 0;
}
.units-block {
  margin-top: 14px;
}
.unit-card,
.evidence-card {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 10px;
  background: #fff;
}
.unit-head,
.ev-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.quote {
  margin: 0 0 10px;
  color: #334155;
  line-height: 1.55;
  font-size: 13px;
}
.rel-list {
  margin: 0 0 12px;
  padding-left: 18px;
  font-size: 13px;
  color: #334155;
}
@media (max-width: 1100px) {
  .explore-layout {
    grid-template-columns: 1fr;
  }
  .col {
    min-height: auto;
  }
}
</style>
