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
      <AiSettings />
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

function AiSettings() {
  const toast = useToast()
  const st = useAsync(() => api.get('/api/settings/llm'), [])
  const [f, setF] = useState(null)
  const [busy, setBusy] = useState('')
  const [res, setRes] = useState(null)
  const [models, setModels] = useState([])
  const d = st.data
  const form = f || (d ? { provider: d.provider, model: d.model, url: d.provider === 'custom' ? d.url : '', key: '' } : null)
  if (st.loading && !d) return <Loading />
  if (st.error) return <ErrorBox error={st.error} />
  const P = d.providers
  const pr = P[form.provider] || P.off
  const body = () => ({ provider: form.provider, model: form.model, url: form.url, key: form.key ? form.key : null })
  const set = (patch) => { setF({ ...form, ...patch }); setRes(null) }
  const run = async (what) => {
    setBusy(what); setRes(null)
    try {
      if (what === 'test') setRes(await api.post('/api/settings/llm/test', body()))
      else if (what === 'models') { const r = await api.post('/api/settings/llm/models', body()); setModels(r.models); toast(`${r.models.length} model(s) available for this key`) }
      else { await api.put('/api/settings/llm', body()); setF(null); st.reload(); toast(form.provider === 'off' ? 'AI model switched off' : `Saved – the assistant now uses ${form.model || pr.model}`) }
    } catch (e) { toast(e.message, 'err') } finally { setBusy('') }
  }
  const sameSaved = d.provider === form.provider && d.key_masked
  return (
    <div className="card col" style={{ gap: 10 }}>
      <b>AI model for the assistant</b>
      <div className="small muted">
        The assistant always works offline with its built-in English / Hindi / Hinglish parser. You can add an AI model (for example <b>Google Gemini Flash</b>) to understand questions the parser does not recognise.
        Only the question text and the suspect labels / numbers are sent to the model, <b>never the call or IPDR records</b>; every answer, number and citation is still computed from the records on this computer.
      </div>
      <div className="kv">
        <div>Now in use</div><div>{d.enabled ? <><b>{P[d.provider]?.label || d.provider}</b> · <span className="mono">{d.model}</span> {d.key_masked && <span className="mono muted">key {d.key_masked}</span>} <span className="badge">{d.source}</span></> : <span className="muted">Off – built-in offline parser only</span>}</div>
      </div>
      {d.env_locked ? (
        <div className="alert info small">The AI model is set in the <span className="mono">.env</span> file / environment (<span className="mono">CDR_LLM_URL</span>, <span className="mono">CDR_LLM_MODEL</span>, <span className="mono">CDR_LLM_KEY</span> or <span className="mono">GEMINI_API_KEY</span>), which overrides this page. Edit that file and restart the app to change it.
          <div style={{ marginTop: 6 }}><button className="btn sm" disabled={!!busy} onClick={() => run('test')}>{busy === 'test' ? <span className="spin" /> : 'Test the model'}</button></div></div>
      ) : (
        <>
          <div className="row wrap" style={{ gap: 8, alignItems: 'flex-end' }}>
            <label className="field">Provider
              <select className="input" value={form.provider} onChange={(e) => { setModels([]); set({ provider: e.target.value, model: P[e.target.value].model, key: '' }) }}>
                {Object.entries(P).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
            </label>
            {form.provider !== 'off' && (
              <label className="field">Model name
                <input className="input mono" list="llm-models" style={{ minWidth: 220 }} value={form.model} placeholder={pr.model} onChange={(e) => set({ model: e.target.value.trim() })} />
                <datalist id="llm-models">{models.map((m) => <option key={m} value={m} />)}</datalist>
              </label>
            )}
            {form.provider === 'custom' && (
              <label className="field" style={{ flex: 1 }}>Chat-completions address
                <input className="input mono" style={{ minWidth: 320 }} placeholder="https://…/v1/chat/completions" value={form.url} onChange={(e) => set({ url: e.target.value.trim() })} />
              </label>
            )}
          </div>
          {form.provider !== 'off' && form.provider !== 'ollama' && (
            <label className="field">API key {sameSaved && <span className="small muted">(leave empty to keep the saved key {d.key_masked})</span>}
              <input className="input mono" type="password" autoComplete="off" style={{ maxWidth: 480 }} placeholder={form.provider === 'gemini' ? 'Paste your Gemini API key (starts with AIza…)' : 'Paste API key'} value={form.key} onChange={(e) => set({ key: e.target.value.trim() })} />
            </label>
          )}
          {form.provider === 'gemini' && <div className="small muted">Get a free key at <span className="mono">aistudio.google.com</span> → <i>Get API key</i>. Model names change over time – press <b>Load models</b> to see the Flash models your key can use (e.g. <span className="mono">gemini-3.8-flash</span>, <span className="mono">gemini-2.5-flash</span>).</div>}
          {form.provider === 'ollama' && <div className="small muted">Install Ollama, then run <span className="mono">ollama pull {form.model || 'llama3.1'}</span>. Nothing leaves this computer.</div>}
          <div className="row wrap" style={{ gap: 8 }}>
            {form.provider !== 'off' && <button className="btn" disabled={!!busy} onClick={() => run('models')}>{busy === 'models' ? <span className="spin" /> : 'Load models'}</button>}
            {form.provider !== 'off' && <button className="btn" disabled={!!busy} onClick={() => run('test')}>{busy === 'test' ? <span className="spin" /> : 'Test'}</button>}
            <button className="btn primary" disabled={!!busy || (pr.needs_key && !form.key && !sameSaved)} onClick={() => run('save')}>{busy === 'save' ? <span className="spin" /> : form.provider === 'off' ? 'Switch AI model off' : 'Save'}</button>
          </div>
        </>
      )}
      {res && <div className={'alert small ' + (res.ok ? 'ok' : 'err')}>{res.message}{res.understood && <div className="mono" style={{ marginTop: 4 }}>Test question: “{res.question}” → understood as {JSON.stringify(res.understood)}</div>}</div>}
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
      <div className="tabs"><button className={tab === 'users' ? 'active' : ''} onClick={() => setTab('users')}>Users & roles</button><button className={tab === 'audit' ? 'active' : ''} onClick={() => setTab('audit')}>Audit log (all cases)</button><button className={tab === 'settings' ? 'active' : ''} onClick={() => setTab('settings')}>Settings (maps & AI)</button></div>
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
