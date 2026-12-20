/* 会话态共享（批次 14/15/20）：
   - me：当前登录用户（App.vue 在 refreshMe / 退出时写入；页面只读）
   - pendingSampleIdentity / pendingWorkbenchBlob：跨页深链参数
   - canWrite/isViewer：与后端 auth_guard 对齐（/admin/* 仅 admin；写操作 operator+）
   批次 20：auth_enabled=false（本机开发）时后端 auth_guard 全量放行，但 /auth/me
   可能不携带角色 —— 此时按 admin 对齐前端，保证管理 tab / 迁移面板 / 数据治理可见。 */
   import { ref } from 'vue'

   export const me = ref({ username: '', role: '' })
   export const pendingSampleIdentity = ref(null)
   export const pendingWorkbenchBlob = ref(null)
   
   export function setMe(u) {
     if (u && u.auth_enabled === false) {
       // 本机开发模式：后端全量放行 → UI 按 admin 呈现
       me.value = { username: u.username || 'dev', role: 'admin' }
       return
     }
     me.value = u ? { username: u.username || '', role: u.role || '' }
                  : { username: '', role: '' }
   }
   
   export function isViewer() { return me.value.role === 'viewer' }
   export function canWrite() { return me.value.role === 'operator' || me.value.role === 'admin' }
   