<template>
  <div class="page reader-page">
    <div class="topbar panel-card">
      <div>
        <h1 class="page-title">书籍阅读与解析</h1>
        <p class="page-desc">目录先加载，正文按章分页拉取，避免大书一次全量下发。</p>
      </div>
      <div class="top-actions">
        <el-select
          v-model="selectedBookId"
          filterable
          clearable
          placeholder="选择书籍"
          style="width: 260px"
          @change="onSelectBook"
        >
          <el-option
            v-for="b in bookOptions"
            :key="b.id"
            :label="`${b.title} (${b.parse_status})`"
            :value="b.id"
          />
        </el-select>
        <el-tag v-if="doc" size="small">{{ doc.parse_status }}</el-tag>
        <el-tag v-if="doc" size="small" type="info">{{ doc.total_blocks }} 块</el-tag>
        <el-button v-if="doc?.is_pdf" @click="openPdf()">在 PDF 中查看</el-button>
        <el-button v-if="selectedBookId" @click="openImageGallery">书籍图片</el-button>
      </div>
    </div>

    <el-empty
      v-if="!selectedBookId"
      description="请选择一本书，或从书籍管理页点击「阅读」。"
    />
    <el-empty
      v-else-if="doc && doc.parse_status !== 'PARSED' && doc.total_blocks === 0"
      description="该书尚未解析出可读内容，请先在书籍管理页发起解析。"
    >
      <el-button type="primary" @click="$router.push('/books')">去解析</el-button>
    </el-empty>

    <div v-else v-loading="loading" class="reader-grid">
      <aside class="pane toc-pane">
        <div class="pane-title">目录</div>
        <el-tree
          v-if="treeData.length"
          :data="treeData"
          node-key="id"
          highlight-current
          :current-node-key="currentChapterId || undefined"
          default-expand-all
          :props="{ label: 'title', children: 'children' }"
          @node-click="onChapterClick"
        />
        <el-empty v-else description="暂无目录" :image-size="64" />
      </aside>

      <main ref="readerRef" class="pane reader-pane">
        <div class="pane-title-row">
          <div class="pane-title">{{ currentChapter?.title || doc?.title || '原文' }}</div>
          <div class="pane-title-actions">
            <el-switch
              v-model="formulaOnly"
              size="small"
              inline-prompt
              active-text="仅公式"
              inactive-text="全部"
            />
            <span v-if="currentChapter" class="pane-sub">
              {{ visibleBlocks.length }}/{{ chapterTotal }} 块
            </span>
          </div>
        </div>

        <div v-loading="blocksLoading" class="chapter-body">
          <template v-if="currentChapter">
            <section
              v-if="blockDrivenOverview || currentChapter.summary || (currentChapter.section_summaries || []).length"
              class="summary-panel"
            >
              <div class="summary-panel-title">段落摘要</div>
              <p v-if="blockDrivenOverview" class="chapter-summary">
                {{ blockDrivenOverview }}
              </p>
              <p v-if="currentChapter.summary" class="chapter-summary">
                {{ currentChapter.summary }}
              </p>
              <div
                v-for="sec in currentChapter.section_summaries || []"
                :key="sec.id"
                class="section-summary"
              >
                <div v-if="sec.heading_title" class="section-summary-heading">
                  {{ sec.heading_title }}
                </div>
                <p>{{ sec.summary }}</p>
              </div>
            </section>
            <div v-else class="summary-missing">本章暂无段落摘要（需先回填 summarize）</div>

            <article
              v-for="block in visibleBlocks"
              :id="`block-${block.id}`"
              :key="block.id"
              :data-block-id="block.id"
              class="block"
              :class="[`type-${block.block_type}`, { active: activeBlockId === block.id }]"
              @click="focusBlock(block)"
            >
              <div
                v-if="block.block_type === 'heading'"
                class="block-heading"
                v-html="renderBlockHtml(block)"
              />
              <pre
                v-else-if="block.block_type === 'code'"
                class="block-code"
                v-html="renderBlockHtml(block)"
              />
              <div
                v-else-if="block.block_type === 'formula'"
                class="block-formula-wrap"
              >
                <div class="block-formula-label">公式（Markdown）</div>
                <div
                  v-if="renderFormulaHtml(block)"
                  class="block-formula-render"
                  v-html="renderFormulaHtml(block)"
                />
                <pre class="block-formula-md" v-html="renderFormulaMarkdown(block)" />
              </div>
              <pre
                v-else-if="block.block_type === 'table'"
                class="block-table"
                v-html="renderBlockHtml(block)"
              />
              <div v-else-if="block.block_type === 'image'" class="block-image">
                <img
                  v-if="selectedBookId"
                  class="block-image-img"
                  :src="blockImageSrc(block)"
                  :alt="blockCaption(block) || block.content || '书籍插图'"
                  loading="lazy"
                  @error="onImageError($event)"
                  @click="openBlockImageDetail(block)"
                />
                <div class="block-image-caption">
                  {{ blockCaption(block) || '（图片）' }}
                </div>
                <div v-if="blockVisionSummary(block)" class="block-image-vision">
                  {{ blockVisionSummary(block) }}
                </div>
              </div>
              <p v-else class="block-text" v-html="renderBlockHtml(block)" />
              <div class="block-meta">
                <el-tag size="small" type="info">{{ block.block_type }}</el-tag>
                <span v-if="block.page_number">p.{{ block.page_number }}</span>
                <el-button
                  v-if="doc?.is_pdf && block.page_number"
                  link
                  type="primary"
                  @click.stop="openPdf(block.page_number, block.bbox, block.coord_system)"
                >
                  跳到 PDF
                </el-button>
              </div>
            </article>

            <div v-if="hasMoreBlocks" class="load-more">
              <el-button :loading="blocksLoading" @click="loadMoreBlocks">加载更多</el-button>
            </div>
            <el-empty
              v-else-if="!chapterBlocks.length && !blocksLoading"
              description="本章无块"
            />
          </template>
          <el-empty v-else description="请选择左侧章节" />
        </div>
      </main>

      <aside class="pane structure-pane">
        <div class="pane-title">结构 / 摘要</div>
        <div v-if="currentChapter" class="structure-list">
          <div class="current-chapter">当前章：{{ currentChapter.title }}</div>
          <div v-if="currentChapter.summary" class="side-summary">
            <div class="side-summary-label">章摘要</div>
            <p>{{ currentChapter.summary }}</p>
          </div>
          <div v-if="blockDrivenOverview" class="side-summary">
            <div class="side-summary-label">块驱动概览</div>
            <p>{{ blockDrivenOverview }}</p>
          </div>
          <div
            v-for="sec in currentChapter.section_summaries || []"
            :key="`side-${sec.id}`"
            class="side-summary section"
          >
            <div class="side-summary-label">
              {{ sec.heading_title || '段组摘要' }}
            </div>
            <p>{{ sec.summary }}</p>
          </div>
          <button
            v-for="block in visibleBlocks"
            :key="block.id"
            class="structure-item"
            :class="{ active: activeBlockId === block.id }"
            @click="focusBlock(block)"
          >
            <el-tag size="small">{{ block.block_type }}</el-tag>
            <span class="structure-text">{{ summarize(block.content) }}</span>
          </button>
          <el-empty
            v-if="!chapterBlocks.length && !blocksLoading"
            description="本章无块"
            :image-size="48"
          />
        </div>
        <el-empty v-else description="点击左侧章节" :image-size="64" />
      </aside>
    </div>

    <el-drawer v-model="pdfVisible" title="PDF 对照" size="48%" destroy-on-close>
      <PdfPageViewer
        v-if="pdfVisible && selectedBookId && doc?.is_pdf"
        :url="getBookFileUrl(selectedBookId)"
        :initial-page="pdfPage"
        :highlight-bbox="pdfBbox"
        :coord-system="pdfCoordSystem"
      />
    </el-drawer>

    <el-drawer v-model="imagesVisible" title="书籍图片" size="52%" destroy-on-close>
      <div v-loading="imagesLoading" class="image-gallery">
        <div class="image-search-row">
          <el-input
            v-model="imageSearchQuery"
            clearable
            placeholder="按词义搜图，如：决策树、ROC 曲线、TCP 握手"
            @keyup.enter="runImageSearch"
          />
          <el-button type="primary" :loading="imagesLoading" @click="runImageSearch">搜图</el-button>
          <el-button v-if="imageSearchActive" @click="clearImageSearch">全部</el-button>
        </div>
        <p class="image-gallery-meta">
          <template v-if="imageSearchActive">
            「{{ imageSearchQueryShown }}」命中 {{ imagesTotal }} 张
            <span v-if="imageSearchModes.length" class="muted">· {{ imageSearchModes.join('+') }}</span>
          </template>
          <template v-else>共 {{ imagesTotal }} 张（已加载 {{ imageItems.length }}）</template>
        </p>
        <div v-if="imageItems.length" class="image-gallery-grid">
          <figure
            v-for="item in imageItems"
            :key="item.id"
            class="image-gallery-card"
            role="button"
            tabindex="0"
            @click="openImageDetail(item)"
            @keydown.enter="openImageDetail(item)"
          >
            <img :src="gallerySrc(item)" :alt="item.caption || item.content || item.id" loading="lazy" />
            <figcaption>
              <span v-if="item.page_number">p.{{ item.page_number }}</span>
              <span class="muted">{{ item.caption || item.content || item.id }}</span>
              <span v-if="item.vision_summary" class="vision-snip">{{ item.vision_summary }}</span>
              <el-tag v-if="item.vision_summary" size="small" type="success">已理解</el-tag>
              <el-tag v-else-if="item.vision_skipped" size="small" type="warning">已忽略</el-tag>
              <el-tag v-else size="small" type="info">待批注</el-tag>
            </figcaption>
          </figure>
        </div>
        <el-empty
          v-else-if="!imagesLoading"
          :description="imageSearchActive ? '没有匹配的图，可换关键词或先做视觉批注/索引' : '该书暂无解析出的图片块'"
        />
        <div v-if="!imageSearchActive && imageItems.length < imagesTotal" class="load-more">
          <el-button :loading="imagesLoading" @click="loadMoreImages">加载更多</el-button>
        </div>
      </div>
    </el-drawer>

    <el-dialog
      v-model="imageDetailVisible"
      :title="imageDetail?.caption || '图片含义'"
      width="640px"
      destroy-on-close
    >
      <div v-if="imageDetail" class="image-detail">
        <img :src="gallerySrc(imageDetail)" :alt="imageDetail.caption || ''" class="image-detail-img" />
        <p v-if="imageDetail.page_number" class="muted">页码 p.{{ imageDetail.page_number }}</p>
        <template v-if="imageDetail.vision_skipped || imageDetail.vision?.skipped">
          <el-empty
            description="碎图/过简，已跳过视觉解析"
            :image-size="72"
          />
          <p v-if="imageDetail.vision_skip_reason || imageDetail.vision?.skip_reason" class="muted">
            原因：{{ imageDetail.vision_skip_reason || imageDetail.vision?.skip_reason }}
          </p>
        </template>
        <template v-else-if="imageDetail.vision && !imageDetail.vision.skipped">
          <h4>图意摘要</h4>
          <p>{{ imageDetail.vision.summary || imageDetail.vision_summary || '—' }}</p>
          <h4>教学含义</h4>
          <p>{{ imageDetail.vision.teaching_point || '—' }}</p>
          <h4>实体</h4>
          <p>
            {{
              (imageDetail.vision.entities || [])
                .map((e) => e.name)
                .filter(Boolean)
                .join('、') || '—'
            }}
          </p>
          <h4>关键词</h4>
          <p>{{ (imageDetail.vision.keywords || imageDetail.vision_keywords || []).join('、') || '—' }}</p>
          <p class="muted">
            {{ imageDetail.vision.fig_type || '' }}
            <span v-if="imageDetail.vision.confidence != null">
              · 置信 {{ Number(imageDetail.vision.confidence).toFixed(2) }}
            </span>
            <span v-if="imageDetail.vision.model"> · {{ imageDetail.vision.model }}</span>
          </p>
        </template>
        <el-empty v-else description="尚未视觉批注，可调用 /images/annotate 生成含义" :image-size="72" />
        <div class="image-detail-actions">
          <el-button type="danger" plain :loading="imageDeleting" @click="discardCurrentImage">
            删除废图
          </el-button>
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import katex from 'katex'
import 'katex/dist/katex.min.css'
import { listBooks, type Book } from '../api/books'
import {
  deleteBookImage,
  fetchBlock,
  fetchBlocks,
  fetchBookImages,
  fetchDocument,
  getBlockImageUrl,
  getBookFileUrl,
  searchBookImages,
  type BookImageItem,
  type UnifiedBlock,
  type UnifiedChapter,
  type UnifiedDocument,
} from '../api/document'
import PdfPageViewer from '../components/PdfPageViewer.vue'

const PAGE_SIZE = 100

const route = useRoute()
const router = useRouter()

const loading = ref(false)
const blocksLoading = ref(false)
const bookOptions = ref<Book[]>([])
const selectedBookId = ref<string>('')
const doc = ref<UnifiedDocument | null>(null)
const activeBlockId = ref<string>('')
const highlightQuote = ref('')
const currentChapterId = ref<string>('')
const readerRef = ref<HTMLElement | null>(null)
const pdfVisible = ref(false)
const pdfPage = ref(1)
const pdfBbox = ref<unknown>(null)
const pdfCoordSystem = ref<string | null>(null)
const imagesVisible = ref(false)
const imagesLoading = ref(false)
const imageItems = ref<BookImageItem[]>([])
const imagesTotal = ref(0)
const imagesOffset = ref(0)
const IMAGE_PAGE = 40
const formulaOnly = ref(false)
const imageDetailVisible = ref(false)
const imageDetail = ref<BookImageItem | null>(null)
const imageDeleting = ref(false)
const imageSearchQuery = ref('')
const imageSearchQueryShown = ref('')
const imageSearchActive = ref(false)
const imageSearchModes = ref<string[]>([])

/** Per-chapter lazy cache */
const chapterCache = reactive<
  Record<string, { blocks: UnifiedBlock[]; total: number; offset: number }>
>({})

type TreeNode = { id: string; title: string; children?: TreeNode[] }

function mapTree(chapters: UnifiedChapter[]): TreeNode[] {
  return chapters.map((c) => ({
    id: c.id,
    title: c.block_count ? `${c.title} (${c.block_count})` : c.title,
    children: c.children?.length ? mapTree(c.children) : undefined,
  }))
}

const treeData = computed(() => (doc.value ? mapTree(doc.value.chapters) : []))

function flattenChapters(chapters: UnifiedChapter[]): UnifiedChapter[] {
  const out: UnifiedChapter[] = []
  const walk = (nodes: UnifiedChapter[]) => {
    for (const n of nodes) {
      out.push(n)
      if (n.children?.length) walk(n.children)
    }
  }
  walk(chapters)
  return out
}

const flatChapters = computed(() => (doc.value ? flattenChapters(doc.value.chapters) : []))

const currentChapter = computed(() => {
  if (!currentChapterId.value) return flatChapters.value[0] || null
  return flatChapters.value.find((c) => c.id === currentChapterId.value) || null
})

const chapterBlocks = computed(
  () => (currentChapterId.value && chapterCache[currentChapterId.value]?.blocks) || [],
)
const visibleBlocks = computed(() =>
  formulaOnly.value ? chapterBlocks.value.filter((b) => b.block_type === 'formula') : chapterBlocks.value,
)

const chapterTotal = computed(
  () =>
    (currentChapterId.value && chapterCache[currentChapterId.value]?.total) ||
    currentChapter.value?.block_count ||
    0,
)

const hasMoreBlocks = computed(() => chapterBlocks.value.length < chapterTotal.value)

const blockDrivenOverview = computed(() => {
  const blocks = visibleBlocks.value.length ? visibleBlocks.value : chapterBlocks.value
  if (!blocks.length) return ''
  const heading = blocks.find((b) => b.block_type === 'heading' && (b.content || '').trim())
  const texts = blocks
    .filter((b) => b.block_type !== 'image' && b.block_type !== 'table')
    .map((b) => (b.content || '').replace(/\s+/g, ' ').trim())
    .filter((t) => t.length >= 20)
    .slice(0, 5)
  if (!texts.length) return ''
  const lead = heading?.content?.trim() || currentChapter.value?.title || '本章'
  const body = texts.map((t) => (t.length > 80 ? `${t.slice(0, 80)}…` : t)).join('；')
  return `${lead}：${body}`
})

function summarize(text?: string | null) {
  if (!text) return '（空）'
  return text.length > 48 ? `${text.slice(0, 48)}…` : text
}

function escapeHtml(text: string) {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function renderBlockHtml(block: UnifiedBlock) {
  const raw = block.content || ''
  const escaped = escapeHtml(raw)
  if (!highlightQuote.value || block.id !== activeBlockId.value) return escaped
  const q = highlightQuote.value
  const idx = raw.indexOf(q)
  if (idx < 0) {
    const short = q.slice(0, Math.min(24, q.length))
    const sidx = short ? raw.indexOf(short) : -1
    if (sidx < 0) return escaped
    const before = escapeHtml(raw.slice(0, sidx))
    const mid = escapeHtml(raw.slice(sidx, sidx + short.length))
    const after = escapeHtml(raw.slice(sidx + short.length))
    return `${before}<mark class="quote-mark">${mid}</mark>${after}`
  }
  const before = escapeHtml(raw.slice(0, idx))
  const mid = escapeHtml(raw.slice(idx, idx + q.length))
  const after = escapeHtml(raw.slice(idx + q.length))
  return `${before}<mark class="quote-mark">${mid}</mark>${after}`
}

function renderFormulaMarkdown(block: UnifiedBlock) {
  const raw = (block.content || '').trim()
  if (!raw) return ''
  const normalized =
    raw.startsWith('$$') || raw.startsWith('$')
      ? raw
      : `$$\n${raw}\n$$`
  return escapeHtml(normalized)
}

function renderFormulaHtml(block: UnifiedBlock) {
  const raw = (block.content || '').trim()
  if (!raw) return ''
  let expr = raw
  let displayMode = true
  if (expr.startsWith('$$') && expr.endsWith('$$') && expr.length >= 4) {
    expr = expr.slice(2, -2).trim()
    displayMode = true
  } else if (expr.startsWith('$') && expr.endsWith('$') && expr.length >= 2) {
    expr = expr.slice(1, -1).trim()
    displayMode = false
  }
  try {
    return katex.renderToString(expr || raw, {
      throwOnError: false,
      displayMode,
      strict: 'ignore',
      trust: false,
    })
  } catch {
    return ''
  }
}

async function loadBooks() {
  const data = await listBooks({ page: 1, page_size: 100 })
  bookOptions.value = data.items
}

function parseQueryBbox(): unknown {
  const raw = typeof route.query.bbox === 'string' ? route.query.bbox : ''
  if (!raw) return null
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

async function ensureChapterLoaded(chapterId: string, reset = false) {
  if (!selectedBookId.value || !chapterId) return
  if (!reset && chapterCache[chapterId]?.blocks.length) return

  blocksLoading.value = true
  try {
    const page = await fetchBlocks(selectedBookId.value, {
      chapterId,
      limit: PAGE_SIZE,
      offset: 0,
    })
    chapterCache[chapterId] = {
      blocks: page.blocks,
      total: page.total,
      offset: page.blocks.length,
    }
  } finally {
    blocksLoading.value = false
  }
}

async function loadMoreBlocks() {
  const chapterId = currentChapterId.value
  if (!selectedBookId.value || !chapterId || !hasMoreBlocks.value) return
  const cached = chapterCache[chapterId]
  if (!cached) {
    await ensureChapterLoaded(chapterId, true)
    return
  }

  blocksLoading.value = true
  try {
    const page = await fetchBlocks(selectedBookId.value, {
      chapterId,
      limit: PAGE_SIZE,
      offset: cached.offset,
    })
    const seen = new Set(cached.blocks.map((b) => b.id))
    const merged = [...cached.blocks]
    for (const b of page.blocks) {
      if (!seen.has(b.id)) merged.push(b)
    }
    chapterCache[chapterId] = {
      blocks: merged,
      total: page.total,
      offset: cached.offset + page.blocks.length,
    }
  } finally {
    blocksLoading.value = false
  }
}

async function ensureBlockVisible(block: UnifiedBlock) {
  const chapterId = block.chapter_id || currentChapterId.value
  if (!chapterId || !selectedBookId.value) return

  currentChapterId.value = chapterId
  await ensureChapterLoaded(chapterId)

  let guard = 0
  while (
    !chapterCache[chapterId]?.blocks.some((b) => b.id === block.id) &&
    (chapterCache[chapterId]?.blocks.length || 0) < (chapterCache[chapterId]?.total || 0) &&
    guard < 20
  ) {
    await loadMoreBlocks()
    guard += 1
  }
}

async function applyDeepLink() {
  if (!selectedBookId.value || !doc.value) return

  const blockId = typeof route.query.blockId === 'string' ? route.query.blockId : ''
  const quote = typeof route.query.quote === 'string' ? route.query.quote : ''
  const pageRaw = typeof route.query.page === 'string' ? route.query.page : ''
  const pageNum = pageRaw ? Number(pageRaw) : NaN
  const queryBbox = parseQueryBbox()
  const queryCoord = typeof route.query.coord === 'string' ? route.query.coord : null

  highlightQuote.value = quote

  if (blockId) {
    try {
      let block =
        chapterBlocks.value.find((b) => b.id === blockId) ||
        Object.values(chapterCache)
          .flatMap((c) => c.blocks)
          .find((b) => b.id === blockId)

      if (!block) {
        block = await fetchBlock(selectedBookId.value, blockId)
      }

      await ensureBlockVisible(block)
      await focusBlock(block)
      const page =
        Number.isFinite(pageNum) && pageNum > 0 ? pageNum : block.page_number || undefined
      if (doc.value?.is_pdf && page) {
        openPdf(page, queryBbox ?? block.bbox, queryCoord ?? block.coord_system)
      }
      return
    } catch {
      ElMessage.warning('证据对应的正文块不存在或已变更')
    }
  }

  if (doc.value?.is_pdf && Number.isFinite(pageNum) && pageNum > 0) {
    openPdf(pageNum, queryBbox, queryCoord)
  }
}

async function loadDocument(bookId: string) {
  loading.value = true
  Object.keys(chapterCache).forEach((k) => delete chapterCache[k])
  try {
    doc.value = await fetchDocument(bookId, { includeBlocks: false })
    const first = flatChapters.value[0]
    currentChapterId.value = first?.id || ''
    activeBlockId.value = ''
    if (first?.id) {
      await ensureChapterLoaded(first.id, true)
      activeBlockId.value = chapterCache[first.id]?.blocks[0]?.id || ''
    }
    await nextTick()
    await applyDeepLink()
  } catch (err) {
    doc.value = null
    ElMessage.error(err instanceof Error ? err.message : '加载失败')
  } finally {
    loading.value = false
  }
}

function onSelectBook(id: string | null) {
  if (!id) {
    router.push({ name: 'reader' })
    doc.value = null
    return
  }
  router.push({ name: 'reader-book', params: { bookId: id } })
}

async function onChapterClick(node: TreeNode) {
  currentChapterId.value = node.id
  await ensureChapterLoaded(node.id)
  const first = chapterCache[node.id]?.blocks[0]
  if (first) await focusBlock(first)
  else {
    await nextTick()
    readerRef.value?.scrollTo({ top: 0, behavior: 'smooth' })
  }
}

async function focusBlock(block: UnifiedBlock) {
  activeBlockId.value = block.id
  if (block.chapter_id) currentChapterId.value = block.chapter_id
  await nextTick()
  const el = document.getElementById(`block-${block.id}`)
  el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

function blockCaption(block: UnifiedBlock): string {
  const meta = block.source_metadata || {}
  const caps = meta.captions
  if (Array.isArray(caps)) {
    const parts = caps
      .map((c) => {
        if (typeof c === 'string') return c.trim()
        if (c && typeof c === 'object' && 'content' in c) {
          return String((c as { content?: unknown }).content || '').trim()
        }
        return ''
      })
      .filter(Boolean)
    if (parts.length) return parts.join('；')
  }
  for (const key of ['caption', 'title', 'fig_caption'] as const) {
    const val = meta[key]
    if (typeof val === 'string' && val.trim()) return val.trim()
  }
  const content = (block.content || '').trim()
  if (content && !content.startsWith('[图片]')) return content
  return ''
}

function blockVision(block: UnifiedBlock): BookImageItem['vision'] {
  const vision = block.source_metadata?.vision
  if (vision && typeof vision === 'object') return vision as BookImageItem['vision']
  return null
}

function blockVisionSummary(block: UnifiedBlock): string {
  const vision = blockVision(block)
  const summary = vision?.summary || vision?.teaching_point
  return typeof summary === 'string' ? summary.trim() : ''
}

function blockImageSrc(block: UnifiedBlock): string {
  if (!selectedBookId.value) return ''
  return getBlockImageUrl(selectedBookId.value, block.id, block.image_url)
}

function gallerySrc(item: BookImageItem): string {
  return getBlockImageUrl(item.book_id, item.id, item.image_url)
}

function onImageError(ev: Event) {
  const el = ev.target as HTMLImageElement | null
  if (el) {
    el.style.display = 'none'
  }
}

function openImageDetail(item: BookImageItem) {
  imageDetail.value = item
  imageDetailVisible.value = true
}

async function discardCurrentImage() {
  const item = imageDetail.value
  const bookId = selectedBookId.value
  if (!item?.id || !bookId) return
  try {
    await ElMessageBox.confirm(
      '删除后该图不再参与搜图、embedding、视觉批注与教程创作，确认是废图？',
      '删除废图',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  imageDeleting.value = true
  try {
    await deleteBookImage(bookId, item.id, 'reader_discard')
    imageItems.value = imageItems.value.filter((x) => x.id !== item.id)
    imagesTotal.value = Math.max(0, imagesTotal.value - 1)
    imageDetailVisible.value = false
    imageDetail.value = null
    ElMessage.success('已删除，后续创作不会再用此图')
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '删除失败')
  } finally {
    imageDeleting.value = false
  }
}

function openBlockImageDetail(block: UnifiedBlock) {
  if (!selectedBookId.value) return
  const vision = blockVision(block)
  imageDetail.value = {
    id: block.id,
    book_id: selectedBookId.value,
    page_number: block.page_number,
    content: block.content,
    caption: blockCaption(block) || null,
    image_url: block.image_url || `/api/books/${selectedBookId.value}/images/${block.id}`,
    vision_summary: blockVisionSummary(block) || null,
    vision_keywords: vision?.keywords || [],
    vision,
  }
  imageDetailVisible.value = true
}

async function openImageGallery() {
  if (!selectedBookId.value) return
  imagesVisible.value = true
  imageSearchQuery.value = ''
  imageSearchActive.value = false
  imageSearchModes.value = []
  imageSearchQueryShown.value = ''
  imageItems.value = []
  imagesOffset.value = 0
  imagesTotal.value = 0
  await loadMoreImages()
}

async function loadMoreImages() {
  if (!selectedBookId.value || imagesLoading.value || imageSearchActive.value) return
  imagesLoading.value = true
  try {
    const page = await fetchBookImages(selectedBookId.value, {
      limit: IMAGE_PAGE,
      offset: imagesOffset.value,
    })
    imageItems.value = [...imageItems.value, ...page.items]
    imagesTotal.value = page.total
    imagesOffset.value = imageItems.value.length
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '加载图片失败')
  } finally {
    imagesLoading.value = false
  }
}

async function runImageSearch() {
  if (!selectedBookId.value) return
  const q = imageSearchQuery.value.trim()
  if (!q) {
    await clearImageSearch()
    return
  }
  imagesLoading.value = true
  try {
    const page = await searchBookImages(selectedBookId.value, q, { limit: 40 })
    imageSearchActive.value = true
    imageSearchQueryShown.value = page.query || q
    imageSearchModes.value = page.modes || []
    imageItems.value = page.items
    imagesTotal.value = page.total
    imagesOffset.value = page.items.length
  } catch (err) {
    ElMessage.error(err instanceof Error ? err.message : '搜图失败')
  } finally {
    imagesLoading.value = false
  }
}

async function clearImageSearch() {
  imageSearchQuery.value = ''
  imageSearchActive.value = false
  imageSearchModes.value = []
  imageSearchQueryShown.value = ''
  imageItems.value = []
  imagesOffset.value = 0
  imagesTotal.value = 0
  await loadMoreImages()
}

function openPdf(page?: number | null, bbox?: unknown, coordSystem?: string | null) {
  if (!doc.value?.is_pdf || !selectedBookId.value) return
  pdfPage.value = page || 1
  pdfBbox.value = bbox ?? null
  pdfCoordSystem.value = coordSystem ?? null
  pdfVisible.value = true
}

watch(
  () => route.params.bookId,
  async (val) => {
    const id = typeof val === 'string' ? val : ''
    selectedBookId.value = id
    if (id) await loadDocument(id)
    else doc.value = null
  },
)

watch(
  () => route.query,
  async () => {
    if (doc.value) await applyDeepLink()
  },
)

onMounted(async () => {
  await loadBooks()
  const id = typeof route.params.bookId === 'string' ? route.params.bookId : ''
  selectedBookId.value = id
  if (id) await loadDocument(id)
})
</script>

<style scoped>
.reader-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: calc(100vh - 96px);
}

.topbar {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  padding: 16px 18px;
}

.topbar .page-desc {
  margin-bottom: 0;
}

.top-actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.reader-grid {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 240px 1fr 280px;
  gap: 12px;
}

.pane {
  background: var(--panel-solid);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 12px;
  overflow: auto;
  min-height: 0;
}

.pane-title {
  font-weight: 650;
  margin-bottom: 10px;
}

.pane-title-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 10px;
}

.pane-title-actions {
  display: inline-flex;
  gap: 10px;
  align-items: center;
}

.pane-title-row .pane-title {
  margin-bottom: 0;
}

.pane-sub {
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
}

.chapter-body {
  min-height: 120px;
}

.summary-panel {
  margin-bottom: 14px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid #c7d2fe;
  background: linear-gradient(180deg, #eef2ff 0%, #f8fafc 100%);
}

.summary-panel-title {
  font-size: 12px;
  font-weight: 650;
  letter-spacing: 0.04em;
  color: #4338ca;
  margin-bottom: 8px;
}

.chapter-summary,
.section-summary p,
.side-summary p {
  margin: 0;
  line-height: 1.65;
  color: #1f2937;
  white-space: pre-wrap;
  font-size: 13px;
}

.section-summary {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed #c7d2fe;
}

.section-summary-heading {
  font-size: 12px;
  font-weight: 600;
  color: #3730a3;
  margin-bottom: 4px;
}

.side-summary {
  border: 1px solid #c7d2fe;
  background: #eef2ff;
  border-radius: 8px;
  padding: 8px 10px;
}

.side-summary.section {
  background: #f8fafc;
  border-color: var(--border);
}

.side-summary-label {
  font-size: 11px;
  font-weight: 650;
  color: #4338ca;
  margin-bottom: 4px;
}

.summary-missing {
  margin-bottom: 12px;
  font-size: 12px;
  color: var(--muted);
}

.block {
  padding: 10px 12px;
  border-radius: 8px;
  margin-bottom: 8px;
  border: 1px solid transparent;
  cursor: pointer;
}

.block:hover,
.block.active {
  background: #eff6ff;
  border-color: #bfdbfe;
}

.block-heading {
  font-size: 16px;
  font-weight: 650;
}

.block-text {
  margin: 0;
  white-space: pre-wrap;
  line-height: 1.7;
}

.block-code,
.block-table {
  margin: 0;
  white-space: pre-wrap;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
  background: #f8fafc;
  padding: 8px;
  border-radius: 6px;
}

.block-formula-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.block-formula-label {
  display: inline-flex;
  align-self: flex-start;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: 0.02em;
  color: #3730a3;
  background: #eef2ff;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  padding: 2px 8px;
}

.block-formula-md {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
  line-height: 1.6;
  text-align: left;
  background: #0f172a;
  border: 1px solid #1e293b;
  border-radius: 8px;
  padding: 10px 12px;
  color: #e2e8f0;
}

.block-formula-render {
  padding: 10px 12px;
  border: 1px solid #dbeafe;
  border-radius: 8px;
  background: #ffffff;
  overflow-x: auto;
}

.block-image {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.block-image-img {
  max-width: 100%;
  max-height: 480px;
  object-fit: contain;
  border-radius: 8px;
  background: #f1f5f9;
  border: 1px solid #e2e8f0;
  cursor: zoom-in;
}

.block-image-caption {
  color: var(--muted);
  font-size: 12px;
}

.block-image-vision {
  color: #334155;
  font-size: 13px;
  line-height: 1.45;
  padding: 6px 8px;
  background: #f8fafc;
  border-radius: 6px;
  border: 1px solid #e2e8f0;
}

.image-search-row {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
  align-items: center;
}
.image-search-row .el-input {
  flex: 1;
}
.image-gallery {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.image-gallery-meta {
  margin: 0;
  color: var(--muted);
  font-size: 13px;
}

.image-gallery-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 12px;
}

.image-gallery-card {
  margin: 0;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}

.image-gallery-card img {
  display: block;
  width: 100%;
  height: 140px;
  object-fit: contain;
  background: #f8fafc;
}

.image-gallery-card figcaption {
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.image-gallery-card .muted {
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.image-gallery-card {
  cursor: pointer;
}

.image-gallery-card .vision-snip {
  color: #334155;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  white-space: normal;
}

.image-detail {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.image-detail-img {
  width: 100%;
  max-height: 360px;
  object-fit: contain;
  background: #f8fafc;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
}

.image-detail h4 {
  margin: 8px 0 0;
  font-size: 14px;
}

.image-detail p {
  margin: 0;
  line-height: 1.5;
}

.image-detail .muted {
  color: var(--muted);
  font-size: 12px;
}

.image-detail-actions {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}

.block-meta {
  margin-top: 6px;
  display: flex;
  gap: 8px;
  align-items: center;
  color: var(--muted);
  font-size: 12px;
}

.load-more {
  display: flex;
  justify-content: center;
  padding: 12px 0 4px;
}

.structure-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.current-chapter {
  font-size: 13px;
  color: var(--muted);
  margin-bottom: 4px;
}

.structure-item {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  text-align: left;
  border: 1px solid var(--border);
  background: #fff;
  border-radius: 8px;
  padding: 8px;
  cursor: pointer;
}

.structure-item.active,
.structure-item:hover {
  border-color: #93c5fd;
  background: #eff6ff;
}

.structure-text {
  font-size: 12px;
  color: #374151;
  line-height: 1.4;
}

:deep(mark.quote-mark) {
  background: #fde68a;
  color: inherit;
  padding: 0 2px;
  border-radius: 2px;
}
</style>
