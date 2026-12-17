import { createPinia, defineStore, storeToRefs } from 'pinia'

export type Role = 'admin' | 'operator' | 'reviewer'
export type TicketStatus = 'PENDING' | 'IN_PROGRESS' | 'RESOLVED' | 'CLOSED'
export type Severity = 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL'
export type Decision = 'APPROVE' | 'REJECT'
export type RunStatus = 'PENDING' | 'RUNNING' | 'WAITING_REVIEW' | 'FOLLOWUP_PENDING' | 'RESUME_PENDING'
  | 'APPROVED' | 'REJECTED' | 'STALE' | 'INSUFFICIENT_EVIDENCE' | 'FAILED'
export interface User { id: string; username: string; role: Role; is_active: boolean }
export interface Ticket {
  id: string
  title: string
  service_name: string
  severity: Severity
  status: TicketStatus
  version: number
  created_by: string
  created_at: string
  updated_at: string
}
export interface TicketDetail extends Ticket { description: string; logs: string | null; occurred_at: string | null }
export interface NewTicket {
  title: string; service_name: string; severity: Severity; description: string; logs: string | null
}
export interface Page<T> { items: T[]; total: number; limit: number; offset: number }
export interface Evidence {
  chunk_id: string
  chunk_index: number
  document_title: string
  version_number: number
  content: string
}
export interface Draft {
  observation?: import('./operations').Observation & { version: number }
  tool_calls?: string[]
  decision_type?: string
  proposed_action?: keyof typeof import('./operations').kinds | null
  summary: string
  hypotheses: { cause: string; reason: string; evidence_ids: string[] }[]
  recommended_steps: string[]
  uncertainties: string[]
}
export interface Run {
  id: string
  ticket_id: string
  ticket_version: number
  run_version: number
  status: RunStatus
  model_name: string | null
  evidence_snapshot: Evidence[]
  result: Draft | null
  error_code: string | null
  is_current: boolean
  created_at: string
  review: { decision: Decision; note: string; created_at: string } | null
}
export interface Turn {
  id: string
  run_id: string
  round_number: number
  followup_request_id: string | null
  approved_followup_key: string | null
  ticket_version: number
  evidence_snapshot: Evidence[]
  result: Draft | null
  error_code: string | null
  created_at: string
  completed_at: string | null
}
export interface ExpectedVersions {
  expected_run_version: number
  expected_ticket_version: number
}
export interface FollowupRequest extends ExpectedVersions {
  followup_request_id: string
  followup_key: string
}
export interface FollowupOption { key: string; label: string }

export class ApiError extends Error {
  constructor(readonly status: number, readonly detail: string) {
    super(detail)
  }
}

export const pinia = createPinia()
const useSession = defineStore('session', {
  state: () => ({ user: null as User | null }),
})
export const { user } = storeToRefs(useSession(pinia))
// Keep credentials out of Pinia state and action payloads.
let token = sessionStorage.getItem('knowops.access_token')

export function signOut() {
  token = null
  sessionStorage.removeItem('knowops.access_token')
  user.value = null
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (token) headers.set('Authorization', 'Bearer ' + token)
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  const response = await fetch('/api/v1' + path, { ...options, headers, cache: 'no-store' })
  if (response.status === 401 && path !== '/auth/login') signOut()
  if (response.status === 204) return undefined as T
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    throw new ApiError(response.status, typeof data?.detail === 'string' ? data.detail : '')
  }
  return data as T
}

export async function restoreSession() {
  if (token) user.value = await request<User>('/auth/me')
}

export async function signIn(username: string, password: string) {
  const result = await request<{ access_token: string }>('/auth/login', {
    method: 'POST', body: JSON.stringify({ username, password }),
  })
  token = result.access_token
  try {
    user.value = await request<User>('/auth/me')
    sessionStorage.setItem('knowops.access_token', token)
  } catch (error) {
    signOut()
    throw error
  }
}

export function errorText(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 401) return '登录信息无效或会话已过期。'
    if (error.status === 403) return '当前账号没有执行此操作的权限。'
    if (error.status === 404) return '记录不存在或当前账号无法访问。'
    if (error.status === 409) {
      if (error.detail.includes('unresolved operation')) return '请先处理该工单的模拟操作，再发起新诊断。'
      if (error.detail.startsWith('Simulation still unhealthy')) return '模拟故障尚未解除或操作仍待执行。请核对审批记录并刷新资源。'
      if (error.detail.startsWith('Knowledge changed')) return '引用的知识版本已过期，请重新发起诊断。'
      if (error.detail.includes('active diagnosis')) return '该工单已有活跃诊断，请查看诊断记录。'
      return '记录状态或版本已变化。请刷新数据，核对后再操作。'
    }
    if (error.status === 422 && error.detail.startsWith('Followup is not approved')) {
      return '该补充项未登记在此合成案例中，请刷新后重新选择。'
    }
    if (error.status === 422 && error.detail.includes('approved synthetic')) {
      return '只有服务端登记的合成工单可以发起诊断。'
    }
    if (error.status === 422) return '填写的内容不符合要求，请检查后重试。'
  }
  return '无法获取服务响应，请检查 API 连接后重试。'
}
