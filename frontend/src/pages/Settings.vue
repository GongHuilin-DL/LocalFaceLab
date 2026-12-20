<template>
  <section>
    <h2>设置 · 模型与迁移中心</h2>

    <h3>账号</h3>
    <div class="row" v-if="authEnabled">
      <input v-model="pw.old" type="password" placeholder="当前密码" autocomplete="current-password"/>
      <input v-model="pw.n1" type="password" placeholder="新密码(≥8位)" autocomplete="new-password"/>
      <button @click="changePw">修改密码</button>
      <span :class="pwOk ? 'ok' : 'err'" v-if="pwMsg">{{ pwMsg }}</span>
    </div>
    <p class="muted" v-else>auth_enabled=false（本机开发模式），无需登录与改密</p>

    <h3>模型与索引</h3>
    <div class="row">
      <button @click="load">刷新</button>
      <span class="muted">特征按 model_id 隔离；切换模型后新入库样本使用当前启用模型，{{
        isAdmin ? '旧样本需迁移（见下方）' : '旧样本需 admin 执行迁移后才能在该管线识别'
      }}</span>
    </div>
    <table class="tbl" v-if="models.length">
      <thead>
        <tr>
          <th>启用</th><th>pipeline</th><th>detector</th><th>embedder</th>
          <th>embeddings</th><th>index</th><th>一致</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="m in models" :key="m.id">
          <td>
            <!-- 批次 20：切换管线 = operator+（后端 auth_guard 对非 /admin 写操作的要求） -->
            <input type="radio" name="active-pipeline" :checked="m.active"
                   :disabled="!writable" @change="askSwitch(m.id)"/>
          </td>
          <td><b>{{ m.id }}</b><span v-if="m.active" class="ok small"> ← 当前</span></td>
          <td>{{ m.detector || '—' }}</td>
          <td>{{ m.embedder || '—' }}</td>
          <td>{{ m.embeddings }}</td>
          <td>{{ m.index_count }}</td>
          <td>{{ m.consistent == null ? '—' : (m.consistent ? '✅' : '❌') }}</td>
          <td>
            <!-- 批次 20：/admin/reindex 仅 admin -->
            <button v-if="isAdmin" :disabled="!m.embeddings" @click="reindex(m.id)">重建索引</button>
            <span v-else class="muted">—</span>
          </td>
        </tr>
      </tbody>
    </table>
    <p class="muted" v-else>未加载到模型列表</p>

    <!-- 迁移缺口引导（批次4；批次 20 起仅 admin：缺口估算依赖 /admin/system 计数） -->
    <div class="mig-banner" v-if="isAdmin && activeName">
      <span>
        当前激活 <b>{{ activeName }}</b>：特征 <b>{{ activeEmb }}</b> / active 样本约
        <b>{{ activeSamples }}</b>
        <template v-if="needMigrate > 0"> —— 预计待迁移 <b class="warn">{{ needMigrate }}</b> 条</template>
        <template v-else> —— 特征已齐，可直接全库核查</template>
      </span>
      <button v-if="needMigrate > 0" @click="migTarget = activeName">去迁移 ↓</button>
    </div>

    <template v-if="isAdmin">
      <h3>跨模型特征迁移（reextract）</h3>
      <div class="row">
        <label class="small">目标管线
          <select v-model="migTarget">
            <option v-for="m in models" :key="m.id" :value="m.id">
              {{ m.id }}{{ m.active ? '（当前）' : '' }}
            </option>
          </select>
        </label>
        <label class="small"><input type="checkbox" v-model="migOverwrite"/> 覆盖已有特征</label>
        <button :disabled="migRunning || !migTarget" @click="runMigrate">
          {{ migRunning ? '迁移中…' : '执行迁移' }}
        </button>
        <span v-if="migMsg" :class="migErr ? 'err' : 'ok'">{{ migMsg }}</span>
      </div>
      <p class="muted small">
        迁移 = 用目标管线的 embedder 为库中已有样本补齐特征（逐条事务、失败逐条返回，索引同步写入）。
        单次上限 500，超出按提示分批。目标可选非当前管线 = 提前备好新空间，切换后零空窗。
      </p>
      <div class="mig-result" v-if="migResult">
        <div>
          新增/更新 <b>{{ migResult.processed }}</b> · 已有跳过 {{ migResult.skipped_have }} ·
          缺图跳过 {{ migResult.skipped_nofile }} ·
          失败 <b :class="migResult.failed.length ? 'err' : ''">{{ migResult.failed.length }}</b>
        </div>
        <div v-for="(f, i) in migResult.failed" :key="i" class="err small">✕ {{ f.sample_id }} — {{ f.error }}</div>
        <div class="row" v-if="migResult.processed">
          <button @click="load">刷新模型表</button>
          <button @click="gotoReview">去「身份库」全库核查 →</button>
          <span class="muted small">旧建议可能已变化；若上表「一致」为 ❌ 再执行重建索引</span>
        </div>
      </div>
    </template>
    <p class="muted" v-else>跨模型特征迁移、重建索引与数据治理仅 admin 角色可用（角色说明见「使用帮助」）。</p>

    <template v-if="isAdmin">
      <h3>数据治理（待分配池）</h3>
      <div class="row">
        <span>pending 未分配样本：<b>{{ sysCounts.pending ?? '—' }}</b> 张（全库样本 {{ sysCounts.samples ?? '—' }}）</span>
        <label class="small">清理
          <input v-model.number="purgeDays" type="number" min="1" max="365" style="width: 64px"/> 天前
        </label>
        <button :disabled="purging" @click="purgePending">{{ purging ? '清理中…' : '执行清理' }}</button>
        <button @click="loadSystem">刷新计数</button>
      </div>
      <div :class="purgeOk ? 'ok' : 'err'" v-if="purgeMsg">{{ purgeMsg }}</div>

      <!-- 批次 20：文件完整性体检 + 失效样本记录清理（/admin/integrity/purge，两段式） -->
      <div class="row">
        <span>
          文件完整性：缺失原图
          <b :class="integrity.missing_original ? 'err' : ''">{{ integrity.missing_original ?? '—' }}</b>
          · 缺失对齐图
          <b :class="integrity.missing_aligned ? 'err' : ''">{{ integrity.missing_aligned ?? '—' }}</b>
        </span>
        <button :disabled="purgeIntBusy" @click="purgeIntegrity">
          {{ purgeIntBusy ? '检查中…' : '清理失效样本记录' }}
        </button>
        <span class="muted small">仅清「原图+对齐图均缺失」的记录；先预览确认再执行，特征与索引键同步移除。</span>
      </div>
      <div :class="purgeIntOk ? 'ok' : 'err'" v-if="purgeIntMsg">{{ purgeIntMsg }}</div>

      <p class="muted small">
        pending = 视频/URL 导入后尚未指派身份的人脸样本；保留期遵循数据最小化原则
        （默认建议 30 天，对应 configs/models.yaml 的 ingest.pending_retention_days）。清理不可恢复。
      </p>
    </template>

    <h3>系统体检</h3>
    <div class="row">
      <button @click="healthCheck" :disabled="healthLoading">{{ healthLoading ? '检查中…' : '体检' }}</button>
      <span v-if="healthStatus" :class="healthStatus === 'ok' ? 'ok' : 'warn'">
        后端 {{ healthStatus }}（degraded = 模型未就绪）· 版本 {{ appVersion || '—' }}
      </span>
    </div>

    <h3>阈值与质量参数（只读，标定后在 configs/models.yaml 调整）</h3>
    <ul class="kv" v-if="Object.keys(configFlat).length">
      <li v-for="(v, k) in configFlat" :key="k"><b>{{ k }}</b>: {{ v }}</li>
    </ul>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import * as api from '../api'
import { me } from '../session'        // 批次 20

const models = ref([])
const config = ref(null)
const pw = ref({ old: '', n1: '' })
const pwMsg = ref('')
const pwOk = ref(false)
const authEnabled = ref(true)

// ---- 跨模型迁移（批次4） ----
const migTarget = ref('')
const migOverwrite = ref(false)
const migRunning = ref(false)
const migResult = ref(null)
const migMsg = ref('')
const migErr = ref(false)

// ---- 数据治理 / 体检 ----
const sysCounts = ref({})
const appVersion = ref('')
const purgeDays = ref(30)
const purging = ref(false)
const purgeMsg = ref('')
const purgeOk = ref(false)
const healthStatus = ref('')
const healthLoading = ref(false)

// ---- 批次 20：角色门禁（与 deps.auth_guard 对齐：/admin/* 仅 admin；写操作 operator+） ----
const isAdmin = computed(() => !authEnabled.value || me.value.role === 'admin')
const writable = computed(() => !authEnabled.value || ['operator', 'admin'].includes(me.value.role))

// ---- 批次 20：文件完整性 / 失效记录清理 ----
const integrity = ref({})
const purgeIntBusy = ref(false)
const purgeIntMsg = ref('')
const purgeIntOk = ref(false)

const configFlat = computed(() => {
  const out = {}
  for (const [k, v] of Object.entries(config.value || {})) {
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      for (const [k2, v2] of Object.entries(v)) out[`${k}.${k2}`] = v2
    } else {
      out[k] = v
    }
  }
  return out
})

const activeRow = computed(() => models.value.find(m => m.active) || null)
const activeName = computed(() => activeRow.value?.id || '')
const activeEmb = computed(() => activeRow.value?.embeddings ?? 0)
const activeSamples = computed(() =>
  Math.max(0, (sysCounts.value.samples || 0) - (sysCounts.value.pending || 0)))
const needMigrate = computed(() => Math.max(0, activeSamples.value - activeEmb.value))

async function load() {
  try {
    models.value = await api.get('/models')
    if (!migTarget.value && activeName.value) migTarget.value = activeName.value
    config.value = await api.get('/config')
    const me2 = await api.get('/auth/me').catch(() => null)
    authEnabled.value = !me2 || me2.auth_enabled !== false
  } catch { /* 不阻塞页面 */ }
  loadSystem()
}

async function loadSystem() {
  if (!isAdmin.value) return            // 批次 20：非 admin 不请求 /admin/*（避免 403 噪音）
  try {
    const s = await api.get('/admin/system')
    sysCounts.value = s.counts || {}
    appVersion.value = s.app_version || ''
    integrity.value = s.integrity || {}  // 批次 20
  } catch { /* 忽略 */ }
}

async function askSwitch(id) {
  const to = models.value.find(m => m.id === id)
  let tip
  if (isAdmin.value) {
    const need = Math.max(0, activeSamples.value - (to?.embeddings ?? 0))
    tip = need > 0
      ? `\n切换后预计还需迁移 ${need} 条旧样本特征（下方「跨模型特征迁移」一键完成）。`
      : '\n该管线特征已齐，切换后可直接全库核查。'
  } else {
    // 批次 20：operator 可切管线但无迁移权限 —— 明确告知后果
    tip = '\n注意：旧样本特征需 admin 在本页执行「跨模型特征迁移」补齐；完成前旧样本在该管线下的识别可能无命中。'
  }
  if (!confirm(`切换激活管线到「${id}」？新入库样本将使用新模型。${tip}`)) {
    await load()          // 取消 → 重渲染让 radio 回弹
    return
  }
  try {
    await api.postJSON('/models/active', { pipeline: id })
    migTarget.value = id
    await load()
  } catch (e) { alert(e.message); await load() }
}

async function reindex(id) {
  if (!confirm(`重建 ${id} 的 FAISS 索引（以数据库为准）？`)) return
  try {
    await api.postJSON('/admin/reindex', { model_id: id })
    await load()
  } catch (e) { alert(e.message) }
}

async function runMigrate() {
  if (!migTarget.value) return
  migRunning.value = true; migMsg.value = ''; migErr.value = false; migResult.value = null
  try {
    migResult.value = await api.postJSON('/admin/reextract', {
      pipeline: migTarget.value, overwrite: migOverwrite.value, limit: 500,
    })
    await load()          // embeddings / 一致 列刷新
  } catch (e) {
    migErr.value = true
    migMsg.value = e.message   // 例：目标样本 N 个，超过单次上限 500 —— 请分批
  } finally { migRunning.value = false }
}

function gotoReview() {
  window.dispatchEvent(new CustomEvent('facelab:goto', { detail: 'id' }))
}

async function purgePending() {
  const days = Math.max(1, Number(purgeDays.value) || 30)
  if (!confirm(`删除 ${days} 天前的全部待分配样本？不可恢复（含图片文件与特征、索引同步移除）。`)) return
  purging.value = true; purgeMsg.value = ''
  try {
    const j = await api.postJSON('/admin/purge-pending', { older_than_days: days })
    purgeOk.value = true
    purgeMsg.value = `已清理 ${j.purged} 条（保留 ${j.older_than_days} 天内）`
    await loadSystem()
  } catch (e) { purgeOk.value = false; purgeMsg.value = e.message }
  finally { purging.value = false }
}

// ---- 批次 20：失效样本记录清理（预览 → 确认，两段式） ----
async function purgeIntegrity() {
  purgeIntBusy.value = true; purgeIntMsg.value = ''
  try {
    const pre = await api.postJSON('/admin/integrity/purge', { confirm: false })
    if (!pre.candidates) {
      purgeIntOk.value = true
      purgeIntMsg.value = '没有失效记录（体检 missing 均为 0，或文件仍部分存在）'
      return
    }
    if (!confirm(`将清理 ${pre.candidates} 条失效样本记录（原图+对齐图均缺失），并同步清特征与索引键。继续？`)) return
    const r = await api.postJSON('/admin/integrity/purge', { confirm: true })
    purgeIntOk.value = true
    purgeIntMsg.value = `已清理 ${r.purged} 条` + (r.by_model ? `；索引键移除 ${JSON.stringify(r.by_model)}` : '')
    await loadSystem()
  } catch (e) { purgeIntOk.value = false; purgeIntMsg.value = e.message }
  finally { purgeIntBusy.value = false }
}

async function healthCheck() {
  healthLoading.value = true
  try {
    const h = await api.get('/health')
    healthStatus.value = h.status || '—'
  } catch (e) { healthStatus.value = '异常：' + e.message }
  finally { healthLoading.value = false }
}

async function changePw() {
  pwOk.value = false
  pwMsg.value = ''
  if ((pw.value.n1 || '').length < 8) {
    pwMsg.value = '新密码至少 8 位'
    return
  }
  try {
    await api.postJSON('/auth/change-password', {
      old_password: pw.value.old,
      new_password: pw.value.n1,
    })
    pwOk.value = true
    pwMsg.value = '已修改，下次登录使用新密码'
    pw.value = { old: '', n1: '' }
  } catch (e) { pwMsg.value = e.message }
}

onMounted(load)
</script>

<style scoped>
.mig-banner { border: 1px solid var(--warn); background: rgba(245, 158, 11, .08);
              border-radius: 8px; padding: 10px 12px; margin: 10px 0; font-size: 13px;
              display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.mig-result { border: 1px dashed var(--line2); border-radius: 8px; padding: 8px 12px;
              margin: 8px 0; font-size: 13px; }
</style>
