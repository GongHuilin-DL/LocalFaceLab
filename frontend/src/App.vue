<template>
  <Login v-if="!loggedIn" @ok="refreshMe" />
  <template v-else>
    <header class="top">
      <h1>LocalFaceLab</h1>
      <nav>
        <button v-for="t in tabs" :key="t.k" :class="{ on: cur === t.k }" @click="cur = t.k">{{ t.label }}</button>
      </nav>
      <div class="user">
        <button v-if="runningTasks > 0" class="task-badge" title="有视频任务在后台运行，点击进入视频导入页"
                @click="cur = 'vid'">⚡ 后台任务 × {{ runningTasks }}</button>
        <select class="theme-sel" :value="mode" title="界面主题"
                @change="setMode($event.target.value)">
          <option v-for="o in options" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
        <span class="muted">{{ me.username }} · {{ me.role }}</span>
        <button @click="onLogout">退出</button>
      </div>
    </header>
    <main>
      <KeepAlive>
        <component :is="current" />
      </KeepAlive>
    </main>
  </template>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { authed as apiAuthed, logout } from './auth'
import { useTheme } from './theme'
import { setMe } from './session'
import { connectTaskSocket, disconnectTaskSocket, onTaskEvent } from './tasks-socket'   // 批次 21
import Login from './pages/Login.vue'
import ImageWorkbench from './pages/ImageWorkbench.vue'
import Camera from './pages/Camera.vue'
import Identities from './pages/Identities.vue'
import SampleAdmin from './pages/SampleAdmin.vue'
import PendingPool from './pages/PendingPool.vue'
import VideoImport from './pages/VideoImport.vue'
import Settings from './pages/Settings.vue'
import Admin from './pages/Admin.vue'
import Help from './pages/Help.vue'

const { mode, setMode, options } = useTheme()
const loggedIn = ref(false)
const me = ref({ username: '', role: '' })
const cur = ref('wb')

const tabs = computed(() => {
  const arr = [
    { k: 'wb', label: '图像工作台', c: ImageWorkbench },
    { k: 'cam', label: '摄像头', c: Camera },
    { k: 'id', label: '身份库', c: Identities },
  ]
  if (me.value.role !== 'viewer') arr.push({ k: 'samples', label: '样本管理', c: SampleAdmin })
  arr.push(
    { k: 'pool', label: '待分配池', c: PendingPool },
    { k: 'vid', label: '视频导入', c: VideoImport },
    { k: 'set', label: '设置', c: Settings },
  )
  if (me.value.role === 'admin') arr.push({ k: 'admin', label: '管理', c: Admin })
  arr.push({ k: 'help', label: '使用帮助', c: Help })
  return arr
})
const current = computed(() => tabs.value.find((t) => t.k === cur.value)?.c)

async function refreshMe() {
  try {
    me.value = await apiAuthed('/auth/me')
    setMe(me.value)
    loggedIn.value = true
    connectTaskSocket()                    // 批次 21：登录成功后建立任务推送连接
  } catch { loggedIn.value = false }
}

function onLogout() {
  logout()
  loggedIn.value = false
  setMe(null)
  runningTasks.value = 0
  disconnectTaskSocket()                   // 批次 21：登出断开且不再重连
}

/* ---- 后台任务角标：10s 轮询兜底 + WS 事件节流加速（批次 21） ---- */
const runningTasks = ref(0)
async function pollTasksBadge() {
  if (!loggedIn.value) { runningTasks.value = 0; return }
  try {
    const rows = await apiAuthed('/tasks?limit=20')
    runningTasks.value = (Array.isArray(rows) ? rows : []).filter(
      (t) => t.type === 'video_import' && ['queued', 'running', 'cancelling'].includes(String(t.status))
    ).length
  } catch { /* 静默：角标非关键路径 */ }
}

let lastKick = 0
onTaskEvent(() => {
  const now = Date.now()
  if (now - lastKick < 1500) return
  lastKick = now
  pollTasksBadge()
})

function onGoto(e) {
  const k = e && e.detail
  if (tabs.value.some((t) => t.k === k)) cur.value = k
}

let taskTimer = null
onMounted(() => {
  refreshMe()
  window.addEventListener('facelab:goto', onGoto)
  pollTasksBadge()
  taskTimer = setInterval(pollTasksBadge, 10000)
})
onBeforeUnmount(() => {
  if (taskTimer) clearInterval(taskTimer)
  window.removeEventListener('facelab:goto', onGoto)
  disconnectTaskSocket()
})
</script>

<style scoped>
.app { min-height: 100vh; display: flex; flex-direction: column; }
.top { display: flex; align-items: center; gap: 16px; flex-wrap: wrap;
       padding: 10px 20px; border-bottom: 1px solid var(--border, #e5e7eb);
       background: var(--panel, #fff); position: sticky; top: 0; z-index: 50; }
.top h1 { font-size: 18px; margin: 0; color: var(--accent, #2563eb); }
nav { display: flex; gap: 6px; flex-wrap: wrap; }
nav button { border: 1px solid transparent; background: transparent; color: var(--muted, #6b7280);
             border-radius: 8px; padding: 6px 12px; font-size: 13px; cursor: pointer; }
nav button:hover { color: var(--accent, #2563eb); }
nav button.on { background: rgba(37, 99, 235, .1); color: var(--accent, #2563eb); font-weight: 600; }
.user { margin-left: auto; display: flex; align-items: center; gap: 10px; }
.muted { color: var(--muted, #6b7280); font-size: 12px; }
.task-badge { border: 1px solid var(--warn, #f59e0b); color: var(--warn, #f59e0b); background: transparent;
              border-radius: 999px; padding: 3px 10px; font-size: 12px; cursor: pointer; }
.task-badge:hover { filter: brightness(1.15); }
.theme-sel { border: 1px solid var(--border, #d1d5db); background: var(--panel, #fff); color: var(--text, #1f2937);
             border-radius: 6px; padding: 4px 6px; font-size: 12px; }
.user button { border: 1px solid var(--border, #d1d5db); background: var(--panel-2, #f9fafb); color: var(--text, #1f2937);
               border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer; }
main { flex: 1; }
</style>
