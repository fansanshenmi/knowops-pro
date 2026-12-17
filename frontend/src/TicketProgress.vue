<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError, request, errorText, user, type Page, type TicketDetail } from './api'
import { formatDate, shortId, statuses } from './presentation'
import type { Simulation } from './operations'

interface History {
  ticket_version: number; actor_id: string; action: string; to_status: string; note: string; created_at: string
}
const props = defineProps<{ ticket: TicketDetail; active?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const path = '/tickets/' + props.ticket.id
const canEdit = computed(() => user.value?.role === 'operator' && user.value.id === props.ticket.created_by && props.ticket.status !== 'CLOSED')
const note = ref('')
const error = ref('')
const busy = ref(false)
const simulation = ref<Simulation>()
const history = ref<Page<History>>()
const page = ref(1)
const actions: Record<string, string> = {
  CREATED: '创建工单', UPDATED: '编辑工单', STARTED: '开始处理', RESOLVED: '验证通过', VERIFIED: '验证未通过', CLOSED: '关闭工单',
}
async function loadHistory(next: number) {
  try {
    history.value = await request<Page<History>>(path + '/history?limit=10&offset=' + (next - 1) * 10)
    page.value = next
  } catch (cause) { error.value = errorText(cause) }
}
async function refresh() {
  busy.value = true
  error.value = ''
  try { simulation.value = await request<Simulation>(path + '/simulation') }
  catch (cause) {
    simulation.value = undefined
    if (!(cause instanceof ApiError && cause.status === 404)) error.value = errorText(cause)
  } finally { busy.value = false }
}
onMounted(() => { void refresh(); void loadHistory(Math.ceil(props.ticket.version / 10)) })

async function write(action: 'reset' | 'start' | 'resolve' | 'fail' | 'close') {
  if (busy.value || !canEdit.value) return
  if (action === 'reset' && !window.confirm('确认重置该工单的模拟故障？历史记录会保留，需要重新诊断。')) return
  if (action === 'close' && !window.confirm('关闭后无法重新打开，确认关闭？')) return
  busy.value = true
  error.value = ''
  try {
    const expected_version = props.ticket.version
    if (action === 'reset') {
      await request(path + '/simulation/reset', { method: 'POST', body: JSON.stringify({ expected_version: simulation.value?.version }) })
    } else if (action === 'start' || action === 'close') {
      await request(path + '/status', { method: 'PATCH', body: JSON.stringify({
        expected_version, status: action === 'start' ? 'IN_PROGRESS' : 'CLOSED', note: note.value.trim(),
      }) })
    } else {
      await request(path + '/verifications', { method: 'POST', body: JSON.stringify({
        expected_version, is_successful: action === 'resolve', summary: note.value.trim(),
      }) })
    }
    emit('changed')
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 409) await refresh()
    error.value = errorText(cause)
  } finally { busy.value = false }
}
</script>

<template>
  <section v-if="simulation" class="detail-section">
    <div class="operation-row">
      <strong>{{ simulation.state.scenario }} · 模拟资源 V{{ simulation.version }}</strong>
      <span>{{ simulation.state.healthy ? '服务正常' : '故障持续' }}</span>
      <el-button link type="primary" :disabled="busy" @click="refresh">刷新资源</el-button>
      <el-button v-if="canEdit && ticket.status === 'IN_PROGRESS'" link type="danger" :disabled="busy || active" @click="write('reset')">重置场景</el-button>
    </div>
    <pre class="evidence-text">{{ simulation.state.logs.join('\n') }}</pre>
    <details><summary>查看指标与资源状态</summary><pre class="evidence-text">{{ JSON.stringify(simulation.state, null, 2) }}</pre></details>
  </section>
  <section class="detail-section">
    <h2>工单处理与验证</h2>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <div v-if="canEdit" class="review-form">
      <p v-if="active" class="muted">请先完成当前诊断，再变更工单状态。</p>
      <p v-else-if="ticket.status === 'PENDING'" class="muted">如需演练模拟修复，请先开始处理，再发起诊断。</p>
      <p v-else-if="ticket.status === 'IN_PROGRESS'" class="muted">核对最新资源状态后记录验证结果。验证未通过时，工单仍保持处理中。</p>
      <label>{{ ticket.status === 'IN_PROGRESS' ? '验证结果说明' : '处理说明' }}
        <el-input v-model="note" type="textarea" :rows="2" maxlength="2000" :disabled="busy || active" />
      </label>
      <div class="operation-row">
        <el-button v-if="ticket.status === 'PENDING'" type="primary" :disabled="busy || active || !note.trim()" @click="write('start')">开始处理</el-button>
        <el-button v-else-if="ticket.status === 'RESOLVED'" :disabled="busy || active || !note.trim()" @click="write('close')">关闭工单</el-button>
        <template v-else>
          <el-button type="primary" :disabled="busy || active || !note.trim() || simulation?.state.healthy === false" @click="write('resolve')">验证通过并解决</el-button>
          <el-button :disabled="busy || active || !note.trim()" @click="write('fail')">记录验证未通过</el-button>
        </template>
      </div>
    </div>
    <details v-if="history" open>
      <summary>处理记录（{{ history.total }}）</summary>
      <div v-for="item in history.items" :key="item.ticket_version">
        <p class="muted">V{{ item.ticket_version }} · {{ actions[item.action] }} · {{ statuses[item.to_status] }} · {{ shortId(item.actor_id) }} · {{ formatDate(item.created_at) }}</p>
        <p class="preserve">{{ item.note }}</p>
      </div>
      <el-pagination v-if="history.total > 10" :current-page="page" :page-size="10" :total="history.total"
        small layout="prev, pager, next" :pager-count="5" @current-change="loadHistory" />
    </details>
  </section>
</template>
<style scoped>
details { margin-top: 14px; overflow-wrap: anywhere; }
summary { color: var(--accent); margin-bottom: 10px; }
details p { margin: 4px 0; }
details div { margin-bottom: 14px; }
</style>
