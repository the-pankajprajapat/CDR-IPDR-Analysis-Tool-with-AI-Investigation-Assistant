import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Table, Loading, ErrorBox, useToast } from '../components/ui.jsx'
import { maptilerUrl, resetMapConfig } from '../components/basemap.js'

function MapSettings() {
  const toast = useToast()
  const st = useAsync(() => api.get('/api/settings'), [])
  const [key, setKey] = useState('')
  const [style, setStyle] = useState(null)
  const [test, setTest] = useState(null) // null | 'loading' | 'ok' | 'bad'
  const d = st.data
  const cur = style || d?.style || 'base-v4'
  const tryKey = (k) => {
    if (!k) return
    setTest('loading')
    const img = new Image()
    img.referrerPolicy = 'strict-origin-when-cross-origin'
    img.onload = () => setTest('ok')
    img.onerror = () => setTest('bad')
    img.src = maptilerUrl(cur, k).replace('{z}/{x}/{y}{r}', '2/2/1')
  }
  const save = async (body) => {
    try { await api.put('/api/settings/map', body); resetMapConfig(); setKey(''); st.reload(); toast('Map settings saved – open a map to see them') } catch (e) { toast(e.message, 'err') }
  }
  if (st.loading && !d) return <Loading />
  if (st.error) return <ErrorBox error={st.error} />
  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="card col" style={{ gap: 10 }}>
        <b>Map provider – MapTiler</b>
        <div className="small muted">
          Paste your MapTiler API key to use MapTiler maps on the Tower locations and Tower dump pages. Without a key the free CARTO / OpenStreetMap maps are used.
          The key is stored in this computer's database (never in the code / GitHub). In the MapTiler dashboard restrict the key to your address (e.g. <span className="mono">http://127.0.0.1:8000</span>, <span className="mono">http://localhost:8000</span>).
        </div>
        <div className="kv">
          <div>Current key</div><div className="mono">{d.maptiler_key_masked || <span className="muted">none – free maps are used</span>} {d.maptiler_key_source && <span className="badge">{d.maptiler_key_source}</span>}</div>
          <div>Map style</div><div>{d.styles[d.style] || d.style}</div>
        </div>
        {d.env_locked ? (
          <div className="alert info small">The key comes from the <span className="mono">MAPTILER_KEY</span> setting in the <span className="mono">.env</span> file / environment, which overrides this page. Edit that file to change it.</div>
        ) : (
          <div className="row wrap" style={{ gap: 8 }}>
            <input className="input mono" style={{ minWidth: 280, flex: 1 }} placeholder="Paste MapTiler API key" value={key} onChange={(e) => { setKey(e.target.value.trim()); setTest(null) }} />
            <button className="btn" disabled={!key} onClick={() => tryKey(key)}>Test key</button>
            <button className="btn primary" disabled={!key} onClick={() => save({ maptiler_key: key, style: cur })}>Save key</button>
            {d.maptiler_key_masked && d.maptiler_key_source === 'admin settings' && <button className="btn danger" onClick={() => save({ maptiler_key: '' })}>Remove key</button>}
          </div>
        )}
        {test === 'loading' && <div className="small muted"><span className="spin" /> contacting MapTiler…</div>}
        {test === 'ok' && <div className="alert ok small">✓ MapTiler accepted the key.</div>}
        {test === 'bad' && <div className="alert err small">MapTiler did not return a map tile – check the key, the allowed origins of the key, or your internet connection.</div>}
        <label className="field">Map style (default background)
          <select className="input" value={cur} onChange={(e) => { setStyle(e.target.value); if (d.maptiler_key_masked && !key) save({ style: e.target.value }) }}>
            {Object.entries(d.styles).map(([k, v]) => <option key={k} value={k}>{v} ({k})</option>)}
          </select>
        </label>
        <div className="small muted">Every map also has a style button (top-right) to switch between MapTiler styles, the free maps and “No background (offline)”.</div>
      </div>
      <div className="card col" style={{ gap: 6 }}>
        <b>AI assistant</b>
        <div className="small">{d.llm_enabled
          ? <>Optional language model enabled: <span className="mono">{d.llm_model}</span> – used only to understand questions the built-in parser could not; answers are still computed from the records.</>
          : <>Built-in offline engine (no external AI model). To add an optional language model for understanding unusual questions, set <span className="mono">CDR_LLM_URL</span>, <span className="mono">CDR_LLM_MODEL</span> (and <span className="mono">CDR_LLM_KEY</span>) in the <span className="mono">.env</span> file.</>}
        </div>
      </div>
    </div>
  )
}

export function AuditLog({ caseId }) {
  const [filters, setFilters] = useState({ username: '', action: '' })
  const log = useAsync(() => api.get('/api/audit', { case_id: caseId, ...filters, limit: 500 }), [caseId, filters.username, filters.action])
  return (
    <div className="col">
      <div className="row wrap">
        <input className="input" placeholder="Filter by username" value={filters.username} onChange={(e) => setFilters({ ...filters, username: e.target.value })} />
        <input className="input" placeholder="Filter by action (e.g. assistant, import, finding)" style={{ minWidth: 300 }} value={filters.action} onChange={(e) => setFilters({ ...filters, action: e.target.value })} />
        <button className="btn sm" onClick={log.reload}>Refresh</button>
      </div>
      {log.loading ? <Loading /> : <ErrorBox error={log.error} />}
      {log.data && (
        <Table maxHeight={560} rows={log.data} columns={[
          { label: 'Time (UTC)', render: (r) => <span className="mono">{r.ts}</span> },
          { label: 'User', key: 'username' },
          { label: 'Action', render: (r) => <span className={'badge ' + (r.action.startsWith('assistant') ? 'blue' : r.action.includes('fail') ? 'red' : r.action.startsWith('finding') ? 'amber' : '')}>{r.action}</span> },
          { label: 'Case', key: 'case_id' },
          { label: 'Details', render: (r) => <span className="small mono" style={{ wordBreak: 'break-all' }}>{r.details}</span> },
          { label: 'IP', key: 'ip' },
        ]} />
      )}
    </div>
  )
}

export default function AdminPanel() {
  const [tab, setTab] = useState('users')
  const users = useAsync(() => api.get('/api/users'), [])
  const [form, setForm] = useState({ username: '', full_name: '', role: 'investigator', password: '' })
  const toast = useToast()
  const add = async () => {
    try { await api.post('/api/users', form); toast('User created'); setForm({ username: '', full_name: '', role: 'investigator', password: '' }); users.reload() } catch (e) { toast(e.message, 'err') }
  }
  const patch = async (id, body) => { try { await api.patch(`/api/users/${id}`, body); users.reload() } catch (e) { toast(e.message, 'err') } }
  return (
    <div>
      <div className="tabs"><button className={tab === 'users' ? 'active' : ''} onClick={() => setTab('users')}>Users & roles</button><button className={tab === 'audit' ? 'active' : ''} onClick={() => setTab('audit')}>Audit log (all cases)</button><button className={tab === 'settings' ? 'active' : ''} onClick={() => setTab('settings')}>Settings (maps)</button></div>
      {tab === 'users' ? (
        <div className="col">
          <div className="alert info small"><b>admin</b>: everything incl. users & audit · <b>investigator</b>: import data, analyse, verify findings, reports · <b>analyst</b>: read-only analysis, assistant, raise (not verify) findings.</div>
          <ErrorBox error={users.error} />
          <Table rows={users.data || []} columns={[
            { label: 'Username', key: 'username' }, { label: 'Name', key: 'full_name' },
            { label: 'Role', render: (u) => <select className="input" value={u.role} onChange={(e) => patch(u.id, { role: e.target.value })}><option>admin</option><option>investigator</option><option>analyst</option></select> },
            { label: 'Status', render: (u) => <button className={'btn sm ' + (u.active ? 'ok' : 'danger')} onClick={() => patch(u.id, { active: !u.active })}>{u.active ? 'Active' : 'Disabled'}</button> },
            { label: 'Created', key: 'created_at' },
          ]} />
          <div className="row wrap">
            <input className="input" placeholder="username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} />
            <input className="input" placeholder="full name / rank" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
            <select className="input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}><option>investigator</option><option>analyst</option><option>admin</option></select>
            <input className="input" type="password" placeholder="password (min 8)" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
            <button className="btn primary" onClick={add} disabled={form.username.length < 3 || form.password.length < 8}>Add user</button>
          </div>
        </div>
      ) : tab === 'settings' ? <MapSettings /> : <AuditLog />}
    </div>
  )
}
