/* 任务进度 WebSocket 客户端（批次 21）
   后端：GET /ws/tasks?token=<jwt>（注意：无 /api/v1 前缀，ws.py 独立挂载）
   消息：{task_id, status, progress, message}（进度按整数百分比变化推送；
        cancelled 终态不广播、连接不补发快照 —— 消费方以 HTTP 轮询兜底对账）
   策略：断线指数退避重连（2s → 60s 封顶，连上即清零）；
        登录成功 connectTaskSocket() / 登出 disconnectTaskSocket()，由 App.vue 控制生命周期。 */
        import { ref } from 'vue'
        import { getToken } from './auth'
        
        export const wsConnected = ref(false)
        
        let sock = null
        let retry = 0
        let timer = null
        const handlers = new Set()
        
        export function onTaskEvent(fn) {
          handlers.add(fn)
          return () => handlers.delete(fn)
        }
        
        function scheduleReconnect() {
          if (timer) return
          retry += 1
          const delay = Math.min(60000, 2000 * 2 ** (retry - 1))
          timer = setTimeout(() => { timer = null; connectTaskSocket() }, delay)
        }
        
        export function connectTaskSocket() {
          if (sock) return
          const t = getToken()
          const proto = location.protocol === 'https:' ? 'wss' : 'ws'
          const q = t ? `?token=${encodeURIComponent(t)}` : ''
          try {
            sock = new WebSocket(`${proto}://${location.host}/ws/tasks${q}`)
          } catch {
            sock = null
            scheduleReconnect()
            return
          }
          sock.onopen = () => {
            wsConnected.value = true
            retry = 0
            if (timer) { clearTimeout(timer); timer = null }
          }
          sock.onmessage = (e) => {
            let m = null
            try { m = JSON.parse(e.data) } catch { return }
            if (!m || !m.task_id) return
            handlers.forEach((fn) => { try { fn(m) } catch { /* 单个消费方异常不扩散 */ } })
          }
          sock.onclose = () => {
            wsConnected.value = false
            sock = null
            scheduleReconnect()
          }
          sock.onerror = () => { try { sock && sock.close() } catch { /* noop */ } }
        }
        
        export function disconnectTaskSocket() {
          if (timer) { clearTimeout(timer); timer = null }
          retry = 0
          if (sock) { try { sock.onclose = null; sock.close() } catch { /* noop */ } sock = null }
          wsConnected.value = false
        }
        