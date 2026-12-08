<template>
  <div class="page">
    <div class="toolbar panel-card page-head">
      <div>
        <h1 class="page-title">任务管理</h1>
        <p class="page-desc">查看解析进度、日志，并支持取消进行中的任务。</p>
      </div>
      <el-button type="primary" @click="loadTasks">刷新</el-button>
    </div>

    <div class="panel-card table-wrap">
    <el-table v-loading="loading" :data="tasks" empty-text="暂无任务">
      <el-table-column prop="id" label="任务 ID" min-width="220" />
      <el-table-column prop="book_id" label="书籍 ID" min-width="220" />
      <el-table-column prop="task_type" label="类型" width="120" />
      <el-table-column label="状态" width="120">
        <template #default="{ row }">
          <el-tag size="small" :type="statusType(row.status)">{{ row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="stage" label="阶段" width="120" />
      <el-table-column label="进度" width="140">
        <template #default="{ row }">
          <el-progress :percentage="row.progress || 0" :stroke-width="12" />
        </template>
      </el-table-column>
      <el-table-column label="创建时间" width="180">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="180" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row.id)">详情</el-button>
          <el-button
            link
            type="danger"
            :disabled="isTerminalStatus(row.status)"
            @click="onCancel(row.id)"
          >
            取消
          </el-button>
        </template>
      </el-table-column>
    </el-table>
    </div>

    <el-drawer v-model="detailVisible" title="任务详情" size="480px">
      <template v-if="current">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="状态">{{ current.status }}</el-descriptions-item>
          <el-descriptions-item label="阶段">{{ current.stage || '—' }}</el-descriptions-item>
          <el-descriptions-item label="进度">{{ current.progress }}%</el-descriptions-item>
          <el-descriptions-item label="引擎">
            {{ current.engine_name }} {{ current.engine_version || '' }}
          </el-descriptions-item>
          <el-descriptions-item label="错误">
            {{ current.error_message || '—' }}
          </el-descriptions-item>
        </el-descriptions>
        <h3 style="margin-top: 20px">日志</h3>
        <el-timeline>
          <el-timeline-item
            v-for="log in current.logs || []"
            :key="log.id"
            :timestamp="formatTime(log.created_at)"
            placement="top"
          >
            [{{ log.level }}] {{ log.message }}
          </el-timeline-item>
        </el-timeline>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  cancelTask,
  getTask,
  isTerminalStatus,
  listTasks,
  type ParseTask,
} from '../api/tasks'

const loading = ref(false)
const tasks = ref<ParseTask[]>([])
const detailVisible = ref(false)
const current = ref<ParseTask | null>(null)
let refreshTimer: number | undefined

function formatTime(value?: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString()
}

function statusType(status: string) {
  if (status === 'FAILED') return 'danger'
  if (status === 'COMPLETED' || status === 'PARSED') return 'success'
  if (status === 'CANCELLED') return 'info'
  return 'warning'
}

async function loadTasks() {
  loading.value = true
  try {
    tasks.value = await listTasks(50)
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载失败')
  } finally {
    loading.value = false
  }
}

async function openDetail(id: string) {
  try {
    current.value = await getTask(id)
    detailVisible.value = true
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载详情失败')
  }
}

async function onCancel(id: string) {
  try {
    await ElMessageBox.confirm('确认取消该任务？', '取消确认', { type: 'warning' })
    await cancelTask(id)
    ElMessage.success('已取消')
    await loadTasks()
  } catch (err) {
    if (err === 'cancel' || err === 'close') return
    ElMessage.error(err instanceof Error ? err.message : '取消失败')
  }
}

onMounted(() => {
  loadTasks()
  refreshTimer = window.setInterval(loadTasks, 5000)
})

onUnmounted(() => {
  if (refreshTimer) window.clearInterval(refreshTimer)
})
</script>

<style scoped>
.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 12px;
}

.page-head {
  padding: 18px 20px;
}

.page-head .page-desc {
  margin-bottom: 0;
}

.table-wrap {
  padding: 8px 12px 12px;
}
</style>
