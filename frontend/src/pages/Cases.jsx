import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Loading, ErrorBox, Modal, useToast, Empty } from '../components/ui.jsx'
import AdminPanel from './Admin.jsx'

export default function Cases({ user, onOpen, onLogout }) {
  const cases = useAsync(() => api.get('/api/cases'), [])
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState({ name: '', fir_no: '', description: '', incident_start: '', incident_end: '' })
  const [busy, setBusy] = useState(false)
  const [admin, setAdmin] = useState(false)
  const toast = useToast()
  const canWrite = user.permissions.includes('write')

  const create = async () => {
    setBusy(true)
    try {
      const body = { ...form, incident_start: form.incident_start ? form.incident_start.replace('T', ' ') + ':00' : null,
        incident_end: form.incident_end ? form.incident_end.replace('T', ' ') + ':00' : null }
      const r = await api.post('/api/cases', body)
      onOpen(r.id)
    } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const loadDemo = async () => {
    setBusy(true)
    try { const r = await api.post('/api/demo/load'); toast('Demo case created with synthetic data'); onOpen(r.id) } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }

  return (
    <div style={{ minHeight: '100%' }}>
      <div className="topbar" style={{ background: 'var(--navy)', color: '#fff', borderColor: 'var(--navy)' }}>
        <img src="/favicon.svg" width="30" alt="" />
        <div><b>CDR / IPDR Analysis Platform</b><div className="small" style={{ color: '#94a3b8' }}>AI Investigation Assistant</div></div>
        <div className="spacer" />
        {user.permissions.includes('manage_users') && <button className="btn sm" onClick={() => setAdmin(true)}>Users & audit log</button>}
        <span className="small">{user.full_name || user.username} <span className="badge">{user.role}</span></span>
        <button className="btn sm" onClick={onLogout}>Sign out</button>
      </div>
      <div className="content" style={{ maxWidth: 1150, margin: '0 auto', width: '100%' }}>
        <div className="row" style={{ marginBottom: 14 }}>
          <h2 style={{ flex: 1 }}>Cases</h2>
          {canWrite && <button className="btn" onClick={loadDemo} disabled={busy}>▶ Load synthetic demo case</button>}
          {canWrite && <button className="btn primary" onClick={() => setCreating(true)}>+ New case</button>}
        </div>
        <div className="alert info" style={{ marginBottom: 14 }}>
          Use only synthetic or authorised data. AI observations are leads that must be verified by an officer before being treated as investigative conclusions.
        </div>
        {cases.loading ? <Loading /> : <ErrorBox error={cases.error} />}
        {cases.data && !cases.data.length && <Empty>No cases assigned to you yet. {canWrite && 'Create one or load the synthetic demo case.'}</Empty>}
        <div className="grid g3">
          {(cases.data || []).map((c) => (
            <div key={c.id} className="card" style={{ cursor: 'pointer' }} onClick={() => onOpen(c.id)}>
              <div className="row"><b style={{ flex: 1 }}>{c.name}</b><span className="badge">#{c.id}</span></div>
              <div className="small muted" style={{ margin: '4px 0 10px' }}>{c.fir_no || 'No FIR ref'} · created by {c.created_by_name || '—'} · {c.created_at?.slice(0, 10)}</div>
              <div className="row wrap small">
                <span className="badge blue">{c.files} files</span>
                <span className="badge">{c.cdr_records} CDR rows</span>
                <span className="badge">{c.ipdr_records} IPDR rows</span>
                <span className="badge amber">{c.suspects} suspects</span>
              </div>
            </div>
          ))}
        </div>
      </div>
      {creating && (
        <Modal title="New case" onClose={() => setCreating(false)}>
          <div className="col">
            <label className="field">Case name<input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label className="field">FIR / reference no.<input className="input" value={form.fir_no} onChange={(e) => setForm({ ...form, fir_no: e.target.value })} /></label>
            <label className="field">Brief<textarea className="input" rows="3" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
            <div className="grid g2">
              <label className="field">Incident from<input type="datetime-local" className="input" value={form.incident_start} onChange={(e) => setForm({ ...form, incident_start: e.target.value })} /></label>
              <label className="field">Incident to<input type="datetime-local" className="input" value={form.incident_end} onChange={(e) => setForm({ ...form, incident_end: e.target.value })} /></label>
            </div>
            <div className="small muted">The incident window lets the assistant answer questions like “Where was S1 after the incident?”.</div>
            <div className="row"><div className="spacer" /><button className="btn primary" disabled={busy || form.name.length < 2} onClick={create}>Create case</button></div>
          </div>
        </Modal>
      )}
      {admin && <Modal title="Administration" onClose={() => setAdmin(false)} width={1000}><AdminPanel user={user} /></Modal>}
    </div>
  )
}
