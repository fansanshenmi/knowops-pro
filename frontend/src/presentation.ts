export const statuses: Record<string, string> = {
  PENDING: '待处理', IN_PROGRESS: '处理中', RESOLVED: '已解决', CLOSED: '已关闭',
}
export const severities: Record<string, string> = {
  LOW: '低', MEDIUM: '中', HIGH: '高', CRITICAL: '紧急',
}
export const runStatuses: Record<string, string> = {
  PENDING: '等待执行', RUNNING: '诊断中', WAITING_REVIEW: '待人工审核',
  FOLLOWUP_PENDING: '等待补充诊断', RESUME_PENDING: '审核已提交',
  APPROVED: '审核通过', REJECTED: '已驳回', STALE: '已过期',
  FAILED: '诊断失败', INSUFFICIENT_EVIDENCE: '证据不足',
}
const diagnosticErrors = new Map([
  ['FOLLOWUP_ATTEMPTS_EXHAUSTED', '补充诊断的自动重试次数已用完。'],
  ['RESUME_ATTEMPTS_EXHAUSTED', '审核归档的自动重试次数已用完。'],
  ['TICKET_STALE', '工单状态或版本已变化。'],
  ['KNOWLEDGE_STALE', '引用的知识版本已失效。'],
  ['INSUFFICIENT_EVIDENCE', '缺少支持诊断的证据。'],
  ['DIAGNOSTIC_TEMPORARY', '诊断服务暂时不可用。'],
  ['CHECKPOINT_UNAVAILABLE', '诊断检查点暂时无法连接。'],
  ['ATTEMPTS_EXHAUSTED', '诊断的自动重试次数已用完。'],
])
export function diagnosticError(code: string) {
  return diagnosticErrors.get(code) ?? '后台诊断未能完成。'
}
const dateFormat = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short',
})
export function formatDate(value: string) {
  return dateFormat.format(new Date(value))
}
export function shortId(id: string) {
  return id.slice(0, 8) + '…' + id.slice(-4)
}
