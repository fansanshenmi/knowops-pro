<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ApiError, errorText, request, user, type Page } from './api'
import { formatDate } from './presentation'

const statuses = { PENDING: '等待处理', PROCESSING: '处理中', COMPLETED: '已完成', FAILED: '失败' }
interface DocumentRow {
  id: string; title: string; version_counter: number; updated_at: string
  active_version_id: string | null; target_version_id: string | null
}
interface Version {
  id: string; version_number: number; original_filename: string; created_at: string
  status: keyof typeof statuses; chunk_count: number; error_code: string | null
}
interface DocumentDetail extends DocumentRow { versions: Version[] }
interface Hit {
  document_title: string; version_number: number; chunk_id: string; chunk_index: number
  content: string; distance: number; page_start: number | null; page_end: number | null
  char_start: number | null; char_end: number | null
}
const admin = computed(() => user.value?.role === 'admin')
const library = ref(admin.value)
const busy = ref(false)
const error = ref('')
const docs = '/knowledge/documents'
const status = ref('')
const list = ref<Page<DocumentRow>>({ items: [], limit: 10, total: 0, offset: 0 })
const current = ref<DocumentDetail>()
const uploading = ref(false)
const target = ref<DocumentRow>()
const title = ref('')
const file = ref<File>()
const examples = ['数据库连接池耗尽如何排查？', '数据库更新了但缓存还是旧值怎么办？', '服务健康检查失败时要检查哪些配置？']
const query = ref('')
const count = ref(5)
const hits = ref<Hit[]>()

async function run(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await action() }
  catch (cause) {
    if (cause instanceof ApiError && cause.detail === 'EXTERNAL_QUERY_NOT_APPROVED')
      error.value = '该问题未登记为合成查询，请选择下方示例。'
    else if (cause instanceof ApiError && cause.status === 413) error.value = '文件超过服务器大小限制。'
    else if (cause instanceof ApiError && cause.status === 415) error.value = '文件无效，请选择非空 UTF-8 文本或文本型 PDF。'
    else if (cause instanceof ApiError && cause.status === 503) error.value = '向量服务暂不可用，请检查服务配置后重试。'
    else error.value = errorText(cause)
  } finally { busy.value = false }
}

async function detail(id: string) {
  current.value = await request<DocumentDetail>(docs + '/' + id)
}
async function load(offset = 0, id?: string) {
  const params = new URLSearchParams({ limit: '10', offset: String(offset) })
  if (status.value) params.set('status', status.value)
  list.value = await request<Page<DocumentRow>>(docs + '?' + params)
  current.value = undefined
  const selected = id ?? list.value.items[0]?.id
  if (selected) await detail(selected)
}
function refresh() {
  return run(() => load(list.value.offset, status.value ? undefined : current.value?.id))
}
let timer: number
onMounted(() => {
  if (!admin.value) return
  refresh()
  timer = window.setInterval(() => {
    const doc = current.value
    const version = doc?.versions.find(v => v.id === doc.target_version_id)
    if (doc && library.value && !busy.value && !uploading.value && !error.value &&
      (version?.status === 'PENDING' || version?.status === 'PROCESSING')) {
      run(() => detail(doc.id))
    }
  }, 4000)
})
onUnmounted(() => window.clearInterval(timer))

function openUpload(doc?: DocumentRow) {
  target.value = doc
  title.value = doc?.title ?? ''
  file.value = undefined
  error.value = ''
  uploading.value = true
}
async function submit() {
  if (!file.value || !title.value.trim()) return
  const body = new FormData()
  body.set('file', file.value)
  if (!target.value) body.set('title', title.value.trim())
  const path = target.value ? docs + '/' + target.value.id + '/versions' : docs
  const result = await request<{ document_id: string }>(path, { method: 'POST', body })
  uploading.value = false
  hits.value = undefined
  const offset = target.value && !status.value ? list.value.offset : 0
  status.value = ''
  await load(offset, result.document_id)
}
async function retry(id: string) {
  await request(docs + '/' + id + '/retry', { method: 'POST' })
  status.value = ''
  await load(0, id)
}
function remove(doc: DocumentRow) {
  if (!window.confirm('删除《' + doc.title + '》及其全部版本？删除后将无法检索该文档。')) return
  run(async () => {
    await request<void>(docs + '/' + doc.id, { method: 'DELETE' })
    current.value = undefined
    hits.value = undefined
    await load()
  })
}
function search() {
  if (!query.value.trim()) return
  run(async () => {
    hits.value = undefined
    const body = JSON.stringify({ query: query.value.trim(), top_k: count.value })
    hits.value = (await request<{ items: Hit[] }>('/knowledge/search', { method: 'POST', body })).items
  })
}
</script>

<template>
  <div class="page-heading">
    <div><h1>企业知识库</h1><p class="muted">仅使用已登记的合成资料和问题，请勿提交真实业务数据。</p></div>
    <el-button v-if="admin && library" type="primary" :disabled="busy" @click="openUpload()">上传文档</el-button>
  </div>
  <p v-if="!admin && user?.role !== 'operator'">当前账号没有知识库访问权限。</p>
  <section v-else class="knowledge">
    <div v-if="admin" class="tabs">
      <button :aria-pressed="library" :disabled="busy" @click="library = true; error = ''">文档管理</button>
      <button :aria-pressed="!library" :disabled="busy" @click="library = false; error = ''; hits = undefined">检索测试</button>
    </div>
    <el-alert v-if="error && !uploading" type="error" :title="error" :closable="false" />
    <template v-if="admin && library">
      <div class="controls">
        <el-select v-model="status" aria-label="目标版本状态" :disabled="busy" @change="run(() => load())">
          <el-option label="全部状态" value="" />
          <el-option v-for="(name, key) in statuses" :key="key" :label="name" :value="key" />
        </el-select>
        <el-button :loading="busy" @click="refresh">刷新</el-button>
        <span class="muted">共 {{ list.total }} 份文档</span>
      </div>
      <div class="catalog panel">
        <div class="index">
          <button v-for="row in list.items" :key="row.id" :disabled="busy" :aria-pressed="current?.id === row.id"
            @click="run(() => detail(row.id))">
            <strong>{{ row.title }}</strong>
            <small>v{{ row.version_counter }} · {{ formatDate(row.updated_at) }}</small>
          </button>
          <p v-if="!busy && !list.items.length">{{ status ? '没有符合条件的文档。' : '还没有文档，请先上传合成资料。' }}</p>
          <div v-if="list.total > list.limit" class="controls">
            <el-button :disabled="busy || !list.offset" @click="run(() => load(list.offset - list.limit))">上一页</el-button>
            <span>{{ list.offset / list.limit + 1 }}</span>
            <el-button :disabled="busy || list.offset + list.limit >= list.total || list.offset >= 10000"
              @click="run(() => load(list.offset + list.limit))">下一页</el-button>
          </div>
        </div>
        <article v-if="current">
          <h2>{{ current.title }}</h2>
          <p class="muted">{{ current.active_version_id ? '已有生效版本' : '尚无生效版本' }} · 新版本发布后才会替换原索引。</p>
          <div class="controls">
            <el-button :disabled="busy" @click="openUpload(current)">上传新版本</el-button>
            <el-button link type="danger" :disabled="busy" @click="remove(current)">删除文档</el-button>
          </div>
          <section v-for="v in current.versions.slice().reverse()" :key="v.id" class="version">
            <h3>v{{ v.version_number }}　{{ v.original_filename }}</h3>
            <p><strong :class="{ failed: v.status === 'FAILED' }">{{ statuses[v.status] }}</strong>
              <b v-if="current.active_version_id === v.id"> · 当前生效</b> · {{ v.chunk_count }} 个片段 · {{ formatDate(v.created_at) }}</p>
            <p v-if="v.error_code" class="failed">{{ v.error_code === 'EXTERNAL_SOURCE_NOT_APPROVED' ? '文件未登记，请上传未经修改的合成资料。' : '处理失败，请检查文件与后台任务。' }}（{{ v.error_code }}）</p>
            <el-button v-if="v.status === 'FAILED' && current.target_version_id === v.id" :disabled="busy"
              @click="run(() => retry(current!.id))">重试处理</el-button>
          </section>
        </article>
      </div>
      <el-dialog v-model="uploading" :title="target ? '上传新版本' : '上传文档'" width="min(460px, 92vw)"
        destroy-on-close :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy">
        <form class="upload-form" @submit.prevent="run(submit)">
          <el-alert v-if="error" type="error" :title="error" :closable="false" />
          <label>文档标题<el-input v-model="title" maxlength="200" :disabled="!!target || busy" /></label>
          <label>合成资料（UTF-8 TXT、Markdown 或文本型 PDF）
            <input type="file" required accept=".txt,.md,.pdf" :disabled="busy"
              @change="file = ($event.target as HTMLInputElement).files?.[0]" />
          </label>
          <el-button native-type="submit" type="primary" :loading="busy" :disabled="!file || !title.trim()">提交处理</el-button>
        </form>
      </el-dialog>
    </template>
    <template v-else>
      <form class="controls" @submit.prevent="search">
        <el-input v-model="query" :disabled="busy" aria-label="检索问题" placeholder="输入已登记的问题，或选择下方示例"
          maxlength="2000" clearable @input="hits = undefined" />
        <el-select v-model="count" :disabled="busy" aria-label="返回数量" @change="hits = undefined">
          <el-option v-for="n in [3, 5, 10, 20]" :key="n" :label="'前 ' + n + ' 条'" :value="n" />
        </el-select>
        <el-button type="primary" native-type="submit" :loading="busy" :disabled="!query.trim()">检索</el-button>
      </form>
      <div class="examples">
        <button v-for="q in examples" :key="q" :disabled="busy" @click="query = q; hits = undefined; error = ''">{{ q }}</button>
      </div>
      <p v-if="hits" class="muted" role="status">{{ hits.length ? '找到 ' + hits.length + ' 个片段。余弦距离越小，文本越相似，不能据此判定故障原因。' : '没有可用片段，请确认文档已完成索引。' }}</p>
      <article v-for="hit in hits" :key="hit.chunk_id" class="hit">
        <h2>{{ hit.document_title }} <small>v{{ hit.version_number }} · 片段 #{{ hit.chunk_index }} · 距离 {{ hit.distance.toFixed(4) }}</small></h2>
        <p class="preserve">{{ hit.content }}</p>
        <small class="muted">
          <span v-if="hit.page_start !== null">页码 {{ hit.page_start }}–{{ hit.page_end }} · </span>
          <span v-if="hit.char_start !== null">字符 {{ hit.char_start }}–{{ hit.char_end }} · </span>
          引用 ID {{ hit.chunk_id }}
        </small>
      </article>
    </template>
  </section>
</template>

<style scoped>
.knowledge { overflow-wrap: anywhere; }
.controls, .examples { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 16px 0; }
.controls .el-input { flex: 1 1 230px; }
.controls .el-select { width: 132px; }
.catalog { display: grid; grid-template-columns: minmax(220px, 34%) minmax(0, 1fr); overflow: hidden; }
.index { border-right: 1px solid var(--line); }
.index p, .index .controls { padding: 12px; }
.index button[aria-pressed] { display: grid; text-align: left; width: 100%; padding: 16px; gap: 6px; color: var(--ink); background: white; border: 0; border-bottom: 1px solid var(--line); cursor: pointer; }
.index button[aria-pressed=true], .index button[aria-pressed]:hover { background: var(--nav); color: var(--accent); box-shadow: inset 3px 0 var(--accent); }
.index small { color: var(--muted); }
.catalog article { padding: 22px; }
.version, .hit { padding: 16px 0; border-top: 1px solid var(--line); }
.version b, .examples button { color: var(--accent); }
.failed { color: #ac3434; }
.upload-form, .upload-form label { display: grid; gap: 12px; min-width: 0; }
.upload-form input { width: 100%; }
.examples button { padding: 4px 0; background: transparent; border: none; cursor: pointer; text-align: left; }
.examples button:hover { text-decoration: underline; }
.hit p { max-width: 76ch; }
@media (max-width: 920px) {
  .catalog { grid-template-columns: minmax(0, 1fr); }
  .index { border-right: none; border-bottom: 1px solid var(--line); max-height: 220px; overflow: auto; }
  .catalog article { padding: 16px; }
}
</style>
