import axios from 'axios'
import { api, type ApiEnvelope } from './client'

export interface FileSummary {
  id: string
  filename: string
  content_type?: string | null
  sha256: string
  size_bytes: number
  storage_path: string
}

export interface Book {
  id: string
  title: string
  author?: string | null
  category?: string | null
  description?: string | null
  overview_summary?: string | null
  knowledge_meta?: Record<string, unknown> | null
  file_id?: string | null
  cover_path?: string | null
  status: string
  parse_status: string
  graph_status: string
  created_at: string
  updated_at: string
  deleted_at?: string | null
  file?: FileSummary | null
}

export interface RestructureStatusItem {
  book_id: string
  title: string
  status: string
  stage?: string | null
  progress: number
  error?: string | null
  celery_task_id?: string | null
  updated_at?: string | null
  has_overview: boolean
  overview_summary?: string | null
  content_scope?: string | null
  goals?: string | null
}

export interface RestructureStatus {
  counts: Record<string, number>
  total: number
  done: number
  percent: number
  items: RestructureStatusItem[]
}

export interface BookList {
  items: Book[]
  total: number
  page: number
  page_size: number
}

export interface DuplicatePayload {
  duplicate: boolean
  file_id: string
  sha256: string
  filename: string
  existing_books: Array<{
    id: string
    title: string
    author?: string | null
    created_at: string
  }>
}

export type ChapterSplitMode = 'heading' | 'toc_guided'

export interface UploadBookInput {
  file: File
  title: string
  author?: string
  category?: string
  description?: string
  force_create?: boolean
  /** Required: heading = MinerU 标题树；toc_guided = 解析后目录引导划章 */
  chapter_split_mode: ChapterSplitMode
  onProgress?: (percent: number) => void
}

export class ApiError extends Error {
  code: number
  status: number
  data: unknown

  constructor(message: string, code: number, status: number, data: unknown) {
    super(message)
    this.code = code
    this.status = status
    this.data = data
  }
}

export async function listBooks(params: {
  page?: number
  page_size?: number
  q?: string
  category?: string
}): Promise<BookList> {
  const { data } = await api.get<ApiEnvelope<BookList>>('/api/books', { params })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载失败', data.code, 200, data.data)
  }
  return data.data
}

export async function getBook(id: string): Promise<Book> {
  const { data } = await api.get<ApiEnvelope<Book>>(`/api/books/${id}`)
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '书籍不存在', data.code, 200, data.data)
  }
  return data.data
}

export async function updateBook(
  id: string,
  payload: Partial<Pick<Book, 'title' | 'author' | 'category' | 'description'>>,
): Promise<Book> {
  const { data } = await api.patch<ApiEnvelope<Book>>(`/api/books/${id}`, payload)
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '更新失败', data.code, 200, data.data)
  }
  return data.data
}

export async function deleteBook(id: string): Promise<void> {
  const { data } = await api.delete<ApiEnvelope<{ deleted: boolean }>>(`/api/books/${id}`)
  if (data.code !== 0) {
    throw new ApiError(data.message || '删除失败', data.code, 200, data.data)
  }
}

export interface BatchTaskItem {
  book_id: string
  title: string
  task_id?: string | null
  status?: string | null
  reason?: string | null
}

export interface BatchTaskResult {
  action: string
  started: BatchTaskItem[]
  skipped: BatchTaskItem[]
  started_count: number
  skipped_count: number
  candidate_count: number
}

export async function restructureBook(
  bookId: string,
  params?: { force?: boolean; reindex?: boolean },
): Promise<{ book_id: string; celery_task_id?: string; status?: string }> {
  const { data } = await api.post<
    ApiEnvelope<{ book_id: string; celery_task_id?: string; status?: string }>
  >(`/api/books/${bookId}/restructure`, null, {
    params: {
      force: params?.force ?? true,
      reindex: params?.reindex ?? false,
      async: true,
    },
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '体系重构发起失败', data.code, 200, data.data)
  }
  return data.data
}

export async function fetchRestructureStatus(): Promise<RestructureStatus> {
  const { data } = await api.get<ApiEnvelope<RestructureStatus>>('/api/books/restructure-status')
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '获取重构进度失败', data.code, 200, data.data)
  }
  return data.data
}

export interface UploadBookResult extends Book {
  auto_parse_task?: {
    id: string
    status?: string
    book_id?: string
  } | null
}

export async function uploadBook(input: UploadBookInput): Promise<UploadBookResult> {
  const form = new FormData()
  form.append('file', input.file)
  form.append('title', input.title)
  if (input.author) form.append('author', input.author)
  if (input.category) form.append('category', input.category)
  if (input.description) form.append('description', input.description)
  form.append('force_create', input.force_create ? 'true' : 'false')
  form.append('chapter_split_mode', input.chapter_split_mode)

  try {
    const { data } = await api.post<ApiEnvelope<UploadBookResult>>('/api/books', form, {
      // Large PDFs can take a long time; 0 = no axios timeout.
      timeout: 0,
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: (evt) => {
        if (!input.onProgress || !evt.total) return
        input.onProgress(Math.round((evt.loaded / evt.total) * 100))
      },
    })
    if (data.code !== 0 || !data.data) {
      throw new ApiError(data.message || '上传失败', data.code, 200, data.data)
    }
    return data.data
  } catch (err) {
    if (axios.isAxiosError(err) && err.response) {
      const body = err.response.data as ApiEnvelope<DuplicatePayload>
      throw new ApiError(
        body?.message || '上传失败',
        body?.code ?? err.response.status,
        err.response.status,
        body?.data,
      )
    }
    throw err
  }
}

export interface TocEntry {
  title: string
  level: number
  print_page?: number | null
  pdf_page_start?: number | null
  pdf_page_end?: number | null
  anchor_matched?: boolean
}

export interface TocAnchor {
  title: string
  print_page?: number | null
  pdf_page?: number | null
  offset?: number | null
}

export interface TocDraft {
  toc_pdf_pages?: string | null
  entries: TocEntry[]
  offset?: number | null
  anchors?: TocAnchor[]
  status?: 'pending_pages' | 'draft' | 'calibrated' | 'applied'
  ocr_page_count?: number | null
  meta?: Record<string, unknown>
}

export interface TocApplyResult {
  book_id: string
  chapters: number
  reassigned_blocks: number
  offset?: number | null
  entries: number
  summarize_queued?: boolean
  summarize_task_id?: string | null
  cleared_section_summaries?: number
  parse_queued?: boolean
  parse_task?: { id?: string } | null
  parse_profile?: 'code' | 'normal'
}

async function unwrapToc<T>(promise: Promise<{ data: ApiEnvelope<T> }>, fallback: string): Promise<T> {
  const { data } = await promise
  if (data.code !== 0 || data.data == null) {
    throw new ApiError(data.message || fallback, data.code, 200, data.data)
  }
  return data.data
}

export async function getTocDraft(bookId: string): Promise<TocDraft> {
  return unwrapToc(api.get<ApiEnvelope<TocDraft>>(`/api/books/${bookId}/toc`), '加载目录草稿失败')
}

export async function analyzeToc(bookId: string, tocPdfPages: string): Promise<TocDraft> {
  return unwrapToc(
    api.post<ApiEnvelope<TocDraft>>(
      `/api/books/${bookId}/toc/analyze`,
      { toc_pdf_pages: tocPdfPages },
      { timeout: 300000 },
    ),
    '目录分析失败',
  )
}

export async function calibrateToc(bookId: string): Promise<TocDraft> {
  return unwrapToc(
    api.post<ApiEnvelope<TocDraft>>(`/api/books/${bookId}/toc/calibrate`, {}, { timeout: 120000 }),
    '偏移测算失败',
  )
}

export async function saveTocDraft(
  bookId: string,
  patch: Partial<TocDraft>,
): Promise<TocDraft> {
  return unwrapToc(
    api.put<ApiEnvelope<TocDraft>>(`/api/books/${bookId}/toc/draft`, patch),
    '保存目录草稿失败',
  )
}

export async function applyToc(
  bookId: string,
  options?: { parse_profile?: 'code' | 'normal' },
): Promise<TocApplyResult> {
  return unwrapToc(
    api.post<ApiEnvelope<TocApplyResult>>(`/api/books/${bookId}/toc/apply`, {}, {
      timeout: 120000,
      params: { parse_profile: options?.parse_profile || 'code' },
    }),
    '划章应用失败',
  )
}

export async function confirmChapterSplit(
  bookId: string,
): Promise<{ book_id: string; chapter_split_confirmed: boolean; chapter_split_confirmed_at?: string }> {
  return unwrapToc(
    api.post<
      ApiEnvelope<{ book_id: string; chapter_split_confirmed: boolean; chapter_split_confirmed_at?: string }>
    >(`/api/books/${bookId}/chapters/confirm`, {}),
    '确认章节失败',
  )
}

export async function confirmImagesExtract(
  bookId: string,
  options?: { tier?: 'batch' | 'complex'; force?: boolean },
): Promise<{
  book_id: string
  images_extract_confirmed: boolean
  images_extract_confirmed_at?: string
  vision?: Record<string, unknown>
}> {
  return unwrapToc(
    api.post<
      ApiEnvelope<{
        book_id: string
        images_extract_confirmed: boolean
        images_extract_confirmed_at?: string
        vision?: Record<string, unknown>
      }>
    >(`/api/books/${bookId}/images/confirm`, null, {
      params: {
        tier: options?.tier || 'batch',
        force: options?.force ?? false,
      },
      timeout: 60000,
    }),
    '确认抽图失败',
  )
}
