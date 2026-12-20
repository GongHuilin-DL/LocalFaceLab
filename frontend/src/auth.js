const KEY = 'facelab.token'
export const getToken = () => localStorage.getItem(KEY) || ''
export const setToken = (t) => t ? localStorage.setItem(KEY, t) : localStorage.removeItem(KEY)
export const logout = () => setToken('')

export async function login(username, password) {
  const res = await fetch('/api/v1/auth/login', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  if (!res.ok) { let m = res.statusText; try { m = (await res.json()).detail || m } catch {} ; throw new Error(m) }
  const j = await res.json(); setToken(j.token); return j
}

export async function authed(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {})
  const t = getToken(); if (t) headers['Authorization'] = 'Bearer ' + t
  const res = await fetch('/api/v1' + path, { ...opts, headers })
  if (res.status === 401 && !path.startsWith('/auth/')) { logout(); location.reload(); throw new Error('登录已失效') }
  if (!res.ok) { let m = res.statusText; try { m = (await res.json()).detail || m } catch {} ; throw new Error(m) }
  const ct = res.headers.get('content-type') || ''
  return ct.includes('json') ? res.json() : res
}

export async function downloadFile(path, filename) {
  const res = await fetch('/api/v1' + path, { headers: { Authorization: 'Bearer ' + getToken() } })
  if (!res.ok) throw new Error('下载失败')
  const blob = await res.blob()
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob); a.download = filename; a.click()
  URL.revokeObjectURL(a.href)
}
