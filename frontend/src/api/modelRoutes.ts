import { api, type ApiEnvelope } from './client'

export type SlotKind = 'chat' | 'embedding' | 'vision'

export interface ModelSlot {
  id: string
  label: string
  kind: SlotKind
  description: string
  models: string[]
  enabled: boolean
  effective_models: string[]
}

export interface ModelRoutesPayload {
  updated_at: string | null
  source: string
  slot_defs: Array<{
    id: string
    label: string
    kind: SlotKind
    description: string
  }>
  slots: ModelSlot[]
}

export async function fetchModelRoutes() {
  const { data } = await api.get<ApiEnvelope<ModelRoutesPayload>>('/api/model-routes')
  return data.data
}

export async function saveModelRoutes(
  slots: Record<string, { models: string[]; enabled: boolean }>,
) {
  const { data } = await api.put<ApiEnvelope<ModelRoutesPayload>>('/api/model-routes', {
    slots,
  })
  return data.data
}

export async function resetModelRoutes() {
  const { data } = await api.post<ApiEnvelope<ModelRoutesPayload>>('/api/model-routes/reset')
  return data.data
}

export async function applyRecommendedModelRoutes() {
  const { data } = await api.post<
    ApiEnvelope<ModelRoutesPayload & { note?: string }>
  >('/api/model-routes/apply-recommended')
  return data.data
}
