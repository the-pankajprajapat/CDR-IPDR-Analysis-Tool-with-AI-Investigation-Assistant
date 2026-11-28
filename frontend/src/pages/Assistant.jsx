import React, { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { Modal, useToast, Table, Num } from '../components/ui.jsx'

const STARTERS_EN = [
  'Give me a case summary', 'Who are the top 5 contacts of S1?', 'Which numbers are common between the suspects?',
  'Show calls between S1 and S2 on 14 March', 'Where was S1 on the night of 14 March?', 'When were the suspects at the same location?',
  'Show IMEI and SIM changes', 'Who used IP 49.36.128.77 port 40123 at 2026-03-15 10:12:33?', 'Was S1\'s phone switched off after the incident?',
  'Show calls between 10 pm and 2 am', 'Show unusual patterns for S3', 'What apps did S2 use?',
]
const STARTERS_HI = ['S1 के सबसे ज्यादा संपर्क कौन हैं?', 'संदिग्धों के बीच कॉमन नंबर कौन से हैं?', '14 मार्च की रात S1 कहाँ था?', 'S2 का IMEI और सिम बदलाव दिखाओ', 'रात 10 बजे से 2 बजे तक S2 की कॉल दिखाओ']

function renderText(t) {
  // minimal **bold** support
  return String(t).split(/(\*\*[^*]+\*\*)/g).map((p, i) => (p.startsWith('**') ? <b key={i}>{p.slice(2, -2)}</b> : p))
}

function AnswerCard({ m, onRef, onSave, onEvidence, onAsk, active, onSelect }) {
  const p = m.payload
  const [showTable, setShowTable] = useState(true)
  if (!p) return <div className="msg-a"><div className="ans">{m.content}</div></div>
  const it = p.interpreted || {}
  return (
    <div className={'msg-a ' + (p.supported ? '' : 'unsupported')} style={active ? { boxShadow: '0 0 0 2px #93c5fd' } : undefined} onClick={onSelect}>
      <div className="row" style={{ marginBottom: 4 }}>
        <span className="badge blue">✦ Assistant</span>
        {!p.supported && <span className="badge amber">Data does not support a full answer</span>}
        <span className="badge">{p.intent}</span>
        <div className="spacer" />
        <span className="small muted">{m.created_at?.slice(11, 16)}</span>
      </div>
      <div className="ans">{renderText(p.answer)}</div>
      {p.bullets?.length > 0 && (
        <ul>{p.bullets.map((b, i) => <li key={i}>{renderText(b.text)}{b.refs.map((r) => <button key={r} className="ref" onClick={(e) => { e.stopPropagation(); onRef(r) }}>{r}</button>)}</li>)}</ul>
      )}
      {p.table?.rows?.length > 0 && (
        <div style={{ marginTop: 6 }}>
          <button className="btn sm" onClick={(e) => { e.stopPropagation(); setShowTable(!showTable) }}>{showTable ? '▾' : '▸'} Table ({p.table.rows.length} rows)</button>
          {showTable && <div style={{ marginTop: 6 }}><Table maxHeight={300} columns={p.table.columns} rows={p.table.rows} /></div>}
        </div>
      )}
      <div className="interp">
        Interpreted as: <b>{p.intent}</b>
        {it.parties?.length ? <> · parties {it.parties.join(', ')}</> : null}
        {it.start || it.end ? <> · window {it.start || '…'} → {it.end || '…'}</> : null}
        {it.time_of_day ? <> · daily {it.time_of_day.join('–')}</> : null}
        {it.ips?.length ? <> · IP {it.ips.join(', ')}{it.port ? ':' + it.port : ''}</> : null}
        {p.lang === 'hi' ? ' · Hindi' : ''}
      </div>
      <div className="row wrap" style={{ marginTop: 8 }}>
        {p.evidence?.length > 0 && <button className="btn sm" onClick={(e) => { e.stopPropagation(); onEvidence(p) }}>☰ Open {p.evidence.length} evidence record(s)</button>}
        {p.supported && p.evidence?.length > 0 && <button className="btn sm" onClick={(e) => { e.stopPropagation(); onSave(m) }}>✔ Save as finding (needs verification)</button>}
      </div>
      {p.suggestions?.length > 0 && (
        <div className="sugg">{p.suggestions.map((s) => <button key={s} onClick={(e) => { e.stopPropagation(); onAsk(s) }}>{s}</button>)}</div>
      )}
      <div className="disclaimer">⚠ {p.disclaimer}</div>
    </div>
  )
}

export default function Assistant({ ctx, pending, visible }) {
  const [msgs, setMsgs] = useState([])
  const [q, setQ] = useState('')
  const [busy, setBusy] = useState(false)
  const [scope, setScope] = useState([])
  const [activeId, setActiveId] = useState(null)
  const [flash, setFlash] = useState(null)
  const [saving, setSaving] = useState(null)
  const logRef = useRef(null)
  const evRefs = useRef({})
  const toast = useToast()
  const [starters, setStarters] = useState(null)
  useEffect(() => { api.get(`/api/cases/${ctx.caseId}/assistant/starters`).then(setStarters).catch(() => {}) }, [ctx.caseId])

  useEffect(() => {
    api.get(`/api/cases/${ctx.caseId}/chat`).then((rows) => {
      setMsgs(rows)
      const last = [...rows].reverse().find((r) => r.role === 'assistant')
      if (last) setActiveId(last.id)
    }).catch(() => {})
  }, [ctx.caseId])
  useEffect(() => { if (pending?.q) send(pending.q) }, [pending?.k]) // eslint-disable-line
  useEffect(() => { logRef.current?.scrollTo(0, logRef.current.scrollHeight) }, [msgs.length, visible])

  const send = async (text) => {
    const question = (text ?? q).trim()
    if (!question || busy) return
    setQ('')
    const tmp = { id: 'u' + Date.now(), role: 'user', content: question }
    setMsgs((m) => [...m, tmp])
    setBusy(true)
    try {
      const r = await api.post(`/api/cases/${ctx.caseId}/assistant`, { question, selected: scope.length ? scope : null })
      const am = { id: r.message_id, role: 'assistant', content: r.answer, payload: r, created_at: new Date().toISOString().replace('T', ' ') }
      setMsgs((m) => [...m, am])
      setActiveId(r.message_id)
    } catch (e) {
      setMsgs((m) => [...m, { id: 'e' + Date.now(), role: 'assistant', content: 'Error: ' + e.message }])
    } finally { setBusy(false) }
  }

  const active = msgs.find((m) => m.id === activeId)?.payload
  const onRef = (msgId) => (r) => {
    setActiveId(msgId)
    setFlash(r)
    setTimeout(() => evRefs.current[r]?.scrollIntoView({ block: 'center', behavior: 'smooth' }), 50)
    setTimeout(() => setFlash(null), 1800)
  }
  const openEvidence = (p) => {
    const cdr = p.evidence.filter((e) => e.kind === 'cdr').map((e) => e.id)
    const td = p.evidence.filter((e) => e.kind === 'tdump').map((e) => e.id)
    if (td.length && !cdr.length) ctx.nav('records', { kind: 'tdump', ids: td, highlight: td })
    else if (cdr.length) ctx.nav('records', { ids: cdr, highlight: cdr })
    else ctx.nav('records', { kind: 'ipdr', ...(p.filters || {}) })
  }
  const openOne = (e) => ctx.nav('records', e.kind === 'cdr' ? { ids: [e.id], highlight: [e.id] } : e.kind === 'tdump' ? { kind: 'tdump', ids: [e.id], highlight: [e.id] } : { kind: 'ipdr', msisdn: e.msisdn, start: e.ts, end: e.end || e.ts })

  const saveFinding = async () => {
    try {
      await api.post(`/api/cases/${ctx.caseId}/findings`, { statement: saving.statement, question: saving.question, evidence: saving.evidence })
      toast('Saved as finding – pending officer verification'); setSaving(null)
    } catch (e) { toast(e.message, 'err') }
  }
  const startSave = (m) => {
    const idx = msgs.indexOf(m)
    const question = msgs.slice(0, idx).reverse().find((x) => x.role === 'user')?.content
    const p = m.payload
    const statement = [p.answer, ...(p.bullets || []).slice(0, 6).map((b) => '• ' + b.text + (b.refs.length ? ` [${b.refs.join(', ')}]` : ''))].join('\n')
    setSaving({ statement, question, evidence: p.evidence })
  }

  const isHi = /[\u0900-\u097F]/.test(q)

  return (
    <div className="chat">
      <div className="chat-main">
        <div className="row wrap" style={{ padding: '10px 14px', borderBottom: '1px solid var(--line)' }}>
          <span className="small muted">Scope (optional):</span>
          {ctx.targets.map((t) => (
            <button key={t.number} className={'chip ' + (scope.includes(t.number) ? 'on' : '')} onClick={() => setScope(scope.includes(t.number) ? scope.filter((x) => x !== t.number) : [...scope, t.number])}>
              {t.label || t.number}
            </button>
          ))}
          <div className="spacer" />
          <span className="small muted">English · हिन्दी · Hinglish</span>
          {msgs.length > 0 && ctx.can('write') && <button className="btn sm" onClick={async () => { await api.del(`/api/cases/${ctx.caseId}/chat`); setMsgs([]); setActiveId(null) }}>Clear</button>}
        </div>
        <div className="chat-log" ref={logRef}>
          {!msgs.length && (
            <div className="col" style={{ alignItems: 'center', textAlign: 'center', padding: '20px 10px' }}>
              <div style={{ fontSize: 34 }}>✦</div>
              <h3>Ask about the records in this case</h3>
              <div className="small muted" style={{ maxWidth: 560 }}>Answers are computed from the uploaded CDR/IPDR data. Every finding references the source file and row; the assistant will say when the data does not support an answer. AI output must be verified by an officer.</div>
              <div className="sugg" style={{ justifyContent: 'center', maxWidth: 760 }}>{(starters?.en || STARTERS_EN).map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}</div>
              <div className="sugg" style={{ justifyContent: 'center' }}>{(starters?.hi || STARTERS_HI).map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}</div>
            </div>
          )}
          {msgs.map((m) => (m.role === 'user'
            ? <div key={m.id} className="msg-u">{m.content}</div>
            : <AnswerCard key={m.id} m={m} active={m.id === activeId} onSelect={() => setActiveId(m.id)} onRef={onRef(m.id)} onSave={startSave} onEvidence={openEvidence} onAsk={send} />))}
          {busy && <div className="msg-a"><span className="spin" /> Analysing records…</div>}
        </div>
        <div className="chat-input">
          <textarea className="input" rows="1" value={q} placeholder="e.g. Who did S1 call most at night?  /  संदिग्धों के बीच कॉमन नंबर कौन से हैं?"
            onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }} />
          <button className="btn primary" onClick={() => send()} disabled={busy || !q.trim()}>{isHi ? 'पूछें' : 'Ask'}</button>
        </div>
      </div>

      <div className="ev-panel">
        <div className="card-h" style={{ padding: '12px 12px 0' }}><h3>Evidence</h3>{active?.evidence?.length ? <span className="badge blue">{active.evidence.length}</span> : null}</div>
        <div className="small muted" style={{ padding: '0 12px 6px' }}>Source records behind the selected answer. Click to open in the Records explorer.</div>
        <div className="ev-list">
          {!active?.evidence?.length && <div className="empty small">No evidence for the selected answer.</div>}
          {(active?.evidence || []).map((e) => (
            <div key={e.ref} ref={(el) => { evRefs.current[e.ref] = el }} className={'ev-item ' + (flash === e.ref ? 'flash' : '')} onClick={() => openOne(e)}>
              <div className="row"><span className="ref">{e.ref}</span><span className="mono">{e.ts}</span><div className="spacer" /><span className="badge">{e.kind.toUpperCase()}</span></div>
              {e.kind === 'cdr' || e.kind === 'tdump' ? (
                <div style={{ marginTop: 3 }}><Num n={e.target} label={ctx.label} /> {e.direction === 'OUT' ? '→' : '←'} <Num n={e.other} label={ctx.label} /> · {e.service}{e.duration != null && e.service === 'VOICE' ? ` · ${e.duration}s` : ''}
                  {e.address && <div className="small muted">{e.address}</div>}</div>
              ) : (
                <div style={{ marginTop: 3 }}><Num n={e.msisdn} label={ctx.label} /> · <span className="mono">{e.public_ip}:{e.public_port}</span> → {e.service}</div>
              )}
              <div className="src">📄 {e.file} · row <b>{e.row}</b></div>
            </div>
          ))}
          {active?.evidence_truncated > 0 && <div className="small muted">+{active.evidence_truncated} more – use “Open evidence”.</div>}
        </div>
      </div>

      {saving && (
        <Modal title="Save as finding" onClose={() => setSaving(null)} width={680}>
          <div className="col">
            <div className="alert warn small">This creates a <b>pending</b> observation. It becomes part of the verified case record only after an investigating officer checks the referenced rows and marks it verified.</div>
            <label className="field">Statement (edit as needed)<textarea className="input" rows="8" value={saving.statement} onChange={(e) => setSaving({ ...saving, statement: e.target.value })} /></label>
            <div className="small muted">{saving.evidence.length} evidence reference(s) attached: {saving.evidence.slice(0, 6).map((e) => `${e.file} #${e.row}`).join(', ')}{saving.evidence.length > 6 ? '…' : ''}</div>
            <div className="row"><div className="spacer" /><button className="btn" onClick={() => setSaving(null)}>Cancel</button><button className="btn primary" onClick={saveFinding}>Save finding</button></div>
          </div>
        </Modal>
      )}
    </div>
  )
}
