<template>
  <section>
    <h2>系统管理</h2>

    <!-- ① 用户管理 -->
    <h3>① 用户管理</h3>
    <div class="row">
      <input v-model="nu.name" placeholder="用户名"/>
      <input v-model="nu.password" type="password" placeholder="密码(≥8位)"/>
      <select v-model="nu.role">
        <option>viewer</option><option>operator</option><option>admin</option>
      </select>
      <button @click="createUser">新建</button>
      <button @click="loadUsers">刷新</button>
      <span class="muted" v-if="users.length">共 {{ users.length }} 个用户</span>
    </div>
    <table class="tbl" v-if="users.length">
      <thead>
        <tr><th>用户名</th><th>角色</th><th>状态</th><th>操作</th></tr>
      </thead>
      <tbody>
        <tr v-for="u in users" :key="u.username">
          <td>{{ u.username }}</td>
          <td>
            <select :value="u.role" @change="setRole(u, $event.target.value)">
              <option>viewer</option><option>operator</option><option>admin</option>
            </select>
          </td>
          <td>{{ u.disabled ? '已停用' : '启用' }}</td>
          <td>
            <button @click="toggleUser(u)">{{ u.disabled ? '启用' : '停用' }}</button>
            <button @click="resetPw(u)">重置密码</button>
          </td>
        </tr>
      </tbody>
    </table>
    <p class="muted" v-else>暂无用户（点「刷新」加载）</p>

    <!-- ② 系统状态 -->
    <h3>② 系统状态</h3>
    <div class="row"><button @click="loadSystem">刷新</button></div>
    <ul class="kv" v-if="sys">
      <li v-for="(v, k) in sysFlat" :key="k"><b>{{ k }}</b>: {{ v }}</li>
    </ul>

    <!-- ③ 备份与恢复 -->
    <h3>③ 备份与恢复</h3>
    <div class="row">
      <label><input type="checkbox" v-model="incImages"/> 包含图片</label>
      <button @click="makeBackup">创建备份</button>
      <span class="muted">恢复前会自动生成 pre_restore 快照；请先停止进行中的任务</span>
    </div>
    <table class="tbl" v-if="backups.length">
      <thead>
        <tr><th>文件</th><th>大小</th><th>时间</th><th>操作</th></tr>
      </thead>
      <tbody>
        <tr v-for="b in backups" :key="b.name">
          <td class="mono small">{{ b.name }}</td>
          <td>{{ b.size_mb }} MB</td>
          <td>{{ b.created_at }}</td>
          <td>
            <button @click="download(b.name)">下载</button>
            <button class="danger" @click="restore(b.name)">恢复</button>
          </td>
        </tr>
      </tbody>
    </table>
    <p class="muted" v-else>暂无备份</p>

    <!-- ④ 待分配样本清理 -->
    <h3>④ 待分配样本清理</h3>
    <div class="row">
      <span>当前 pending：<b>{{ pendingCount }}</b> 张</span>
      <input v-model.number="purgeDays" type="number" min="1" style="width:80px"/> 天前的 pending
      <button class="danger" @click="purge">清理</button>
      <span v-if="purged !== null" class="muted">已删除 {{ purged }}</span>
      <button @click="gotoPool">到「待分配池」逐张处理 →</button>
    </div>

    <!-- ⑤ 审计日志 -->
    <h3>⑤ 审计日志</h3>
    <div class="row">
      <button :class="{ on: auditView === 'list' }" @click="auditView = 'list'">明细</button>
      <button :class="{ on: auditView === 'groups' }" @click="switchGroups">分组统计</button>
      <template v-if="auditView === 'groups'">
        <select v-model="auditGroupBy" @change="loadGroups">
          <option value="action">按 action</option>
          <option value="actor">按 actor</option>
          <option value="entity_type">按对象类型</option>
          <option value="entity_id">按对象 ID</option>
        </select>
        <select v-model="groupSort">
          <option value="count-desc">条数 ↓</option>
          <option value="count-asc">条数 ↑</option>
          <option value="key-asc">名称 ↑</option>
        </select>
      </template>
      <span class="muted" v-else>共 {{ auditTotal }} 条</span>
    </div>
    <div class="row">
      <input class="grow" v-model.trim="auditExpr"
             placeholder='表达式：action~=identity and actor=admin and ts>=2025-01-01'
             @keyup.enter="auditSearch"/>
      <button @click="auditSearch">搜索</button>
      <button @click="clearExpr">清空条件</button>
      <button @click="exportAuditCsv" :disabled="csvBusy">{{ csvBusy ? '导出中…' : '导出 CSV' }}</button>
      <button @click="auditHelpOpen = !auditHelpOpen">{{ auditHelpOpen ? '收起语法' : '语法?' }}</button>
    </div>
    <div v-if="auditHelpOpen" class="audit-help">
      <p>字段：action / actor / entity_type / entity_id / detail / ts；运算符：=、!=、~=（包含）、>、>=、<、<=（ts 支持比较）。</p>
      <p>组合：AND / OR / NOT / 括号；相邻条件可省略 AND；值含空格用引号；ts 格式 2025-01-31 或 2025-01-31 10:00。</p>
      <p>示例：action~=identity · (entity_type=sample or action~=purge) and not actor=api · detail~="迁移" and ts>=2025-01-01</p>
      <p>导出 CSV = 按「当前表达式 + 当前排序」导出全部匹配记录（非当前页）。</p>
    </div>
    <div v-if="auditErr" class="err">{{ auditErr }}</div>

    <template v-if="auditView === 'list'">
      <table class="tbl" v-if="audit.length">
        <thead>
          <tr>
            <th class="sortable" @click="auditSort('ts')">时间 {{ arrow('ts') }}</th>
            <th class="sortable" @click="auditSort('actor')">操作者 {{ arrow('actor') }}</th>
            <th class="sortable" @click="auditSort('action')">动作 {{ arrow('action') }}</th>
            <th class="sortable" @click="auditSort('entity_type')">对象 {{ arrow('entity_type') }}</th>
            <th>详情</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(a, i) in audit" :key="i">
            <td class="mono small">{{ a.ts }}</td>
            <td>{{ a.actor }}</td>
            <td>{{ a.action }}</td>
            <td class="mono small">{{ a.entity_type }}/{{ a.entity_id }}</td>
            <td class="mono small">{{ a.detail }}</td>
          </tr>
        </tbody>
      </table>
      <p class="muted" v-else>无匹配记录</p>
      <div class="row" v-if="auditTotal">
        <label class="small">每页
          <select v-model.number="auditPageSize" @change="auditPage = 1; loadAudit()">
            <option :value="20">20</option><option :value="50">50</option>
            <option :value="100">100</option><option :value="200">200</option>
          </select>
        </label>
        <button :disabled="auditPage <= 1" @click="auditPage--; loadAudit()">上一页</button>
        <span class="mono">第 {{ auditPage }} / {{ auditPages }} 页</span>
        <button :disabled="auditPage >= auditPages" @click="auditPage++; loadAudit()">下一页</button>
        <label class="small">跳至
          <input v-model.number="auditJump" type="number" min="1" :max="auditPages"
                 style="width:64px" @keyup.enter="auditJumpTo"/>
        </label>
        <button @click="auditJumpTo">跳转</button>
      </div>
    </template>
    <template v-else>
      <table class="tbl" v-if="auditGroupsView.length">
        <thead><tr><th>{{ groupLabel }}</th><th>条数</th></tr></thead>
        <tbody>
          <tr v-for="g in auditGroupsView" :key="g.key">
            <td class="mono small">{{ g.key }}</td>
            <td>{{ g.count }}</td>
          </tr>
        </tbody>
      </table>
      <p class="muted" v-else>无分组数据</p>
    </template>

    <!-- ⑥ 身份包导入 / 导出（Phase 6 收尾） -->
    <h3>⑥ 身份包导入 / 导出</h3>
    <div class="row">
      <label class="small">身份
        <select v-model="pkgId">
          <option value="">选择身份…</option>
          <option v-for="it in pkgIdentities" :key="it.id" :value="it.id">
            {{ it.display_name }}（{{ it.sample_count }} 张）
          </option>
        </select>
      </label>
      <label class="small"><input type="checkbox" v-model="pkgWithEmb"/> 包含特征（跨机免重提）</label>
      <button :disabled="!pkgId || pkgBusy" @click="exportPkg">导出 zip</button>
      <span class="flex1"></span>
      <label class="file-pill">导入身份包 zip
        <input type="file" accept=".zip" :disabled="pkgBusy" @change="importPkg"/>
      </label>
    </div>
    <p class="muted small">
      导出 = 单身份全量（样本图片 + 可选特征向量）。导入：包内含特征且模型空间一致 → 可直接检索；
      不含特征 → 按当前激活管线自动重提（样本多时较慢）；同名 / 同外部 ID 冲突以后端返回为准。
    </p>
    <pre v-if="pkgMsg" class="pkg-msg mono small">{{ pkgMsg }}</pre>
  </section>
</template>

<script setup>
import { computed, onActivated, onMounted, ref } from 'vue'
import * as api from '../api'
import { downloadFile } from '../auth'

/* ---- 用户 ---- */
const users = ref([])
const nu = ref({ name: '', password: '', role: 'operator' })
async function loadUsers() { try { users.value = await api.get('/auth/users') } catch { /* ignore */ } }
async function createUser() {
  try {
    await api.postJSON('/auth/users', { username: nu.value.name, password: nu.value.password, role: nu.value.role })
    nu.value = { name: '', password: '', role: 'operator' }
    await loadUsers()
  } catch (e) { alert(e.message) }
}
async function setRole(u, role) {
  try { await api.postJSON(`/auth/users/${u.username}/role`, { role }); await loadUsers() }
  catch (e) { alert(e.message) }
}
async function toggleUser(u) {
  try { await api.postJSON(`/auth/users/${u.username}/disabled`, { disabled: !u.disabled }); await loadUsers() }
  catch (e) { alert(e.message) }
}
async function resetPw(u) {
  const p = prompt(`为 ${u.username} 设置新密码（≥8 位）`)
  if (!p) return
  try { await api.postJSON(`/auth/users/${u.username}/reset-password`, { new_password: p }) }
  catch (e) { alert(e.message) }
}

/* ---- 系统 / 备份 / 清理 ---- */
const sys = ref(null)
const backups = ref([])
const incImages = ref(true)
const purgeDays = ref(30)
const purged = ref(null)
const pendingCount = computed(() => sys.value?.counts?.pending ?? '—')
const sysFlat = computed(() => {
  const o = {}
  for (const [k, v] of Object.entries(sys.value || {})) {
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      for (const [k2, v2] of Object.entries(v)) o[`${k}.${k2}`] = v2
    } else o[k] = v
  }
  return o
})
async function loadSystem() { try { sys.value = await api.get('/admin/system') } catch (e) { sys.value = { error: e.message } } }
async function loadBackups() { try { backups.value = await api.get('/admin/backups') } catch { /* ignore */ } }
async function makeBackup() {
  try { await api.postJSON('/admin/backup', { include_images: incImages.value }); await loadBackups() }
  catch (e) { alert(e.message) }
}
async function download(name) {
  try { await downloadFile(`/admin/backups/${encodeURIComponent(name)}`, name) }
  catch (e) { alert(e.message) }
}
async function restore(name) {
  if (!confirm(`确认用 ${name} 恢复？当前数据会先自动快照，完成后页面刷新。`)) return
  try {
    await api.postJSON('/admin/restore', { filename: name, confirm: true })
    alert('恢复完成，页面即将刷新')
    location.reload()
  } catch (e) { alert(e.message) }
}
async function purge() {
  try {
    purged.value = (await api.postJSON('/admin/purge-pending', { older_than_days: purgeDays.value })).purged
    await loadSystem()
  } catch (e) { alert(e.message) }
}
function gotoPool() { window.dispatchEvent(new CustomEvent('facelab:goto', { detail: 'pool' })) }

/* ---- 审计（表达式 / 排序 / 分页 / 分组 / CSV） ---- */
const auditView = ref('list')
const auditExpr = ref('')
const auditHelpOpen = ref(false)
const auditErr = ref('')
const audit = ref([])
const auditTotal = ref(0)
const auditPage = ref(1)
const auditPageSize = ref(20)
const auditJump = ref(1)
const auditSortBy = ref('ts')
const auditOrder = ref('desc')
const auditGroups = ref([])
const auditGroupBy = ref('action')
const groupSort = ref('count-desc')
const csvBusy = ref(false)

const auditPages = computed(() => Math.max(1, Math.ceil(auditTotal.value / auditPageSize.value)))
const groupLabel = computed(() =>
  ({ action: '动作', actor: '操作者', entity_type: '对象类型', entity_id: '对象 ID' }[auditGroupBy.value] || auditGroupBy.value))
const auditGroupsView = computed(() => {
  const g = [...auditGroups.value]
  if (groupSort.value === 'count-asc') g.sort((a, b) => a.count - b.count)
  else if (groupSort.value === 'key-asc') g.sort((a, b) => String(a.key).localeCompare(String(b.key), 'zh'))
  else g.sort((a, b) => b.count - a.count)
  return g
})

function auditParams(extra = {}) {
  const p = new URLSearchParams({ sort_by: auditSortBy.value, order: auditOrder.value, ...extra })
  if (auditExpr.value) p.set('expr', auditExpr.value)
  return p
}
async function loadAudit() {
  auditErr.value = ''
  try {
    const p = auditParams()
    p.set('limit', String(auditPageSize.value))
    p.set('offset', String((auditPage.value - 1) * auditPageSize.value))
    const r = await api.get(`/admin/audit?${p.toString()}`)
    audit.value = r.items || []
    auditTotal.value = r.total || 0
    auditJump.value = auditPage.value
  } catch (e) { auditErr.value = e.message }
}
function auditSearch() { auditPage.value = 1; loadAudit() }
function clearExpr() { auditExpr.value = ''; auditSearch() }
function auditSort(k) {
  if (auditSortBy.value === k) auditOrder.value = auditOrder.value === 'asc' ? 'desc' : 'asc'
  else { auditSortBy.value = k; auditOrder.value = k === 'ts' ? 'desc' : 'asc' }
  auditPage.value = 1; loadAudit()
}
const arrow = (k) => (auditSortBy.value === k ? (auditOrder.value === 'asc' ? '↑' : '↓') : '↕')
function auditJumpTo() {
  auditPage.value = Math.min(auditPages.value, Math.max(1, Number(auditJump.value) || 1))
  loadAudit()
}
async function loadGroups() {
  auditErr.value = ''
  try {
    const r = await api.get(`/admin/audit/groups?${auditParams().toString()}`)
    auditGroups.value = r.groups || []
  } catch (e) { auditErr.value = e.message }
}
function switchGroups() {
  auditView.value = 'groups'
  if (!auditGroups.value.length) loadGroups()
}
const stamp = () => {
  const d = new Date(), p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`
}
async function exportAuditCsv() {
  csvBusy.value = true; auditErr.value = ''
  try {
    await downloadFile(`/admin/audit/export?${auditParams().toString()}`, `audit-${stamp()}.csv`)
  } catch (e) { auditErr.value = e.message }
  finally { csvBusy.value = false }
}

/* ---- 身份包（Phase 6 收尾） ---- */
const pkgIdentities = ref([])
const pkgId = ref('')
const pkgWithEmb = ref(true)
const pkgBusy = ref(false)
const pkgMsg = ref('')
async function loadPkgIdentities() {
  try {
    const j = await api.get('/identities?limit=500')
    pkgIdentities.value = Array.isArray(j) ? j : (j.items || [])
    if (pkgId.value && !pkgIdentities.value.some(x => x.id === pkgId.value)) pkgId.value = ''
  } catch { /* ignore */ }
}
async function exportPkg() {
  if (!pkgId.value) return
  const it = pkgIdentities.value.find(x => x.id === pkgId.value)
  pkgBusy.value = true; pkgMsg.value = '导出中…'
  try {
    const safe = (it?.display_name || pkgId.value).replace(/[\\/:*?"<>|]/g, '_')
    await downloadFile(`/identities/${pkgId.value}/export?include_embeddings=${pkgWithEmb.value}`,
                       `${safe}.zip`)
    pkgMsg.value = '导出完成（见浏览器下载目录）'
  } catch (e) { pkgMsg.value = '导出失败：' + e.message }
  finally { pkgBusy.value = false }
}
async function importPkg(e) {
  const f = e.target.files?.[0]
  if (!f) return
  if (!confirm(`导入身份包「${f.name}」？如与现有身份冲突，以后端返回为准。`)) { e.target.value = ''; return }
  pkgBusy.value = true; pkgMsg.value = '导入中…'
  try {
    const fd = new FormData()
    fd.append('file', f)
    const j = await api.postForm('/identities/import', fd)
    pkgMsg.value = '导入完成：\n' + JSON.stringify(j, null, 2)
  } catch (e) { pkgMsg.value = '导入失败：' + e.message }
  finally { pkgBusy.value = false; e.target.value = '' }
}

onMounted(() => { loadUsers(); loadSystem(); loadBackups(); loadAudit(); loadPkgIdentities() })
onActivated(() => { loadSystem(); if (audit.value.length) loadAudit() })
</script>

<style scoped>
.sortable { cursor: pointer; user-select: none; white-space: nowrap; }
.sortable:hover { color: var(--accent); }
.audit-help { border: 1px dashed var(--line2); border-radius: 8px; padding: 8px 12px;
              font-size: 12px; color: var(--muted); margin: 6px 0; }
.audit-help p { margin: 2px 0; }
.grow { flex: 1; min-width: 280px; }
.file-pill { position: relative; display: inline-flex; align-items: center;
             border: 1px dashed var(--line2); border-radius: 6px; padding: 5px 12px;
             font-size: 13px; cursor: pointer; overflow: hidden; }
.file-pill input { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
.pkg-msg { border: 1px dashed var(--line2); border-radius: 8px; padding: 8px 12px;
           margin: 8px 0; white-space: pre-wrap; max-height: 200px; overflow: auto; }
</style>
