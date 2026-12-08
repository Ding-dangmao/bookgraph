import axios from 'axios'
import { api, type ApiEnvelope } from './client'
import { ApiError } from './books'

export interface TaskLog {
  id: string
  level: string
  message: string
  data?: Record<string, unknown>
  created_at?: string | null
}

export interface ParseTask {
  id: string
  book_id: string
  task_type: string
  celery_task_id?: string | null
  status: string
  stage?: string | null
  progress: number
  engine_name?: string | null
  engine_version?: string | null
  params?: Record<string, unknown>
  error_message?: string | null
  started_at?: string | null
  finished_at?: string | null
  created_at?: string | null
  updated_at?: string | null
  logs?: TaskLog[]
}

export async function startParse(
  bookId: string,
  payload?: {
    page_range?: string
    tier?: string
    ocr_mode?: string
    parse_mode?: string
  },
): Promise<ParseTask> {
  try {
    const { data } = await api.post<ApiEnvelope<ParseTask>>(
      `/api/books/${bookId}/parse`,
      payload || {},
    )
    if (data.code !== 0 || !data.data) {
      throw new ApiError(data.message || '发起解析失败', data.code, 200, data.data)
    }
    return data.data
  } catch (err) {
    if (axios.isAxiosError(err) && err.response) {
      const body = err.response.data as ApiEnvelope<ParseTask>
      throw new ApiError(
        body?.message || '发起解析失败',
        body?.code ?? err.response.status,
        err.response.status,
        body?.data,
      )
    }
    throw err
  }
}

export async function getTask(taskId: string): Promise<ParseTask> {
  const { data } = await api.get<ApiEnvelope<ParseTask>>(`/api/tasks/${taskId}`)
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '任务不存在', data.code, 200, data.data)
  }
  return data.data
}

export async function listTasks(limit = 50): Promise<ParseTask[]> {
  const { data } = await api.get<ApiEnvelope<ParseTask[]>>('/api/tasks', { params: { limit } })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载任务失败', data.code, 200, data.data)
  }
  return data.data
}

/** Latest task for a book (optionally filtered by task_type). */
export async function getLatestBookTask(
  bookId: string,
  taskType?: string,
): Promise<ParseTask | null> {
  const tasks = await listTasks(100)
  const matched = tasks.filter(
    (t) => t.book_id === bookId && (!taskType || t.task_type === taskType),
  )
  return matched[0] || null
}

export async function cancelTask(taskId: string): Promise<ParseTask> {
  const { data } = await api.post<ApiEnvelope<ParseTask>>(`/api/tasks/${taskId}/cancel`)
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '取消失败', data.code, 200, data.data)
  }
  return data.data
}

export function isTerminalStatus(status: string): boolean {
  return ['COMPLETED', 'PARSED', 'FAILED', 'CANCELLED'].includes(status)
}
