<template>
  <div class="shell">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark" aria-hidden="true">
          <span class="mark-node" />
          <span class="mark-node" />
          <span class="mark-node" />
        </div>
        <div>
          <div class="brand-name">BookGraph</div>
          <div class="brand-sub">知识图谱平台</div>
        </div>
      </div>

      <nav class="nav">
        <router-link
          v-for="item in navItems"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{ active: isActive(item.to) }"
        >
          <el-icon :size="18"><component :is="item.icon" /></el-icon>
          <span>{{ item.label }}</span>
        </router-link>
      </nav>

      <div class="promo">
        <div class="promo-icon" aria-hidden="true">
          <el-icon :size="20"><Reading /></el-icon>
        </div>
        <div class="promo-title">AI 书籍解析</div>
        <div class="promo-desc">让知识更有结构</div>
        <div class="promo-ver">v1.0.0</div>
      </div>
    </aside>

    <div class="workspace">
      <header class="topbar">
        <el-input
          v-model="topQuery"
          class="top-search"
          clearable
          placeholder="用自然语言探索知识…"
          @keyup.enter="onTopSearch"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
          <template #append>
            <el-button @click="onTopImageSearch">搜图</el-button>
            <el-button type="primary" @click="onTopSearch">探索</el-button>
          </template>
        </el-input>

        <div class="top-actions">
          <button class="icon-btn" type="button" title="界面风格" @click="toastStyle">
            <el-icon :size="18"><Sunny /></el-icon>
          </button>
          <button class="icon-btn" type="button" title="任务通知" @click="$router.push('/tasks')">
            <el-icon :size="18"><Bell /></el-icon>
            <span v-if="!healthOk" class="dot" />
          </button>
          <div class="user-chip">
            <div class="avatar">BG</div>
            <div class="user-meta">
              <div class="user-name">BookGraph</div>
              <div class="user-role">{{ healthOk ? 'API 正常' : 'API 检测中' }}</div>
            </div>
          </div>
        </div>
      </header>

      <main class="main">
        <router-view />
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  Bell,
  ChatDotRound,
  Collection,
  Compass,
  Connection,
  List,
  Notebook,
  Picture,
  PictureFilled,
  Reading,
  Search,
  Setting,
  Share,
  Sunny,
} from '@element-plus/icons-vue'
import { fetchHealth } from './api/client'

const route = useRoute()
const router = useRouter()
const healthOk = ref(false)
const topQuery = ref('')

const navItems = [
  { to: '/books', label: '书籍管理', icon: Collection },
  { to: '/reader', label: '书籍阅读', icon: Notebook },
  { to: '/images', label: '全库搜图', icon: Picture },
  { to: '/vision-queue', label: 'Vision队列', icon: PictureFilled },
  { to: '/explore', label: '知识探索', icon: Compass },
  { to: '/graph', label: '知识图谱', icon: Share },
  { to: '/entities', label: '知识详情', icon: Connection },
  { to: '/models', label: '模型浏览', icon: ChatDotRound },
  { to: '/model-settings', label: '模型编排', icon: Setting },
  { to: '/tasks', label: '任务管理', icon: List },
]

function isActive(path: string) {
  if (path === '/reader') return route.path.startsWith('/reader')
  return route.path === path || route.path.startsWith(`${path}/`)
}

function onTopSearch() {
  const q = topQuery.value.trim()
  router.push({ path: '/explore', query: q ? { q } : {} })
}

function onTopImageSearch() {
  const q = topQuery.value.trim()
  router.push({ path: '/images', query: q ? { q } : {} })
}

function toastStyle() {
  ElMessage.info('当前为浅色工作台风格')
}

onMounted(async () => {
  try {
    const data = await fetchHealth()
    healthOk.value = data?.status === 'ok'
  } catch {
    healthOk.value = false
  }
})
</script>

<style scoped>
.shell {
  display: grid;
  grid-template-columns: 232px 1fr;
  min-height: 100vh;
}

.sidebar {
  position: sticky;
  top: 0;
  height: 100vh;
  display: flex;
  flex-direction: column;
  padding: 18px 14px;
  color: #dbe7ff;
  background:
    radial-gradient(420px 240px at 20% -10%, rgba(59, 130, 246, 0.35), transparent 60%),
    linear-gradient(180deg, var(--sidebar-2) 0%, var(--sidebar) 100%);
  border-right: 1px solid rgba(255, 255, 255, 0.06);
}

.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 10px 18px;
}

.brand-mark {
  width: 36px;
  height: 36px;
  border-radius: 12px;
  background: linear-gradient(145deg, #3b82f6, #1d4ed8);
  display: grid;
  place-items: center;
  grid-template-columns: repeat(2, 8px);
  gap: 3px;
  padding: 8px;
}

.mark-node {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.92);
}

.mark-node:last-child {
  grid-column: 1 / span 2;
  justify-self: center;
}

.brand-name {
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 700;
  color: #fff;
  letter-spacing: -0.02em;
}

.brand-sub {
  font-size: 11px;
  color: rgba(219, 231, 255, 0.65);
  margin-top: 2px;
}

.nav {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 12px;
  border-radius: 12px;
  color: rgba(219, 231, 255, 0.78);
  transition: background 0.15s ease, color 0.15s ease;
}

.nav-item:hover {
  background: rgba(255, 255, 255, 0.06);
  color: #fff;
}

.nav-item.active {
  background: linear-gradient(90deg, #2f6bff, #3b82f6);
  color: #fff;
  box-shadow: 0 8px 18px rgba(47, 107, 255, 0.35);
}

.promo {
  margin-top: 12px;
  padding: 14px;
  border-radius: 16px;
  background: linear-gradient(160deg, rgba(47, 107, 255, 0.28), rgba(15, 23, 42, 0.55));
  border: 1px solid rgba(147, 197, 253, 0.18);
}

.promo-icon {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: rgba(255, 255, 255, 0.12);
  margin-bottom: 10px;
}

.promo-title {
  font-weight: 650;
  color: #fff;
  font-size: 14px;
}

.promo-desc {
  margin-top: 4px;
  font-size: 12px;
  color: rgba(219, 231, 255, 0.7);
}

.promo-ver {
  margin-top: 10px;
  font-size: 11px;
  color: rgba(191, 219, 254, 0.55);
}

.workspace {
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 24px;
  backdrop-filter: blur(14px);
  background: rgba(247, 250, 255, 0.78);
  border-bottom: 1px solid rgba(226, 232, 243, 0.9);
}

.top-search {
  width: min(420px, 48vw);
}

.top-search :deep(.el-input__wrapper) {
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.9);
  box-shadow: 0 0 0 1px var(--border) inset;
}

.top-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.icon-btn {
  position: relative;
  width: 38px;
  height: 38px;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.9);
  color: var(--muted);
  display: grid;
  place-items: center;
  cursor: pointer;
}

.icon-btn .dot {
  position: absolute;
  top: 8px;
  right: 9px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #f59e0b;
}

.user-chip {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4px 10px 4px 4px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid var(--border);
}

.avatar {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
  color: #fff;
  background: linear-gradient(145deg, #60a5fa, #2563eb);
}

.user-name {
  font-size: 13px;
  font-weight: 650;
}

.user-role {
  font-size: 11px;
  color: var(--muted);
}

.main {
  min-width: 0;
  flex: 1;
}

@media (max-width: 960px) {
  .shell {
    grid-template-columns: 1fr;
  }

  .sidebar {
    position: relative;
    height: auto;
  }

  .user-meta {
    display: none;
  }
}
</style>
