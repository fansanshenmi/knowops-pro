<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { errorText, restoreSession, signIn, signOut, user } from './api'
import { statuses } from './presentation'

const route = useRoute()
const router = useRouter()
const sections: Record<string, string> = { dashboard: '工作台', tickets: '工单管理', approvals: '审批中心', knowledge: '企业知识库' }
const links = computed(() => user.value?.role === 'reviewer' ? { approvals: '审批中心' } : sections)
const section = computed(() => String(route.name) in sections ? String(route.name) : 'tickets')
watch([user, section], () => {
  if (user.value?.role === 'reviewer' && section.value !== 'approvals') void router.replace('/approvals')
})
const busy = ref(true)
const error = ref('')
const username = ref('')
const password = ref('')
const heading = computed(() => route.name === 'diagnosis' ? '诊断详情' : '工单详情')
const views = { '': '全部工单', ...statuses }
onMounted(async () => {
  try { await restoreSession() } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
})

async function login() {
  if (busy.value || !username.value.trim() || !password.value) return
  busy.value = true
  error.value = ''
  try { await signIn(username.value, password.value) }
  catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false; password.value = '' }
}
</script>

<template>
  <div class="shell">
    <aside class="rail" aria-label="主导航">
      <RouterLink :to="user?.role === 'reviewer' ? '/approvals' : '/dashboard'" class="mark" aria-label="KnowOps Pro 首页">K</RouterLink>
      <RouterLink v-if="user?.role !== 'reviewer'" to="/tickets" class="rail-selected" aria-label="工单管理">
        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
          <rect x="4" y="3" width="16" height="18" rx="3"/><path d="M8 8h8m-8 4h8m-8 4h5"/>
        </svg>
      </RouterLink>
    </aside>
    <aside class="navigation">
      <div class="brand"><strong>KnowOps Pro</strong><span>智能故障诊断与工单处置</span></div>
      <nav v-if="user" aria-label="工单视图">
        <p class="nav-label">工作空间</p>
        <RouterLink v-for="(name, key) in links" :key="key" :to="{ name: key }" :class="{ selected: key === section }">{{ name }}</RouterLink>
        <template v-if="user.role !== 'reviewer'">
        <hr />
        <p class="nav-label">工单视图</p>
        <RouterLink v-for="(label, status) in views" :key="status"
          :to="{ name: 'tickets', query: status ? { status } : {} }"
          :class="{ selected: route.name === 'tickets' && (route.query.status || '') === status }">
          {{ label }}
        </RouterLink>
        </template>
      </nav>
      <div class="nav-footer">KnowOps Pro</div>
    </aside>
    <div class="workspace">
      <header class="toolbar">
        <div class="crumbs"><span>工作空间</span><span class="slash">/</span>
          <RouterLink :to="{ name: section }">{{ sections[section] }}</RouterLink>
          <template v-if="user && section !== route.name"><span class="slash">/</span><b>{{ heading }}</b></template>
        </div>
        <el-dropdown v-if="user" trigger="click" @command="signOut">
          <button class="account" type="button"><span class="avatar">{{ user.username.charAt(0).toUpperCase() }}</span><span class="username">{{ user.username }}</span><span aria-hidden="true">⌄</span></button>
          <template #dropdown><el-dropdown-menu><el-dropdown-item command="logout">退出登录</el-dropdown-item></el-dropdown-menu></template>
        </el-dropdown>
      </header>
      <nav v-if="user" class="compact-nav" aria-label="工作空间">
        <RouterLink v-for="(name, key) in links" :key="key" :to="{ name: key }" :class="{ selected: key === section }">{{ name }}</RouterLink>
      </nav>
      <main class="content">
        <RouterView v-if="user" :key="user.id" />
        <form v-else class="login panel" @submit.prevent="login">
          <h1>登录工作台</h1>
          <p class="muted">使用 KnowOps Pro 账号访问工单与诊断。</p>
          <el-alert v-if="error" :title="error" type="error" :closable="false" />
          <label>用户名<el-input v-model="username" autocomplete="username" maxlength="64" /></label>
          <label>密码<el-input v-model="password" type="password" autocomplete="current-password" maxlength="128" show-password /></label>
          <el-button native-type="submit" type="primary" :loading="busy" :disabled="!username.trim() || !password">登录</el-button>
        </form>
      </main>
    </div>
  </div>
</template>
