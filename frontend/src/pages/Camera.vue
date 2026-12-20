<template>
  <section>
    <h2>摄像头采集</h2>
    <div class="row">
      <button @click="start" :disabled="streaming">开启摄像头</button>
      <button @click="capture" :disabled="!streaming">抓拍</button>
      <button @click="stop" :disabled="!streaming">关闭</button>
      <select v-if="devices.length > 1" v-model="deviceId" @change="onDeviceChange" title="选择摄像头">
        <option v-for="d in devices" :key="d.deviceId" :value="d.deviceId">
          {{ d.label || d.deviceId.slice(0, 8) }}
        </option>
      </select>
      <span class="muted" v-if="streaming">预览中{{ mirrored ? '（镜像仅预览）' : '' }}</span>
    </div>
    <div class="cam-wrap">
      <video v-show="streaming" ref="videoEl" autoplay playsinline muted
             :class="{ mirror: mirrored }"></video>
      <div class="cam-side">
        <div class="row">
          <label class="small">
            <input type="checkbox" v-model="autoOn" :disabled="!streaming" @change="toggleAuto"/> 自动识别
          </label>
          <select v-model.number="autoInterval" :disabled="!autoOn" @change="restartAuto">
            <option :value="2">2s</option><option :value="3">3s</option>
            <option :value="5">5s</option><option :value="10">10s</option>
          </select>
          <label class="small"><input type="checkbox" v-model="mirrored"/> 镜像预览</label>
        </div>
        <div class="auto-status" v-if="autoOn && streaming">
          <span :class="lastAuto && lastAuto.matched ? 'ok' : 'muted'">
            {{ lastAuto ? `${lastAuto.time} · ${lastAuto.text}` : '等待下一次抓拍…' }}
          </span>
        </div>
        <div class="captures" v-if="captures.length">
          <div class="muted small">最近抓拍（点击载入下方工作台详查；保留 12 张）</div>
          <div class="cap-row">
            <img v-for="c in captures" :key="c.t" :src="c.url" :title="c.time" @click="openCapture(c)" alt=""/>
          </div>
        </div>
      </div>
    </div>
    <FacePanel ref="panel" />
    <p class="muted">
      摄像头接口要求安全上下文：localhost 可直接使用；局域网访问需 HTTPS。
      切换分页卡会自动关闭摄像头（隐私保护），回到本页需重新开启。
    </p>
  </section>
</template>
<script setup>
import { onActivated, onDeactivated, onUnmounted, ref } from 'vue'
import FacePanel from '../components/FacePanel.vue'
import * as api from '../api'

const videoEl = ref(), panel = ref(), streaming = ref(false)
const devices = ref([]), deviceId = ref('')
const autoOn = ref(false), autoInterval = ref(3), mirrored = ref(false)
const lastAuto = ref(null)
const captures = ref([])
let stream = null, timer = null, autoBusy = false

const STATUS_TEXT = { no_match: '无匹配', index_empty: '索引为空（先迁移特征）',
                    no_face: '无人脸', quality_rejected: '质量不足' }

async function start() {
try {
  const cons = deviceId.value
    ? { deviceId: { exact: deviceId.value }, width: { ideal: 1280 } }
    : { width: { ideal: 1280 } }
  stream = await navigator.mediaDevices.getUserMedia({ video: cons })
  videoEl.value.srcObject = stream
  streaming.value = true
  await listDevices()
  if (autoOn.value) restartAuto()
} catch (e) { alert('摄像头开启失败：' + e.message) }
}

async function listDevices() {
try {
  const all = await navigator.mediaDevices.enumerateDevices()
  devices.value = all.filter(d => d.kind === 'videoinput')
  if (!deviceId.value && devices.value.length) deviceId.value = devices.value[0].deviceId
} catch { /* 忽略 */ }
}

async function onDeviceChange() {
if (!streaming.value) return
stopStreamOnly()
await start()
}

function stopStreamOnly() {
stream?.getTracks().forEach(t => t.stop())
stream = null
streaming.value = false
stopAuto()
}
function stop() { stopStreamOnly() }

function grabFrame(mime = 'image/jpeg', q = 0.92) {
const v = videoEl.value, c = document.createElement('canvas')
c.width = v.videoWidth; c.height = v.videoHeight
c.getContext('2d').drawImage(v, 0, 0)
return new Promise(res => c.toBlob(res, mime, q))
}

function capture() {
if (!streaming.value) return
grabFrame().then(b => {
  if (!b) return
  addCapture(b)
  panel.value?.setImage(b)
})
}

function addCapture(blob) {
const url = URL.createObjectURL(blob)
captures.value.unshift({ url, blob, t: Date.now(), time: new Date().toLocaleTimeString() })
if (captures.value.length > 12) {
  const old = captures.value.pop()
  URL.revokeObjectURL(old.url)
}
}
function openCapture(c) { panel.value?.setImage(c.blob) }

// ---- 自动识别（串行，避免 GPU 抢占） ----
function toggleAuto() { autoOn.value ? restartAuto() : stopAuto() }
function restartAuto() {
stopAuto()
if (!autoOn.value || !streaming.value) return
timer = setInterval(autoTick, Math.max(1, autoInterval.value) * 1000)
}
function stopAuto() { if (timer) { clearInterval(timer); timer = null } }
async function autoTick() {
if (autoBusy || !streaming.value) return
autoBusy = true
try {
  const blob = await grabFrame('image/jpeg', 0.85)
  const r = await api.recognize(blob, 0)     // 检测器已按 det_score 降序，取 0 号脸
  const cand = r.candidates && r.candidates[0]
  let text, matched = false
  if (r.status === 'matched') { text = `✅ ${cand.display_name}（${cand.score.toFixed(3)}）`; matched = true }
  else if (r.status === 'ambiguous') text = cand ? `⚠️ 疑似 ${cand.display_name}（${cand.score.toFixed(3)}）` : '⚠️ 置信度不足'
  else text = STATUS_TEXT[r.status] || r.status
  lastAuto.value = { text, matched, time: new Date().toLocaleTimeString() }
} catch (e) { lastAuto.value = { text: '识别失败：' + e.message, matched: false } }
finally { autoBusy = false }
}

// ---- KeepAlive 生命周期：切页自动停流（隐私），回页状态保留、需重开摄像头 ----
onDeactivated(() => { stopStreamOnly() })
onActivated(() => { /* 状态保留 */ })
onUnmounted(() => {
stopStreamOnly()
captures.value.forEach(c => URL.revokeObjectURL(c.url))
})
</script>
<style scoped>
.cam-wrap { display: flex; gap: 14px; align-items: flex-start; flex-wrap: wrap; }
.cam-wrap video { width: 460px; max-width: 100%; background: #000; border-radius: 8px; }
video.mirror { transform: scaleX(-1); }
.cam-side { flex: 1; min-width: 260px; }
.auto-status { margin: 8px 0; font-size: 14px; }
.captures { margin-top: 8px; }
.cap-row { display: flex; gap: 6px; flex-wrap: wrap; }
.cap-row img { width: 72px; height: 72px; object-fit: cover; border-radius: 6px;
             border: 1px solid var(--line2); cursor: pointer; }
</style>
