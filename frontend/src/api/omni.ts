import axios from 'axios'

/** Same-origin proxies (see vite.config.ts) → OmniRoute usable catalog / inference */
const usableBase = '/omni-usable'
const inferenceBase = '/omni-v1'

export interface UsableModelDetail {
  id: string
  ok: boolean
  status: number
  kind: 'chat' | 'embedding' | string
  latency_ms?: number
  message?: string
  owned_by?: string | null
  type?: string | null
  name?: string | null
  context_length?: number | null
  max_input_tokens?: number | null
  max_output_tokens?: number | null
  capabilities?: Record<string, unknown> | null
}

export interface UsableModelsResponse {
  updated_at: string
  probe: Record<string, unknown>
  count: number
  models: string[]
  models_detail: UsableModelDetail[]
  call?: Record<string, unknown>
  failed?: unknown[]
}

export interface ChatMessage {
  role: 'system' | 'user' | 'assistant'
  content: string
}

export interface ChatCompletionResponse {
  id?: string
  model?: string
  choices?: Array<{
    index?: number
    finish_reason?: string
    message?: { role?: string; content?: string }
  }>
  error?: { message?: string; type?: string }
}

const usableClient = axios.create({
  baseURL: usableBase,
  timeout: 20000,
})

const inferenceClient = axios.create({
  baseURL: inferenceBase,
  timeout: 120000,
})

export async function fetchUsableModelsHealth() {
  const { data } = await usableClient.get<{
    status: string
    updated_at: string | null
    usable_count: number
    probe?: Record<string, unknown>
  }>('/health')
  return data
}

export async function fetchUsableModels(includeFailed = false) {
  const { data } = await usableClient.get<UsableModelsResponse>('/api/usable-models', {
    params: { include_failed: includeFailed },
  })
  return data
}

export async function chatCompletion(params: {
  model: string
  messages: ChatMessage[]
  max_tokens?: number
  temperature?: number
}) {
  const { data } = await inferenceClient.post<ChatCompletionResponse>('/chat/completions', {
    model: params.model,
    messages: params.messages,
    max_tokens: params.max_tokens ?? 1024,
    temperature: params.temperature ?? 0.7,
    stream: false,
  })
  return data
}
