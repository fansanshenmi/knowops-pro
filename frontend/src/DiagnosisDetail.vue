<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import Badge from './Badge.vue'
import Approvals from './Approvals.vue'
import OperationForm from './OperationForm.vue'
import { kinds } from './operations'
import {
  ApiError, errorText, request, user, type Decision, type FollowupOption, type FollowupRequest,
  type Page, type Run, type TicketDetail, type Turn,
} from './api'
import { diagnosticError, formatDate, runStatuses, severities, shortId, statuses } from './presentation'

const route = useRoute()
const operationRevision = ref(0)
const run = ref<Run>()
const ticket = ref<TicketDetail>()
const turns = ref<Turn[]>([])
const options = ref<FollowupOption[]>([])
const selectedTurnId = ref('')
const followupKey = ref('')
const pendingFollowup = ref<FollowupRequest>()
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const optionsError = ref('')
const actionMessage = ref('')
const note = ref('')
const tab = ref<'result' | 'evidence' | 'review'>('result')
const tabs = { result: '诊断结果', evidence: '证据引用', review: '审核记录' } as const
const highlighted = ref('')
const pollPaused = ref(false)
const synchronizing = ref(false)
const MAX_ROUNDS = 3
const POLL_LIMIT = 60
let polls = 0
let timer: ReturnType<typeof setTimeout> | undefined
let controller: AbortController | undefined

const latestTurn = computed(() => turns.value.at(-1))
const selectedTurn = computed(() => turns.value.find(turn => turn.id === selectedTurnId.value) ?? latestTurn.value)
const historical = computed(() => selectedTurn.value?.id !== latestTurn.value?.id)
const canWrite = computed(() => !synchronizing.value && run.value?.is_current && ticket.value && user.value?.role === 'operator'
  && user.value.id === ticket.value.created_by && run.value.ticket_version === ticket.value.version
  && ticket.value.status !== 'CLOSED')
const awaitingReview = computed(() => canWrite.value && run.value?.status === 'WAITING_REVIEW'
  && !run.value.review && latestTurn.value?.completed_at && latestTurn.value.result)
const canReview = computed(() => awaitingReview.value && !historical.value && !pendingFollowup.value)
const hasNextRound = computed(() => !!latestTurn.value && latestTurn.value.round_number < MAX_ROUNDS)
const canFollowup = computed(() => canReview.value && hasNextRound.value)
const needsRecovery = computed(() =>
  (run.value?.status === 'FOLLOWUP_PENDING' && run.value.error_code === 'FOLLOWUP_ATTEMPTS_EXHAUSTED')
  || (run.value?.status === 'RESUME_PENDING' && run.value.error_code === 'RESUME_ATTEMPTS_EXHAUSTED'),
)
const processing = computed(() => run.value?.is_current && !needsRecovery.value
  && ['PENDING', 'RUNNING', 'FOLLOWUP_PENDING', 'RESUME_PENDING'].includes(run.value.status))
const stateNotice = computed(() => {
  const current = run.value
  if (!current) return ''
  if (current.error_code === 'KNOWLEDGE_STALE') return '引用的知识版本已过期，请重新发起诊断。'
  if (!current.is_current || current.status === 'STALE' || current.ticket_version !== ticket.value?.version) {
    return '工单状态、版本或引用知识已变化，此诊断仅供历史查看。'
  }
  if (needsRecovery.value && current.error_code) return diagnosticError(current.error_code)
  switch (current.status) {
    case 'PENDING': return '诊断已提交，正在等待后台执行。'
    case 'RUNNING': return '后台正在检索证据并生成诊断。'
    case 'FOLLOWUP_PENDING': return '补充诊断正在处理，可以切换查看已完成的轮次。'
    case 'WAITING_REVIEW': return 'AI 生成的诊断草案，尚未经过人工确认。'
    case 'RESUME_PENDING': return '审核决定已保存，等待后台归档。'
    case 'APPROVED': return '人工审核已通过，后台已完成归档。'
    case 'REJECTED': return '此诊断草案已被人工驳回，后台已完成归档。'
    case 'FAILED': return '诊断失败，请核对工单与服务状态。'
    case 'INSUFFICIENT_EVIDENCE': return '没有足够的知识证据支持诊断。'
  }
  return ''
})

function storageKey(id: string) {
  return 'knowops.followup.' + user.value?.id + '.' + id
}

function updatePending(id: string, payload?: FollowupRequest) {
  const key = storageKey(id)
  if (payload) sessionStorage.setItem(key, JSON.stringify(payload))
  else sessionStorage.removeItem(key)
  if (route.params.id === id) pendingFollowup.value = payload
}

function stopPoll() {
  clearTimeout(timer)
  timer = undefined
}

function schedulePoll() {
  stopPoll()
  if (controller?.signal.aborted || saving.value || (!processing.value && !synchronizing.value)) return
  if (polls >= POLL_LIMIT) {
    pollPaused.value = true
    return
  }
  timer = setTimeout(() => { polls++; void load() }, 2000)
}

async function load() {
  stopPoll()
  controller?.abort()
  const pending = new AbortController()
  controller = pending
  const signal = AbortSignal.any([pending.signal, AbortSignal.timeout(15000)])
  loading.value = true
  error.value = ''
  const path = '/diagnostics/' + encodeURIComponent(String(route.params.id))
  try {
    const current = await request<Run>(path, { signal })
    const [linked, history] = await Promise.all([
      request<TicketDetail>('/tickets/' + encodeURIComponent(current.ticket_id), { signal }),
      request<Page<Turn>>(path + '/turns', { signal }),
    ])
    // Another tab can start or complete a round between the two reads.
    const confirmed = await request<Run>(path, { signal })
    if (pending.signal.aborted) return false
    synchronizing.value = current.run_version !== confirmed.run_version
    if (synchronizing.value) return false
    ticket.value = linked
    run.value = confirmed
    turns.value = history.items
    if (pendingFollowup.value) {
      const payload = pendingFollowup.value
      const recorded = history.items.some(turn => turn.followup_request_id === payload.followup_request_id)
      if (recorded || current.run_version !== payload.expected_run_version
        || linked.version !== payload.expected_ticket_version || !confirmed.is_current) {
        updatePending(current.id)
        if (recorded) selectedTurnId.value = ''
        actionMessage.value = recorded ? '已确认补充诊断已提交。' : '版本已变化，请核对当前状态和轮次。'
      }
    }
    optionsError.value = ''
    if (awaitingReview.value && hasNextRound.value) {
      try {
        const available = await request<FollowupOption[]>(path + '/followup-options', { signal })
        if (!pending.signal.aborted) {
          options.value = available
          if (!available.some(option => option.key === followupKey.value)) followupKey.value = ''
        }
      } catch (cause) {
        if (!pending.signal.aborted) {
          options.value = []
          optionsError.value = errorText(cause)
        }
      }
    } else {
      options.value = []
      followupKey.value = ''
    }
    return !pending.signal.aborted
  } catch (cause) {
    if (!pending.signal.aborted) error.value = errorText(cause)
    return false
  } finally {
    if (!pending.signal.aborted) {
      loading.value = false
      schedulePoll()
    }
  }
}

function refresh() {
  polls = 0
  pollPaused.value = false
  return load()
}

watch(() => [route.params.id, user.value?.id] as const, ([id, userId]) => {
  controller?.abort()
  run.value = ticket.value = undefined
  turns.value = []
  synchronizing.value = false
  options.value = []
  pendingFollowup.value = undefined
  note.value = actionMessage.value = highlighted.value = selectedTurnId.value = followupKey.value = ''
  tab.value = 'result'
  if (typeof id !== 'string' || !userId) { stopPoll(); return }
  try {
    const saved = sessionStorage.getItem(storageKey(id))
    if (saved) pendingFollowup.value = JSON.parse(saved) as FollowupRequest
  } catch {
    actionMessage.value = '无法读取浏览器内的补充请求记录。'
  }
  void refresh()
}, { immediate: true })
onBeforeUnmount(() => { stopPoll(); controller?.abort() })

function evidenceFor(id: string) { return selectedTurn.value?.evidence_snapshot.find(item => item.chunk_id === id) }
function selectTurn(turn: Turn) {
  selectedTurnId.value = turn.id === latestTurn.value?.id ? '' : turn.id
  highlighted.value = ''
  if (tab.value === 'review' && historical.value) tab.value = 'result'
}

async function openEvidence(id: string) {
  highlighted.value = id
  tab.value = 'evidence'
  await nextTick()
  document.getElementById('chunk-' + id)?.focus()
}

async function submit(action: 'followups' | 'review' | 'resume', decision?: Decision) {
  const current = run.value
  const linked = ticket.value
  if (!current || !linked || loading.value || saving.value || synchronizing.value
    || error.value || historical.value || !canWrite.value) return
  if (action === 'review' && (!canReview.value || !note.value.trim() || !decision)) return
  if (action === 'resume' && !needsRecovery.value) return
  if (action === 'followups' && !pendingFollowup.value
    && (!canFollowup.value || !options.value.some(option => option.key === followupKey.value))) return

  const id = current.id
  const account = user.value?.id
  const stillHere = () => route.params.id === id && user.value?.id === account && !controller?.signal.aborted
  const versions = { expected_run_version: current.run_version, expected_ticket_version: linked.version }
  saving.value = true
  actionMessage.value = ''
  stopPoll()
  try {
    let body: unknown = versions
    if (action === 'review') body = { ...versions, decision, note: note.value.trim() }
    if (action === 'followups') {
      if (pendingFollowup.value) {
        if (!await load() || !stillHere() || !pendingFollowup.value || !awaitingReview.value) return
        body = pendingFollowup.value
      } else {
        try {
          const followup = { ...versions, followup_request_id: crypto.randomUUID(), followup_key: followupKey.value }
          updatePending(id, followup)
          body = followup
        } catch {
          actionMessage.value = '无法在此浏览器保留请求编号，补充诊断未提交。'
          return
        }
      }
    }

    await request('/diagnostics/' + id + '/' + action, {
      method: 'POST', body: JSON.stringify(body), signal: AbortSignal.timeout(15000),
    })
    if (!stillHere()) return
    if (action === 'review') {
      note.value = ''
      tab.value = 'review'
      actionMessage.value = '审核决定已保存。'
    } else {
      selectedTurnId.value = ''
      tab.value = 'result'
      if (action === 'resume') actionMessage.value = '已请求后台恢复。'
    }
    await refresh()
  } catch (cause) {
    if (!stillHere()) return
    const uncertain = !(cause instanceof ApiError) || cause.status >= 500 || cause.status < 400
    if (action === 'followups' && !uncertain && cause.status !== 401) updatePending(id)
    actionMessage.value = action === 'followups' && uncertain
      ? '暂时无法确认补充诊断是否已提交，正在查询服务器记录。'
      : errorText(cause)
    if (uncertain || (cause instanceof ApiError && cause.status === 409)) {
      await refresh()
      if (stillHere() && action === 'followups' && uncertain && pendingFollowup.value) {
        actionMessage.value = '仍无法确认提交结果，可使用原请求编号重试。'
      }
    }
  } finally {
    saving.value = false
    schedulePoll()
  }
}
</script>

<template>
  <div v-if="!run && (loading || synchronizing)" class="table-state" role="status">
    {{ synchronizing ? '诊断状态已变化，正在同步…' : '正在加载诊断详情…' }}
    <el-button v-if="pollPaused || error" link type="primary" @click="refresh">刷新结果</el-button>
  </div>
  <div v-else-if="error && !run" class="error-state" role="alert">{{ error }} <el-button link type="primary" @click="refresh">重试</el-button></div>
  <template v-else-if="run && ticket">
    <div class="crumbs page-crumbs"><RouterLink to="/tickets">工单</RouterLink><span>/</span>
      <RouterLink :to="{ name: 'ticket', params: { id: ticket.id } }">{{ ticket.title }}</RouterLink><span>/</span><span>诊断记录</span>
    </div>
    <div class="page-heading detail-heading">
      <div><h1>{{ ticket.title }}</h1>
        <p class="muted metadata"><span :title="run.id">诊断 ID {{ shortId(run.id) }}</span><span>工单版本 V{{ run.ticket_version }}</span><span>诊断版本 V{{ run.run_version }}</span><time>{{ formatDate(run.created_at) }}</time></p>
      </div>
      <div class="heading-actions"><Badge :value="run.status" :label="runStatuses[run.status] || run.status" />
        <el-button :disabled="saving || loading" @click="refresh">刷新结果 <span class="refresh-icon" aria-hidden="true">↻</span></el-button></div>
    </div>
    <section aria-labelledby="rounds-heading" class="rounds-section">
      <h2 id="rounds-heading">诊断轮次</h2>
      <p v-if="!turns.length" class="muted">暂无轮次记录。</p>
      <div v-else class="rounds-list">
        <button v-for="turn in turns" :key="turn.id" type="button" class="round-option"
          :aria-pressed="selectedTurn?.id === turn.id" :disabled="saving" @click="selectTurn(turn)">
          <strong>第 {{ turn.round_number }} 轮</strong>
          <span>{{ turn.id === latestTurn?.id ? '当前轮次' : '历史轮次' }} · {{
            turn.error_code ? '有异常' : turn.completed_at ? '已完成' : '未完成'
          }}</span>
        </button>
      </div>
      <div v-if="selectedTurn" class="metadata muted round-times">
        <span>创建 <time>{{ formatDate(selectedTurn.created_at) }}</time></span>
        <span>完成 <time v-if="selectedTurn.completed_at">{{ formatDate(selectedTurn.completed_at) }}</time><template v-else>—</template></span>
      </div>
    </section>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert v-if="actionMessage" :title="actionMessage" type="info" :closable="false" />
    <p v-if="pollPaused && (processing || synchronizing)" class="muted" role="status">自动刷新已暂停，可点击“刷新结果”查询进度。</p>
    <p v-else-if="synchronizing" class="muted" role="status">诊断状态已变化，正在同步…</p>
    <div class="tabs diagnosis-tabs" aria-label="诊断视图">
      <button v-for="(label, key) in tabs" :key="key" type="button" :aria-pressed="tab === key" :disabled="historical && key === 'review'" @click="tab = key">{{ label }}</button>
    </div>
    <div class="diagnosis-layout">
      <div class="diagnosis-main">
        <div v-if="stateNotice && !historical" class="notice" :class="{ warning: !run.is_current || ['FAILED', 'STALE', 'INSUFFICIENT_EVIDENCE', 'REJECTED'].includes(run.status) }" role="status">
          <strong>{{ stateNotice }}</strong>
          <div v-if="run.status === 'WAITING_REVIEW' && run.is_current">下列内容基于本次合成工单和知识证据，故障根因仍待人工核实。</div>
        </div>
        <p v-if="historical" class="notice">正在查看第 {{ selectedTurn?.round_number }} 轮历史快照。</p>
        <p v-if="selectedTurn?.error_code && (historical || selectedTurn.error_code !== run.error_code || !needsRecovery)"
          class="notice warning" role="status">{{ diagnosticError(selectedTurn.error_code) }}</p>
        <p v-if="run.error_code && !historical && !needsRecovery && run.error_code !== selectedTurn?.error_code"
          class="notice warning" role="status">{{ diagnosticError(run.error_code) }}</p>
        <template v-if="tab === 'result'">
          <p v-if="!selectedTurn?.result" class="muted">本轮暂无诊断结果。</p>
          <template v-if="selectedTurn?.result">
            <section class="detail-section"><h2>诊断摘要</h2><p class="summary preserve">{{ selectedTurn.result.summary }}</p>
              <template v-if="selectedTurn.result.observation">
                <h3>模拟资源快照 V{{ selectedTurn.result.observation.version }}</h3>
                <p class="preserve">{{ selectedTurn.result.observation.logs.join('；') }}</p>
                <pre class="evidence-text">{{ JSON.stringify(selectedTurn.result.observation.metrics, null, 2) }}</pre>
                <p class="muted preserve">查询工具　{{ selectedTurn.result.tool_calls?.join(' → ') }}</p>
                <p>{{ selectedTurn.result.proposed_action ? '建议申请' + kinds[selectedTurn.result.proposed_action] : '当前证据仅供人工研判。' }}</p>
              </template>
            </section>
            <section class="detail-section">
              <h2>可能原因 <small>({{ selectedTurn.result.hypotheses.length }})</small></h2>
              <div v-for="(hypothesis, index) in selectedTurn.result.hypotheses" :key="index" class="hypothesis">
                <span class="ordinal">{{ index + 1 }}</span><div><h3>{{ hypothesis.cause }}</h3>
                  <p class="preserve">{{ hypothesis.reason }}</p>
                  <template v-for="id in hypothesis.evidence_ids" :key="id">
                    <button v-if="evidenceFor(id)" class="citation" type="button" @click="openEvidence(id)">
                      ↳ {{ evidenceFor(id)?.document_title }} · Chunk {{ evidenceFor(id)?.chunk_index }}
                    </button>
                    <span v-else class="muted">引用片段不可用（{{ shortId(id) }}）</span>
                  </template>
                </div>
              </div>
            </section>
            <section class="detail-section"><h2>建议排查步骤</h2><ol class="steps"><li v-for="(step, index) in selectedTurn.result.recommended_steps" :key="index">{{ step }}</li></ol></section>
            <section class="detail-section"><h2>不确定性</h2><ul class="uncertainty"><li v-for="(item, index) in selectedTurn.result.uncertainties" :key="index">{{ item }}</li></ul></section>
          </template>
        </template>
        <section v-if="tab !== 'review'" class="detail-section">
          <h2>引用的知识证据 <small>({{ (selectedTurn?.evidence_snapshot.length ?? 0) }})</small></h2>
          <p v-if="!(selectedTurn?.evidence_snapshot.length ?? 0)" class="muted">本轮暂无证据片段。</p>
          <article v-for="item in selectedTurn?.evidence_snapshot" :id="'chunk-' + item.chunk_id" :key="item.chunk_id"
            class="evidence panel" :class="{ highlighted: highlighted === item.chunk_id }" tabindex="-1">
            <h3>{{ item.document_title }} <span class="version-label">引用版本 V{{ item.version_number }}</span></h3>
            <p class="muted">Chunk {{ item.chunk_index }} · {{ shortId(item.chunk_id) }}</p>
            <blockquote class="evidence-text">{{ item.content }}</blockquote>
          </article>
        </section>
        <section v-else class="detail-section">
          <h2>审核记录</h2>
          <p v-if="!run.review" class="muted">当前没有已提交的审核决定。</p>
          <template v-else><Badge :value="run.status"
            :label="run.review.decision === 'APPROVE' ? '通过决定' : '驳回决定'" />
            <p class="preserve">{{ run.review.note }}</p><time class="muted">{{ formatDate(run.review.created_at) }}</time></template>
        </section>
        <section v-if="tab === 'result'" class="detail-section">
          <h2>工单描述</h2><p class="preserve">{{ ticket.description }}</p>
        </section>
        <template v-if="!historical && run.status === 'APPROVED'">
          <p v-if="ticket.status === 'PENDING'" class="notice">请先在关联工单中开始处理，随后重新诊断以获取最新版本的操作依据。</p>
          <OperationForm v-if="canWrite && ticket.status === 'IN_PROGRESS' && latestTurn?.result?.observation && latestTurn.result.proposed_action"
            :key="run.id" :run-id="run.id" :snapshot="latestTurn.result.observation"
            :suggestion="latestTurn.result.proposed_action" @submitted="operationRevision++" />
          <Approvals :key="run.id + operationRevision" :ticket-id="ticket.id" :run-id="run.id" />
        </template>
      </div>
      <aside class="detail-aside">
        <section><h2>诊断信息</h2><dl class="details">
          <dt>诊断状态</dt><dd><Badge :value="run.status" :label="runStatuses[run.status] || run.status" /></dd>
          <dt>工单状态</dt><dd><Badge :value="ticket.status" :label="statuses[ticket.status]" /></dd>
          <dt>模型</dt><dd>{{ run.model_name || '—' }}</dd>
          <dt>证据数量</dt><dd>{{ (selectedTurn?.evidence_snapshot.length ?? 0) }} 条</dd>
          <dt>诊断版本</dt><dd>V{{ run.run_version }}</dd>
          <dt>工单当前版本</dt><dd>V{{ ticket.version }}</dd>
        </dl><p class="muted">工单状态与诊断审核状态分别记录。</p></section>
        <section v-if="!historical && (canFollowup || (pendingFollowup && awaitingReview))">
          <h2>补充诊断</h2>
          <template v-if="pendingFollowup">
            <p class="muted">提交结果待确认。重试时会先查询服务器，再沿用原请求内容。</p>
            <el-button :disabled="loading || saving || !!error" @click="submit('followups')">核对并重试原请求</el-button>
          </template>
          <template v-else>
            <el-alert v-if="optionsError" :title="optionsError" type="error" :closable="false" />
            <p v-else-if="!options.length" class="muted">{{ loading ? '正在读取补充选项…' : '当前案例没有登记的补充选项。' }}</p>
            <template v-else>
              <label for="followup-option">补充证据</label>
              <select id="followup-option" v-model="followupKey" class="followup-select" :disabled="loading || saving || !!error">
                <option value="" disabled>选择服务端登记的补充项</option>
                <option v-for="option in options" :key="option.key" :value="option.key">{{ option.label }}</option>
              </select>
              <el-button type="primary" :disabled="loading || saving || !!error || !followupKey"
                @click="submit('followups')">发起第 {{ (latestTurn?.round_number ?? 0) + 1 }} 轮诊断</el-button>
            </template>
          </template>
        </section>
        <section v-if="!historical && canWrite && needsRecovery">
          <h2>恢复后台处理</h2>
          <p class="muted">将继续处理已保存的{{ run.status === 'FOLLOWUP_PENDING' ? '补充请求' : '审核决定' }}。</p>
          <el-button type="primary" :disabled="loading || saving || !!error" @click="submit('resume')">恢复后台处理</el-button>
        </section>
        <section v-if="canReview">
          <h2>人工审核</h2>
          <p v-if="!hasNextRound" class="muted">已达到三轮上限，请核对本轮结果后提交审核。</p>
          <div class="review-form">
            <label>审核意见 <span class="required">*</span><el-input v-model="note" type="textarea" :rows="4"
              maxlength="2000" :disabled="saving" placeholder="请填写审核意见，例如证据是否充分。" /></label>
            <div class="review-buttons">
              <el-button type="primary" :disabled="loading || saving || !!error || !note.trim()" @click="submit('review', 'APPROVE')">审核通过</el-button>
              <el-button plain type="danger" :disabled="loading || saving || !!error || !note.trim()" @click="submit('review', 'REJECT')">驳回诊断</el-button>
            </div>
            <p class="muted" aria-live="polite">{{ saving ? '正在提交审核…' : '审核决定保存后不可更改。' }}</p>
          </div>
        </section>
        <section><h2>关联工单</h2><dl class="details">
          <dt>工单标题</dt><dd><RouterLink :to="{ name: 'ticket', params: { id: ticket.id } }">{{ ticket.title }}</RouterLink></dd>
          <dt>服务</dt><dd>{{ ticket.service_name }}</dd>
          <dt>严重程度</dt><dd><Badge :value="ticket.severity" :label="severities[ticket.severity]" /></dd>
        </dl></section>
      </aside>
    </div>
  </template>
</template>
