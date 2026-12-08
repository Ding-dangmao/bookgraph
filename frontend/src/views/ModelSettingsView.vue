<template>
  <div class="page settings-page">
    <div class="toolbar panel-card page-head">
      <div>
        <h1 class="page-title">模型编排</h1>
        <p class="page-desc">
          免费模型请求级轮询分流；单次失败继续换下一个把请求补完；local/* 不参与轮询，仅全挂后兜底
        </p>
      </div>
      <div class="head-actions">
        <el-tag size="small" type="info">来源 {{ sourceLabel }}</el-tag>
        <el-tag v-if="updatedAt" size="small">{{ formatTime(updatedAt) }}</el-tag>
        <el-button :loading="loading" @click="reload">刷新</el-button>
        <el-button type="success" plain :loading="saving" @click="onApplyRecommended">
          应用免费优先
        </el-button>
        <el-button @click="onReset">恢复默认</el-button>
        <el-button type="primary" :loading="saving" @click="onSave">保存</el-button>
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

    <div class="layout">
      <aside class="col catalog panel-card">
        <div class="col-head">
          <h2>可用模型</h2>
          <el-radio-group v-model="catalogKind" size="small">
            <el-radio-button label="chat">对话</el-radio-button>
            <el-radio-button label="embedding">向量</el-radio-button>
            <el-radio-button label="all">全部</el-radio-button>
          </el-radio-group>
        </div>
        <el-select
          v-model="catalogProvider"
          clearable
          filterable
          placeholder="按提供者筛选"
          class="provider-select"
        >
          <el-option label="全部提供者" value="" />
          <el-option
            v-for="p in catalogProviders"
            :key="p.name"
            :label="`${p.name} (${p.count})`"
            :value="p.name"
          />
        </el-select>
        <el-input v-model="catalogQuery" clearable placeholder="搜索可用模型…" class="search">
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
        <p class="muted tip">按提供者分组；点「加入」到当前场景</p>
        <div v-loading="catalogLoading" class="model-list">
          <template v-for="group in groupedCatalog" :key="group.provider">
            <div class="provider-head">
              <span class="provider-name">{{ group.provider }}</span>
              <span class="provider-count">{{ group.items.length }}</span>
            </div>
            <ul>
              <li v-for="m in group.items" :key="m.id">
                <div class="model-id">{{ m.id }}</div>
                <div class="model-meta">
                  <el-tag size="small" effect="plain">{{ m.kind }}</el-tag>
                  <el-button
                    link
                    type="primary"
                    size="small"
                    :disabled="!activeSlot"
                    @click="addModel(m.id)"
                  >
                    加入
                  </el-button>
                </div>
              </li>
            </ul>
          </template>
        </div>
      </aside>

      <section class="col slots panel-card">
        <div class="col-head">
          <h2>场景编排</h2>
          <span class="muted tip">当前：{{ activeSlot?.label || '—' }}</span>
        </div>
        <div class="slots-body">
          <div class="slot-nav">
            <button
              v-for="slot in slots"
              :key="slot.id"
              type="button"
              class="slot-btn"
              :class="{ active: activeId === slot.id }"
              @click="activeId = slot.id"
            >
              <span class="slot-label">{{ slot.label }}</span>
              <el-tag size="small" effect="plain">{{ slot.kind }}</el-tag>
              <span class="slot-count">{{ slot.models.length }}</span>
            </button>
          </div>

          <div v-if="activeSlot" class="slot-editor">
            <div class="editor-head">
              <div>
                <h3>{{ activeSlot.label }}</h3>
                <p class="muted tip">{{ activeSlot.description }}</p>
                <p
                  v-if="
                    activeSlot.id === 'graph_entities' ||
                    activeSlot.id === 'graph_relations' ||
                    activeSlot.id === 'graph_enrich'
                  "
                  class="muted tip"
                >
                  图谱：实体 → 关系 → enrich。关系/enrich 请用对话/推理类模型，勿挂 coding/cheap/flash。
                </p>
              </div>
              <el-switch v-model="activeSlot.enabled" active-text="启用" inactive-text="禁用" />
            </div>

            <div class="manual-add">
              <el-input
                v-model="manualId"
                clearable
                placeholder="手动 id：Omni 用 provider/model；本机密钥用 local/deepseek-v4-flash"
                @keyup.enter="addManual"
              />
              <el-button @click="addManual">添加</el-button>
            </div>
            <p class="muted tip route-hint">
              远程模型 Redis 轮询起点 + 失败顺延补全；<code>local/*</code> 永不进轮询，只在远程全失败时用本机密钥
            </p>

            <el-empty
              v-if="!activeSlot.models.length"
              description="尚未指定模型，将使用环境变量默认值"
              :image-size="56"
            />
            <ol v-else class="order-list">
              <li v-for="(mid, idx) in activeSlot.models" :key="mid + idx">
                <span class="ord">{{ idx + 1 }}</span>
                <span class="mid">{{ mid }}</span>
                <div class="ops">
                  <el-button link :disabled="idx === 0" @click="move(idx, -1)">上移</el-button>
                  <el-button
                    link
                    :disabled="idx === activeSlot.models.length - 1"
                    @click="move(idx, 1)"
                  >
                    下移
                  </el-button>
                  <el-button link type="danger" @click="removeAt(idx)">移除</el-button>
                </div>
              </li>
            </ol>

            <p v-if="activeSlot.effective_models?.length" class="muted tip effective">
              生效顺序：{{ activeSlot.effective_models.join(' → ') }}
            </p>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { fetchUsableModels, type UsableModelDetail } from '../api/omni'
import {
  applyRecommendedModelRoutes,
  fetchModelRoutes,
  resetModelRoutes,
  saveModelRoutes,
  type ModelSlot,
} from '../api/modelRoutes'
import { groupByProvider, modelProvider } from '../utils/modelProvider'

const loading = ref(false)
const saving = ref(false)
const catalogLoading = ref(false)
const errorMsg = ref('')
const source = ref('')
const updatedAt = ref<string | null>(null)
const slots = ref<ModelSlot[]>([])
const activeId = ref('')
const catalog = ref<UsableModelDetail[]>([])
const catalogKind = ref<'chat' | 'embedding' | 'all'>('chat')
const catalogProvider = ref('')
const catalogQuery = ref('')
const manualId = ref('')

const activeSlot = computed(() => slots.value.find((s) => s.id === activeId.value) || null)

const sourceLabel = computed(() => {
  if (source.value === 'database') return '已保存'
  if (source.value === 'env_defaults') return '环境默认'
  return source.value || '—'
})

const kindScopedCatalog = computed(() => {
  const kind = catalogKind.value
  return catalog.value.filter((m) => {
    if (kind === 'all') return true
    if (activeSlot.value?.kind === 'embedding') return m.kind === 'embedding'
    if (activeSlot.value?.kind === 'vision') return m.kind === 'chat'
    return m.kind === kind
  })
})

const catalogProviders = computed(() => {
  const counts = new Map<string, number>()
  for (const m of kindScopedCatalog.value) {
    const p = modelProvider(m.id, m.owned_by)
    counts.set(p, (counts.get(p) || 0) + 1)
  }
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([name, count]) => ({ name, count }))
})

const filteredCatalog = computed(() => {
  const q = catalogQuery.value.trim().toLowerCase()
  const provider = catalogProvider.value
  return kindScopedCatalog.value.filter((m) => {
    if (provider && modelProvider(m.id, m.owned_by) !== provider) return false
    if (!q) return true
    return (
      m.id.toLowerCase().includes(q) ||
      (m.name || '').toLowerCase().includes(q) ||
      modelProvider(m.id, m.owned_by).toLowerCase().includes(q)
    )
  })
})

const groupedCatalog = computed(() => groupByProvider(filteredCatalog.value))

function formatTime(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString()
}

function addModel(id: string) {
  const slot = activeSlot.value
  if (!slot) return
  if (slot.models.includes(id)) {
    ElMessage.info('已在列表中')
    return
  }
  slot.models.push(id)
  slot.effective_models = [...slot.models]
}

function addManual() {
  const id = manualId.value.trim()
  if (!id) return
  addModel(id)
  manualId.value = ''
}

function move(idx: number, delta: number) {
  const slot = activeSlot.value
  if (!slot) return
  const j = idx + delta
  if (j < 0 || j >= slot.models.length) return
  const arr = slot.models
  ;[arr[idx], arr[j]] = [arr[j], arr[idx]]
  slot.effective_models = [...arr]
}

function removeAt(idx: number) {
  const slot = activeSlot.value
  if (!slot) return
  slot.models.splice(idx, 1)
  slot.effective_models = [...slot.models]
}

async function reload() {
  loading.value = true
  errorMsg.value = ''
  try {
    const data = await fetchModelRoutes()
    slots.value = (data.slots || []).map((s) => ({
      ...s,
      models: [...(s.models || [])],
      effective_models: [...(s.effective_models || s.models || [])],
    }))
    source.value = data.source
    updatedAt.value = data.updated_at
    if (!activeId.value || !slots.value.some((s) => s.id === activeId.value)) {
      activeId.value = slots.value[0]?.id || ''
    }
  } catch (e: unknown) {
    errorMsg.value = (e as { message?: string })?.message || '加载编排失败'
  } finally {
    loading.value = false
  }
}

async function loadCatalog() {
  catalogLoading.value = true
  try {
    const data = await fetchUsableModels(false)
    catalog.value = data.models_detail || []
  } catch {
    catalog.value = []
  } finally {
    catalogLoading.value = false
  }
}

async function onSave() {
  saving.value = true
  try {
    const body: Record<string, { models: string[]; enabled: boolean }> = {}
    for (const s of slots.value) {
      body[s.id] = { models: [...s.models], enabled: s.enabled }
    }
    const data = await saveModelRoutes(body)
    slots.value = (data.slots || []).map((s) => ({
      ...s,
      models: [...(s.models || [])],
      effective_models: [...(s.effective_models || s.models || [])],
    }))
    source.value = data.source
    updatedAt.value = data.updated_at
    ElMessage.success('已保存模型编排')
  } catch (e: unknown) {
    ElMessage.error((e as { message?: string })?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

function applySlotsPayload(data: {
  slots?: ModelSlot[]
  source?: string
  updated_at?: string | null
}) {
  slots.value = (data.slots || []).map((s) => ({
    ...s,
    models: [...(s.models || [])],
    effective_models: [...(s.effective_models || s.models || [])],
  }))
  source.value = data.source || source.value
  updatedAt.value = data.updated_at ?? updatedAt.value
}

async function onApplyRecommended() {
  try {
    await ElMessageBox.confirm(
      '将各场景设为：网上免费 Omni 模型优先轮询，最后用 local/deepseek（本机 DEEPSEEK_API_KEY）兜底。覆盖当前编排。',
      '应用免费优先预设',
      { type: 'info' },
    )
  } catch {
    return
  }
  saving.value = true
  try {
    const data = await applyRecommendedModelRoutes()
    applySlotsPayload(data)
    ElMessage.success(data.note || '已应用免费优先编排')
  } catch (e: unknown) {
    ElMessage.error((e as { message?: string })?.message || '应用失败')
  } finally {
    saving.value = false
  }
}

async function onReset() {
  try {
    await ElMessageBox.confirm('恢复为环境变量默认模型顺序？已保存编排将被清空。', '确认', {
      type: 'warning',
    })
  } catch {
    return
  }
  saving.value = true
  try {
    const data = await resetModelRoutes()
    applySlotsPayload(data)
    ElMessage.success('已恢复默认')
  } catch (e: unknown) {
    ElMessage.error((e as { message?: string })?.message || '重置失败')
  } finally {
    saving.value = false
  }
}

onMounted(async () => {
  await Promise.all([reload(), loadCatalog()])
})
</script>

<style scoped>
.settings-page {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 68px);
  max-height: calc(100vh - 68px);
  overflow: hidden;
  box-sizing: border-box;
  padding-bottom: 16px;
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 16px;
  margin-bottom: 12px;
  flex-shrink: 0;
}

.page-head .page-title {
  margin-bottom: 2px;
  font-size: 18px;
}

.page-desc {
  margin-bottom: 0;
  font-size: 13px;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.state-alert {
  margin-bottom: 10px;
  flex-shrink: 0;
}

.layout {
  display: grid;
  grid-template-columns: minmax(240px, 320px) 1fr;
  gap: 12px;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.col {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  overflow: hidden;
}

.col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 14px 8px;
  flex-shrink: 0;
}

.col-head h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}

.provider-select {
  margin: 0 14px 6px;
  width: calc(100% - 28px);
  flex-shrink: 0;
}

.search {
  margin: 0 14px 6px;
  flex-shrink: 0;
}

.tip {
  margin: 0 14px 8px;
  font-size: 12px;
}

.muted {
  color: var(--muted);
}

.model-list {
  margin: 0;
  padding: 0 10px 12px;
  overflow: auto;
  flex: 1;
  min-height: 0;
}

.provider-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px 4px;
  position: sticky;
  top: 0;
  z-index: 1;
  background: rgba(255, 255, 255, 0.94);
  backdrop-filter: blur(6px);
}

.provider-name {
  font-size: 12px;
  font-weight: 700;
  color: var(--accent-deep);
}

.provider-count {
  font-size: 11px;
  color: var(--muted);
}

.model-list ul {
  list-style: none;
  margin: 0;
  padding: 0 0 8px;
}

.model-list li {
  padding: 8px 10px;
  border-radius: 10px;
}

.model-list li:hover {
  background: var(--accent-soft);
}

.model-id {
  font-size: 12px;
  font-weight: 600;
  word-break: break-all;
}

.model-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 4px;
}

.slots-body {
  display: grid;
  grid-template-columns: 220px 1fr;
  gap: 0;
  flex: 1;
  min-height: 0;
  overflow: hidden;
  border-top: 1px solid var(--border);
}

.slot-nav {
  overflow: auto;
  border-right: 1px solid var(--border);
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.slot-btn {
  display: grid;
  grid-template-columns: 1fr auto;
  grid-template-rows: auto auto;
  gap: 4px 8px;
  text-align: left;
  padding: 10px;
  border-radius: 10px;
  border: 1px solid transparent;
  background: transparent;
  cursor: pointer;
  color: inherit;
}

.slot-btn:hover {
  background: var(--accent-soft);
}

.slot-btn.active {
  background: var(--accent-soft);
  border-color: rgba(47, 107, 255, 0.35);
}

.slot-label {
  grid-column: 1 / -1;
  font-size: 13px;
  font-weight: 600;
}

.slot-count {
  font-size: 11px;
  color: var(--muted);
}

.slot-editor {
  overflow: auto;
  padding: 14px 16px;
  min-height: 0;
}

.editor-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
  margin-bottom: 12px;
}

.editor-head h3 {
  margin: 0 0 4px;
  font-size: 15px;
}

.manual-add {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 8px;
  margin-bottom: 8px;
}

.route-hint {
  margin: 0 0 12px;
}

.route-hint code {
  font-size: 12px;
  padding: 1px 6px;
  border-radius: 6px;
  background: var(--accent-soft);
  color: var(--accent-deep);
}

.order-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.order-list li {
  display: grid;
  grid-template-columns: 28px 1fr auto;
  gap: 10px;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: #fff;
}

.ord {
  width: 24px;
  height: 24px;
  border-radius: 8px;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 700;
  color: var(--accent);
  background: var(--accent-soft);
}

.mid {
  font-size: 13px;
  font-weight: 600;
  word-break: break-all;
}

.ops {
  display: flex;
  gap: 2px;
}

.effective {
  margin-top: 14px;
  word-break: break-all;
}

@media (max-width: 1100px) {
  .layout {
    grid-template-columns: 1fr;
  }

  .catalog {
    height: min(36vh, 320px);
  }

  .slots-body {
    grid-template-columns: 1fr;
  }

  .slot-nav {
    border-right: none;
    border-bottom: 1px solid var(--border);
    max-height: 160px;
  }
}
</style>
