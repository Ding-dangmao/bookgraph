import axios from 'axios'

// 同源请求：经 Vite 代理到 backend，避免浏览器直连 127.0.0.1:8088
// （远程/端口转发场景下本机没有后端会导致 Network Error）
const baseURL = import.meta.env.VITE_API_BASE_URL ?? ''

export const api = axios.create({
  baseURL,
  timeout: 15000,
})

export interface ApiEnvelope<T> {
  code: number
  message: string
  data: T
}

export async function fetchHealth() {
  const { data } = await api.get<ApiEnvelope<unknown>>('/health')
  return { ...data, status: (data.data as { status?: string } | null)?.status }
}

export async function fetchPing() {
  const { data } = await api.get<ApiEnvelope<{ pong: boolean }>>('/api/ping')
  return data
}
