<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { errorText, request, user, type Ticket, type Page } from './api'
import { kinds, type Operation, type Scenario } from './operations'
import { statuses, formatDate } from './presentation'

const router = useRouter()
const tickets = ref<Ticket[]>([])
const queue = ref<Page<Operation>>()
const scenarios = ref<Scenario[]>([])
const counts = ref<Record<string, number>>({})
const error = ref('')
const busy = ref(false)

async function load() {
  busy.value = true
  error.value = ''
  try {
    const [recent, pending, demos, totals] = await Promise.all([
      request<Page<Ticket>>('/tickets?limit=6'),
      request<Page<Operation>>('/operations?pending=true&limit=6'),
      user.value?.role === 'operator' ? request<Scenario[]>('/scenarios') : [],
      Promise.all(Object.keys(statuses).map(async status => [
        status, (await request<Page<Ticket>>('/tickets?limit=1&status=' + status)).total,
      ])),
    ])
    tickets.value = recent.items
    queue.value = pending
    scenarios.value = demos
    counts.value = Object.fromEntries(totals)
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
onMounted(load)

async function create({ title, service_name, description, logs }: Scenario) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const created = await request<Ticket>('/tickets', {
      method: 'POST', body: JSON.stringify({ title, service_name, description, logs }),
    })
    await router.push('/tickets/' + created.id)
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
</script>

<template>
  <div class="page-heading"><h1>工作台</h1><el-button :loading="busy" @click="load">刷新概况</el-button></div>
  <el-alert v-if="error" :title="error" type="error" :closable="false" />
  <div class="counts">
    <RouterLink v-for="(label, status) in statuses" :key="status" :to="{ name: 'tickets', query: { status } }">
      {{ label }}<strong>{{ counts[status] ?? '—' }}</strong>
    </RouterLink>
  </div>
  <div class="diagnosis-layout">
    <div>
      <section class="detail-section">
        <h2>最近创建的工单</h2>
        <div v-if="tickets.length" class="panel run-list">
          <RouterLink v-for="ticket in tickets" :key="ticket.id" :to="'/tickets/' + ticket.id">
            <strong class="preserve">{{ ticket.title }}</strong><span>{{ statuses[ticket.status] }} · {{ formatDate(ticket.updated_at) }}</span>
          </RouterLink>
        </div>
        <p v-else-if="!busy && !error" class="muted">还没有工单。</p>
      </section>
      <section v-if="scenarios.length" class="detail-section">
        <h2>合成故障演练</h2>
        <p class="muted">创建一张独立的合成工单，开始处理后发起诊断。模拟修复仅影响该工单的演练数据。</p>
        <div v-for="demo in scenarios" :key="demo.scenario" class="demo operation-row">
          <span>{{ demo.scenario }}　{{ demo.title }}</span>
          <el-button :disabled="busy" @click="create(demo)">创建演练工单</el-button>
        </div>
      </section>
    </div>
    <aside class="detail-aside">
      <h2>待审批操作 <small>{{ queue?.total }}</small></h2>
      <p v-if="queue && !queue.total" class="muted">暂无待审批操作。</p>
      <p v-for="item in queue?.items" :key="item.operation_id">{{ kinds[item.kind] }} · {{ item.target }}<br>
        <span class="muted">{{ formatDate(item.expires_at) }} 到期</span></p>
      <RouterLink to="/approvals">查看审批中心 →</RouterLink>
    </aside>
  </div>
</template>
<style scoped>
.counts { display: grid; grid-template-columns: repeat(4, 1fr); border-block: 1px solid var(--line); margin-bottom: 28px; }
.counts a { color: var(--muted); padding-block: 16px; }
.counts strong { display: block; font-size: 24px; margin-top: 5px; color: var(--ink); }
.counts a:hover strong { color: var(--accent); }
.demo { justify-content: space-between; padding-block: 10px; border-top: 1px solid var(--line); }
</style>
