import React, { useState } from 'react'
import { api } from '../api.js'
import { Card, Table, useToast, useAsync } from '../components/ui.jsx'

export default function CaseSetup({ ctx }) {
  const c = ctx.case
  const [form, setForm] = useState({ label: `S${(c.suspects?.length || 0) + 1}`, name: '', number: '' })
  const toast = useToast()
  const users = useAsync(() => (ctx.can('manage_users') ? api.get('/api/users') : []), [])
  const add = async () => {
    try { await api.post(`/api/cases/${ctx.caseId}/suspects`, form); ctx.refresh(); setForm({ label: `S${(c.suspects?.length || 0) + 2}`, name: '', number: '' }) } catch (e) { toast(e.message, 'err') }
  }
  const rename = async (s) => {
    const name = prompt(`Name for ${s.label} (${s.number}) – use fictitious names for synthetic data:`, s.name || '')
    if (name === null) return
    try { await api.patch(`/api/cases/${ctx.caseId}/suspects/${s.id}`, { name }); ctx.refresh() } catch (e) { toast(e.message, 'err') }
  }
  const del = async (s) => { if (confirm(`Remove suspect ${s.label}?`)) { await api.del(`/api/cases/${ctx.caseId}/suspects/${s.id}`); ctx.refresh() } }
  const addMember = async (uid) => { try { await api.post(`/api/cases/${ctx.caseId}/members`, { user_id: Number(uid) }); ctx.refresh() } catch (e) { toast(e.message, 'err') } }
  const hasCdr = (n) => ctx.targets.some((t) => t.number === n)
  const [edit, setEdit] = useState(null)
  const startEdit = () => setEdit({ name: c.name || '', fir_no: c.fir_no || '', description: c.description || '',
    incident_start: (c.incident_start || '').replace(' ', 'T').slice(0, 16), incident_end: (c.incident_end || '').replace(' ', 'T').slice(0, 16) })
  const saveEdit = async () => {
    try { await api.patch(`/api/cases/${ctx.caseId}`, edit); setEdit(null); ctx.refresh(); toast('Case details saved') } catch (e) { toast(e.message, 'err') }
  }

  return (
    <div className="col" style={{ gap: 14 }}>
      <Card title="Case details" actions={ctx.can('write') && !edit && <button className="btn sm" onClick={startEdit}>✎ Edit</button>}>
        {!edit ? (
          <div className="kv">
            <div>Name</div><div>{c.name}</div><div>FIR / ref</div><div>{c.fir_no || '—'}</div>
            <div>Brief</div><div>{c.description || '—'}</div>
            <div>Incident window</div><div>{c.incident_start ? `${c.incident_start} → ${c.incident_end || ''}` : <span className="muted">not set – set it to ask “where was S1 after the incident?”</span>}</div>
          </div>
        ) : (
          <div className="col">
            <div className="grid g2">
              <label className="field">Case name<input className="input" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></label>
              <label className="field">FIR / reference no.<input className="input" value={edit.fir_no} onChange={(e) => setEdit({ ...edit, fir_no: e.target.value })} /></label>
            </div>
            <label className="field">Brief<textarea className="input" rows="3" value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></label>
            <div className="grid g2">
              <label className="field">Incident from<input type="datetime-local" className="input" value={edit.incident_start} onChange={(e) => setEdit({ ...edit, incident_start: e.target.value })} /></label>
              <label className="field">Incident to<input type="datetime-local" className="input" value={edit.incident_end} onChange={(e) => setEdit({ ...edit, incident_end: e.target.value })} /></label>
            </div>
            <div className="row"><div className="spacer" /><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn primary" disabled={edit.name.trim().length < 2} onClick={saveEdit}>Save</button></div>
          </div>
        )}
      </Card>
      <Card title="Suspects" actions={<span className="small muted">Labels & names let the assistant understand “S1”, “Ravi”, etc.</span>}>
        <Table rows={c.suspects || []} empty="No suspects added" columns={[
          { label: 'Label', render: (s) => <span className="badge navy">{s.label}</span> }, { label: 'Name', key: 'name' },
          { label: 'Number', render: (s) => <span className="mono">{s.number}</span> },
          { label: 'CDR', render: (s) => (hasCdr(s.number) ? <span className="badge green">uploaded</span> : <span className="badge amber">not uploaded</span>) },
          { label: '', render: (s) => ctx.can('write') && <span className="row"><button className="btn sm" onClick={() => rename(s)}>✎ Rename</button><button className="btn sm danger" onClick={() => del(s)}>Remove</button></span> },
        ]} />
        {ctx.can('write') && (
          <div className="row wrap" style={{ marginTop: 10 }}>
            <input className="input" style={{ width: 70 }} placeholder="S1" value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} />
            <input className="input" placeholder="Name (fictitious/alias)" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <input className="input mono" placeholder="10-digit number" value={form.number} onChange={(e) => setForm({ ...form, number: e.target.value })} />
            <button className="btn primary" onClick={add} disabled={!form.label || !form.number}>Add suspect</button>
          </div>
        )}
      </Card>
      <Card title="Case team (access control)">
        <Table rows={c.members || []} columns={[{ label: 'User', key: 'username' }, { label: 'Name', key: 'full_name' }, { label: 'Role', render: (m) => <span className="badge">{m.role}</span> }]} />
        {ctx.can('manage_users') && users.data && (
          <div className="row" style={{ marginTop: 10 }}>
            <select className="input" defaultValue="" onChange={(e) => e.target.value && addMember(e.target.value)}>
              <option value="">+ Assign user to case…</option>
              {users.data.filter((u) => !(c.members || []).some((m) => m.id === u.id)).map((u) => <option key={u.id} value={u.id}>{u.username} ({u.role})</option>)}
            </select>
          </div>
        )}
        <div className="small muted" style={{ marginTop: 6 }}>Only assigned users (and administrators) can open this case.</div>
      </Card>
    </div>
  )
}
