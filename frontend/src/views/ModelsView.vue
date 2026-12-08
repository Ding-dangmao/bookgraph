<template>
  <div class="page models-page">
    <div class="toolbar panel-card page-head">
      <div>
        <h1 class="page-title">模型浏览</h1>
        <p class="page-desc">
          可用模型短名单（:20138）· 对话走 OmniRoute 推理（:20128）
        </p>
      </div>
      <div class="head-actions">
        <el-tag v-if="health" size="small" :type="health.status === 'ok' ? 'success' : 'warning'">
          可用 {{ health.usable_count ?? models.length }} ·
          {{ health.updated_at ? formatTime(health.updated_at) : '未探测' }}
        </el-tag>
        <el-button :loading="loading" @click="loadModels">刷新</el-button>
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
      <aside class="col list-col panel-card">
        <div class="col-head">
          <h2>模型列表</h2>
          <el-radio-group v-model="kindFilter" size="small">
            <el-radio-button label="all">全部</el-radio-button>
            <el-radio-button label="chat">对话</el-radio-button>
            <el-radio-button label="embedding">向量</el-radio-button>
          </el-radio-group>
        </div>
        <el-select
          v-model="providerFilter"
          clearable
          filterable
          placeholder="按提供者筛选"
          class="provider-select"
        >
          <el-option label="全部提供者" value="" />
          <el-option
            v-for="p in providers"
            :key="p.name"
            :label="`${p.name} (${p.count})`"
            :value="p.name"
          />
        </el-select>
        <el-input
          v-model="query"
          clearable
          placeholder="搜索模型 id / 名称…"
          class="search"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
        <p class="muted tip">共 {{ filteredModels.length }} / {{ models.length }}</p>
        <div v-loading="loading" class="model-list">
          <template v-for="group in groupedModels" :key="group.provider">
            <div class="provider-head">
              <span class="provider-name">{{ group.provider }}</span>
              <span class="provider-count">{{ group.items.length }}</span>
            </div>
            <ul>
              <li
                v-for="m in group.items"
                :key="m.id"
                :class="{ active: selectedId === m.id }"
                @click="selectModel(m)"
              >
                <div class="model-id">{{ m.id }}</div>
                <div class="model-meta">
                  <el-tag size="small" effect="plain" :type="m.kind === 'chat' ? 'primary' : 'info'">
                    {{ m.kind }}
                  </el-tag>
                  <span v-if="m.latency_ms != null">{{ m.latency_ms }} ms</span>
                </div>
                <div v-if="m.name && m.name !== m.id" class="model-name">{{ m.name }}</div>
              </li>
            </ul>
          </template>
        </div>
        <el-empty v-if="!loading && !filteredModels.length" description="无匹配模型" :image-size="56" />
      </aside>

      <section class="col chat-col panel-card">
        <div class="col-head chat-head">
          <div>
            <h2>简单对话</h2>
            <p class="muted tip">本地记录本会话消息，可切换模型继续聊</p>
          </div>
          <div class="chat-tools">
            <el-select
              v-model="selectedId"
              filterable
              clearable
              placeholder="选择对话模型（可选）"
              class="model-select"
              @change="onSelectChange"
            >
              <el-option-group
                v-for="group in chatModelGroups"
                :key="group.provider"
                :label="`${group.provider} (${group.items.length})`"
              >
                <el-option
                  v-for="m in group.items"
                  :key="m.id"
                  :label="m.id"
                  :value="m.id"
                />
              </el-option-group>
            </el-select>
            <el-button :disabled="!messages.length" @click="clearChat">清空</el-button>
          </div>
        </div>

        <div ref="threadEl" class="thread">
          <el-empty
            v-if="!messages.length"
            description="选一个 chat 模型，开始对话"
            :image-size="64"
          />
          <div
            v-for="(msg, idx) in messages"
            :key="idx"
            class="bubble"
            :class="msg.role"
          >
            <div class="bubble-meta">
              <span>{{ msg.role === 'user' ? '你' : '助手' }}</span>
              <span v-if="msg.model" class="bubble-model">{{ msg.model }}</span>
              <span class="bubble-time">{{ formatClock(msg.at) }}</span>
            </div>
            <div class="bubble-body">{{ msg.content }}</div>
          </div>
          <div v-if="sending" class="bubble assistant pending">
            <div class="bubble-meta"><span>助手</span></div>
            <div class="bubble-body">思考中…</div>
          </div>
        </div>

        <div class="composer">
          <el-input
            v-model="draft"
            type="textarea"
            :rows="3"
            resize="none"
            placeholder="输入消息，Enter 发送 · Shift+Enter 换行"
            :disabled="sending"
            @keydown="onDraftKeydown"
          />
          <el-button
            type="primary"
            :loading="sending"
            :disabled="!canSend"
            @click="sendMessage"
          >
            发送
          </el-button>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import {
  chatCompletion,
  fetchUsableModels,
  fetchUsableModelsHealth,
  type UsableModelDetail,
} from '../api/omni'
import { groupByProvider, modelProvider } from '../utils/modelProvider'

interface UiMessage {
  role: 'user' | 'assistant'
  content: string
  model?: string
  at: number
}

const STORAGE_KEY = 'bookgraph.omni.chat'

const loading = ref(false)
const sending = ref(false)
const errorMsg = ref('')
const models = ref<UsableModelDetail[]>([])
const health = ref<{ status: string; updated_at: string | null; usable_count: number } | null>(null)
const query = ref('')
const kindFilter = ref<'all' | 'chat' | 'embedding'>('chat')
const providerFilter = ref('')
const selectedId = ref('')
const draft = ref('')
const messages = ref<UiMessage[]>([])
const threadEl = ref<HTMLElement | null>(null)

const chatModels = computed(() => models.value.filter((m) => m.kind === 'chat'))
const chatModelGroups = computed(() => groupByProvider(chatModels.value))

const providers = computed(() => {
  const counts = new Map<string, number>()
  for (const m of models.value) {
    if (kindFilter.value !== 'all' && m.kind !== kindFilter.value) continue
    const p = modelProvider(m.id, m.owned_by)
    counts.set(p, (counts.get(p) || 0) + 1)
  }
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([name, count]) => ({ name, count }))
})

const filteredModels = computed(() => {
  const q = query.value.trim().toLowerCase()
  const provider = providerFilter.value
  return models.value.filter((m) => {
    if (kindFilter.value !== 'all' && m.kind !== kindFilter.value) return false
    if (provider && modelProvider(m.id, m.owned_by) !== provider) return false
    if (!q) return true
    return (
      m.id.toLowerCase().includes(q) ||
      (m.name || '').toLowerCase().includes(q) ||
      (m.owned_by || '').toLowerCase().includes(q) ||
      modelProvider(m.id, m.owned_by).toLowerCase().includes(q)
    )
  })
})

const groupedModels = computed(() => groupByProvider(filteredModels.value))

const canSend = computed(
  () => !!selectedId.value && !!draft.value.trim() && !sending.value,
)

function formatTime(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString()
}

function formatClock(ts: number) {
  return new Date(ts).toLocaleTimeString()
}

function selectModel(m: UsableModelDetail) {
  selectedId.value = m.id
  if (m.kind !== 'chat') {
    ElMessage.info('向量模型不可对话，请改选 chat 模型')
  }
}

function onSelectChange(id: string) {
  if (!id) return
  const m = models.value.find((x) => x.id === id)
  if (m && m.kind !== 'chat') {
    ElMessage.warning('请选择 chat 类型模型')
    selectedId.value = chatModels.value[0]?.id || ''
  }
}

async function loadModels() {
  loading.value = true
  errorMsg.value = ''
  try {
    const [list, h] = await Promise.all([
      fetchUsableModels(false),
      fetchUsableModelsHealth().catch(() => null),
    ])
    models.value = list.models_detail || []
    health.value = h
      ? {
          status: h.status,
          updated_at: h.updated_at,
          usable_count: h.usable_count,
        }
      : {
          status: 'ok',
          updated_at: list.updated_at,
          usable_count: list.count,
        }
    if (!selectedId.value) {
      selectedId.value = chatModels.value[0]?.id || ''
    } else if (!models.value.some((m) => m.id === selectedId.value)) {
      selectedId.value = chatModels.value[0]?.id || ''
    }
  } catch (e: unknown) {
    const msg =
      (e as { response?: { data?: { detail?: string; message?: string } }; message?: string })
        ?.response?.data?.detail ||
      (e as { response?: { data?: { message?: string } }; message?: string })?.response?.data
        ?.message ||
      (e as { message?: string })?.message ||
      '加载可用模型失败'
    errorMsg.value = String(msg)
  } finally {
    loading.value = false
  }
}

function persistChat() {
  try {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ selectedId: selectedId.value, messages: messages.value }),
    )
  } catch {
    /* ignore quota */
  }
}

function restoreChat() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return
    const data = JSON.parse(raw) as { selectedId?: string; messages?: UiMessage[] }
    if (Array.isArray(data.messages)) messages.value = data.messages
    if (data.selectedId) selectedId.value = data.selectedId
  } catch {
    /* ignore */
  }
}

function clearChat() {
  messages.value = []
  persistChat()
}

async function scrollToBottom() {
  await nextTick()
  const el = threadEl.value
  if (el) el.scrollTop = el.scrollHeight
}

function onDraftKeydown(ev: KeyboardEvent) {
  if (ev.key === 'Enter' && !ev.shiftKey) {
    ev.preventDefault()
    void sendMessage()
  }
}

async function sendMessage() {
  if (!canSend.value) return
  const model = selectedId.value
  const content = draft.value.trim()
  draft.value = ''
  messages.value.push({ role: 'user', content, model, at: Date.now() })
  persistChat()
  await scrollToBottom()

  sending.value = true
  try {
    const history = messages.value.map((m) => ({
      role: m.role as 'user' | 'assistant',
      content: m.content,
    }))
    const res = await chatCompletion({ model, messages: history, max_tokens: 1024 })
    const reply = res.choices?.[0]?.message?.content?.trim()
    if (!reply) {
      throw new Error(res.error?.message || '模型未返回内容')
    }
    messages.value.push({
      role: 'assistant',
      content: reply,
      model: res.model || model,
      at: Date.now(),
    })
    persistChat()
  } catch (e: unknown) {
    const err =
      (e as { response?: { data?: { error?: { message?: string }; detail?: string } }; message?: string })
        ?.response?.data?.error?.message ||
      (e as { response?: { data?: { detail?: string } }; message?: string })?.response?.data
        ?.detail ||
      (e as { message?: string })?.message ||
      '对话失败'
    ElMessage.error(String(err))
    messages.value.push({
      role: 'assistant',
      content: `（错误）${err}`,
      model,
      at: Date.now(),
    })
    persistChat()
  } finally {
    sending.value = false
    await scrollToBottom()
  }
}

watch(selectedId, () => persistChat())

onMounted(async () => {
  restoreChat()
  await loadModels()
  await scrollToBottom()
})
</script>

<style scoped>
.models-page {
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
  gap: 10px;
  flex-shrink: 0;
}

.state-alert {
  margin-bottom: 10px;
  flex-shrink: 0;
}

.layout {
  display: grid;
  grid-template-columns: minmax(260px, 340px) 1fr;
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

.chat-head {
  align-items: center;
  flex-wrap: wrap;
}

.chat-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.model-select {
  width: min(280px, 36vw);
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

.provider-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px 4px;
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
  text-transform: none;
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

.tip {
  margin: 0 14px 6px;
  font-size: 12px;
  flex-shrink: 0;
}

.muted {
  color: var(--muted);
}

.model-list {
  list-style: none;
  margin: 0;
  padding: 0 10px 12px;
  overflow: auto;
  flex: 1;
  min-height: 0;
}

.model-list li {
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid transparent;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.model-list li:hover {
  background: var(--accent-soft);
}

.model-list li.active {
  background: var(--accent-soft);
  border-color: rgba(47, 107, 255, 0.35);
}

.model-id {
  font-size: 13px;
  font-weight: 600;
  word-break: break-all;
}

.model-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
  font-size: 12px;
  color: var(--muted);
}

.model-name {
  margin-top: 4px;
  font-size: 12px;
  color: var(--muted);
}

.thread {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 8px 14px 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  background:
    linear-gradient(180deg, rgba(247, 250, 255, 0.65), rgba(255, 255, 255, 0.2));
  border-top: 1px solid var(--border);
  border-bottom: 1px solid var(--border);
}

.bubble {
  max-width: min(720px, 92%);
  padding: 10px 12px;
  border-radius: 14px;
  border: 1px solid var(--border);
  background: #fff;
}

.bubble.user {
  align-self: flex-end;
  background: #eef4ff;
  border-color: rgba(47, 107, 255, 0.22);
}

.bubble.assistant {
  align-self: flex-start;
}

.bubble.pending {
  opacity: 0.75;
}

.bubble-meta {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: 11px;
  color: var(--muted);
  margin-bottom: 6px;
}

.bubble-model {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bubble-body {
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 14px;
  line-height: 1.55;
}

.composer {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 10px;
  padding: 12px 14px;
  align-items: end;
  flex-shrink: 0;
}

@media (max-width: 960px) {
  .models-page {
    height: auto;
    max-height: none;
    overflow: visible;
  }

  .layout {
    grid-template-columns: 1fr;
    overflow: visible;
  }

  .col {
    height: min(62vh, 560px);
  }

  .chat-tools {
    flex-wrap: wrap;
    justify-content: flex-end;
  }

  .model-select {
    width: 100%;
  }
}
</style>
