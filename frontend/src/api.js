// Thin API client. The session token is kept in sessionStorage (cleared when the tab closes).
const KEY = 'cdr_token'

export const getToken = () => sessionStorage.getItem(KEY)
export const setToken = (t) => (t ? sessionStorage.setItem(KEY, t) : sessionStorage.removeItem(KEY))

let onUnauthorized = () => {}
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn }

async function request(method, url, body, isForm) {
  const headers = {}
  const t = getToken()
  if (t) headers.Authorization = `Bearer ${t}`
  if (body && !isForm) headers['Content-Type'] = 'application/json'
  const res = await fetch(url, { method, headers, body: body ? (isForm ? body : JSON.stringify(body)) : undefined })
  if (res.status === 401 && !url.endsWith('/auth/login')) {
    setToken(null)
    onUnauthorized()
  }
  const ct = res.headers.get('content-type') || ''
  const data = ct.includes('application/json') ? await res.json() : await res.blob()
  if (!res.ok) {
    const msg = data && data.detail ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)) : res.statusText
    throw new Error(msg)
  }
  return data
}

const qs = (params) => {
  const p = Object.entries(params || {}).filter(([, v]) => v !== undefined && v !== null && v !== '' && v !== false)
  return p.length ? '?' + new URLSearchParams(p.map(([k, v]) => [k, Array.isArray(v) ? v.join(',') : String(v)])).toString() : ''
}

export const api = {
  get: (url, params) => request('GET', url + qs(params)),
  post: (url, body) => request('POST', url, body),
  patch: (url, body) => request('PATCH', url, body),
  put: (url, body) => request('PUT', url, body),
  del: (url) => request('DELETE', url),
  uploadForm: (url, form) => request('POST', url, form, true),
  upload: (url, file) => { const f = new FormData(); f.append('file', file); return request('POST', url, f, true) },
  download: async (url, filename) => {
    const blob = await request('GET', url)
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = filename
    document.body.appendChild(a); a.click(); a.remove()
    setTimeout(() => URL.revokeObjectURL(a.href), 2000)
  },
}

export const fmtDur = (s) => {
  if (!s) return '0s'
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60
  return (h ? `${h}h ` : '') + (m || h ? `${m}m ` : '') + `${sec}s`
}
