<template>
  <div class="page books-page">
    <section class="hero panel-card">
      <div class="hero-copy">
        <div class="hero-kicker">BookGraph</div>
        <h1 class="hero-title">AI 书籍解析与知识图谱平台</h1>
        <p class="hero-desc">从书籍中提取知识，构建可溯源的知识图谱</p>
        <div class="hero-actions">
          <el-button type="primary" size="large" class="upload-btn" @click="openUpload">
            <el-icon class="btn-icon"><Upload /></el-icon>
            上传书籍
          </el-button>
        </div>
        <p class="hero-hint">支持一次选择多本 PDF/EPUB；入库后自动解析 → 知识抽取 → 体系重构</p>
      </div>
      <div class="hero-art" aria-hidden="true">
        <svg viewBox="0 0 320 220" class="art-svg">
          <defs>
            <linearGradient id="bookGrad" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stop-color="#60a5fa" />
              <stop offset="100%" stop-color="#2563eb" />
            </linearGradient>
            <linearGradient id="glow" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#93c5fd" stop-opacity="0.55" />
              <stop offset="100%" stop-color="#93c5fd" stop-opacity="0" />
            </linearGradient>
          </defs>
          <ellipse cx="168" cy="188" rx="110" ry="18" fill="url(#glow)" />
          <rect x="78" y="118" width="92" height="58" rx="8" fill="url(#bookGrad)" transform="rotate(-12 124 147)" />
          <rect x="118" y="108" width="96" height="62" rx="8" fill="#3b82f6" transform="rotate(6 166 139)" />
          <rect x="148" y="98" width="88" height="58" rx="8" fill="#1d4ed8" transform="rotate(-4 192 127)" />
          <circle cx="210" cy="58" r="10" fill="#60a5fa" />
          <circle cx="248" cy="86" r="7" fill="#93c5fd" />
          <circle cx="176" cy="42" r="6" fill="#bfdbfe" />
          <circle cx="262" cy="48" r="5" fill="#3b82f6" />
          <path d="M210 58 L248 86 L176 42 L262 48 L210 58" stroke="#93c5fd" stroke-width="2" fill="none" opacity="0.85" />
          <path d="M176 42 L148 98" stroke="#93c5fd" stroke-width="1.5" opacity="0.55" />
          <path d="M248 86 L210 120" stroke="#93c5fd" stroke-width="1.5" opacity="0.45" />
        </svg>
      </div>
    </section>

    <section class="metrics">
      <div v-for="m in metrics" :key="m.label" class="metric panel-card">
        <div class="metric-icon" :style="{ background: m.bg, color: m.color }">
          <el-icon :size="18"><component :is="m.icon" /></el-icon>
        </div>
        <div>
          <div class="metric-value">{{ m.value }}</div>
          <div class="metric-label">{{ m.label }}</div>
        </div>
      </div>
    </section>

    <section class="list-panel panel-card">
      <div class="list-head">
        <div>
          <h2 class="list-title">书籍列表</h2>
          <p class="list-desc">确认章节后：正文解析 ∥ DocLayout 抽图（每 10 张落库）→ 确认抽图后 Vision；知识抽取另线</p>
        </div>
        <div class="filters">
          <el-input
            v-model="query"
            clearable
            placeholder="搜索书名或作者"
            style="width: 220px"
            @keyup.enter="loadBooks"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
          <el-select v-model="parseFilter" clearable placeholder="解析状态" style="width: 140px">
            <el-option label="已解析" value="PARSED" />
            <el-option label="解析中" value="PARSING" />
            <el-option label="待解析" value="PENDING" />
            <el-option label="失败" value="FAILED" />
          </el-select>
          <el-select
            v-model="category"
            clearable
            filterable
            placeholder="分类"
            style="width: 150px"
            @change="loadBooks"
          >
            <el-option v-for="c in bookCategories" :key="c" :label="c" :value="c" />
          </el-select>
          <el-button @click="loadBooks">查询</el-button>
        </div>
      </div>

      <el-table
        v-loading="loading"
        :data="filteredBooks"
        class="books-table"
        empty-text="暂无书籍"
        :header-cell-style="headerStyle"
      >
        <el-table-column label="封面" width="78">
          <template #default="{ row }">
            <div class="cover" :style="coverStyle(row.title)">
              {{ coverInitial(row.title) }}
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="书名" min-width="160" />
        <el-table-column label="书级总览" min-width="220">
          <template #default="{ row }">
            <div v-if="bookOverview(row)" class="overview-cell">
              <div class="overview-line">{{ bookOverview(row)?.summary || '—' }}</div>
            </div>
            <span v-else class="muted-dash">待重构</span>
          </template>
        </el-table-column>
        <el-table-column prop="author" label="作者" width="120">
          <template #default="{ row }">{{ row.author || '—' }}</template>
        </el-table-column>
        <el-table-column label="划章" width="150">
          <template #default="{ row }">
            <el-tag
              v-if="chapterSplitMode(row)"
              size="small"
              :type="needsTocGuide(row) ? 'warning' : 'info'"
              effect="plain"
            >
              {{ chapterSplitLabel(row) }}
            </el-tag>
            <el-tag
              v-if="isChapterConfirmed(row)"
              size="small"
              type="success"
              effect="plain"
              style="margin-left: 6px"
            >
              已确认
            </el-tag>
            <el-tag
              v-else-if="chapterSplitMode(row)"
              size="small"
              type="warning"
              effect="plain"
              style="margin-left: 6px"
            >
              待确认
            </el-tag>
            <span v-else class="muted-dash">—</span>
          </template>
        </el-table-column>
        <el-table-column label="解析状态" width="130">
          <template #default="{ row }">
            <span class="status-pill" :class="parsePill(row.parse_status)">
              <el-icon v-if="row.parse_status === 'PARSED'" :size="12"><CircleCheckFilled /></el-icon>
              <el-icon v-else-if="isBusy(row)" class="spin" :size="12"><Loading /></el-icon>
              {{ parseLabel(row.parse_status) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="知识图谱" width="120">
          <template #default="{ row }">
            <span v-if="row.graph_status === 'COMPLETED'" class="graph-pill">
              <el-icon :size="12"><Share /></el-icon>
              已生成
            </span>
            <span v-else class="muted-dash">—</span>
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="170">
          <template #default="{ row }">
            {{ formatTime(row.created_at) }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="280" fixed="right">
          <template #default="{ row }">
            <div class="ops">
              <button class="op" type="button" @click="openReader(row)">查看</button>
              <button
                v-if="!isChapterConfirmed(row)"
                class="op accent"
                type="button"
                @click="onConfirmChapters(row)"
              >
                {{ needsTocGuide(row) || chapterSplitMode(row) === 'toc_guided' ? '目录引导划章' : '确认章节' }}
              </button>
              <button
                v-if="needsImagesConfirm(row)"
                class="op accent"
                type="button"
                :disabled="confirmingImagesId === row.id"
                @click="onConfirmImages(row)"
              >
                {{ confirmingImagesId === row.id ? '确认中…' : '确认抽图' }}
              </button>
              <button
                class="op"
                type="button"
                :disabled="row.graph_status !== 'COMPLETED'"
                @click="openGraph(row)"
              >
                图谱
              </button>
              <button class="op" type="button" @click="openDetail(row)">详情</button>
              <el-dropdown trigger="click">
                <button class="op more" type="button">
                  更多
                  <el-icon :size="12"><ArrowDown /></el-icon>
                </button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item @click="openEdit(row)">编辑</el-dropdown-item>
                    <el-dropdown-item divided @click="onDelete(row)">删除</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination
          background
          layout="total, prev, pager, next"
          :total="total"
          :page-size="pageSize"
          :current-page="page"
          @current-change="onPageChange"
        />
      </div>
    </section>

    <el-dialog v-model="uploadVisible" title="上传书籍（可多选）" width="640px" destroy-on-close>
      <el-form label-width="90px">
        <el-form-item label="划章方式" required>
          <el-radio-group v-model="uploadForm.chapter_split_mode">
            <el-radio value="toc_guided">目录引导划章（推荐）</el-radio>
            <el-radio value="heading">版面标题划章</el-radio>
          </el-radio-group>
          <div class="muted" style="margin-top: 6px; line-height: 1.4">
            「目录引导」：上传后会弹出目录 OCR 划章，确认后再解析挂块。「版面标题」：确认章节后按版面标题建树再解析。
          </div>
        </el-form-item>
        <el-form-item label="文件" required>
          <div
            class="dropzone"
            :class="{ 'is-dragover': uploadDragOver, 'is-disabled': uploading }"
            @dragenter.prevent="onUploadDragEnter"
            @dragover.prevent="onUploadDragOver"
            @dragleave.prevent="onUploadDragLeave"
            @drop.prevent="onUploadDrop"
            @click="triggerUploadPicker"
          >
            <input
              ref="uploadFileInput"
              class="dropzone-input"
              type="file"
              multiple
              accept=".pdf,.epub,application/pdf,application/epub+zip"
              @change="onFileChange"
            />
            <el-icon class="dropzone-icon" :size="28"><Upload /></el-icon>
            <div class="dropzone-title">拖拽 PDF / EPUB 到此处</div>
            <div class="dropzone-hint">或点击选择文件，支持一次多本</div>
          </div>
        </el-form-item>
        <el-form-item v-if="uploadItems.length" label="书目">
          <div class="upload-list">
            <div v-for="(item, idx) in uploadItems" :key="item.key" class="upload-item">
              <el-input v-model="item.title" placeholder="书名（必填）" />
              <div class="upload-item-meta">
                <span class="upload-fname" :title="item.file.name">{{ item.file.name }}</span>
                <button class="op" type="button" :disabled="uploading" @click="removeUploadItem(idx)">
                  移除
                </button>
              </div>
            </div>
          </div>
        </el-form-item>
        <el-form-item label="作者">
          <el-input v-model="uploadForm.author" placeholder="可选，应用到本次全部书目" />
        </el-form-item>
        <el-form-item label="分类">
          <el-select
            v-model="uploadForm.category"
            clearable
            filterable
            allow-create
            default-first-option
            placeholder="可选，空则按书名推断；应用到全部"
            style="width: 100%"
          >
            <el-option v-for="c in bookCategories" :key="c" :label="c" :value="c" />
          </el-select>
        </el-form-item>
        <el-form-item label="简介">
          <el-input v-model="uploadForm.description" type="textarea" :rows="2" placeholder="可选，应用到全部" />
        </el-form-item>
        <div v-if="uploading" class="upload-progress">
          <div class="upload-progress-label">
            正在上传 {{ uploadCurrentIndex }}/{{ uploadItems.length }}
            <span v-if="uploadCurrentName">· {{ uploadCurrentName }}</span>
          </div>
          <el-progress :percentage="uploadPercent" />
        </div>
      </el-form>
      <template #footer>
        <el-button :disabled="uploading" @click="uploadVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="uploading"
          :disabled="!uploadForm.chapter_split_mode"
          @click="submitUpload()"
        >
          上传{{ uploadItems.length > 1 ? ` ${uploadItems.length} 本` : '' }}
        </el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" title="书籍详情" size="420px">
      <template v-if="current">
        <el-descriptions :column="1" border>
          <el-descriptions-item label="书名">{{ current.title }}</el-descriptions-item>
          <el-descriptions-item label="作者">{{ current.author || '—' }}</el-descriptions-item>
          <el-descriptions-item label="分类">{{ current.category || '—' }}</el-descriptions-item>
          <el-descriptions-item label="简介">{{ current.description || '—' }}</el-descriptions-item>
          <el-descriptions-item label="书级总览">
            {{ bookOverview(current)?.summary || current.overview_summary || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="主要内容">
            {{ bookOverview(current)?.content_scope || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="目标方向">
            {{ bookOverview(current)?.goals || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="划章方式">
            {{ chapterSplitLabel(current) }}
            <span v-if="needsTocGuide(current)" class="muted">（待目录引导）</span>
          </el-descriptions-item>
          <el-descriptions-item label="状态">{{ current.status }}</el-descriptions-item>
          <el-descriptions-item label="解析">{{ current.parse_status }}</el-descriptions-item>
          <el-descriptions-item label="图谱">{{ current.graph_status }}</el-descriptions-item>
          <el-descriptions-item label="文件">{{ current.file?.filename || '—' }}</el-descriptions-item>
          <el-descriptions-item label="SHA-256">
            <span class="mono">{{ current.file?.sha256 || '—' }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="大小">
            {{ formatSize(current.file?.size_bytes) }}
          </el-descriptions-item>
        </el-descriptions>
      </template>
    </el-drawer>

    <el-dialog v-model="editVisible" title="编辑书籍" width="480px">
      <el-form label-width="80px">
        <el-form-item label="书名" required>
          <el-input v-model="editForm.title" />
        </el-form-item>
        <el-form-item label="作者">
          <el-input v-model="editForm.author" />
        </el-form-item>
        <el-form-item label="分类">
          <el-select
            v-model="editForm.category"
            clearable
            filterable
            allow-create
            default-first-option
            placeholder="选择或输入分类"
            style="width: 100%"
          >
            <el-option v-for="c in bookCategories" :key="c" :label="c" :value="c" />
          </el-select>
        </el-form-item>
        <el-form-item label="简介">
          <el-input v-model="editForm.description" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="tocVisible"
      :title="tocBook ? `目录引导划章 · ${tocBook.title}` : '目录引导划章'"
      width="920px"
      destroy-on-close
      @closed="onTocClosed"
    >
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="先划目录再建树：OCR 出起始印刷页，止页=下一同级/更高级起页−1；设「印刷1页=PDF」换算。确认后自动执行后续流程。"
        style="margin-bottom: 12px"
      />
      <el-form label-width="110px" class="toc-form">
        <el-form-item label="目录 PDF 页">
          <div class="toc-row">
            <el-input
              v-model="tocPages"
              placeholder="目录页 5-12；无页码目录填 auto（扫正文 M01/第N章）"
              style="max-width: 360px"
            />
            <el-button type="primary" :loading="tocAnalyzing" @click="onTocAnalyze">分析目录</el-button>
            <el-button :loading="tocCalibrating" :disabled="!tocEntries.length" @click="onTocCalibrate">
              测算偏移
            </el-button>
          </div>
        </el-form-item>
        <el-form-item label="印刷1页=PDF">
          <div class="toc-row">
            <el-input-number
              v-model="tocPrint1PdfPage"
              :min="1"
              :step="1"
              size="small"
              controls-position="right"
              placeholder="PDF页"
            />
            <el-button
              type="success"
              plain
              :disabled="!tocEntries.length || tocPrint1PdfPage == null"
              @click="onApplyManualOffset"
            >
              按此推算起止
            </el-button>
            <span class="muted">规定正文印刷第 1 页对应哪个 PDF 页；不必逐行填起止</span>
          </div>
        </el-form-item>
        <el-form-item label="状态">
          <el-tag size="small">{{ tocStatus || '—' }}</el-tag>
          <el-tag v-if="tocOffset != null" size="small" type="success" style="margin-left: 8px">
            offset={{ tocOffset }}（pdf ≈ print + offset）
          </el-tag>
          <el-tag v-if="tocAnchors.length" size="small" type="info" style="margin-left: 8px">
            锚点 {{ tocAnchors.length }}
          </el-tag>
        </el-form-item>
      </el-form>

      <el-table :data="tocEntries" size="small" max-height="420" border>
        <el-table-column label="标题" min-width="220">
          <template #default="{ row }">
            <el-input v-model="row.title" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="层级" width="90">
          <template #default="{ row }">
            <el-input-number v-model="row.level" :min="1" :max="6" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column label="印刷页" width="100">
          <template #default="{ row }">
            <el-input-number
              v-model="row.print_page"
              :min="1"
              size="small"
              controls-position="right"
            />
          </template>
        </el-table-column>
        <el-table-column label="PDF起" width="100">
          <template #default="{ row }">
            <el-input-number
              v-model="row.pdf_page_start"
              :min="1"
              size="small"
              controls-position="right"
            />
          </template>
        </el-table-column>
        <el-table-column label="PDF止" width="100">
          <template #default="{ row }">
            <el-input-number
              v-model="row.pdf_page_end"
              :min="1"
              size="small"
              controls-position="right"
            />
          </template>
        </el-table-column>
        <el-table-column label="锚点" width="70">
          <template #default="{ row }">
            <el-tag v-if="row.anchor_matched" size="small" type="success">是</el-tag>
            <span v-else class="muted">否</span>
          </template>
        </el-table-column>
        <el-table-column label="" width="70">
          <template #default="{ $index }">
            <el-button link type="danger" size="small" @click="tocEntries.splice($index, 1)">删</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="toc-actions-bar">
        <el-button size="small" @click="addTocEntry">加一行</el-button>
        <el-button size="small" :loading="tocSaving" :disabled="!tocEntries.length" @click="onTocSave">
          保存草稿
        </el-button>
      </div>

      <template #footer>
        <el-button @click="tocVisible = false">关闭</el-button>
        <el-button
          type="primary"
          :loading="tocApplying"
          :disabled="!tocEntries.length"
          @click="onTocApply"
        >
          确认并应用划章
        </el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="figureNoticeVisible"
      title="教材图文结合：适用场景与已知局限"
      width="560px"
      append-to-body
      :close-on-click-modal="false"
      @closed="dismissFigureNotice"
    >
      <div class="figure-notice">
        <p class="figure-notice-lead">
          学习正文现已按 Vision 解析结果（对象说明、教学点、图意摘要）匹配语境贴图。本公告仅在本次更新后弹出一次。
        </p>
        <div class="figure-notice-block ok">
          <div class="figure-notice-h">较适用的区域</div>
          <ul>
            <li>已完成抽图与 Vision 标注，且有清晰「图 X-Y」题注的教材。</li>
            <li>结构分明的理工/技术章节（工具链、JVM、OSI、分层架构、算法示意等）。</li>
            <li>正文用「下图 / 如图所示 / 承接前文图 X-Y」明确指向某一图意时。</li>
          </ul>
        </div>
        <div class="figure-notice-block warn">
          <div class="figure-notice-h">可能仍会出现的问题</div>
          <ul>
            <li>Vision/OCR 偶发错标，会导致选图偏离语境。</li>
            <li>同章多张相近主题图时，可能贴到「相关但不精确」的图。</li>
            <li>缺少可匹配插图时可能暂时留空，避免乱贴；旧文需重生成才会更新贴图。</li>
          </ul>
        </div>
        <p class="figure-notice-tip">建议先确认 Vision 队列完成后再生成图文教程。</p>
      </div>
      <template #footer>
        <el-button type="primary" @click="figureNoticeVisible = false">知道了</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  ArrowDown,
  CircleCheckFilled,
  Collection,
  Connection,
  Loading,
  Search,
  Share,
  Upload,
} from '@element-plus/icons-vue'
import {
  ApiError,
  analyzeToc,
  applyToc,
  calibrateToc,
  confirmChapterSplit,
  confirmImagesExtract,
  deleteBook,
  getTocDraft,
  listBooks,
  restructureBook,
  saveTocDraft,
  updateBook,
  uploadBook,
  type Book,
  type ChapterSplitMode,
  type DuplicatePayload,
  type TocAnchor,
  type TocEntry,
} from '../api/books'
import { BOOK_CATEGORIES } from '../constants/bookCategories'
import { startExtract } from '../api/graph'
import {
  getLatestBookTask,
  getTask,
  isTerminalStatus,
  listTasks,
  startParse,
} from '../api/tasks'

interface UploadItem {
  key: string
  file: File
  title: string
}

const router = useRouter()
const route = useRoute()

const loading = ref(false)

const FIGURE_NOTICE_VERSION = '2026-12-02-figure-binding-v1'
const FIGURE_NOTICE_KEY = 'bookgraph.figure_binding_notice_seen'
const figureNoticeVisible = ref(false)

function dismissFigureNotice() {
  try {
    localStorage.setItem(FIGURE_NOTICE_KEY, FIGURE_NOTICE_VERSION)
  } catch {
    /* ignore */
  }
  figureNoticeVisible.value = false
}
const books = ref<Book[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const query = ref('')
const category = ref('')
const bookCategories = [...BOOK_CATEGORIES]
const parseFilter = ref<string | null>(null)
const parsingIds = ref<Set<string>>(new Set())
const extractingIds = ref<Set<string>>(new Set())
const restructuringIds = ref<Set<string>>(new Set())
const pollTimers = new Map<string, number>()
const taskSuccessRate = ref('—')

const tocVisible = ref(false)
const tocBook = ref<Book | null>(null)
const tocPages = ref('5-12')
const tocEntries = ref<TocEntry[]>([])
const tocAnchors = ref<TocAnchor[]>([])
const tocOffset = ref<number | null>(null)
const tocPrint1PdfPage = ref<number | null>(null)
const tocStatus = ref('')
const tocAnalyzing = ref(false)
const tocCalibrating = ref(false)
const tocSaving = ref(false)
const tocApplying = ref(false)

function bookOverview(row: Book | null | undefined) {
  if (!row) return null
  const meta = (row.knowledge_meta || {}) as Record<string, any>
  const overview = meta.overview
  if (overview && typeof overview === 'object') return overview as {
    summary?: string
    content_scope?: string
    goals?: string
  }
  if (row.overview_summary) return { summary: row.overview_summary }
  return null
}

const uploadVisible = ref(false)
const uploading = ref(false)
const uploadPercent = ref(0)
const uploadItems = ref<UploadItem[]>([])
const uploadCurrentIndex = ref(0)
const uploadCurrentName = ref('')
const uploadDragOver = ref(false)
const uploadFileInput = ref<HTMLInputElement | null>(null)
let uploadDragDepth = 0
const uploadForm = reactive({
  author: '',
  category: '',
  description: '',
  chapter_split_mode: 'toc_guided' as '' | ChapterSplitMode,
})

const detailVisible = ref(false)
const current = ref<Book | null>(null)

const editVisible = ref(false)
const saving = ref(false)
const editId = ref<string | null>(null)
const editForm = reactive({
  title: '',
  author: '',
  category: '',
  description: '',
})

const headerStyle = {
  background: '#f7f9fd',
  color: '#5b6b82',
  fontWeight: '600',
  borderBottom: '1px solid #e2e8f3',
}

const filteredBooks = computed(() => {
  if (!parseFilter.value) return books.value
  return books.value.filter((b) => b.parse_status === parseFilter.value)
})

const metrics = computed(() => {
  const parsed = books.value.filter((b) => b.parse_status === 'PARSED').length
  const graphed = books.value.filter((b) => b.graph_status === 'COMPLETED').length
  return [
    {
      label: '收录书籍',
      value: String(total.value),
      icon: Collection,
      bg: '#ebf1ff',
      color: '#2f6bff',
    },
    {
      label: '已解析完成',
      value: String(parsed),
      icon: CircleCheckFilled,
      bg: '#e8f8ee',
      color: '#16a34a',
    },
    {
      label: '图谱已生成',
      value: String(graphed),
      icon: Share,
      bg: '#eef2ff',
      color: '#4f46e5',
    },
    {
      label: '任务成功率',
      value: taskSuccessRate.value,
      icon: Connection,
      bg: '#ecfeff',
      color: '#0891b2',
    },
  ]
})

function coverInitial(title: string) {
  return (title || 'B').trim().slice(0, 1).toUpperCase()
}

function coverStyle(title: string) {
  const hues = [210, 222, 198, 236, 185]
  const h = hues[(title || '').length % hues.length]
  return {
    background: `linear-gradient(160deg, hsl(${h} 78% 52%), hsl(${h + 18} 72% 38%))`,
  }
}

function parseLabel(status: string) {
  const map: Record<string, string> = {
    PARSED: '解析完成',
    PARSING: '解析中',
    PENDING: '待解析',
    FAILED: '解析失败',
  }
  return map[status] || status
}

function parsePill(status: string) {
  if (status === 'PARSED') return 'ok'
  if (status === 'PARSING') return 'run'
  if (status === 'FAILED') return 'fail'
  return 'wait'
}

function isBusy(row: Book) {
  return row.parse_status === 'PARSING' || parsingIds.value.has(row.id)
}

function markBusy(set: Set<string>, id: string, on: boolean) {
  const next = new Set(set)
  if (on) next.add(id)
  else next.delete(id)
  return next
}

function formatTime(value?: string) {
  if (!value) return '—'
  const d = new Date(value)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function formatSize(bytes?: number | null) {
  if (!bytes && bytes !== 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

async function loadTaskStats() {
  try {
    const tasks = await listTasks(50)
    const terminal = tasks.filter((t) => isTerminalStatus(t.status))
    if (!terminal.length) {
      taskSuccessRate.value = '—'
      return
    }
    const ok = terminal.filter((t) => t.status === 'COMPLETED' || t.status === 'PARSED').length
    taskSuccessRate.value = `${Math.round((ok / terminal.length) * 100)}%`
  } catch {
    taskSuccessRate.value = '—'
  }
}

async function loadBooks() {
  loading.value = true
  try {
    const data = await listBooks({
      page: page.value,
      page_size: pageSize,
      q: query.value || undefined,
      category: category.value || undefined,
    })
    books.value = data.items
    total.value = data.total
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载失败')
  } finally {
    loading.value = false
  }
}

function onPageChange(p: number) {
  page.value = p
  loadBooks()
}

function openUpload() {
  uploadItems.value = []
  uploadPercent.value = 0
  uploadCurrentIndex.value = 0
  uploadCurrentName.value = ''
  uploadDragOver.value = false
  uploadDragDepth = 0
  uploadForm.author = ''
  uploadForm.category = ''
  uploadForm.description = ''
  uploadForm.chapter_split_mode = 'toc_guided'
  uploadVisible.value = true
}

function chapterSplitMode(row: Book | null | undefined): ChapterSplitMode | null {
  const mode = (row?.knowledge_meta as Record<string, unknown> | null | undefined)
    ?.chapter_split_mode
  if (mode === 'heading' || mode === 'toc_guided') return mode
  return null
}

function chapterSplitLabel(row: Book | null | undefined): string {
  const mode = chapterSplitMode(row)
  if (mode === 'toc_guided') return '目录引导'
  if (mode === 'heading') return '版面标题'
  return '—'
}

function needsTocGuide(row: Book | null | undefined): boolean {
  if (chapterSplitMode(row) !== 'toc_guided') return false
  const toc = (row?.knowledge_meta as Record<string, unknown> | null | undefined)?.toc_guide
  const status =
    toc && typeof toc === 'object' && toc !== null
      ? String((toc as { status?: string }).status || '')
      : ''
  return status !== 'applied'
}

function isChapterConfirmed(row: Book | null | undefined): boolean {
  const meta = (row?.knowledge_meta as Record<string, unknown> | null | undefined) || {}
  return meta.chapter_split_confirmed === true
}

function isImagesConfirmed(row: Book | null | undefined): boolean {
  const meta = (row?.knowledge_meta as Record<string, unknown> | null | undefined) || {}
  return meta.images_extract_confirmed === true
}

function needsImagesConfirm(row: Book | null | undefined): boolean {
  if (!row) return false
  if (!isChapterConfirmed(row)) return false
  if (row.parse_status !== 'PARSED') return false
  return !isImagesConfirmed(row)
}

const confirmingImagesId = ref<string | null>(null)

function titleFromFilename(name: string) {
  return name.replace(/\.(pdf|epub)$/i, '')
}

function triggerUploadPicker() {
  if (uploading.value) return
  uploadFileInput.value?.click()
}

function addUploadFiles(fileList: File[]) {
  const files = fileList.filter((f) => /\.(pdf|epub)$/i.test(f.name))
  if (!files.length) {
    ElMessage.warning('请选择 PDF 或 EPUB 文件')
    return
  }
  const existingKeys = new Set(
    uploadItems.value.map((i) => `${i.file.name}:${i.file.size}:${i.file.lastModified}`),
  )
  const additions: UploadItem[] = []
  for (const file of files) {
    const key = `${file.name}:${file.size}:${file.lastModified}`
    if (existingKeys.has(key)) continue
    additions.push({ key, file, title: titleFromFilename(file.name) })
  }
  if (!additions.length) {
    ElMessage.info('所选文件已在列表中')
    return
  }
  uploadItems.value = [...uploadItems.value, ...additions]
}

function onFileChange(evt: Event) {
  const input = evt.target as HTMLInputElement
  addUploadFiles(Array.from(input.files || []))
  input.value = ''
}

function onUploadDragEnter() {
  if (uploading.value) return
  uploadDragDepth += 1
  uploadDragOver.value = true
}

function onUploadDragOver() {
  if (uploading.value) return
  uploadDragOver.value = true
}

function onUploadDragLeave() {
  uploadDragDepth = Math.max(0, uploadDragDepth - 1)
  if (uploadDragDepth === 0) uploadDragOver.value = false
}

function onUploadDrop(evt: DragEvent) {
  uploadDragDepth = 0
  uploadDragOver.value = false
  if (uploading.value) return
  const files = Array.from(evt.dataTransfer?.files || [])
  addUploadFiles(files)
}

function removeUploadItem(idx: number) {
  uploadItems.value = uploadItems.value.filter((_, i) => i !== idx)
}

async function uploadOne(
  item: UploadItem,
  forceCreate: boolean,
): Promise<'ok' | 'skip'> {
  const trackAutoParse = (book: {
    id: string
    auto_parse_task?: { id?: string; skipped?: boolean; reason?: string } | null
  }) => {
    const task = book.auto_parse_task
    if (task?.skipped) return
    if (task?.id) {
      parsingIds.value = markBusy(parsingIds.value, book.id, true)
      watchTask(book.id, task.id, 'parse', { quiet: true })
    }
  }

  const splitMode = uploadForm.chapter_split_mode
  if (splitMode !== 'heading' && splitMode !== 'toc_guided') {
    throw new Error('请选择划章方式')
  }
  try {
    const book = await uploadBook({
      file: item.file,
      title: item.title.trim(),
      author: uploadForm.author.trim() || undefined,
      category: uploadForm.category.trim() || undefined,
      description: uploadForm.description.trim() || undefined,
      force_create: forceCreate,
      chapter_split_mode: splitMode,
      onProgress: (p) => {
        uploadPercent.value = p
      },
    })
    trackAutoParse(book)
    return { status: 'ok' as const, book }
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      const payload = err.data as DuplicatePayload
      try {
        await ElMessageBox.confirm(
          `《${item.title}》检测到相同文件已存在（${payload?.filename || '未知文件'}）。是否仍创建新的书籍记录？`,
          '重复文件',
          { type: 'warning', confirmButtonText: '仍要创建', cancelButtonText: '跳过' },
        )
        const book = await uploadBook({
          file: item.file,
          title: item.title.trim(),
          author: uploadForm.author.trim() || undefined,
          category: uploadForm.category.trim() || undefined,
          description: uploadForm.description.trim() || undefined,
          force_create: true,
          chapter_split_mode: splitMode,
          onProgress: (p) => {
            uploadPercent.value = p
          },
        })
        trackAutoParse(book)
        return { status: 'ok' as const, book }
      } catch {
        return { status: 'skip' as const }
      }
    }
    throw err
  }
}

async function submitUpload() {
  if (!uploadItems.value.length) {
    ElMessage.warning('请选择 PDF 或 EPUB 文件')
    return
  }
  if (uploadForm.chapter_split_mode !== 'heading' && uploadForm.chapter_split_mode !== 'toc_guided') {
    ElMessage.warning('请选择划章方式')
    return
  }
  const blank = uploadItems.value.find((i) => !i.title.trim())
  if (blank) {
    ElMessage.warning(`请填写书名：${blank.file.name}`)
    return
  }
  uploading.value = true
  let okCount = 0
  let skipCount = 0
  let lastBook: Book | null = null
  const tocFirst = uploadForm.chapter_split_mode === 'toc_guided'
  try {
    for (let i = 0; i < uploadItems.value.length; i += 1) {
      const item = uploadItems.value[i]
      uploadCurrentIndex.value = i + 1
      uploadCurrentName.value = item.title.trim()
      uploadPercent.value = 0
      const result = await uploadOne(item, false)
      if (result.status === 'ok') {
        okCount += 1
        lastBook = result.book
      } else {
        skipCount += 1
      }
    }
    if (okCount > 0) {
      ElMessage.success(
        tocFirst
          ? skipCount > 0
            ? `成功上传 ${okCount} 本；请完成「目录引导划章」后再解析。跳过 ${skipCount} 本`
            : `成功上传 ${okCount} 本；请完成「目录引导划章」，确认后才会开始解析`
          : skipCount > 0
            ? `成功上传 ${okCount} 本；请先点「确认章节」再解析。跳过 ${skipCount} 本`
            : `成功上传 ${okCount} 本；请先点「确认章节」，确认后才会开始解析`,
      )
      uploadVisible.value = false
      page.value = 1
      await loadBooks()
      await loadTaskStats()
      if (tocFirst && lastBook) {
        const fresh = books.value.find((b) => b.id === lastBook!.id) || lastBook
        await openTocGuide(fresh)
      }
    } else {
      ElMessage.warning('没有新书籍被创建')
    }
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '上传失败')
  } finally {
    uploading.value = false
    uploadPercent.value = 0
    uploadCurrentName.value = ''
  }
}

function openDetail(row: Book) {
  current.value = row
  detailVisible.value = true
}

function openGraph(row: Book) {
  router.push({ path: '/graph', query: { bookId: row.id } })
}

async function openReader(row: Book) {
  if (row.parse_status !== 'PARSED') {
    try {
      await ElMessageBox.confirm(
        '该书尚未解析完成，阅读页可能为空。仍要打开吗？',
        '提示',
        { type: 'warning', confirmButtonText: '仍要打开', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  router.push({ name: 'reader-book', params: { bookId: row.id } })
}

function openEdit(row: Book) {
  editId.value = row.id
  editForm.title = row.title
  editForm.author = row.author || ''
  editForm.category = row.category || ''
  editForm.description = row.description || ''
  editVisible.value = true
}

async function submitEdit() {
  if (!editId.value || !editForm.title.trim()) {
    ElMessage.warning('书名不能为空')
    return
  }
  saving.value = true
  try {
    await updateBook(editId.value, {
      title: editForm.title.trim(),
      author: editForm.author.trim() || null,
      category: editForm.category.trim() || null,
      description: editForm.description.trim() || null,
    })
    ElMessage.success('已保存')
    editVisible.value = false
    await loadBooks()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function onDelete(row: Book) {
  try {
    await ElMessageBox.confirm(`确认删除《${row.title}》？此操作为软删除。`, '删除确认', {
      type: 'warning',
    })
    await deleteBook(row.id)
    ElMessage.success('已删除')
    await loadBooks()
  } catch (err) {
    if (err === 'cancel' || err === 'close') return
    ElMessage.error(err instanceof Error ? err.message : '删除失败')
  }
}

function clearPoll(bookId: string) {
  const timer = pollTimers.get(bookId)
  if (timer) {
    window.clearInterval(timer)
    pollTimers.delete(bookId)
  }
}

function watchTask(
  bookId: string,
  taskId: string,
  kind: 'parse' | 'extract' = 'parse',
  options: { quiet?: boolean } = {},
) {
  const quiet = Boolean(options.quiet)
  clearPoll(bookId)
  const timer = window.setInterval(async () => {
    try {
      const task = await getTask(taskId)
      if (isTerminalStatus(task.status)) {
        clearPoll(bookId)
        if (kind === 'parse') {
          parsingIds.value = markBusy(parsingIds.value, bookId, false)
        } else {
          extractingIds.value = markBusy(extractingIds.value, bookId, false)
        }
        const label = kind === 'parse' ? '解析' : '知识抽取'
        const ok =
          task.status !== 'FAILED' && task.status !== 'CANCELLED'
        if (!quiet) {
          if (task.status === 'FAILED') {
            ElMessage.error(task.error_message || `${label}失败`)
          } else if (task.status === 'CANCELLED') {
            ElMessage.warning(`${label}已取消`)
          } else {
            ElMessage.success(`${label}完成`)
          }
        }
        await loadBooks()
        await loadTaskStats()
        // Parse success → backend auto-queues extract; follow that task if present
        if (kind === 'parse' && ok) {
          try {
            const latest = await getLatestBookTask(bookId, 'EXTRACT_GRAPH')
            if (
              latest?.id &&
              (latest.status === 'PENDING' || latest.status === 'EXTRACTING')
            ) {
              extractingIds.value = markBusy(extractingIds.value, bookId, true)
              watchTask(bookId, latest.id, 'extract', { quiet: true })
            }
          } catch {
            /* ignore follow-up */
          }
        }
      }
    } catch {
      clearPoll(bookId)
      if (kind === 'parse') parsingIds.value = markBusy(parsingIds.value, bookId, false)
      else extractingIds.value = markBusy(extractingIds.value, bookId, false)
    }
  }, 2000)
  pollTimers.set(bookId, timer)
}

async function onExtract(row: Book) {
  extractingIds.value = markBusy(extractingIds.value, row.id, true)
  try {
    const task = await startExtract(row.id)
    ElMessage.success(`已发起知识抽取（${task.status}）`)
    await loadBooks()
    watchTask(row.id, task.id, 'extract')
  } catch (err) {
    extractingIds.value = markBusy(extractingIds.value, row.id, false)
    if (err instanceof ApiError && err.code === 409 && err.data && typeof err.data === 'object') {
      const existing = err.data as { id?: string }
      if (existing.id) {
        ElMessage.warning('已有进行中的抽取任务，开始跟踪进度')
        watchTask(row.id, existing.id, 'extract')
        extractingIds.value = markBusy(extractingIds.value, row.id, true)
        return
      }
    }
    ElMessage.error(err instanceof Error ? err.message : '发起抽取失败')
  }
}

async function onParse(row: Book, parseMode: 'code_preserve' | 'default' = 'code_preserve') {
  const modeLabel =
    parseMode === 'code_preserve'
      ? '代码保真（可用档位 + fence→CODE，供教程还原示例）'
      : '快速（flash）'
  try {
    await ElMessageBox.confirm(
      `将对《${row.title}》发起解析：${modeLabel}。是否继续？`,
      '解析书籍',
      { type: 'info', confirmButtonText: '开始', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  parsingIds.value = markBusy(parsingIds.value, row.id, true)
  try {
    const payload =
      parseMode === 'code_preserve'
        ? { parse_mode: 'code_preserve' }
        : { parse_mode: 'default', tier: 'flash', ocr_mode: 'txt' }
    const task = await startParse(row.id, payload)
    ElMessage.success(`已发起${modeLabel}解析（${task.status}）`)
    await loadBooks()
    watchTask(row.id, task.id, 'parse')
  } catch (err) {
    parsingIds.value = markBusy(parsingIds.value, row.id, false)
    if (err instanceof ApiError && err.code === 409 && err.data && typeof err.data === 'object') {
      const existing = err.data as { id?: string }
      if (existing.id) {
        ElMessage.warning('已有进行中的解析任务，开始跟踪进度')
        watchTask(row.id, existing.id, 'parse')
        parsingIds.value = markBusy(parsingIds.value, row.id, true)
        return
      }
    }
    ElMessage.error(err instanceof Error ? err.message : '发起解析失败')
  }
}

function applyTocDraftLocal(draft: {
  toc_pdf_pages?: string | null
  entries?: TocEntry[]
  offset?: number | null
  anchors?: TocAnchor[]
  status?: string
}) {
  if (draft.toc_pdf_pages) tocPages.value = draft.toc_pdf_pages
  tocEntries.value = (draft.entries || []).map((e) => ({
    title: e.title,
    level: e.level ?? 2,
    print_page: e.print_page ?? undefined,
    pdf_page_start: e.pdf_page_start ?? undefined,
    pdf_page_end: e.pdf_page_end ?? undefined,
    anchor_matched: !!e.anchor_matched,
  }))
  tocOffset.value = draft.offset ?? null
  tocPrint1PdfPage.value =
    draft.offset != null && Number.isFinite(Number(draft.offset))
      ? Math.max(1, 1 + Number(draft.offset))
      : tocPrint1PdfPage.value
  tocAnchors.value = draft.anchors || []
  tocStatus.value = draft.status || 'draft'
}

async function openTocGuide(row: Book) {
  tocBook.value = row
  tocVisible.value = true
  tocPages.value = '5-12'
  tocEntries.value = []
  tocAnchors.value = []
  tocOffset.value = null
  tocPrint1PdfPage.value = null
  tocStatus.value = ''
  try {
    const draft = await getTocDraft(row.id)
    if (draft.entries?.length) applyTocDraftLocal(draft)
  } catch {
    /* empty draft ok */
  }
}

async function onConfirmImages(row: Book) {
  try {
    await ElMessageBox.confirm(
      `确认《${row.title}》抽图结果可用后，将启动 Vision 图义理解。可先到「Vision 队列」废掉无关图。`,
      '确认抽图并启动 Vision',
      {
        type: 'info',
        confirmButtonText: '确认并启动 Vision',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }
  confirmingImagesId.value = row.id
  try {
    const out = await confirmImagesExtract(row.id, { tier: 'batch' })
    const vision = out.vision || {}
    if (vision.celery_task_id) {
      ElMessage.success(`已确认抽图，Vision 已入队（${String(vision.celery_task_id).slice(0, 8)}）`)
    } else if (vision.skipped) {
      ElMessage.warning(`已确认抽图，但 Vision 未启动：${vision.reason || 'skipped'}`)
    } else {
      ElMessage.success('已确认抽图')
    }
    await loadBooks()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '确认抽图失败')
  } finally {
    confirmingImagesId.value = null
  }
}

async function onConfirmChapters(row: Book) {
  if (chapterSplitMode(row) === 'toc_guided' || needsTocGuide(row)) {
    await openTocGuide(row)
    return
  }
  try {
    await ElMessageBox.confirm(
      `确认《${row.title}》将按版面标题建树，并开始解析→抽取→重构？`,
      '确认章节',
      { type: 'info', confirmButtonText: '确认并解析', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await confirmChapterSplit(row.id)
    const task = await startParse(row.id, { parse_mode: 'code_preserve' })
    parsingIds.value = markBusy(parsingIds.value, row.id, true)
    watchTask(row.id, task.id, 'parse', { quiet: false })
    ElMessage.success('已确认章节，解析已排队')
    await loadBooks()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '确认失败')
  }
}

function onTocClosed() {
  tocBook.value = null
}

function addTocEntry() {
  tocEntries.value.push({
    title: '',
    level: 2,
    print_page: undefined,
    pdf_page_start: undefined,
    pdf_page_end: undefined,
    anchor_matched: false,
  })
}

async function onTocAnalyze() {
  if (!tocBook.value) return
  const pagesSpec = tocPages.value.trim() || 'auto'
  tocAnalyzing.value = true
  try {
    const draft = await analyzeToc(tocBook.value.id, pagesSpec)
    applyTocDraftLocal(draft)
    if (tocPrint1PdfPage.value != null && tocPrint1PdfPage.value >= 1) {
      const offset = Number(tocPrint1PdfPage.value) - 1
      tocOffset.value = offset
      assignRangesFromOffset(offset)
    }
    const withStart = tocEntries.value.filter((e) => e.pdf_page_start != null).length
    const src = String((draft.meta as any)?.toc_source || '')
    const srcHint =
      src === 'body_patterns'
        ? '来源：正文标题扫描'
        : src === 'pdf_outline'
          ? '来源：PDF 书签'
          : src.startsWith('ocr')
            ? '来源：目录 OCR'
            : ''
    ElMessage.success(
      `已提取 ${tocEntries.value.length} 条（${withStart} 条有 PDF 起页）${srcHint ? ' · ' + srcHint : ''}。`,
    )
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '目录分析失败')
  } finally {
    tocAnalyzing.value = false
  }
}

function assignRangesFromOffset(offset: number) {
  const metaMax = Number((tocBook.value as any)?.page_count || 0)
  const fromPrint = tocEntries.value
    .filter((e) => e.print_page != null)
    .map((e) => Number(e.print_page) + offset)
  const maxPage = Math.max(
    1,
    metaMax,
    ...fromPrint,
    ...tocEntries.value.map((e) => Number(e.pdf_page_start || 0)),
  )

  // Prefer print+offset; keep existing PDF起 (ebook outline) when no print page.
  const next = tocEntries.value.map((e) => {
    let start: number | null = null
    let printPage = e.print_page ?? null
    if (e.print_page != null) {
      start = Math.max(1, Number(e.print_page) + offset)
    } else if (e.pdf_page_start != null) {
      start = Math.max(1, Number(e.pdf_page_start))
      if (printPage == null && offset >= 0) {
        const inferred = start - offset
        printPage = inferred >= 1 ? inferred : null
      }
    }
    return {
      ...e,
      print_page: printPage,
      pdf_page_start: start,
      pdf_page_end: null as number | null,
    }
  })
  // backfill missing starts (front-matter) from following entry
  for (let i = next.length - 1; i >= 0; i--) {
    if (next[i].pdf_page_start != null) continue
    for (let j = i + 1; j < next.length; j++) {
      if (next[j].pdf_page_start != null) {
        next[i].pdf_page_start = next[j].pdf_page_start
        break
      }
    }
  }
  for (let i = 0; i < next.length; i++) {
    const cur = next[i]
    if (cur.pdf_page_start == null) continue
    let end = maxPage
    for (let j = i + 1; j < next.length; j++) {
      const nxt = next[j]
      if (nxt.pdf_page_start == null) continue
      if ((nxt.level ?? 2) <= (cur.level ?? 2)) {
        end = Math.max(Number(cur.pdf_page_start), Number(nxt.pdf_page_start) - 1)
        break
      }
    }
    cur.pdf_page_end = end
  }
  tocEntries.value = next
}

function onApplyManualOffset() {
  if (tocPrint1PdfPage.value == null || tocPrint1PdfPage.value < 1) {
    ElMessage.warning('请填写印刷第 1 页对应的 PDF 页码')
    return
  }
  const offset = Number(tocPrint1PdfPage.value) - 1
  tocOffset.value = offset
  assignRangesFromOffset(offset)
  tocStatus.value = 'calibrated'
  ElMessage.success(`已按「印刷1页 = PDF ${tocPrint1PdfPage.value}」推算（offset=${offset}）`)
}

async function onTocCalibrate() {
  if (!tocBook.value) return
  tocCalibrating.value = true
  try {
    await saveTocDraft(tocBook.value.id, {
      toc_pdf_pages: tocPages.value.trim(),
      entries: tocEntries.value,
      offset: tocOffset.value,
    })
    const draft = await calibrateToc(tocBook.value.id)
    applyTocDraftLocal(draft)
    ElMessage.success(
      `偏移测算完成：offset=${draft.offset ?? '—'}，锚点 ${draft.anchors?.length || 0}`,
    )
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '偏移测算失败')
  } finally {
    tocCalibrating.value = false
  }
}

async function onTocSave() {
  if (!tocBook.value) return
  tocSaving.value = true
  try {
    const draft = await saveTocDraft(tocBook.value.id, {
      toc_pdf_pages: tocPages.value.trim(),
      entries: tocEntries.value,
      offset: tocOffset.value,
      status: (tocStatus.value as 'draft' | 'calibrated' | 'applied') || 'draft',
    })
    applyTocDraftLocal(draft)
    ElMessage.success('草稿已保存')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '保存失败')
  } finally {
    tocSaving.value = false
  }
}

async function onTocApply() {
  if (!tocBook.value) return
  let selectedProfile: 'code' | 'normal' | null = null
  try {
    await ElMessageBox.confirm(
      `将按当前目录条目重建《${tocBook.value.title}》的章节树，并自动执行后续流程。请选择解析方式：`,
      '确认章节并继续',
      {
        type: 'warning',
        distinguishCancelAndClose: true,
        confirmButtonText: '代码解析',
        cancelButtonText: '普通解析',
      },
    )
    // confirm -> 代码解析; cancel -> 普通解析
    selectedProfile = 'code'
  } catch (err) {
    if (err === 'cancel') {
      selectedProfile = 'normal'
    } else {
      return
    }
  }
  if (!selectedProfile) return
  tocApplying.value = true
  try {
    const bookId = tocBook.value.id
    await saveTocDraft(bookId, {
      toc_pdf_pages: tocPages.value.trim(),
      entries: tocEntries.value,
      offset: tocOffset.value,
    })
    const result = await applyToc(bookId, {
      parse_profile: selectedProfile,
    })
    await confirmChapterSplit(bookId)
    tocStatus.value = 'applied'
    if (result.parse_queued && result.parse_task?.id) {
      parsingIds.value = markBusy(parsingIds.value, bookId, true)
      watchTask(bookId, result.parse_task.id, 'parse', { quiet: true })
      ElMessage.success(
        `已确认章节：${result.chapters} 章；已排队${selectedProfile === 'code' ? '代码解析' : '普通解析'}。`,
      )
    } else {
      ElMessage.success(
        `已确认章节：${result.chapters} 章，重挂 ${result.reassigned_blocks} 个块。`,
      )
    }
    tocVisible.value = false
    await loadBooks()
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '划章失败')
  } finally {
    tocApplying.value = false
  }
}

async function onRestructure(row: Book) {
  try {
    await ElMessageBox.confirm(
      `将对《${row.title}》执行体系重构（重建目录 → 摘要 → 书级总览）。是否继续？`,
      '体系重构',
      { type: 'info', confirmButtonText: '开始', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  restructuringIds.value = markBusy(restructuringIds.value, row.id, true)
  try {
    await restructureBook(row.id, { force: true })
    ElMessage.success('已排队体系重构')
    await loadBooks()
  } catch (err) {
    restructuringIds.value = markBusy(restructuringIds.value, row.id, false)
    ElMessage.error(err instanceof Error ? err.message : '体系重构发起失败')
  }
}

watch(
  () => route.query.q,
  (q) => {
    if (typeof q === 'string') {
      query.value = q
      loadBooks()
    }
  },
)

onMounted(async () => {
  if (typeof route.query.q === 'string') query.value = route.query.q
  await Promise.all([loadBooks(), loadTaskStats()])
  try {
    if (localStorage.getItem(FIGURE_NOTICE_KEY) !== FIGURE_NOTICE_VERSION) {
      window.setTimeout(() => {
        figureNoticeVisible.value = true
      }, 400)
    }
  } catch {
    figureNoticeVisible.value = true
  }
})

onUnmounted(() => {
  for (const timer of pollTimers.values()) window.clearInterval(timer)
  pollTimers.clear()
})
</script>

<style scoped>
.books-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.figure-notice {
  display: flex;
  flex-direction: column;
  gap: 12px;
  font-size: 13.5px;
  line-height: 1.65;
  color: #334155;
}

.figure-notice-lead {
  margin: 0;
}

.figure-notice-block {
  border-radius: 12px;
  padding: 12px 14px;
}

.figure-notice-block.ok {
  border: 1px solid rgba(16, 185, 129, 0.28);
  background: rgba(16, 185, 129, 0.06);
}

.figure-notice-block.warn {
  border: 1px solid rgba(245, 158, 11, 0.32);
  background: rgba(245, 158, 11, 0.07);
}

.figure-notice-h {
  font-weight: 600;
  margin-bottom: 6px;
  color: #0f172a;
}

.figure-notice ul {
  margin: 0;
  padding-left: 1.15rem;
}

.figure-notice li + li {
  margin-top: 4px;
}

.figure-notice-tip {
  margin: 0;
  color: #64748b;
  font-size: 12.5px;
}

.hero {
  display: grid;
  grid-template-columns: 1.2fr 0.8fr;
  gap: 12px;
  padding: 28px 32px;
  overflow: hidden;
  background:
    linear-gradient(120deg, rgba(255, 255, 255, 0.96), rgba(235, 241, 255, 0.9)),
    var(--panel-solid);
}

.hero-kicker {
  font-family: var(--font-display);
  font-size: 28px;
  font-weight: 700;
  color: var(--accent);
  letter-spacing: -0.03em;
}

.hero-title {
  margin: 8px 0 10px;
  font-size: 28px;
  line-height: 1.25;
  font-weight: 700;
  letter-spacing: -0.02em;
}

.hero-desc {
  margin: 0 0 20px;
  color: var(--muted);
  font-size: 14px;
  max-width: 420px;
}

.hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.upload-btn {
  border-radius: 12px;
  padding: 12px 18px;
  font-weight: 650;
}

.batch-btn {
  border-radius: 12px;
  padding: 12px 16px;
  font-weight: 600;
}

.hero-hint {
  margin: 12px 0 0;
  color: var(--muted);
  font-size: 12px;
}

.btn-icon {
  margin-right: 6px;
}

.upload-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
  max-height: 260px;
  overflow: auto;
}

.upload-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 1px solid #e2e8f3;
  border-radius: 10px;
  background: #f8fafc;
}

.upload-item-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  align-items: center;
}

.upload-fname {
  color: var(--muted);
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.upload-progress {
  margin-top: 4px;
}

.upload-progress-label {
  margin-bottom: 6px;
  font-size: 13px;
  color: var(--muted);
}

.hero-art {
  display: flex;
  align-items: center;
  justify-content: center;
}

.art-svg {
  width: min(320px, 100%);
  height: auto;
}

.metrics {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 12px;
}

.metric {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 16px 18px;
}

.metric-icon {
  width: 40px;
  height: 40px;
  border-radius: 12px;
  display: grid;
  place-items: center;
}

.metric-value {
  font-family: var(--font-display);
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.02em;
}

.metric-label {
  margin-top: 2px;
  font-size: 12px;
  color: var(--muted);
}

.list-panel {
  padding: 18px 18px 12px;
}

.list-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.list-title {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
}

.list-desc {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: 13px;
}

.filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}

.books-table {
  width: 100%;
}

.books-table :deep(.el-table__inner-wrapper::before) {
  display: none;
}

.books-table :deep(td.el-table__cell),
.books-table :deep(th.el-table__cell) {
  border-bottom-color: #edf1f7;
}

.cover {
  width: 42px;
  height: 56px;
  border-radius: 8px;
  color: #fff;
  font-size: 16px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 6px 14px rgba(37, 99, 235, 0.25);
}

.ops {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.op {
  border: none;
  background: transparent;
  color: var(--accent);
  font-size: 13px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 6px;
}

.op:hover:not(:disabled) {
  background: var(--accent-soft);
}

.op:disabled {
  color: #94a3b8;
  cursor: not-allowed;
}

.op.more {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.op.accent {
  font-weight: 600;
  background: var(--accent-soft);
}

.muted-dash {
  color: #94a3b8;
}

.dropzone {
  position: relative;
  width: 100%;
  min-height: 132px;
  border: 1.5px dashed rgba(37, 99, 235, 0.35);
  border-radius: 12px;
  background: linear-gradient(180deg, rgba(239, 246, 255, 0.75), rgba(255, 255, 255, 0.95));
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 18px 16px;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, box-shadow 0.15s ease;
}

.dropzone:hover,
.dropzone.is-dragover {
  border-color: #2563eb;
  background: rgba(219, 234, 254, 0.55);
  box-shadow: inset 0 0 0 1px rgba(37, 99, 235, 0.12);
}

.dropzone.is-disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.dropzone-input {
  display: none;
}

.dropzone-icon {
  color: #2563eb;
}

.dropzone-title {
  font-size: 14px;
  font-weight: 600;
  color: #1e3a8a;
}

.dropzone-hint {
  font-size: 12px;
  color: #64748b;
}

.overview-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  line-height: 1.35;
}

.overview-line {
  font-size: 12px;
  color: #334155;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.overview-line.muted {
  color: #64748b;
  -webkit-line-clamp: 1;
}

.status-pill {
  display: inline-flex;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
}

.status-pill.ok {
  background: #dcfce7;
  color: #166534;
}

.status-pill.fail {
  background: #fee2e2;
  color: #991b1b;
}

.status-pill.busy {
  background: #dbeafe;
  color: #1d4ed8;
}

.status-pill.idle {
  background: #f1f5f9;
  color: #64748b;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  word-break: break-all;
}

.toc-guide-needed {
  color: var(--el-color-warning) !important;
  font-weight: 600;
}

.toc-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  width: 100%;
}

.toc-actions-bar {
  margin-top: 10px;
  display: flex;
  gap: 8px;
}

.muted {
  color: var(--muted);
  font-size: 12px;
}

.spin {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 1100px) {
  .hero {
    grid-template-columns: 1fr;
  }

  .metrics {
    grid-template-columns: repeat(2, 1fr);
  }
}

@media (max-width: 640px) {
  .metrics {
    grid-template-columns: 1fr;
  }
}
</style>
