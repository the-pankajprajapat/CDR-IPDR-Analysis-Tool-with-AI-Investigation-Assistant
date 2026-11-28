import React from 'react'
import { api } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, Empty, Num } from '../components/ui.jsx'

export default function Devices({ ctx }) {
  const q = useAsync(() => api.get(`/api/cases/${ctx.caseId}/devices`), [ctx.caseId])
  if (q.loading) return <Loading />
  if (q.error) return <ErrorBox error={q.error} />
  const d = q.data
  if (!d.per_target.length) return <Empty>No CDR imported yet.</Empty>
  const L = ctx.label
  return (
    <div className="col" style={{ gap: 14 }}>
      <div className="row"><div className="spacer" /><button className="btn sm primary" onClick={() => ctx.ask('Show IMEI and SIM changes')}>✦ Ask assistant</button></div>
      <Card title={`IMEI / SIM change events (${d.changes.length})`}>
        <Table rows={d.changes} empty="No IMEI or IMSI changes detected" onRow={(c) => ctx.nav('records', { ids: c.evidence.map((e) => e.id) })} columns={[
          { label: 'Target', render: (c) => <Num n={c.target} label={L} /> },
          { label: 'Type', render: (c) => <span className={'badge ' + (c.type === 'IMEI' ? 'red' : 'amber')}>{c.type === 'IMEI' ? 'Handset (IMEI)' : 'SIM (IMSI)'}</span> },
          { label: 'From', render: (c) => <span className="mono">{c.from}</span> },
          { label: 'To', render: (c) => <span className="mono">{c.to}</span> },
          { label: 'Old value last seen', render: (c) => <span className="mono small">{c.last_old_ts}</span> },
          { label: 'New value first seen', render: (c) => <span className="mono small">{c.ts}</span> },
          { label: 'Note', render: (c) => (c.switches_between_pair > 2 ? <span className="badge">alternating – possibly dual-SIM handset</span> : '') },
          { label: 'Evidence', render: (c) => <span className="small">{c.evidence.map((e) => `${e.file} #${e.row}`).join(', ')}</span> },
        ]} />
      </Card>
      <Card title={`Handsets used with more than one number (${d.shared_imei.length})`}>
        {!d.shared_imei.length && <Empty>No IMEI shared across numbers.</Empty>}
        {d.shared_imei.map((s) => (
          <div key={s.imei} className="card sev-high" style={{ marginBottom: 8 }}>
            <div className="row"><b>IMEI <span className="mono">{s.imei}</span></b><div className="spacer" /><button className="btn sm" onClick={() => ctx.nav('records', { imei: s.imei })}>All records with this IMEI</button></div>
            <ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>
              {s.numbers.map((n) => <li key={n.number}><Num n={n.number} label={L} /> — {n.records} records, <span className="mono small">{n.first} → {n.last}</span> <span className="badge">{n.source}</span></li>)}
            </ul>
          </div>
        ))}
      </Card>
      <div className="grid g2">
        {['IMEI', 'IMSI'].map((type) => (
          <Card key={type} title={type === 'IMEI' ? 'Handsets (IMEI) per target' : 'SIM cards (IMSI) per target'}>
            <Table rows={d.per_target.filter((p) => p.type === type).flatMap((p) => (p.available ? p.values.map((v) => ({ ...v, target: p.target })) : [{ target: p.target, value: null }]))} columns={[
              { label: 'Target', render: (r) => <Num n={r.target} label={L} /> },
              { label: type, render: (r) => (r.value ? <span className="mono">{r.value}</span> : <span className="badge amber">not present in CDR</span>) },
              { label: 'Records', key: 'count' },
              { label: 'First seen', render: (r) => <span className="mono small">{r.first}</span> },
              { label: 'Last seen', render: (r) => <span className="mono small">{r.last}</span> },
            ]} />
          </Card>
        ))}
      </div>
    </div>
  )
}
