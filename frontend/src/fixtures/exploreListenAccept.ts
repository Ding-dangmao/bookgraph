/**
 * Knowledge Explorer — listen/accept benchmark fixture (prototype).
 * Content is illustrative; one evidence item uses a real sample-book block for reader jump.
 */
import type { EntityDetail, GraphEvidence, GraphEntity, GraphRelation } from '../api/graph'
import type { ExploreResponse } from '../api/explore'

export const BENCHMARK_QUERY = '为什么服务器需要先调用 listen()，再调用 accept()？'

export const EXAMPLE_QUERIES = [
  BENCHMARK_QUERY,
  '为什么 accept 会返回新套接字？',
  'listen 的 backlog 是什么？',
  'TCP 三次握手发生在什么时候？',
]

/** Sample book "计算机网络样例" — real block for evidence jump demo */
const SAMPLE_BOOK_ID = 'df076c6f-ffb1-41c8-a6f5-bfa46588dc82'
const SAMPLE_CHAPTER_ID = '8dfde91f-a60d-42bf-bd65-3cfe5540b242'
const SAMPLE_BLOCK_ID = 'a65b662c-1b27-4420-8356-d5f1627aa6c8'
const REAL_TCP_ID = '3edbd5be-482d-4c43-8510-0a53d365c5f0'
const REAL_RELIABLE_ID = '8ca5d4f5-d409-4f7c-81b6-6460fadbd68d'

const IDS = {
  listen: 'proto-listen',
  accept: 'proto-accept',
  socket: 'proto-socket',
  tcp: REAL_TCP_ID,
  backlog: 'proto-backlog',
  handshake: 'proto-handshake',
  client: 'proto-client-conn',
  queue: 'proto-conn-queue',
} as const

export function matchesBenchmarkQuery(q: string): boolean {
  const n = q.trim().toLowerCase().replace(/\s+/g, '')
  if (!n) return false
  if (q.trim() === BENCHMARK_QUERY) return true
  const hasListen = n.includes('listen')
  const hasAccept = n.includes('accept')
  return hasListen && hasAccept
}

function node(
  id: string,
  name: string,
  entity_type: string,
  description: string,
  extra?: Partial<GraphEntity>,
): GraphEntity {
  return {
    id,
    name,
    canonical_name: name.toLowerCase(),
    entity_type,
    description,
    confidence: 0.9,
    has_evidence: Boolean(extra?.has_evidence),
    domain: 'network-programming',
    aliases: extra?.aliases || [],
    origin: extra?.origin || 'llm_supplemented',
    review_status: extra?.review_status || 'pending',
    schema_version: 'v2',
    ...extra,
  }
}

function edge(
  id: string,
  source_id: string,
  target_id: string,
  relation_type: string,
  source_name: string,
  target_name: string,
  description?: string,
): GraphRelation {
  return {
    id,
    source_id,
    target_id,
    source_name,
    target_name,
    relation_type,
    description: description || null,
    confidence: 0.85,
    has_evidence: false,
    origin: 'graph_inferred',
    review_status: 'pending',
  }
}

const nodes: GraphEntity[] = [
  node(IDS.listen, 'listen()', 'Method', '将套接字置于监听状态，等待连接请求进入队列。', {
    aliases: ['listen', '监听'],
    origin: 'llm_supplemented',
  }),
  node(IDS.accept, 'accept()', 'Method', '从已完成连接队列取出连接，返回通信用新套接字。', {
    aliases: ['accept', '接受连接'],
    origin: 'llm_supplemented',
  }),
  node(IDS.socket, 'Socket', 'Technology', '网络编程中的通信端点抽象。', {
    aliases: ['套接字'],
    origin: 'llm_supplemented',
  }),
  node(IDS.tcp, 'TCP', 'Technology', '面向连接的可靠传输协议。', {
    has_evidence: true,
    origin: 'source_based',
    aliases: ['Transmission Control Protocol'],
  }),
  node(IDS.backlog, 'backlog', 'Concept', 'listen 参数：内核为未完成/已完成连接保留的队列长度上限。', {
    aliases: ['连接队列长度'],
  }),
  node(IDS.handshake, '三次握手', 'Concept', 'TCP 建立连接的三步确认过程。', {
    aliases: ['TCP handshake'],
  }),
  node(IDS.client, '客户端连接', 'Concept', '主动发起 connect 的对端连接请求。'),
  node(IDS.queue, '连接队列', 'DataStructure', '内核维护的半连接/全连接队列，供 accept 取出。', {
    aliases: ['已完成连接队列'],
  }),
]

const edges: GraphRelation[] = [
  edge('e1', IDS.socket, IDS.listen, 'USES', 'Socket', 'listen()', '服务器套接字调用 listen'),
  edge('e2', IDS.listen, IDS.queue, 'EXPLAINS', 'listen()', '连接队列', 'listen 创建并维护连接队列'),
  edge('e3', IDS.listen, IDS.accept, 'CALLS_BEFORE', 'listen()', 'accept()', '必须先 listen 再 accept'),
  edge('e4', IDS.accept, IDS.queue, 'USES', 'accept()', '连接队列', 'accept 从队列取连接'),
  edge('e5', IDS.tcp, IDS.handshake, 'IMPLEMENTS', 'TCP', '三次握手', '连接建立依赖三次握手'),
  edge('e6', IDS.handshake, IDS.queue, 'DEPENDS_ON', '三次握手', '连接队列', '握手完成后进入已完成队列'),
  edge('e7', IDS.client, IDS.handshake, 'USES', '客户端连接', '三次握手'),
  edge('e8', IDS.backlog, IDS.listen, 'PART_OF', 'backlog', 'listen()', 'listen 的关键参数'),
  edge('e9', IDS.accept, IDS.socket, 'DERIVED_FROM', 'accept()', 'Socket', '返回新的已连接套接字'),
]

const evidenceReal: GraphEvidence = {
  id: '0bfa801a-c867-4a20-a5ad-28e0fde9605a',
  book_id: SAMPLE_BOOK_ID,
  chapter_id: SAMPLE_CHAPTER_ID,
  block_id: SAMPLE_BLOCK_ID,
  entity_id: REAL_RELIABLE_ID,
  relation_id: null,
  page_number: 1,
  quote: 'TCP 提供可靠传输',
  source_type: 'block_quote',
  bbox: [72, 120, 480, 220],
  coord_system: 'mineru',
}

const evidenceProtoListen: GraphEvidence = {
  id: 'proto-ev-listen',
  book_id: SAMPLE_BOOK_ID,
  chapter_id: SAMPLE_CHAPTER_ID,
  block_id: null,
  entity_id: IDS.listen,
  relation_id: null,
  page_number: null,
  quote:
    '【原型示意】listen() 将套接字转换为被动打开状态，使内核开始接受对该端口的连接请求。',
  source_type: 'prototype',
  bbox: null,
  coord_system: null,
}

const evidenceProtoAccept: GraphEvidence = {
  id: 'proto-ev-accept',
  book_id: SAMPLE_BOOK_ID,
  chapter_id: SAMPLE_CHAPTER_ID,
  block_id: null,
  entity_id: IDS.accept,
  relation_id: null,
  page_number: null,
  quote:
    '【原型示意】accept() 阻塞（或非阻塞）地从已完成连接队列取出一项，并返回一个新的已连接套接字用于读写。',
  source_type: 'prototype',
  bbox: null,
  coord_system: null,
}

function detailFor(n: GraphEntity, extraEvidence: GraphEvidence[] = []): EntityDetail {
  const rels = edges.filter((e) => e.source_id === n.id || e.target_id === n.id)
  const ev = [
    ...extraEvidence,
    ...([evidenceProtoListen, evidenceProtoAccept, evidenceReal].filter(
      (e) => e.entity_id === n.id,
    )),
  ]
  // Attach real TCP-related evidence when viewing TCP node
  if (n.id === IDS.tcp) {
    ev.push({ ...evidenceReal, entity_id: IDS.tcp })
  }
  return {
    ...n,
    relations: rels,
    evidence: ev,
    knowledge_units: [
      {
        id: `ku-${n.id}-def`,
        entity_id: n.id,
        unit_type: 'definition',
        title: `${n.name} 定义（原型）`,
        content: n.description || '',
        difficulty: 'beginner',
        origin: n.origin || 'llm_supplemented',
        review_status: 'pending',
        confidence: 0.7,
      },
    ],
    learning_dependencies: [],
  }
}

const entities: Record<string, EntityDetail> = Object.fromEntries(
  nodes.map((n) => [n.id, detailFor(n)]),
)

export function listenAcceptExploreResponse(query: string): ExploreResponse {
  return {
    query,
    is_prototype: true,
    intent: {
      subject: 'listen / accept',
      focus: 'flow',
      needs_evidence: true,
    },
    answer: {
      summary:
        'listen() 与 accept() 负责不同阶段的工作。服务器必须先建立监听状态，再从已完成连接队列中接受客户端连接。',
      bullets: [
        'listen()：将套接字设置为监听状态，使其能够等待连接请求。',
        'accept()：从已完成连接的队列中取出连接，并返回用于通信的新套接字。',
        '因此需要先 listen 再 accept；顺序颠倒无法正确接受连接。',
      ],
    },
    flow: ['socket()', 'bind()', 'listen()', 'accept()'],
    related: [
      { id: IDS.listen, name: 'listen()', role: 'core', entity_type: 'Method', short: '进入监听' },
      { id: IDS.accept, name: 'accept()', role: 'core', entity_type: 'Method', short: '取出连接' },
      { id: IDS.socket, name: 'Socket', role: 'upstream', entity_type: 'Technology', short: '端点抽象' },
      { id: IDS.tcp, name: 'TCP', role: 'upstream', entity_type: 'Technology', short: '可靠传输' },
      { id: IDS.queue, name: '连接队列', role: 'implements', entity_type: 'DataStructure', short: '内核队列' },
      { id: IDS.handshake, name: '三次握手', role: 'peer', entity_type: 'Concept', short: '建连过程' },
      { id: IDS.backlog, name: 'backlog', role: 'downstream', entity_type: 'Concept', short: '队列上限' },
      { id: IDS.client, name: '客户端连接', role: 'peer', entity_type: 'Concept', short: '主动连接' },
    ],
    subgraph: { nodes, edges },
    evidence: [evidenceProtoListen, evidenceProtoAccept, evidenceReal],
    followups: [
      '为什么 accept 会返回新套接字？',
      'listen 的 backlog 是什么？',
      'TCP 三次握手发生在什么时候？',
    ],
    entities,
    notice: null,
  }
}
