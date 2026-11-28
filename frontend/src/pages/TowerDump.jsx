import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, Empty, Num, Stat } from '../components/ui.jsx'

const REASON_BADGE = { suspect: 'red', target: 'red', imei: 'red', called_key: 'amber', called_contact: 'amber', contact: '' }

export default function TowerDump({ ctx }) {
  const [win, setWin] = useState({ start: '', end: '' })
  const [minDumps, setMinDumps] = useState(2)
  const q = useAsync(() => api.get(`/api/cases/${ctx.caseId}/towerdump`, { ...win, min_dumps: minDumps }), [ctx.caseId, JSON.stringify(win), minDumps])
  const L = ctx.label
  const evRows = (evs) => ctx.nav('records', { kind: 'tdump', ids: (evs || []).map((e) => e.id), highlight: (evs || []).map((e) => e.id) })

  if (q.loading && !q.data) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const d = q.data
  if (!d.dumps.length && !win.start && !win.end) {
    return (
      <Empty>
        <div className="col" style={{ alignItems: 'center', gap: 8 }}>
          <b>No tower dump imported in this case yet.</b>
          <span className="small muted">A tower dump lists every phone that used a cell site during a time window (e.g. around the crime scene).
            Import it under <b>Import data</b> and choose record type <b>Tower dump</b>.</span>
          <button className="btn primary sm" onClick={() => ctx.nav('import')}>Go to Import data</button>
        </div>
      </Empty>
    )
  }
  const perDump = (r) => r.per_dump.map((p) => `${p.file.replace(/\.(csv|xlsx?|txt)$/i, '')} ${p.first.slice(5, 16)}`).join('; ')
  return (
    <div className="col" style={{ gap: 14 }}>
      <Card>
        <div className="row wrap">
          <label className="field" style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>From
            <input className="input" type="datetime-local" value={win.start} onChange={(e) => setWin({ ...win, start: e.target.value })} /></label>
          <label className="field" style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>To
            <input className="input" type="datetime-local" value={win.end} onChange={(e) => setWin({ ...win, end: e.target.value })} /></label>
          <label className="field" style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>Seen in at least
            <select className="input" value={minDumps} onChange={(e) => setMinDumps(Number(e.target.value))}>{[2, 3, 4, 5].map((n) => <option key={n} value={n}>{n} dumps</option>)}</select></label>
          {(win.start || win.end) && <button className="btn sm" onClick={() => setWin({ start: '', end: '' })}>Clear window</button>}
          <div className="spacer" />
          <button className="btn sm primary" onClick={() => ctx.ask('Which tower dump numbers are linked to the suspects?')}>✦ Ask assistant</button>
        </div>
        <div className="small muted" style={{ marginTop: 8 }}>Presence in a tower dump only means the phone was active in that cell's coverage area during the window – a lead to verify, not proof of being at an exact spot.</div>
      </Card>
      {d.note && <div className="alert info">{d.note}</div>}
      <div className="grid g4">
        <Stat label="Tower dumps" value={d.dumps.length} />
        <Stat label="Records" value={d.total_records.toLocaleString()} />
        <Stat label="Unique numbers on site" value={d.unique_numbers.toLocaleString()} />
        <Stat label="Linked to the case" value={d.case_links_total} sub={`${d.multi_dump_total} in ${d.min_dumps}+ dumps`} />
      </div>
      <Card title="Dump files">
        <Table rows={d.dumps} columns={[
          { label: 'File', key: 'file' },
          { label: 'Site / address', render: (r) => <span className="small">{r.address || '—'}</span> },
          { label: 'Cells', render: (r) => <span className="mono small">{r.cells.join(', ')}</span> },
          { label: 'Window', render: (r) => <span className="mono small">{r.first} → {r.last}</span> },
          { label: 'Records', key: 'records' },
          { label: 'Numbers', key: 'unique_numbers' },
          { label: 'IMEIs', key: 'unique_imeis' },
        ]} />
      </Card>
      <Card title={`Numbers on site linked to the case (${d.case_links_total})`} actions={<span className="small muted">suspects, CDR targets, their contacts, known handsets</span>}>
        <Table rows={d.case_links} empty="No number in the dump(s) matches the suspects, CDR targets, their contacts or known handsets." onRow={(r) => evRows(r.evidence)} columns={[
          { label: 'Number', render: (r) => <Num n={r.number} label={L} /> },
          { label: 'Why it matters', render: (r) => <div className="col" style={{ gap: 2 }}>{r.reasons.map((x, i) => <span key={i} className="small"><span className={'badge ' + (REASON_BADGE[x.type] || '')}>{x.type.replace('_', ' ')}</span> {x.text}</span>)}</div> },
          { label: 'On site', render: (r) => <span className="mono small">{r.first} → {r.last}</span> },
          { label: 'Dumps', key: 'dump_count' },
          { label: 'Records', key: 'records' },
          { label: 'Source', render: (r) => <span className="small">{r.evidence.slice(0, 2).map((e) => `${e.file} #${e.row}`).join(', ')}</span> },
        ]} />
      </Card>
      <Card title={`Numbers present in ${d.min_dumps} or more dumps (${d.multi_dump_total})`}>
        <Table rows={d.multi_dump} empty={d.dumps.length < 2 ? 'Needs at least two tower dumps.' : 'No number appears in several dumps.'} onRow={(r) => evRows(r.evidence)} columns={[
          { label: 'Number', render: (r) => <Num n={r.number} label={L} /> },
          { label: 'Dumps', key: 'dump_count' },
          { label: 'Seen in', render: (r) => <span className="small">{perDump(r)}</span> },
          { label: 'Records', key: 'records' },
          { label: 'IMEI(s)', render: (r) => <span className="mono small">{r.imeis.join(', ')}</span> },
        ]} />
      </Card>
      {d.imei_multi_sim.length > 0 && (
        <Card title={`Handsets used with more than one SIM on site (${d.imei_multi_sim.length})`}>
          <Table rows={d.imei_multi_sim} onRow={(r) => evRows(r.evidence)} columns={[
            { label: 'IMEI', render: (r) => <span className="mono">{r.imei}</span> },
            { label: 'Numbers', render: (r) => r.numbers.map((n) => <span key={n} style={{ marginRight: 8 }}><Num n={n} label={L} /></span>) },
            { label: 'Source', render: (r) => <span className="small">{r.evidence.slice(0, 3).map((e) => `${e.file} #${e.row}`).join(', ')}</span> },
          ]} />
        </Card>
      )}
    </div>
  )
}
