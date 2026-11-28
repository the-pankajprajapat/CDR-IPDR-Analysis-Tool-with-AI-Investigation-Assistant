import React, { useState } from 'react'
import { api, setToken } from '../api.js'

const DEMO = [
  ['io.sharma', 'Investigator@123', 'Investigating Officer'],
  ['analyst', 'Analyst@123', 'Analyst (read-only)'],
  ['admin', 'Admin@123', 'Administrator'],
]

export default function Login({ onLogin }) {
  const [username, setU] = useState('')
  const [password, setP] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e, u = username, p = password) => {
    e?.preventDefault()
    setBusy(true); setErr('')
    try {
      const r = await api.post('/api/auth/login', { username: u, password: p })
      setToken(r.token)
      onLogin(r.user)
    } catch (ex) { setErr(ex.message) } finally { setBusy(false) }
  }

  return (
    <div className="login-wrap">
      <form className="login" onSubmit={submit}>
        <img src="/favicon.svg" width="44" height="44" alt="" />
        <h1>CDR / IPDR Analysis Platform</h1>
        <div className="muted small" style={{ marginBottom: 18 }}>AI Investigation Assistant · Authorised personnel only</div>
        <div className="col">
          <label className="field">Username<input className="input" value={username} onChange={(e) => setU(e.target.value)} autoFocus autoComplete="username" /></label>
          <label className="field">Password<input className="input" type="password" value={password} onChange={(e) => setP(e.target.value)} autoComplete="current-password" /></label>
          {err && <div className="alert err">{err}</div>}
          <button className="btn primary" disabled={busy || !username || !password} style={{ justifyContent: 'center', padding: 10 }}>
            {busy ? <span className="spin" /> : 'Sign in'}
          </button>
        </div>
        <div style={{ marginTop: 20, borderTop: '1px solid var(--line)', paddingTop: 12 }}>
          <div className="small muted" style={{ marginBottom: 6 }}>Demo accounts (synthetic data only):</div>
          <div className="col" style={{ gap: 6 }}>
            {DEMO.map(([u, p, r]) => (
              <button type="button" key={u} className="btn sm" onClick={() => submit(null, u, p)} style={{ justifyContent: 'space-between' }}>
                <span><b>{u}</b> <span className="muted">· {r}</span></span><span className="mono muted">{p}</span>
              </button>
            ))}
          </div>
        </div>
        <div className="small muted" style={{ marginTop: 14 }}>All activity, including AI assistant queries, is recorded in the audit log.</div>
      </form>
    </div>
  )
}
