<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { errorText, request, user, type NewTicket, type Page, type Ticket } from './api'
import Badge from './Badge.vue'
import { formatDate, severities, shortId, statuses } from './presentation'

const route = useRoute()
const router = useRouter()
const limit = 20
const maxPage = 501
const tabs = { '': '全部工单', ...statuses }
const search = ref('')
const service = ref('')
const severity = ref('')
const activeStatus = computed(() => typeof route.query.status === 'string' && Object.hasOwn(statuses, route.query.status) ? route.query.status : '')
const page = ref(1)
const result = ref<Page<Ticket>>()
const loading = ref(true)
const error = ref('')
let controller: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined
watch([activeStatus, search, service, severity], () => {
  page.value = 1
  schedule()
})

function schedule() {
  clearTimeout(timer)
  controller?.abort()
  loading.value = true
  error.value = ''
  timer = setTimeout(load, 200)
}

async function load() {
  clearTimeout(timer)
  controller?.abort()
  const pending = new AbortController()
  controller = pending
  loading.value = true
  error.value = ''
  const params = new URLSearchParams({ limit: String(limit), offset: String((page.value - 1) * limit) })
  for (const [key, value] of Object.entries({
    q: search.value.trim(), service_name: service.value.trim(), severity: severity.value, status: activeStatus.value,
  })) if (value) params.set(key, value)
  try {
    const records = await request<Page<Ticket>>('/tickets?' + params, { signal: pending.signal })
    if (!pending.signal.aborted) result.value = records
  } catch (cause) {
    if (!pending.signal.aborted) { result.value = undefined; error.value = errorText(cause) }
  } finally {
    if (!pending.signal.aborted) loading.value = false
  }
}
void load()
onBeforeUnmount(() => { clearTimeout(timer); controller?.abort() })

function selectStatus(status: string) { void router.push({ name: 'tickets', query: status ? { status } : {} }) }
function clearFilters() {
  search.value = service.value = severity.value = ''
  selectStatus('')
}

const createOpen = ref(false)
const saving = ref(false)
const createError = ref('')
const occurredAt = ref('')
const form = reactive<NewTicket>({ title: '', service_name: '', severity: 'MEDIUM', description: '', logs: '' })
async function createTicket() {
  if (saving.value || !form.title.trim() || !form.service_name.trim() || !form.description.trim()) return
  saving.value = true
  createError.value = ''
  try {
    const ticket = await request<Ticket>('/tickets', {
      method: 'POST', body: JSON.stringify({
        ...form, logs: form.logs || null, occurred_at: occurredAt.value ? new Date(occurredAt.value).toISOString() : null,
      }),
    })
    await router.push({ name: 'ticket', params: { id: ticket.id } })
  } catch (cause) { createError.value = errorText(cause) }
  finally { saving.value = false }
}
</script>

<template>
  <div class="page-heading">
    <div><h1>工单</h1><p class="muted">追踪故障、处理状态与验证记录</p></div>
    <el-button v-if="user?.role === 'operator'" type="primary" @click="createOpen = true">＋ 新建工单</el-button>
  </div>
  <div class="tabs" aria-label="工单状态">
    <button v-for="(label, status) in tabs" :key="status" type="button"
      :aria-pressed="activeStatus === status" @click="selectStatus(status)">{{ label }}</button>
  </div>
  <div class="filters">
    <el-input v-model="search" class="search-field" maxlength="200" clearable placeholder="搜索工单标题" aria-label="搜索工单标题" @keyup.enter="load">
      <template #prefix><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/></svg></template>
    </el-input>
    <el-select :model-value="activeStatus" placeholder="状态：全部" aria-label="状态筛选" @update:model-value="selectStatus">
      <el-option label="状态：全部" value="" />
      <el-option v-for="(label, value) in statuses" :key="value" :label="'状态：' + label" :value="value" />
    </el-select>
    <el-select v-model="severity" placeholder="严重程度：全部" aria-label="严重程度筛选">
      <el-option label="严重程度：全部" value="" />
      <el-option v-for="(label, value) in severities" :key="value" :label="'严重程度：' + label" :value="value" />
    </el-select>
    <el-input v-model="service" clearable maxlength="100" placeholder="服务：全部" aria-label="按服务名称筛选" @keyup.enter="load" />
    <el-button link type="primary" @click="clearFilters">清除筛选</el-button>
  </div>
  <div v-if="error" class="error-state" role="alert">{{ error }} <el-button link type="primary" @click="load">重试</el-button></div>
  <div v-else class="panel">
    <div class="table-scroll" :aria-busy="loading">
      <table class="ticket-table">
        <thead><tr><th>工单标题</th><th>所属服务</th><th>严重程度</th><th>状态</th><th>更新时间</th></tr></thead>
        <tbody>
          <tr v-if="loading"><td colspan="5" class="table-state">正在加载工单…</td></tr>
          <tr v-else-if="!result?.items.length"><td colspan="5" class="table-state">没有符合条件的工单。</td></tr>
          <template v-else>
            <tr v-for="ticket in result.items" :key="ticket.id">
              <td><RouterLink class="ticket-link" :to="{ name: 'ticket', params: { id: ticket.id } }">{{ ticket.title }}</RouterLink><small :title="ticket.id">{{ shortId(ticket.id) }}</small></td>
              <td>{{ ticket.service_name }}</td>
              <td><Badge :value="ticket.severity" :label="severities[ticket.severity]" /></td>
              <td><Badge :value="ticket.status" :label="statuses[ticket.status]" /></td>
              <td><time :datetime="ticket.updated_at">{{ formatDate(ticket.updated_at) }}</time></td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
    <div v-if="result && !loading" class="table-footer">
      <span>共 <b>{{ result.total }}</b> 条工单</span>
      <div class="pagination"><span>每页 {{ limit }} 条</span>
        <el-pagination :current-page="page" :page-size="limit" :total="Math.min(result.total, maxPage * limit)"
          :pager-count="5" layout="prev, pager, next" small @current-change="(value: number) => { page = value; load() }" />
      </div>
    </div>
  </div>
  <p class="muted table-tip">点击工单查看故障描述与诊断记录。</p>
  <el-dialog v-model="createOpen" title="新建工单" width="min(560px, 92vw)" :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving">
    <form class="stack-form" @submit.prevent="createTicket">
      <el-alert v-if="createError" :title="createError" type="error" :closable="false" />
      <label>工单标题 <span class="required">*</span><el-input v-model="form.title" maxlength="200" /></label>
      <label>服务名称 <span class="required">*</span><el-input v-model="form.service_name" maxlength="100" /></label>
      <label>故障发生时间（本机时区，选填）<input v-model="occurredAt" type="datetime-local" class="followup-select" /></label>
      <label>严重程度<el-select v-model="form.severity"><el-option v-for="(label, value) in severities" :key="value" :label="label" :value="value" /></el-select></label>
      <label>故障描述 <span class="required">*</span><el-input v-model="form.description" type="textarea" :rows="4" maxlength="10000" /></label>
      <label>日志<el-input v-model="form.logs" type="textarea" :rows="3" maxlength="20000" /></label>
      <div class="form-actions"><el-button :disabled="saving" @click="createOpen = false">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="saving"
          :disabled="!form.title.trim() || !form.service_name.trim() || !form.description.trim()">创建工单</el-button></div>
    </form>
  </el-dialog>
</template>
