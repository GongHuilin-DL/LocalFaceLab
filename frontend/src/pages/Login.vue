<template>
  <div class="login-wrap">
    <form class="login" @submit.prevent="submit">
      <h2>LocalFaceLab</h2>

      <template v-if="mode === 'setup'">
        <p class="muted">首次使用：创建管理员账号（系统中还没有任何用户）</p>
        <input v-model="username" placeholder="管理员用户名（默认 admin）" autocomplete="username"/>
        <input v-model="password" type="password" placeholder="密码（至少 8 位）" autocomplete="new-password"/>
        <input v-model="password2" type="password" placeholder="确认密码" autocomplete="new-password"/>
        <button :disabled="busy || !canSetup">{{ busy ? '创建中…' : '创建并进入系统' }}</button>
        <p class="muted small">命令行方式：python scripts/manage_admin.py bootstrap</p>
      </template>

      <template v-else-if="mode === 'login'">
        <input v-model="username" placeholder="用户名" autocomplete="username"/>
        <input v-model="password" type="password" placeholder="密码" autocomplete="current-password"/>
        <button :disabled="busy || !username || !password">{{ busy ? '登录中…' : '登录' }}</button>
        <p class="muted small">忘记密码？在后端机器执行：<br/>
          <span class="mono">python scripts/manage_admin.py reset-password --username &lt;用户名&gt; --password "新密码"</span>
        </p>
      </template>

      <template v-else>
        <p class="muted">正在连接后端…</p>
      </template>

      <div class="err" v-if="error">{{ error }}</div>
    </form>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import * as api from '../api'
import { login, setToken } from '../auth'

const emit = defineEmits(['ok'])
const mode = ref('loading')            // loading | setup | login
const username = ref('admin')
const password = ref('')
const password2 = ref('')
const busy = ref(false)
const error = ref('')

const canSetup = computed(() =>
  username.value.trim().length > 0 &&
  password.value.length >= 8 &&
  password.value === password2.value)

onMounted(async () => {
  try {
    const st = await api.get('/auth/status')
    if (st.auth_enabled === false) { emit('ok'); return }   // auth 关闭的本机开发模式
    mode.value = st.needs_bootstrap ? 'setup' : 'login'
    if (st.needs_bootstrap) username.value = 'admin'
  } catch (e) {
    error.value = `无法连接后端（请确认 uvicorn 已启动）：${e.message}`
    mode.value = 'login'
  }
})

async function submit() {
  busy.value = true; error.value = ''
  try {
    if (mode.value === 'setup') {
      const res = await api.postJSON('/auth/bootstrap', {
        username: username.value.trim(), password: password.value,
      })
      setToken(res.token)                     // 初始化成功即登录
    } else {
      await login(username.value.trim(), password.value)
    }
    emit('ok')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>
