import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Table, Loading, ErrorBox, useToast } from '../components/ui.jsx'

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
      <div className="tabs"><button className={tab === 'users' ? 'active' : ''} onClick={() => setTab('users')}>Users & roles</button><button className={tab === 'audit' ? 'active' : ''} onClick={() => setTab('audit')}>Audit log (all cases)</button></div>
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
      ) : <AuditLog />}
    </div>
  )
}
