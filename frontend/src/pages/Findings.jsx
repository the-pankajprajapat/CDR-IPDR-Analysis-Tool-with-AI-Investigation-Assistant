import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Card, Loading, ErrorBox, Empty, useToast, Modal } from '../components/ui.jsx'

const ST = { pending: ['amber', 'Pending verification'], verified: ['green', 'Verified by officer'], rejected: ['red', 'Rejected'] }

export default function Findings({ ctx }) {
  const q = useAsync(() => api.get(`/api/cases/${ctx.caseId}/findings`), [ctx.caseId])
  const [filter, setFilter] = useState('all')
  const [review, setReview] = useState(null)
  const [manual, setManual] = useState(false)
  const [text, setText] = useState('')
  const toast = useToast()
  const canVerify = ctx.can('verify')

  const submitReview = async () => {
    try { await api.patch(`/api/cases/${ctx.caseId}/findings/${review.f.id}`, { status: review.status, note: review.note }); toast('Review recorded in the audit log'); setReview(null); q.reload() } catch (e) { toast(e.message, 'err') }
  }
  const addManual = async () => {
    try { await api.post(`/api/cases/${ctx.caseId}/findings`, { statement: text, evidence: [] }); setManual(false); setText(''); q.reload() } catch (e) { toast(e.message, 'err') }
  }
  if (q.loading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const rows = q.data.filter((f) => filter === 'all' || f.status === filter)
  const count = (s) => q.data.filter((f) => f.status === s).length

  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="alert info">AI-generated observations are saved here as <b>pending</b>. An investigating officer must check the referenced source rows and mark each one <b>verified</b> or <b>rejected</b> (with a note) before it is treated as part of the case record. Reports clearly separate verified findings from pending observations.</div>
      <div className="row wrap">
        {['all', 'pending', 'verified', 'rejected'].map((s) => <button key={s} className={'chip ' + (filter === s ? 'on' : '')} onClick={() => setFilter(s)}>{s} {s !== 'all' ? `(${count(s)})` : `(${q.data.length})`}</button>)}
        <div className="spacer" />
        <button className="btn sm" onClick={() => setManual(true)}>+ Manual observation</button>
      </div>
      {!rows.length && <Empty>No findings yet. Use “Save as finding” on an assistant answer.</Empty>}
      {rows.map((f) => (
        <Card key={f.id} className={f.status === 'verified' ? 'sev-low' : f.status === 'rejected' ? 'sev-high' : 'sev-medium'}>
          <div className="row wrap"><span className={'badge ' + ST[f.status][0]}>{ST[f.status][1]}</span><span className="small muted">#{f.id} · raised by {f.creator} · {f.created_at}</span><div className="spacer" />
            {canVerify && f.status === 'pending' && <><button className="btn sm ok" onClick={() => setReview({ f, status: 'verified', note: '' })}>✔ Verify</button><button className="btn sm danger" onClick={() => setReview({ f, status: 'rejected', note: '' })}>✕ Reject</button></>}
            {canVerify && f.status !== 'pending' && <button className="btn sm" onClick={() => setReview({ f, status: 'pending', note: '' })}>Re-open</button>}
          </div>
          {f.question && <div className="small muted" style={{ marginTop: 6 }}>Question: “{f.question}”</div>}
          <div style={{ whiteSpace: 'pre-wrap', margin: '6px 0', fontSize: 13.5 }}>{f.statement}</div>
          {f.evidence.length > 0 && (
            <div className="row wrap small">
              <span className="muted">Evidence:</span>
              {f.evidence.slice(0, 12).map((e, i) => <span key={i} className="badge">{e.ref ? e.ref + ' · ' : ''}{e.file} #{e.row}</span>)}
              {f.evidence.length > 12 && <span className="muted">+{f.evidence.length - 12}</span>}
              <button className="btn sm" onClick={() => { const k = ['cdr', 'tdump', 'ipdr'].find((x) => f.evidence.some((e) => e.kind === x)) || 'cdr'; ctx.nav('records', { kind: k, ids: f.evidence.filter((e) => e.kind === k).map((e) => e.id) }) }}>Check source rows</button>
            </div>
          )}
          {f.reviewed_at && <div className="small" style={{ marginTop: 6 }}><b>Review</b> by {f.reviewer} at {f.reviewed_at}: {f.review_note}</div>}
        </Card>
      ))}
      {review && (
        <Modal title={review.status === 'verified' ? 'Verify finding' : review.status === 'rejected' ? 'Reject finding' : 'Re-open finding'} onClose={() => setReview(null)}>
          <div className="col">
            <div className="small" style={{ whiteSpace: 'pre-wrap', maxHeight: 160, overflow: 'auto', background: '#f8fafc', padding: 8, borderRadius: 6 }}>{review.f.statement}</div>
            <label className="field">Review note (required – e.g. which source rows were checked, corroboration)<textarea className="input" rows="3" value={review.note} onChange={(e) => setReview({ ...review, note: e.target.value })} /></label>
            <div className="row"><div className="spacer" /><button className="btn primary" disabled={review.status !== 'pending' && !review.note.trim()} onClick={submitReview}>Confirm</button></div>
          </div>
        </Modal>
      )}
      {manual && (
        <Modal title="Manual observation" onClose={() => setManual(false)}>
          <textarea className="input" rows="5" style={{ width: '100%' }} value={text} onChange={(e) => setText(e.target.value)} />
          <div className="row" style={{ marginTop: 10 }}><div className="spacer" /><button className="btn primary" disabled={text.length < 3} onClick={addManual}>Save</button></div>
        </Modal>
      )}
    </div>
  )
}
