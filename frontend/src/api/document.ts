import { api, type ApiEnvelope } from './client'
import { ApiError } from './books'

export interface UnifiedBlock {
  id: string
  block_type: string
  content?: string | null
  page_number?: number | null
  print_page_number?: number | null
  bbox?: unknown
  coord_system?: string | null
  order_index: number
  source_metadata?: Record<string, unknown>
  chapter_id?: string | null
  /** Relative API path for IMAGE blocks */
  image_url?: string | null
}

export interface BookImageVision {
  fig_type?: string
  summary?: string
  teaching_point?: string
  keywords?: string[]
  entities?: Array<{ name?: string; type?: string }>
  confidence?: number
  model?: string
  annotated_at?: string
  skipped?: boolean
  skip_reason?: string
}

export interface BookImageItem {
  id: string
  book_id: string
  book_title?: string | null
  chapter_id?: string | null
  page_number?: number | null
  content?: string | null
  caption?: string | null
  bbox?: unknown
  image_url: string
  storage_path?: string | null
  available?: boolean
  object_identity?: string | null
  teaching_point?: string | null
  vision_summary?: string | null
  vision_keywords?: string[]
  vision_skipped?: boolean
  vision_skip_reason?: string | null
  vision?: BookImageVision | null
  score?: number
}

export interface UnifiedSectionSummary {
  id: string
  heading_title?: string | null
  summary: string
  order_index: number
  page_start?: number | null
  page_end?: number | null
}

export interface UnifiedChapter {
  id: string
  title: string
  level: number
  order_index: number
  page_start?: number | null
  page_end?: number | null
  parent_id?: string | null
  block_count?: number
  summary?: string | null
  section_summaries?: UnifiedSectionSummary[]
  blocks: UnifiedBlock[]
  children: UnifiedChapter[]
}

export interface UnifiedDocument {
  book_id: string
  title: string
  parse_status: string
  graph_status: string
  file_content_type?: string | null
  file_filename?: string | null
  is_pdf: boolean
  chapters: UnifiedChapter[]
  total_chapters: number
  total_blocks: number
  include_blocks?: boolean
  meta?: Record<string, unknown>
}

export interface BlockPage {
  blocks: UnifiedBlock[]
  total: number
  limit: number
  offset: number
  chapter_id?: string | null
}

export async function fetchDocument(
  bookId: string,
  options?: { includeBlocks?: boolean },
): Promise<UnifiedDocument> {
  const { data } = await api.get<ApiEnvelope<UnifiedDocument>>(`/api/books/${bookId}/document`, {
    params: { include_blocks: options?.includeBlocks ?? false },
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载文档失败', data.code, 200, data.data)
  }
  return data.data
}

export async function fetchBlocks(
  bookId: string,
  options?: { chapterId?: string; limit?: number; offset?: number },
): Promise<BlockPage> {
  const { data } = await api.get<
    ApiEnvelope<{
      book_id: string
      chapter_id?: string | null
      blocks: UnifiedBlock[]
      total: number
      limit?: number
      offset?: number
    }>
  >(`/api/books/${bookId}/blocks`, {
    params: {
      chapter_id: options?.chapterId,
      limit: options?.limit ?? 100,
      offset: options?.offset ?? 0,
    },
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载内容块失败', data.code, 200, data.data)
  }
  return {
    blocks: data.data.blocks,
    total: data.data.total,
    limit: data.data.limit ?? options?.limit ?? 100,
    offset: data.data.offset ?? options?.offset ?? 0,
    chapter_id: data.data.chapter_id,
  }
}

export async function fetchBlock(bookId: string, blockId: string): Promise<UnifiedBlock> {
  const { data } = await api.get<ApiEnvelope<UnifiedBlock>>(
    `/api/books/${bookId}/blocks/${blockId}`,
  )
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '正文块不存在', data.code, 200, data.data)
  }
  return data.data
}

export function getBookFileUrl(bookId: string): string {
  const base = api.defaults.baseURL || ''
  return `${base}/api/books/${bookId}/file`
}

/** Absolute URL for an IMAGE block (usable in <img src>). */
export function getBlockImageUrl(bookId: string, blockId: string, imageUrl?: string | null): string {
  const base = api.defaults.baseURL || ''
  if (imageUrl) {
    if (imageUrl.startsWith('http://') || imageUrl.startsWith('https://')) return imageUrl
    return `${base}${imageUrl.startsWith('/') ? '' : '/'}${imageUrl}`
  }
  return `${base}/api/books/${bookId}/images/${blockId}`
}

/** Discard a textbook figure (废图). Excluded from search / embedding / tutorials. */
export async function deleteBookImage(
  bookId: string,
  blockId: string,
  reason = '',
): Promise<{ ok: boolean; discarded: boolean; already_discarded?: boolean }> {
  const { data } = await api.delete<
    ApiEnvelope<{ ok: boolean; discarded: boolean; already_discarded?: boolean }>
  >(`/api/books/${bookId}/images/${blockId}`, {
    params: reason ? { reason } : undefined,
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '删除图片失败', data.code, 200, data.data)
  }
  return data.data
}

export async function fetchBookImages(
  bookId: string,
  options?: { limit?: number; offset?: number },
): Promise<{ items: BookImageItem[]; total: number; limit: number; offset: number }> {
  const { data } = await api.get<
    ApiEnvelope<{
      items: BookImageItem[]
      total: number
      limit?: number
      offset?: number
    }>
  >(`/api/books/${bookId}/images`, {
    params: {
      limit: options?.limit ?? 100,
      offset: options?.offset ?? 0,
    },
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载图片列表失败', data.code, 200, data.data)
  }
  return {
    items: data.data.items || [],
    total: data.data.total ?? 0,
    limit: data.data.limit ?? options?.limit ?? 100,
    offset: data.data.offset ?? options?.offset ?? 0,
  }
}

export async function searchBookImages(
  bookId: string,
  query: string,
  options?: { limit?: number },
): Promise<{ items: BookImageItem[]; total: number; modes: string[]; query: string }> {
  const { data } = await api.get<
    ApiEnvelope<{
      items: BookImageItem[]
      total: number
      modes?: string[]
      query?: string
    }>
  >(`/api/books/${bookId}/images/search`, {
    params: {
      q: query,
      limit: options?.limit ?? 24,
    },
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '搜图失败', data.code, 200, data.data)
  }
  return {
    items: data.data.items || [],
    total: data.data.total ?? 0,
    modes: data.data.modes || [],
    query: data.data.query || query,
  }
}

/** Full-library hybrid image search (vector + lexical). */
export async function searchGlobalImages(
  query: string,
  options?: {
    limit?: number
    bookIds?: string[]
    context?: string[]
    splitQuery?: boolean
  },
): Promise<{
  items: BookImageItem[]
  total: number
  modes: string[]
  query: string
  queries_used: string[]
}> {
  const { data } = await api.post<
    ApiEnvelope<{
      items: BookImageItem[]
      total: number
      modes?: string[]
      query?: string
      queries_used?: string[]
    }>
  >('/api/search/images', {
    query,
    limit: options?.limit ?? 36,
    book_ids: options?.bookIds || [],
    context: options?.context || [],
    split_query: options?.splitQuery ?? true,
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '全库搜图失败', data.code, 200, data.data)
  }
  return {
    items: data.data.items || [],
    total: data.data.total ?? 0,
    modes: data.data.modes || [],
    query: data.data.query || query,
    queries_used: data.data.queries_used || [],
  }
}

export interface VisionMissingItem {
  id: string
  block_id: string
  book_id: string
  book_title?: string
  page_number?: number | null
  caption?: string
  image_url: string
  status?: 'missing_vision' | 'queued' | string
  /** Actual Redis queue tier if this block/book is currently queued. */
  queue_tier?: 'batch' | 'complex' | null
  queue_task?: string | null
  /** How many times vision annotate has failed for this block. */
  retry_count?: number
  last_error?: string
  last_tier?: string
  last_fail_at?: string
}

export interface VisionQueuedJob {
  celery_task_id?: string
  task?: string
  book_id?: string
  block_id?: string | null
  tier?: 'batch' | 'complex' | string
  model?: string
}

export interface VisionMissingResult {
  items: VisionMissingItem[]
  total: number
  limit: number
  offset: number
  queue_depth: number | null
  queued_jobs?: VisionQueuedJob[]
  progress: {
    images: number
    visioned: number
    missing: number
    pct: number
  }
  models: { batch: string; complex: string }
}

/** Vision backlog: images not yet annotated (ops queue). */
export async function fetchVisionMissing(options?: {
  limit?: number
  offset?: number
}): Promise<VisionMissingResult> {
  const { data } = await api.get<ApiEnvelope<VisionMissingResult>>('/api/vision/missing', {
    params: {
      limit: options?.limit ?? 100,
      offset: options?.offset ?? 0,
    },
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载 vision 队列失败', data.code, 200, data.data)
  }
  return data.data
}

/** Queue/run annotate for one missing figure. */
export async function annotateVisionBlock(
  bookId: string,
  blockId: string,
  options?: { tier?: 'batch' | 'complex'; force?: boolean; asyncMode?: boolean },
): Promise<{ status?: string; tier?: string; model?: string; celery_task_id?: string }> {
  const tier = options?.tier ?? 'complex'
  const { data } = await api.post<
    ApiEnvelope<{ status?: string; tier?: string; model?: string; celery_task_id?: string }>
  >(`/api/vision/missing/${bookId}/${blockId}/annotate`, null, {
    params: {
      tier,
      force: options?.force ?? true,
      async_mode: options?.asyncMode ?? true,
    },
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '入队失败', data.code, 200, data.data)
  }
  return data.data
}
