import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Loading, ErrorBox, Modal, useToast } from '../components/ui.jsx'
import { QuickImport } from '../components/importing.jsx'
import AdminPanel from './Admin.jsx'

const fmtDate = (s) => {
  if (!s) return ''
  const d = new Date(s.replace(' ', 'T') + (s.length <= 19 ? 'Z' : ''))
  return isNaN(d) ? s : d.toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}
const ago = (s) => {
  if (!s) return ''
  const d = new Date(s.replace(' ', 'T') + 'Z')
  const m = Math.round((Date.now() - d.getTime()) / 60000)
  if (isNaN(m)) return s
  if (m < 1) return 'just now'
  if (m < 60) return `${m} min ago`
  if (m < 1440) return `${Math.round(m / 60)} h ago`
  return `${Math.round(m / 1440)} d ago`
}
const n = (v) => (v || 0).toLocaleString()

function autoName(results) {
  const reps = results.filter((r) => r.status === 'imported').map((r) => r.report)
  const targets = [...new Set(reps.flatMap((r) => r.targets || []))]
  const today = new Date().toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
  if (targets.length) return `Analysis of ${targets.slice(0, 2).join(', ')}${targets.length > 2 ? ` +${targets.length - 2}` : ''} · ${today}`
  if (reps.some((r) => r.kind === 'towerdump')) return `Tower dump analysis · ${today}`
  if (reps.some((r) => r.kind === 'ipdr')) return `IPDR analysis · ${today}`
  return `New investigation · ${today}`
}

export default function Cases({ user, onOpen, onLogout }) {
  const cases = useAsync(() => api.get('/api/cases'), [])
  const dash = useAsync(() => api.get('/api/dashboard'), [])
  const [creating, setCreating] = useState(false)
  const [form, setForm] = useState({ name: '', fir_no: '', description: '', incident_start: '', incident_end: '' })
  const [busy, setBusy] = useState(false)
  const [admin, setAdmin] = useState(false)
  const [q, setQ] = useState('')
  const [quick, setQuick] = useState({ name: '', label: true })
  const [done, setDone] = useState(null)
  const [nfiles, setNfiles] = useState(0)
  const toast = useToast()
  const canWrite = user.permissions.includes('write')

  const create = async () => {
    setBusy(true)
    try {
      const body = { ...form, incident_start: form.incident_start ? form.incident_start.replace('T', ' ') + ':00' : null,
        incident_end: form.incident_end ? form.incident_end.replace('T', ' ') + ':00' : null }
      const r = await api.post('/api/cases', body)
      onOpen(r.id, 'import')
    } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const loadDemo = async () => {
    setBusy(true)
    try { const r = await api.post('/api/demo/load'); toast('Demo case created with synthetic data'); onOpen(r.id) } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const ensureCase = async () => {
    const name = quick.name.trim() || `New investigation · ${new Date().toLocaleString()}`
    const r = await api.post('/api/cases', { name })
    return r.id
  }
  const finished = async (cid, results) => {
    const ok = results.filter((r) => r.status === 'imported')
    if (!quick.name.trim() && ok.length) {
      try { await api.patch(`/api/cases/${cid}`, { name: autoName(results) }) } catch { /* keep default name */ }
    }
    cases.reload(); dash.reload()
    const allOk = results.length > 0 && ok.length === results.length
    setDone({ cid, ok: ok.length, total: results.length, rows: ok.reduce((a, r) => a + r.report.rows_imported, 0) })
    if (allOk) setTimeout(() => onOpen(cid), 900)
  }

  const t = dash.data?.totals
  const list = (cases.data || []).filter((c) => !q || `${c.name} ${c.fir_no} ${c.description}`.toLowerCase().includes(q.toLowerCase()))
  const hasCases = (cases.data || []).length > 0

  return (
    <div className="home">
      <div className="home-top">
        <img src="/favicon.svg" width="30" alt="" />
        <div><b>CDR / IPDR Analysis</b><div className="small" style={{ color: '#94a3b8' }}>AI Investigation Assistant</div></div>
        <div className="spacer" />
        {user.permissions.includes('manage_users') && <button className="btn sm ghost" onClick={() => setAdmin(true)}>⚙ Users & activity log</button>}
        <span className="small">{user.full_name || user.username} <span className="badge">{user.role}</span></span>
        <button className="btn sm ghost" onClick={onLogout}>Sign out</button>
      </div>

      <div className="home-body">
        {canWrite && (
          <section className="hero">
            <div className="hero-text">
              <h1>Start a new analysis</h1>
              <p>Drop your CDR, IPDR, tower-dump or cell-site files below. The tool recognises the format, checks every row and opens the analysis for you. No setup needed.</p>
              <ol className="steps">
                <li><span>1</span>Drop files</li>
                <li><span>2</span>Automatic check & import</li>
                <li><span>3</span>Explore & ask the assistant</li>
              </ol>
            </div>
            <div className="hero-card">
              {done && done.ok === done.total ? (
                <div className="col" style={{ alignItems: 'center', textAlign: 'center', padding: '26px 10px' }}>
                  <div className="big-ok">✓</div>
                  <h3>{done.ok} file(s) imported · {n(done.rows)} rows</h3>
                  <div className="small muted">Opening the analysis…</div>
                  <button className="btn primary lg" onClick={() => onOpen(done.cid)}>Open the analysis →</button>
                </div>
              ) : (
                <>
                  <QuickImport ensureCase={ensureCase} autoStart={false} labelTargets={quick.label} onFinished={finished} big startLabel="Analyse"
                    onChange={(items) => setNfiles(items.length)}
                    extra={nfiles > 0 && (
                      <div className="col" style={{ gap: 8 }}>
                        <label className="field">Case name (optional – named automatically from the numbers)
                          <input className="input" placeholder="e.g. FIR 112/2026 – Johari Bazaar" value={quick.name} onChange={(e) => setQuick({ ...quick, name: e.target.value })} /></label>
                        <label className="row small muted"><input type="checkbox" checked={quick.label} onChange={(e) => setQuick({ ...quick, label: e.target.checked })} /> Add the number of each CDR as a suspect (S1, S2…)</label>
                      </div>
                    )} />
                  {done && done.ok < done.total && (
                    <div className="row" style={{ marginTop: 10 }}>
                      <span className="small muted">{done.ok} of {done.total} file(s) imported. Fix the remaining file(s) above, or continue.</span>
                      <div className="spacer" />
                      <button className="btn primary" onClick={() => onOpen(done.cid)}>Open the analysis →</button>
                    </div>
                  )}
                </>
              )}
            </div>
          </section>
        )}

        <div className="quick-actions">
          {canWrite && <button className="qa" onClick={loadDemo} disabled={busy}><span className="qa-ico">▶</span><span><b>Try the demo case</b><small>Synthetic robbery case with 3 suspects, IPDR and tower dumps</small></span></button>}
          {canWrite && <button className="qa" onClick={() => setCreating(true)}><span className="qa-ico">＋</span><span><b>Create an empty case</b><small>Add FIR details and an incident window first, then add files</small></span></button>}
          <a className="qa" href="#" onClick={(e) => { e.preventDefault(); document.getElementById('cases')?.scrollIntoView({ behavior: 'smooth' }) }}><span className="qa-ico">☰</span><span><b>Open an existing case</b><small>{n(cases.data?.length)} case(s) available to you</small></span></a>
        </div>

        {t && (
          <div className="stat-strip">
            <div><span className="v">{n(t.cases)}</span><span className="l">Cases</span></div>
            <div><span className="v">{n(t.files)}</span><span className="l">Files</span></div>
            <div><span className="v">{n(t.targets)}</span><span className="l">Numbers analysed</span></div>
            <div><span className="v">{n(t.cdr)}</span><span className="l">CDR records</span></div>
            <div><span className="v">{n(t.ipdr)}</span><span className="l">IPDR sessions</span></div>
            <div><span className="v">{n(t.tdump)}</span><span className="l">Tower-dump records</span></div>
            <div className={t.pending ? 'warn' : ''}><span className="v">{n(t.pending)}</span><span className="l">Findings to verify</span></div>
          </div>
        )}

        <div className="home-grid">
          <section id="cases">
            <div className="row" style={{ marginBottom: 10 }}>
              <h2 style={{ flex: 1 }}>Your cases</h2>
              {hasCases && <input className="input" placeholder="Search cases…" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 220 }} />}
            </div>
            {cases.loading ? <Loading /> : <ErrorBox error={cases.error} />}
            {cases.data && !hasCases && (
              <div className="card empty-cases">
                <b>No cases yet.</b>
                <div className="small muted">{canWrite ? 'Drop files above to start, or try the demo case.' : 'Ask an investigator or admin to add you to a case.'}</div>
              </div>
            )}
            {hasCases && !list.length && <div className="small muted">No case matches “{q}”.</div>}
            <div className="case-list">
              {list.map((c) => (
                <div key={c.id} className="case-card" onClick={() => onOpen(c.id)}>
                  <div className="row">
                    <div className="case-ico">{(c.name || '?').trim().charAt(0).toUpperCase()}</div>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <b className="case-name">{c.name}</b>
                      <div className="small muted">{c.fir_no || 'No FIR ref'} · updated {ago(c.last_activity)} · by {c.created_by_name || '—'}</div>
                    </div>
                    {c.pending_findings > 0 && <span className="badge amber" title="Findings waiting for verification">{c.pending_findings} to verify</span>}
                  </div>
                  <div className="case-stats">
                    <span><b>{n(c.files)}</b> files</span>
                    <span><b>{n(c.targets)}</b> numbers</span>
                    <span><b>{n(c.cdr_records)}</b> CDR</span>
                    {c.ipdr_records > 0 && <span><b>{n(c.ipdr_records)}</b> IPDR</span>}
                    {c.tdump_records > 0 && <span><b>{n(c.tdump_records)}</b> tower dump</span>}
                    <div className="spacer" />
                    {canWrite && <button className="btn sm" onClick={(e) => { e.stopPropagation(); onOpen(c.id, 'import') }}>＋ Add files</button>}
                    <button className="btn sm primary" onClick={(e) => { e.stopPropagation(); onOpen(c.id) }}>Open →</button>
                  </div>
                </div>
              ))}
            </div>
          </section>

          <aside className="col" style={{ gap: 14 }}>
            <div className="card">
              <div className="card-h"><h3>Waiting for verification</h3>{t?.pending ? <span className="badge amber">{t.pending}</span> : null}</div>
              {!dash.data?.pending?.length && <div className="small muted">Nothing pending. Findings saved from the assistant appear here until an officer verifies them.</div>}
              {(dash.data?.pending || []).map((f) => (
                <div key={f.id} className="feed-item clickable" onClick={() => onOpen(f.case_id, 'findings')}>
                  <div className="small">{f.statement.length > 120 ? f.statement.slice(0, 120) + '…' : f.statement}</div>
                  <div className="small muted">{f.case_name} · {ago(f.created_at)}</div>
                </div>
              ))}
            </div>
            <div className="card">
              <div className="card-h"><h3>Recent activity</h3></div>
              {!dash.data?.activity?.length && <div className="small muted">No activity yet.</div>}
              {(dash.data?.activity || []).map((a, i) => (
                <div key={i} className="feed-item clickable" onClick={() => a.case_id && onOpen(a.case_id)}>
                  <div className="small"><b>{a.username}</b> {a.text}{a.detail ? <>: <span className="muted">{String(a.detail).slice(0, 70)}</span></> : null}</div>
                  <div className="small muted">{a.case_name} · {ago(a.ts)}</div>
                </div>
              ))}
            </div>
            <div className="alert info small">Use only synthetic or authorised data. AI observations are leads that an officer must verify before they are treated as conclusions.</div>
          </aside>
        </div>
      </div>

      {creating && (
        <Modal title="Create an empty case" onClose={() => setCreating(false)}>
          <div className="col">
            <label className="field">Case name<input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} autoFocus /></label>
            <label className="field">FIR / reference no.<input className="input" value={form.fir_no} onChange={(e) => setForm({ ...form, fir_no: e.target.value })} /></label>
            <label className="field">Brief<textarea className="input" rows="3" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
            <div className="grid g2">
              <label className="field">Incident from<input type="datetime-local" className="input" value={form.incident_start} onChange={(e) => setForm({ ...form, incident_start: e.target.value })} /></label>
              <label className="field">Incident to<input type="datetime-local" className="input" value={form.incident_end} onChange={(e) => setForm({ ...form, incident_end: e.target.value })} /></label>
            </div>
            <div className="small muted">The incident window lets the assistant answer questions like “Where was S1 after the incident?”. You can change all of this later.</div>
            <div className="row"><div className="spacer" /><button className="btn primary" disabled={busy || form.name.trim().length < 2} onClick={create}>Create & add files</button></div>
          </div>
        </Modal>
      )}
      {admin && <Modal title="Administration" onClose={() => setAdmin(false)} width={1000}><AdminPanel user={user} /></Modal>}
    </div>
  )
}

export { fmtDate }
