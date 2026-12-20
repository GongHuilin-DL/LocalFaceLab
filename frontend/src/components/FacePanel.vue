<template>
  <div class="panel">
    <div v-if="!imgUrl" class="empty">选择或截取一张图片开始</div>
    <template v-else>
      <FaceImage :src="imgUrl" :faces="faces" v-model:selected="selected" />
      <div class="row">
        <button :disabled="busy || !writable || !faces.length" @click="doRecognize">识别 (1:N)</button>
        <button :disabled="busy || !writable || !faces.length || batchRunning" @click="recognizeAll">
          {{ batchRunning ? `批量识别中 ${batchDone}/${faces.length}` : '批量识别全部' }}
        </button>
        <span class="muted">已选 #{{ selected }} / {{ faces.length }} · 模型 {{ modelId }}</span>
        <span v-if="!writable" class="muted small">viewer 只读：识别/入库等操作需 operator 及以上角色</span>
      </div>
      <div class="row" v-if="faces.length">
        <select v-model="enrollId">
          <option value="">— 新建身份 —</option>
          <option v-for="i in identities" :key="i.id" :value="i.id">{{ i.display_name }} ({{ i.sample_count }})</option>
        </select>
        <input v-if="!enrollId" v-model="newName" placeholder="新身份名称" />
        <button :disabled="busy || !writable || (!enrollId && !newName.trim())" @click="doEnroll">入库</button>
        <span class="muted small">{{ writable ? '把当前选中人脸入库（policy=index）' : '入库/并入需 operator 角色' }}</span>
      </div>
      <div class="row" v-if="faces.length">
        <select v-model="verifyId">
          <option value="">— 验证身份 (1:1)：选择身份 —</option>
          <option v-for="i in identities" :key="i.id" :value="i.id">{{ i.display_name }}</option>
        </select>
        <button :disabled="busy || !writable || verifyBusy || !verifyId" @click="doVerifyIdentity">
          {{ verifyBusy ? '验证中…' : '验证' }}
        </button>
        <span class="muted small">图内最优脸 × 该身份全部模板（取最大相似度）</span>
      </div>
      <div v-if="error" class="err">{{ error }}</div>
      <div v-if="verifyResult" class="result">
        <div v-if="verifyResult.status === 'no_face'" class="warn">未检测到人脸</div>
        <div v-else-if="verifyResult.status === 'no_templates'" class="warn">该身份在当前模型下还没有模板（先迁移/入库后再试）</div>
        <div v-else-if="verifyResult.status === 'quality_rejected'" class="warn">人脸质量不足：{{ (verifyResult.reasons || []).join(', ') }}</div>
        <div v-else-if="verifyResult.matched === undefined" class="warn">未识别的验证结果：{{ verifyResult.status || '未知' }}</div>
        <div v-else :class="verifyResult.matched ? 'ok' : 'warn'">
          {{ verifyResult.matched ? '✅ 是该身份' : '❌ 不是该身份' }} · 相似度 {{ fmtSim(verifyResult.similarity) }}<span v-if="verifyResult.templates != null"> · 模板 {{ verifyResult.templates }} 张</span>
        </div>
      </div>
      <div v-if="result" class="result">
        <div v-if="result.status === 'matched'" class="ok">✅ 匹配: {{ result.candidates[0].display_name }} ({{ result.candidates[0].score.toFixed(3) }})</div>
        <div v-else-if="result.status === 'ambiguous'" class="warn">⚠️ 存在候选但置信度不足，需人工确认（匹配阈值 {{ result.thresholds?.match }}）</div>
        <div v-else-if="result.status === 'no_match'" class="warn">未匹配到库内身份（阈值 {{ result.thresholds?.match }}）—— 可直接入库新建，或并入下方候选身份</div>
        <div v-else-if="result.status === 'index_empty'" class="warn">
          当前模型 {{ result.model_id }} 的检索索引为空
          <span class="muted">—— 若刚切换管线，请先到「设置 → 跨模型特征迁移」补齐旧样本特征</span>
          <button @click="gotoSettings">去设置页迁移 →</button>
        </div>
        <div v-else-if="result.status === 'no_face'" class="warn">未检测到人脸</div>
        <div v-else-if="result.status === 'quality_rejected'" class="warn">人脸质量不足: {{ result.reasons.join(', ') }}</div>
        <div v-else-if="result.status === 'enrolled'" class="ok">✅ 入库 {{ result.enrolled.length }} 张<span v-if="result.rejected.length">，{{ result.rejected.length }} 张被拒绝（{{ result.rejected.map(r => r.reasons.join('/')).join('; ') }}）</span></div>
        <ul v-if="result.candidates && result.candidates.length" class="cands">
          <li v-for="c in result.candidates" :key="c.identity_id + c.sample_id">
            <img :src="api.sampleImageUrl(c.sample_id)" />
            <span>{{ c.display_name }}</span><b>{{ c.score.toFixed(3) }}</b>
            <button :disabled="busy || !writable" @click="enrollInto(c.identity_id)"
                    title="把当前选中人脸入库到该身份">并入此身份</button>
            <button v-if="writable" @click="viewSamples(c.identity_id)"
                    title="到「样本管理」页查看该身份全部样本">查看样本</button>
          </li>
        </ul>
      </div>

      <div v-if="batchRows.length" class="result">
        <div class="muted">批量识别结果（每张脸取最优候选；当前激活模型空间）</div>
        <ul class="cands">
          <li v-for="r in batchRows" :key="r.index">
            <span class="mono">#{{ r.index }}</span>
            <template v-if="r.name">
              <img :src="api.sampleImageUrl(r.sample_id)" />
              <span>{{ r.name }}</span><b>{{ r.score.toFixed(3) }}</b>
              <button v-if="writable && r.identity_id" @click="viewSamples(r.identity_id)">查看样本</button>
            </template>
            <span v-else class="muted">{{ r.note }}</span>
          </li>
        </ul>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import FaceImage from './FaceImage.vue'
import * as api from '../api'
import { canWrite, pendingSampleIdentity } from '../session'

/* 批次 23：RBAC 对齐（auth_guard 对全部 POST 要求 operator+，viewer 仅浏览）
   + 验证身份(1:1) + 候选/批量行「查看样本」深链（跳样本管理页定位身份）。 */
const writable = computed(() => canWrite())

const imgUrl = ref(''), imgBlob = ref(null), faces = ref([]), selected = ref(0), modelId = ref('')
const busy = ref(false), error = ref(''), result = ref(null)
const identities = ref([]), enrollId = ref(''), newName = ref('')
const batchRows = ref([]), batchRunning = ref(false), batchDone = ref(0)
const verifyId = ref(''), verifyBusy = ref(false), verifyResult = ref(null)

async function loadIdentities() {
  try { identities.value = await api.get('/identities?limit=200') } catch {}
}

async function setImage(file) {
  result.value = null; verifyResult.value = null; error.value = ''; selected.value = 0
  batchRows.value = []
  imgBlob.value = await api.downscale(file)
  if (imgUrl.value) URL.revokeObjectURL(imgUrl.value)
  imgUrl.value = URL.createObjectURL(imgBlob.value)
  busy.value = true
  try {
    const res = await api.detect(imgBlob.value)
    faces.value = res.faces; modelId.value = res.model_id
    await loadIdentities()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}

async function doRecognize() {
  busy.value = true; error.value = ''
  try { result.value = await api.recognize(imgBlob.value, selected.value) }
  catch (e) { error.value = e.message } finally { busy.value = false }
}

const STATUS_TEXT = { no_match: '无匹配', index_empty: '索引为空', no_face: '无人脸', quality_rejected: '质量不足' }

async function recognizeAll() {
  batchRunning.value = true; batchRows.value = []; batchDone.value = 0; error.value = ''
  try {
    for (let i = 0; i < faces.value.length; i++) {
      try {
        const r = await api.recognize(imgBlob.value, i)
        const c = r.candidates && r.candidates[0]
        if (c && (r.status === 'matched' || r.status === 'ambiguous')) {
          batchRows.value.push({ index: i, name: c.display_name, score: c.score,
                                 sample_id: c.sample_id, identity_id: c.identity_id })
        } else {
          batchRows.value.push({ index: i, note: STATUS_TEXT[r.status] || r.status })
        }
      } catch (e) { batchRows.value.push({ index: i, note: '失败：' + e.message }) }
      batchDone.value = i + 1
    }
  } finally { batchRunning.value = false }
}

async function doEnroll() {
  busy.value = true; error.value = ''
  try {
    let id = enrollId.value
    if (!id) {
      const c = await api.postJSON('/identities', { display_name: newName.value.trim() })
      id = c.id; enrollId.value = id
    }
    const res = await api.addSample(id, imgBlob.value, 'index', selected.value)
    result.value = { status: 'enrolled', ...res }
    await loadIdentities()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}

async function enrollInto(identityId) {
  busy.value = true; error.value = ''
  try {
    const res = await api.addSample(identityId, imgBlob.value, 'index', selected.value)
    result.value = { status: 'enrolled', ...res }
    enrollId.value = identityId
    await loadIdentities()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}

async function doVerifyIdentity() {
  if (!verifyId.value || verifyBusy.value) return
  verifyBusy.value = true; error.value = ''; verifyResult.value = null
  try {
    verifyResult.value = await api.postForm(`/identities/${verifyId.value}/verify`,
                                            api.blobToForm(imgBlob.value))
  } catch (e) { error.value = e.message } finally { verifyBusy.value = false }
}

function viewSamples(identityId) {
  pendingSampleIdentity.value = identityId
  window.dispatchEvent(new CustomEvent('facelab:goto', { detail: 'samples' }))
}

function gotoSettings() { window.dispatchEvent(new CustomEvent('facelab:goto', { detail: 'set' })) }
const fmtSim = (v) => (typeof v === 'number' ? v.toFixed(4) : '—')

onMounted(loadIdentities)
defineExpose({ setImage })
</script>

<style scoped>
.cands li { flex-wrap: wrap; }
.cands button { padding: 2px 8px; font-size: 12px; }
.result > div { line-height: 1.6; }
</style>
