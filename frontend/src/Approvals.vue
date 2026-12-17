<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { ApiError, request, errorText, user, type Decision, type Page } from './api'
import { approvals, execution, kinds, metricNames, type Operation } from './operations'
import { formatDate, shortId } from './presentation'
import Badge from './Badge.vue'

const props = defineProps<{ ticketId?: string; runId?: string }>()
const results = ref<Page<Operation>>()
const page = ref(1)
const pending = ref(false)
const busy = ref(false)
const error = ref('')
const comments = ref<Record<string, string>>({})
const limit = 10
const explanations: Record<string, string> = {
  APPROVAL_EXPIRED: '审批已过期，未执行。', REJECTED: '审批未通过，未执行。',
  AUTHORIZATION_CHANGED: '申请人或审批人权限发生变化。', TICKET_STALE: '工单版本或状态已变化。',
  STALE_EVIDENCE: '资源或诊断证据已变化，请重新诊断。', POLICY_CHANGED: '操作不再符合安全策略。',
  SIMULATION_FAILED: '模拟执行失败，请检查资源状态。',
}
let polls = 0
let timer: ReturnType<typeof setTimeout>
let controller: AbortController | undefined
let closed = false

function stop() {
  clearTimeout(timer)
  controller?.abort()
}
onBeforeUnmount(() => { closed = true; stop() })

async function load() {
  stop()
  const current = new AbortController()
  controller = current
  const query = new URLSearchParams({ limit: String(limit), offset: String((page.value - 1) * limit) })
  if (props.ticketId) query.set('ticket_id', props.ticketId)
  if (pending.value) query.set('pending', 'true')
  try {
    const data = await request<Page<Operation>>('/operations?' + query, { signal: current.signal })
    if (current.signal.aborted) return
    results.value = data
    if (polls < 60 && data.items.some(op => op.approval === 'APPROVED' && ['PENDING', 'RUNNING'].includes(op.status))) {
      polls++
      timer = setTimeout(load, 3000)
    }
  } catch (cause) {
    if (!current.signal.aborted) { error.value = errorText(cause); results.value = undefined }
  }
}
function refresh(next = 1) {
  polls = 0
  page.value = next
  error.value = ''
  void load()
}
watch(() => [props.ticketId, pending.value], () => { results.value = undefined; refresh() }, { immediate: true })

async function review(op: Operation, decision: Decision) {
  if (busy.value || !comments.value[op.operation_id]?.trim()) return
  if (!window.confirm(decision === 'APPROVE' ? '批准后后台将按快照执行模拟操作，确认批准？' : '确认拒绝该操作？')) return
  busy.value = true
  error.value = ''
  const filtered = pending.value
  stop()
  try {
    await request<Operation>('/operations/' + op.operation_id + '/review', {
      method: 'POST', body: JSON.stringify({ decision, comment: comments.value[op.operation_id].trim() }),
    })
    delete comments.value[op.operation_id]
    pending.value = false
  } catch (cause) {
    error.value = cause instanceof ApiError && cause.status === 409 ? '审批状态已变化，已重新读取记录。' : errorText(cause)
  } finally {
    // Removing the pending filter already refreshes the list through its watcher.
    if (!closed && filtered === pending.value) { polls = 0; await load() }
    busy.value = false
  }
}
</script>

<template>
  <section class="detail-section">
    <div class="operation-row">
      <component :is="ticketId ? 'h2' : 'h1'">{{ ticketId ? '模拟操作记录' : '审批中心' }}</component>
      <label><input v-model="pending" :disabled="busy" type="checkbox"> 仅看待审批</label>
      <el-button :disabled="busy" @click="refresh(page)">刷新记录</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <p v-if="polls >= 60" class="muted">自动刷新已暂停，可手动刷新记录。</p>
    <p v-if="!results && !error" role="status">正在加载审批记录…</p>
    <p v-if="results && !results.items.length" class="muted">暂无符合条件的操作。</p>
    <article v-for="op in results?.items" :key="op.operation_id">
      <div class="operation-row">
        <strong>{{ kinds[op.kind] }} · {{ op.before.scenario }} · {{ shortId(op.ticket_id) }}</strong>
        <Badge :value="op.risk" :label="op.risk === 'HIGH' ? '高风险' : op.risk === 'MEDIUM' ? '中风险' : op.risk" />
        <Badge :value="op.approval" :label="'审批 · ' + approvals[op.approval]" />
        <Badge :value="op.status" :label="'执行 · ' + execution[op.status]" />
        <time>{{ formatDate(op.created_at) }}</time>
      </div>
      <p v-if="user?.role !== 'reviewer'">
        <RouterLink :to="'/tickets/' + op.ticket_id">工单 {{ shortId(op.ticket_id) }}</RouterLink>　
        <RouterLink :to="'/diagnostics/' + op.run_id">诊断 {{ shortId(op.run_id) }}</RouterLink>
        <strong v-if="op.run_id === runId"> · 本次诊断</strong>
      </p>
      <p class="preserve">申请原因　{{ op.reason }}<br>预期效果　{{ op.expected }}</p>
      <p>目标资源　{{ op.target }}</p>
      <p class="preserve">诊断结论　{{ op.evidence.report.summary }}</p>
      <div class="measurements">
        <div v-for="(value, key) in op.evidence.report.observation?.metrics" :key="key">
          <span class="muted">{{ metricNames[key] || key }}</span>
          <strong>{{ value }}<template v-if="op.after"> → {{ op.after.metrics[key] }}</template></strong>
        </div>
      </div>
      <p class="muted">知识来源　<span v-for="item in op.evidence.sources" :key="item.chunk_id">
        {{ item.document_title }} V{{ item.version_number }} · 片段 #{{ item.chunk_index }}　
      </span></p>
      <p>资源版本 V{{ op.resource_version }}　参数 {{ Object.keys(op.params).length ? JSON.stringify(op.params) : '无' }}</p>
      <p v-if="op.approval === 'PENDING'" class="muted">有效期至 {{ formatDate(op.expires_at) }}</p>
      <p v-if="op.reviewed_at" class="preserve">审批意见　{{ op.comment }} · {{ formatDate(op.reviewed_at) }}</p>
      <p v-if="op.error_code" role="status">执行说明　{{ explanations[op.error_code] ?? op.error_code }}</p>
      <p v-if="op.after" class="notice" :class="{ warning: !op.after.healthy }">
        执行后{{ op.after.healthy ? '模拟服务已恢复，请人工核验工单。' : '故障仍存在，请继续排查。' }}
      </p>
      <details>
        <summary>操作快照与诊断证据</summary>
        <p>操作 ID　{{ op.operation_id }}<br>申请人　{{ op.requested_by }}<br>审批人　{{ op.reviewed_by || '—' }}<br>
          工单　{{ op.ticket_id }}<br>诊断　{{ op.run_id }}<br>完成时间　{{ op.completed_at ? formatDate(op.completed_at) : '—' }}</p>
        <pre class="evidence-text">{{ JSON.stringify({ 诊断证据: op.evidence, 操作前: op.before, 操作后: op.after }, null, 2) }}</pre>
      </details>
      <div v-if="user?.role === 'reviewer' && user.id !== op.requested_by && op.approval === 'PENDING'" class="review-form">
        <label>审批意见<el-input v-model="comments[op.operation_id]" type="textarea" :rows="2" maxlength="1000" :disabled="busy" /></label>
        <div class="operation-row">
          <el-button type="primary" :disabled="busy || !comments[op.operation_id]?.trim()" @click="review(op, 'APPROVE')">批准模拟操作</el-button>
          <el-button type="danger" plain :disabled="busy || !comments[op.operation_id]?.trim()" @click="review(op, 'REJECT')">拒绝操作</el-button>
        </div>
      </div>
    </article>
    <el-pagination v-if="results && results.total > limit" :current-page="page" :page-size="limit" :disabled="busy"
      :total="Math.min(results.total, 10000 + limit)" :pager-count="5" small layout="prev, pager, next" @current-change="refresh" />
  </section>
</template>
<style scoped>
h2 { margin: 0; }
.measurements { display: flex; gap: 14px 24px; flex-wrap: wrap; padding: 12px 0; }
.measurements strong { display: block; font-size: 17px; margin-top: 5px; }
.operation-row { margin-bottom: 14px; }
article { border-top: 1px solid var(--line); padding-block: 18px; overflow-wrap: anywhere; }
details { color: var(--muted); margin-bottom: 14px; }
summary { color: var(--accent); margin-bottom: 8px; }
.evidence-text { max-height: 340px; overflow: auto; color: var(--ink); }
</style>
