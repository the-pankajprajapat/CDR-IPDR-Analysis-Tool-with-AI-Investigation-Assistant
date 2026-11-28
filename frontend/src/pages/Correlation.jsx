import React, { useState } from 'react'
import { api, fmtDur } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, TargetPicker, Empty, Num } from '../components/ui.jsx'

export default function Correlation({ ctx }) {
  const [sel, setSel] = useState(ctx.targets.map((t) => t.number))
  const [minT, setMinT] = useState(2)
  const q = useAsync(() => (sel.length >= 2 ? api.get(`/api/cases/${ctx.caseId}/common`, { targets: sel, min_targets: minT }) : null), [sel.join(','), minT])
  if (ctx.targets.length < 2) return <Empty>Cross-suspect correlation needs CDRs of at least two targets. Currently {ctx.targets.length} imported.</Empty>
  const L = ctx.label
  const d = q.data
  const selT = ctx.targets.filter((t) => sel.includes(t.number))

  return (
    <div className="col" style={{ gap: 14 }}>
      <Card>
        <div className="row wrap">
          <span className="small muted">Compare CDRs of:</span>
          <TargetPicker targets={ctx.targets} value={sel} onChange={setSel} multi />
          <div className="spacer" />
          {sel.length > 2 && <label className="row small">Present in at least
            <select className="input" value={minT} onChange={(e) => setMinT(Number(e.target.value))}>{[...Array(sel.length - 1).keys()].map((i) => <option key={i} value={i + 2}>{i + 2}</option>)}</select> CDRs</label>}
          <button className="btn sm primary" onClick={() => ctx.ask(`Which numbers are common between ${sel.join(', ')}?`)}>✦ Ask assistant</button>
        </div>
      </Card>
      {sel.length < 2 && <div className="alert warn">Select at least two targets.</div>}
      {q.loading ? <Loading /> : <ErrorBox error={q.error} />}
      {d && (
        <>
          <Card title={`Direct links between selected targets (${d.links.length})`}>
            <Table rows={d.links} empty="No direct communication between the selected targets" columns={[
              { label: 'Link', render: (l) => <span><Num n={l.a} label={L} /> ↔ <Num n={l.b} label={L} /></span> },
              { label: 'Communications', key: 'communications' },
              { label: 'Rows in CDRs', key: 'records_in_cdrs' },
              { label: 'Night', render: (l) => <span className={'badge ' + (l.night ? 'red' : '')}>{l.night}</span> },
              { label: 'Talk time', render: (l) => fmtDur(l.duration) },
              { label: 'First', render: (l) => <span className="mono small">{l.first}</span> },
              { label: 'Last', render: (l) => <span className="mono small">{l.last}</span> },
              { label: '', render: (l) => <button className="btn sm" onClick={() => ctx.ask(`Show calls between ${l.a} and ${l.b}`)}>✦ Analyse</button> },
            ]} />
            <div className="small muted" style={{ marginTop: 6 }}>When both CDRs are uploaded, each call appears in both files; "Communications" de-duplicates by minute & duration.</div>
          </Card>
          <Card title={`Common numbers (${d.common.length})`} actions={<span className="small muted">SMS sender IDs & short codes excluded</span>}>
            <Table maxHeight={560} rows={d.common} empty="No common numbers" onRow={(c) => ctx.nav('records', { other: c.number })} columns={[
              { label: 'Number', render: (c) => <span><Num n={c.number} label={L} /> {c.is_suspect && <span className="badge red">suspect</span>}</span> },
              { label: 'In CDRs', render: (c) => <span className={'badge ' + (c.targets >= 3 ? 'red' : 'amber')}>{c.targets}</span> },
              { label: 'Total records', key: 'total' },
              ...selT.map((t) => ({
                label: t.label || t.number,
                render: (c) => {
                  const p = c.per_target.find((x) => x.target === t.number)
                  return p ? <span className="small"><b>{p.count}×</b> {p.night ? <span className="badge red">{p.night} night</span> : null}<br /><span className="muted mono">{p.first.slice(5, 16)} → {p.last.slice(5, 16)}</span></span> : <span className="muted">—</span>
                },
              })),
              { label: '', render: (c) => <button className="btn sm" onClick={(e) => { e.stopPropagation(); ctx.ask(`Who contacted ${c.number}?`) }}>✦</button> },
            ]} />
          </Card>
        </>
      )}
    </div>
  )
}
