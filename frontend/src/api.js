import { getToken } from './auth'

const BASE = '/api/v1'
const tokenQ = () => { const t = getToken(); return t ? `?token=${encodeURIComponent(t)}` : '' }

async function req(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {})
  const t = getToken(); if (t) headers['Authorization'] = 'Bearer ' + t
  const res = await fetch(BASE + path, { ...opts, headers })
  if (res.status === 401 && !path.startsWith('/auth/')) { location.reload(); throw new Error('登录已失效') }
  if (!res.ok) { let m = res.statusText; try { m = (await res.json()).detail || m } catch {} ; throw new Error(m) }
  const ct = res.headers.get('content-type') || ''
  return ct.includes('json') ? res.json() : res
}

export const get = (p) => req(p)
export const postJSON = (p, body) => req(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
export const putJSON = (p, body) => req(p, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
export const del = (p) => req(p, { method: 'DELETE' })
export const postForm = (p, form) => req(p, { method: 'POST', body: form })
export const blobToForm = (blob, field = 'image', name = 'image.jpg') => { const fd = new FormData(); fd.append(field, blob, name); return fd }
export const sampleImageUrl = (id) => `${BASE}/samples/${id}/image${tokenQ()}`
export const alignedUrl = (id) => `${BASE}/samples/${id}/aligned${tokenQ()}`

export async function downscale(blob, maxSide = 2000) {
  try {
    const bmp = await createImageBitmap(blob, { imageOrientation: 'from-image' })
    const s = Math.min(1, maxSide / Math.max(bmp.width, bmp.height))
    if (s >= 1) return blob
    const c = document.createElement('canvas')
    c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s)
    c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height)
    return await new Promise(r => c.toBlob(r, 'image/jpeg', 0.92))
  } catch { return blob }
}

export const detect = (blob) => postForm('/detect', blobToForm(blob))
export const recognize = (blob, faceIndex) => { const fd = blobToForm(blob); if (faceIndex != null) fd.append('face_index', String(faceIndex)); return postForm('/recognize', fd) }
export const addSample = (identityId, blob, policy = 'best', faceIndex = null) => {
  const fd = blobToForm(blob); fd.append('face_policy', policy)
  if (faceIndex != null) fd.append('face_index', String(faceIndex))
  return postForm(`/identities/${identityId}/samples`, fd)
}
