import type { Draft, Evidence, NewTicket } from './api'

export type Scenario = Omit<NewTicket, 'severity'> & { scenario: 'S01' | 'S02' | 'S03' }
export interface Observation {
  scenario: Scenario['scenario']
  healthy: boolean
  logs: string[]
  metrics: Record<string, number>
}
export interface Simulation { version: number; state: Observation }
export const metricNames: Record<string, string> = {
  db_capacity: '数据库容量', active_connections: '活跃连接', idle_connections: '空闲连接',
  waiting_requests: '等待请求', stale_orders: '过期订单', health_check_failures: '健康检查失败次数',
  request_timeout_ms: '请求超时（毫秒）',
}
export const kinds = { RESTART: '模拟重启服务', CLEAR_CACHE: '模拟清理缓存', SET_CONFIG: '模拟调整连接池' }
export const approvals = { PENDING: '待审批', APPROVED: '已批准', REJECTED: '已拒绝', EXPIRED: '已过期', CANCELED: '已取消' }
export const execution = { PENDING: '待执行', SUCCESS: '已成功', FAILED: '已失败', SKIPPED: '已跳过', UNKNOWN: '结果未知', RUNNING: '执行中' }
export interface Operation {
  operation_id: string
  ticket_id: string
  run_id: string
  requested_by: string
  reviewed_by: string | null
  kind: keyof typeof kinds
  params: Record<string, string | number>
  reason: string
  resource_version: number
  risk: string
  expected: string
  approval: keyof typeof approvals
  status: keyof typeof execution
  comment: string | null
  created_at: string
  expires_at: string
  reviewed_at: string | null
  completed_at: string | null
  error_code: string | null
  before: Observation
  after: Observation | null
  evidence: { report: Draft; sources: Evidence[]; ticket_version: number }
  target: string
}
