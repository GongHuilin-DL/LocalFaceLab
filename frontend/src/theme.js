/* 主题系统：全量变量写入 :root 内联（覆盖 styles.css 的 :root 块），并写 data-theme。
   变量集覆盖全局样式 + 聚类/核查/工作台等页面的全部取值。 */
   import { computed, ref, watchEffect } from 'vue'

   const KEY = 'facelab.theme'
   const mql = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null
   
   const THEMES = {
     dark: {
       bg: '#0b1220', panel: '#0f172a', 'panel-2': '#16233b',
       line: '#1f2937', line2: '#334155', border: '#334155',
       text: '#e2e8f0', muted: '#94a3b8', accent: '#3b82f6',
       ok: '#22c55e', warn: '#f59e0b', danger: '#ef4444',
     },
     light: {
       bg: '#f3f4f6', panel: '#ffffff', 'panel-2': '#f9fafb',
       line: '#e5e7eb', line2: '#d1d5db', border: '#d1d5db',
       text: '#1f2937', muted: '#6b7280', accent: '#2563eb',
       ok: '#16a34a', warn: '#d97706', danger: '#dc2626',
     },
   }
   
   function readSaved() {
     const t = localStorage.getItem(KEY)
     return t === 'light' || t === 'dark' ? t : 'system'
   }
   
   const mode = ref(readSaved())
   const systemDark = ref(!!(mql && mql.matches))
   if (mql) {
     const onChange = (e) => { systemDark.value = e.matches }
     if (mql.addEventListener) mql.addEventListener('change', onChange)
     else if (mql.addListener) mql.addListener(onChange)
   }
   
   const resolved = computed(() =>
     mode.value === 'system' ? (systemDark.value ? 'dark' : 'light') : mode.value)
   
   watchEffect(() => {
     const name = resolved.value
     const root = document.documentElement
     root.dataset.theme = name
     for (const [k, v] of Object.entries(THEMES[name])) root.style.setProperty(`--${k}`, v)
   })
   
   function setMode(m) {
     if (m !== 'light' && m !== 'dark' && m !== 'system') return
     mode.value = m
     localStorage.setItem(KEY, m)
   }
   
   export function useTheme() {
     return {
       mode, resolved, setMode,
       options: [
         { value: 'light', label: '浅色' },
         { value: 'dark', label: '深色' },
         { value: 'system', label: '跟随系统' },
       ],
     }
   }
   