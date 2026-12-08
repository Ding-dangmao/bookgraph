import axios from 'axios'
import { api, type ApiEnvelope } from './client'
import { ApiError } from './books'
import type { ParseTask } from './tasks'

export interface KnowledgeUnit {
  id: string
  entity_id: string
  unit_type: string
  title?: string | null
  content: string
  difficulty?: string | null
  origin: string
  review_status: string
  confidence?: number | null
}

export interface LearningDependency {
  id: string
  source_entity_id: string
  target_entity_id: string
  source_name?: string | null
  target_name?: string | null
  dependency_type: string
  origin: string
  review_status: string
  confidence?: number | null
  description?: string | null
}

export interface GraphEntity {
  id: string
  name: string
  canonical_name: string
  entity_type: string
  description?: string | null
  confidence?: number | null
  has_evidence: boolean
  extraction_run_id?: string | null
  domain?: string | null
  aliases?: string[]
  origin?: string
  review_status?: string
  schema_version?: string
}

export interface GraphRelation {
  id: string
  source_id: string
  target_id: string
  source_name?: string | null
  target_name?: string | null
  relation_type: string
  description?: string | null
  confidence?: number | null
  has_evidence: boolean
  origin?: string
  review_status?: string
}

export interface GraphEvidence {
  id: string
  book_id: string
  chapter_id?: string | null
  block_id?: string | null
  entity_id?: string | null
  relation_id?: string | null
  page_number?: number | null
  quote?: string | null
  source_type?: string | null
  bbox?: unknown
  coord_system?: string | null
}

export interface EntityDetail extends GraphEntity {
  relations: GraphRelation[]
  evidence: GraphEvidence[]
  knowledge_units?: KnowledgeUnit[]
  learning_dependencies?: LearningDependency[]
}

export interface BookGraph {
  book_id: string
  nodes: GraphEntity[]
  edges: GraphRelation[]
  total_nodes: number
  total_edges: number
}

export interface BookGraphParams {
  q?: string
  entity_types?: string
  relation_types?: string
}

export async function fetchBookGraph(
  bookId: string,
  params?: BookGraphParams,
): Promise<BookGraph> {
  const { data } = await api.get<ApiEnvelope<BookGraph>>(`/api/books/${bookId}/graph`, {
    params,
  })
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载图谱失败', data.code, 200, data.data)
  }
  return data.data
}

export async function startExtract(bookId: string): Promise<ParseTask> {
  try {
    const { data } = await api.post<ApiEnvelope<ParseTask>>(
      `/api/books/${bookId}/extract-graph`,
    )
    if (data.code !== 0 || !data.data) {
      throw new ApiError(data.message || '发起抽取失败', data.code, 200, data.data)
    }
    return data.data
  } catch (err) {
    if (axios.isAxiosError(err) && err.response) {
      const body = err.response.data as ApiEnvelope<ParseTask>
      throw new ApiError(
        body?.message || '发起抽取失败',
        body?.code ?? err.response.status,
        err.response.status,
        body?.data,
      )
    }
    throw err
  }
}

export async function listEntities(bookId: string): Promise<{ items: GraphEntity[]; total: number }> {
  const { data } = await api.get<
    ApiEnvelope<{ book_id: string; items: GraphEntity[]; total: number }>
  >(`/api/books/${bookId}/entities`)
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载实体失败', data.code, 200, data.data)
  }
  return { items: data.data.items, total: data.data.total }
}

export async function listRelations(
  bookId: string,
): Promise<{ items: GraphRelation[]; total: number }> {
  const { data } = await api.get<
    ApiEnvelope<{ book_id: string; items: GraphRelation[]; total: number }>
  >(`/api/books/${bookId}/relations`)
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '加载关系失败', data.code, 200, data.data)
  }
  return { items: data.data.items, total: data.data.total }
}

export async function getEntity(entityId: string): Promise<EntityDetail> {
  const { data } = await api.get<ApiEnvelope<EntityDetail>>(`/api/entities/${entityId}`)
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '实体不存在', data.code, 200, data.data)
  }
  return data.data
}

export async function reviewEntity(
  entityId: string,
  review_status: 'pending' | 'verified' | 'rejected',
): Promise<GraphEntity> {
  const { data } = await api.patch<ApiEnvelope<GraphEntity>>(
    `/api/entities/${entityId}/review`,
    { review_status },
  )
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '审核失败', data.code, 200, data.data)
  }
  return data.data
}

export async function reviewLearningDependency(
  depId: string,
  review_status: 'pending' | 'verified' | 'rejected',
): Promise<LearningDependency> {
  const { data } = await api.patch<ApiEnvelope<LearningDependency>>(
    `/api/learning-dependencies/${depId}/review`,
    { review_status },
  )
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '审核失败', data.code, 200, data.data)
  }
  return data.data
}
