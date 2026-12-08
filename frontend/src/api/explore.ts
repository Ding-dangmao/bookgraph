/**
 * Knowledge Explorer — real POST /api/explore client.
 * Fixture mock is no longer used for retrieval success.
 */
import { api, type ApiEnvelope } from './client'
import { ApiError } from './books'
import type {
  EntityDetail,
  GraphEntity,
  GraphEvidence,
  GraphRelation,
  KnowledgeUnit,
} from './graph'

export type ExploreFocus =
  | 'definition'
  | 'principle'
  | 'comparison'
  | 'flow'
  | 'existence'
  | 'general'

export interface ExploreIntent {
  subject: string
  subjects: string[]
  focus: ExploreFocus
  needs_evidence: boolean
}

export interface ExploreFigureRef {
  ref?: string
  block_id?: string
  title?: string
  book?: string
  page?: number | null
  summary?: string
  object?: string
}

export interface ExploreAnswer {
  summary: string
  bullets: string[]
  grounded: boolean
  status: 'ok' | 'partial' | 'insufficient' | 'empty'
  composed_by?: 'template' | 'llm'
  figure_refs?: ExploreFigureRef[]
}

export interface ExploreRelatedItem {
  id: string
  name: string
  role: string
  entity_type?: string
  short?: string
  match_reasons?: string[]
  score?: number
}

export interface ExploreSubgraph {
  nodes: GraphEntity[]
  edges: GraphRelation[]
}

export interface ExploreKnowledgeItem {
  entity: GraphEntity
  match_reasons: string[]
  score: number
  knowledge_units: KnowledgeUnit[]
  role?: string | null
}

export interface ExploreRetrieval {
  modes: string[]
  entity_hits: number
  unit_hits: number
  block_hits: number
  image_hits?: number
  image_queries?: string[]
  expanded_nodes: number
  evidence_count: number
  book_scope: string[]
}

export interface ExploreImageItem {
  id: string
  block_id?: string | null
  book_id?: string | null
  book_title?: string | null
  chapter_id?: string | null
  page_number?: number | null
  caption?: string | null
  figure_id?: string | null
  figure_title?: string | null
  image_url?: string | null
  available?: boolean
  score?: number
  vision_summary?: string | null
  vision_object_identity?: string | null
  vision_teaching_point?: string | null
}

export interface ExploreResponse {
  query: {
    original: string
    intent: ExploreIntent
  }
  status: 'ok' | 'partial' | 'insufficient' | 'empty'
  answer: ExploreAnswer | null
  knowledge: ExploreKnowledgeItem[]
  graph: ExploreSubgraph & { total_nodes?: number; total_edges?: number }
  evidence: GraphEvidence[]
  images?: ExploreImageItem[]
  related_questions: string[]
  retrieval: ExploreRetrieval
  entities: Record<string, EntityDetail>
  /** UI helper fields derived client-side */
  related?: ExploreRelatedItem[]
  followups?: string[]
  flow?: string[]
  notice?: string | null
  is_prototype?: boolean
}

export const EXAMPLE_QUERIES = [
  '什么是 TCP？',
  'listen 和 accept 有什么区别？',
  '为什么服务器先调用 listen 再调用 accept？',
  'bind、listen、accept 的调用顺序是什么？',
  'Socket 和 TCP 有什么关系？',
  '量子纠缠是什么？',
]

export const BENCHMARK_QUERY = EXAMPLE_QUERIES[2]

export interface ExploreRequest {
  query: string
  book_ids?: string[]
  options?: {
    include_graph?: boolean
    include_evidence?: boolean
    expand_relations?: boolean
    max_hops?: number
    max_nodes?: number
    include_images?: boolean
    compose_with_llm?: boolean
    image_limit?: number
  }
}

function adapt(raw: ExploreResponse): ExploreResponse {
  const related: ExploreRelatedItem[] = (raw.knowledge || []).map((k) => ({
    id: k.entity.id,
    name: k.entity.name,
    role: k.role || 'related',
    entity_type: k.entity.entity_type,
    short: (k.match_reasons || []).join(', ') || k.entity.entity_type,
    match_reasons: k.match_reasons,
    score: k.score,
  }))

  let notice: string | null = null
  if (raw.status === 'empty') {
    notice = '未检索到匹配知识'
  } else if (raw.status === 'insufficient') {
    notice = '检索到实体，但知识单元/证据不足'
  } else if (raw.status === 'partial') {
    notice = '部分结果：证据或知识单元不完整'
  }

  return {
    ...raw,
    related,
    followups: raw.related_questions || [],
    flow: [],
    notice,
    is_prototype: false,
    subgraph: raw.graph,
  } as ExploreResponse & { subgraph: ExploreSubgraph }
}

export async function exploreQuery(
  q: string,
  opts?: { book_ids?: string[] },
): Promise<ExploreResponse | null> {
  const query = q.trim()
  if (!query) return null

  const body: ExploreRequest = {
    query,
    book_ids: opts?.book_ids || [],
    options: {
      include_graph: true,
      include_evidence: true,
      expand_relations: true,
      max_hops: 2,
      max_nodes: 40,
      // 词义搜图不接 BookGraph 探索；仅全链路划词提问使用
      include_images: false,
      compose_with_llm: false,
      image_limit: 0,
    },
  }

  const { data } = await api.post<ApiEnvelope<ExploreResponse>>('/api/explore', body)
  if (data.code !== 0 || !data.data) {
    throw new ApiError(data.message || '探索检索失败', data.code, 200, data.data)
  }
  return adapt(data.data)
}
