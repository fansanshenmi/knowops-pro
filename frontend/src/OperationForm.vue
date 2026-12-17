<script setup lang="ts">
import { computed, ref } from 'vue'
import { ApiError, request, errorText, user } from './api'
import { kinds, type Observation, type Operation } from './operations'

const props = defineProps<{ runId: string; snapshot: Observation & { version: number }; suggestion: keyof typeof kinds }>()
const emit = defineEmits<{ submitted: [] }>()
const kind = ref(props.suggestion)
const reason = ref('')
const size = ref(20)
const busy = ref(false)
const error = ref('')
const submitted = ref(false)
const key = 'knowops.operation.' + user.value?.id + '.' + props.runId
const retry = ref(sessionStorage.getItem(key))
const params = computed(() => kind.value === 'SET_CONFIG' ? { pool_size: size.value }
  : kind.value === 'CLEAR_CACHE' ? { namespace: 'orders' } : {})

async function submit() {
  if (busy.value || submitted.value || (!retry.value && !reason.value.trim())) return
  busy.value = true
  error.value = ''
  try {
    if (!retry.value) {
      const payload = JSON.stringify({ operation_id: crypto.randomUUID(), kind: kind.value, params: params.value,
        resource_version: props.snapshot.version, reason: reason.value.trim() })
      sessionStorage.setItem(key, payload)
      retry.value = payload
    }
    await request<Operation>('/diagnostics/' + props.runId + '/operations', { method: 'POST', body: retry.value })
    sessionStorage.removeItem(key)
    retry.value = null
    submitted.value = true
    emit('submitted')
  } catch (cause) {
    if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500) {
      sessionStorage.removeItem(key)
      retry.value = null
      emit('submitted')
    }
    error.value = cause instanceof ApiError && cause.status === 409
      ? '操作申请冲突，请核对已有操作与资源版本，必要时重新诊断。' : errorText(cause)
  } finally { busy.value = false }
}
</script>

<template>
  <section class="detail-section">
    <h2>申请模拟修复</h2>
    <p v-if="submitted" role="status" class="notice">申请已提交，请在下方核对审批及执行结果。</p>
    <form v-else class="stack-form" @submit.prevent="submit">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <p v-if="retry" class="notice warning">上次申请结果待确认。请核对下方记录，重试将沿用原操作编号及申请内容。</p>
      <template v-else>
        <p class="muted">{{ snapshot.scenario }} · 资源 V{{ snapshot.version }} · 仅在独立演练环境生效，需审批人批准。</p>
        <label>操作类型<select v-model="kind" class="followup-select" :disabled="busy">
          <option :value="suggestion">{{ kinds[suggestion] }}（建议）</option>
          <option v-if="suggestion !== 'RESTART'" value="RESTART">模拟重启服务（持久故障可能仍存在）</option>
        </select></label>
        <label v-if="kind === 'SET_CONFIG'">连接池上限（10～30） <input v-model.number="size" type="number" min="10" max="30" required :disabled="busy"></label>
        <p v-if="kind === 'CLEAR_CACHE'">清理范围　orders 命名空间</p>
        <label>申请原因<el-input v-model="reason" :disabled="busy" type="textarea" :rows="3" maxlength="1000" /></label>
      </template>
      <div><el-button type="primary" native-type="submit" :loading="busy" :disabled="!retry && !reason.trim()">{{ retry ? '重试原申请' : '提交操作申请' }}</el-button></div>
    </form>
  </section>
</template>
