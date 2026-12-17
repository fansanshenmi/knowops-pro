<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Badge from './Badge.vue'
import TicketProgress from './TicketProgress.vue'
import Approvals from './Approvals.vue'
import { ApiError, errorText, request, user, type Page, type Run, type TicketDetail } from './api'
import { formatDate, runStatuses, severities, shortId, statuses } from './presentation'

const route = useRoute()
const router = useRouter()
const ticket = ref<TicketDetail>()
const history = ref<Page<Run>>()
const page = ref(1)
const loading = ref(true)
const starting = ref(false)
const error = ref('')
const startError = ref('')
let controller: AbortController | undefined
const active = computed(() => history.value?.items.some(run =>
  run.is_current && ['PENDING', 'RUNNING', 'WAITING_REVIEW', 'FOLLOWUP_PENDING', 'RESUME_PENDING'].includes(run.status),
))
const canStart = computed(() => ticket.value && user.value?.role === 'operator'
  && ticket.value.created_by === user.value.id && ticket.value.status !== 'CLOSED')

async function load() {
  controller?.abort()
  const pending = new AbortController()
  controller = pending
  loading.value = true
  error.value = ''
  const path = '/tickets/' + encodeURIComponent(String(route.params.id))
  try {
    const [current, records] = await Promise.all([
      request<TicketDetail>(path, { signal: pending.signal }),
      request<Page<Run>>(path + '/diagnostics?limit=20&offset=' + (page.value - 1) * 20, { signal: pending.signal }),
    ])
    if (!pending.signal.aborted) { ticket.value = current; history.value = records }
  } catch (cause) {
    if (!pending.signal.aborted) error.value = errorText(cause)
  } finally {
    if (!pending.signal.aborted) loading.value = false
  }
}

watch(() => route.params.id, () => { page.value = 1; ticket.value = undefined; startError.value = ''; void load() }, { immediate: true })
onBeforeUnmount(() => controller?.abort())

async function startDiagnosis() {
  const current = ticket.value
  if (!current || starting.value || !canStart.value || active.value) return
  starting.value = true
  startError.value = ''
  try {
    const run = await request<Run>('/tickets/' + current.id + '/diagnostics', {
      method: 'POST', body: JSON.stringify({ expected_ticket_version: current.version }),
    })
    if (route.name === 'ticket' && route.params.id === current.id) {
      await router.push({ name: 'diagnosis', params: { id: run.id } })
    }
  } catch (cause) {
    startError.value = errorText(cause)
    if (cause instanceof ApiError && cause.status === 409) await load()
  } finally { starting.value = false }
}
</script>

<template>
  <div v-if="loading" class="table-state" role="status">正在加载工单详情…</div>
  <div v-else-if="error" class="error-state" role="alert">{{ error }} <el-button link type="primary" @click="load">重试</el-button></div>
  <template v-else-if="ticket">
    <div class="crumbs page-crumbs"><RouterLink to="/tickets">工单</RouterLink><span>/</span><span>工单详情</span></div>
    <div class="page-heading detail-heading">
      <div><h1>{{ ticket.title }}</h1><p class="muted">工单 ID {{ shortId(ticket.id) }}　·　工单版本 V{{ ticket.version }}</p></div>
      <div class="heading-actions"><Badge :value="ticket.status" :label="statuses[ticket.status]" />
        <el-button v-if="canStart" type="primary"
          :disabled="active" :loading="starting" @click="startDiagnosis">发起诊断</el-button>
        <el-button :disabled="starting" @click="load">刷新工单</el-button>
      </div>
    </div>
    <el-alert v-if="startError" :title="startError" type="error" :closable="false" class="notice" />
    <div class="diagnosis-layout">
      <div>
        <section class="detail-section"><h2>故障描述</h2><p class="preserve">{{ ticket.description }}</p></section>
        <section v-if="ticket.logs" class="detail-section"><h2>工单日志</h2><pre class="evidence-text">{{ ticket.logs }}</pre></section>
        <section class="detail-section">
          <h2>诊断记录 <small>{{ history?.total }}</small></h2>
          <p v-if="!history?.items.length" class="muted">该工单还没有诊断记录。</p>
          <div v-else class="panel run-list">
            <RouterLink v-for="run in history.items" :key="run.id" :to="{ name: 'diagnosis', params: { id: run.id } }">
              <strong>{{ shortId(run.id) }}</strong><time>{{ formatDate(run.created_at) }}</time>
              <Badge :value="run.status" :label="runStatuses[run.status] || run.status" />
            </RouterLink>
          </div>
          <el-pagination v-if="history && history.total > 20" :current-page="page" :page-size="20"
            :total="Math.min(history.total, 10020)" layout="prev, pager, next"
            @current-change="(value: number) => { page = value; load() }" />
        </section>
        <Approvals :ticket-id="ticket.id" />
        <TicketProgress :ticket="ticket" :active="active" @changed="load" />
      </div>
      <aside class="detail-aside"><h2>工单信息</h2><dl class="details">
        <dt>所属服务</dt><dd>{{ ticket.service_name }}</dd>
        <template v-if="ticket.occurred_at"><dt>故障时间</dt><dd>{{ formatDate(ticket.occurred_at) }}</dd></template>
        <dt>严重程度</dt><dd><Badge :value="ticket.severity" :label="severities[ticket.severity]" /></dd>
        <dt>更新时间</dt><dd>{{ formatDate(ticket.updated_at) }}</dd>
        <dt>创建时间</dt><dd>{{ formatDate(ticket.created_at) }}</dd>
      </dl><p v-if="active" class="muted">该工单已有活跃诊断，可查看已有记录。</p></aside>
    </div>
  </template>
</template>
