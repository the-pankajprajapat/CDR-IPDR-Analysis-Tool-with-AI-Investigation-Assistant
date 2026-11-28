import React, { useState } from 'react'
import { api, fmtDur } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, TargetPicker, ChartBox, Num, Sev, Empty, Stat } from '../components/ui.jsx'

export default function Patterns({ ctx }) {
  const [target, setTarget] = useState(ctx.params.target || ctx.targets[0]?.number)
  const [by, setBy] = useState('count')
  const contacts = useAsync(() => target ? api.get(`/api/cases/${ctx.caseId}/contacts`, { target, limit: 40, by }) : null, [target, by])
  const summary = useAsync(() => target ? api.get(`/api/cases/${ctx.caseId}/summary`, { target }) : null, [target])
  const act = useAsync(() => target ? api.get(`/api/cases/${ctx.caseId}/activity`, { target }) : null, [target])
  const pats = useAsync(() => target ? api.get(`/api/cases/${ctx.caseId}/patterns`, { target }) : null, [target])
  if (!ctx.targets.length) return <Empty>No CDR imported yet.</Empty>
  const s = summary.data
  const L = ctx.label

  return (
    <div className="col" style={{ gap: 14 }}>
      <TargetPicker targets={ctx.targets} value={target} onChange={setTarget} />
      {s && s.records > 0 && (
        <div className="grid g4">
          <Stat label="Records" value={s.records} sub={`${s.voice_calls} calls · ${s.sms} SMS · ${s.days_active} active days`} />
          <Stat label="Incoming / Outgoing" value={`${s.incoming} / ${s.outgoing}`} sub={`ratio ${s.in_out_ratio ?? '—'}`} />
          <Stat label="Total talk time" value={fmtDur(s.total_duration)} sub={`${s.unique_contacts} unique contacts`} />
          <Stat label="Night activity (22–06)" value={`${s.night_pct}%`} sub={`${s.night_records} records`} />
        </div>
      )}
      <div className="grid g2">
        <Card title="Hourly activity" actions={<button className="btn sm" onClick={() => ctx.ask(`Explain the hourly activity chart for ${target}`)}>✦ Explain</button>}>
          {act.data && <ChartBox type="bar" height={200} data={{
            labels: [...Array(24).keys()].map((h) => String(h).padStart(2, '0') + ':00'),
            datasets: [{ label: 'records', data: act.data.hourly, backgroundColor: [...Array(24).keys()].map((h) => (h >= 22 || h < 6 ? '#1e293b' : '#2563eb')) }],
          }} />}
          <div className="small muted">Dark bars = night hours (22:00–06:00).</div>
        </Card>
        <Card title="Communication mix">
          {act.data && <ChartBox type="doughnut" height={200} data={{
            labels: Object.keys(act.data.breakdown).map((k) => k.replace('_', ' ')),
            datasets: [{ data: Object.values(act.data.breakdown), backgroundColor: ['#2563eb', '#93c5fd', '#f59e0b', '#fcd34d', '#94a3b8', '#cbd5e1'] }],
          }} options={{ plugins: { legend: { display: true, position: 'right' } } }} />}
        </Card>
      </div>

      <Card title="Unusual contact patterns" actions={<button className="btn sm" onClick={() => ctx.ask(`Show unusual patterns for ${target}`)}>✦ Ask assistant</button>}>
        {pats.loading ? <Loading /> : <ErrorBox error={pats.error} />}
        {pats.data && !pats.data.length && <Empty>No unusual patterns detected by the rule-based checks.</Empty>}
        <div className="col" style={{ gap: 8 }}>
          {(pats.data || []).map((p, i) => (
            <div key={i} className={'card sev-' + p.severity} style={{ padding: '8px 12px' }}>
              <div className="row wrap"><Sev s={p.severity} /><b>{p.title}</b><div className="spacer" />
                <button className="btn sm" onClick={() => ctx.nav('records', { ids: p.evidence.map((e) => e.id) })}>Evidence ({p.evidence.length})</button></div>
              <div className="small muted">{p.detail}</div>
            </div>
          ))}
        </div>
      </Card>

      <Card title="Top & frequent contacts" actions={
        <div className="row small">Sort by
          <select className="input" value={by} onChange={(e) => setBy(e.target.value)}><option value="count">number of records</option><option value="duration">talk time</option><option value="calls">voice calls</option></select>
        </div>}>
        {contacts.loading ? <Loading /> : <ErrorBox error={contacts.error} />}
        {contacts.data && (
          <Table maxHeight={520} rows={contacts.data} onRow={(c) => ctx.nav('records', { target, other: c.other })} columns={[
            { label: '#', render: (c) => contacts.data.indexOf(c) + 1 },
            { label: 'Contact', render: (c) => <span><Num n={c.other} label={L} /> {!c.standard && <span className="badge">service/short code</span>} {c.common_with > 1 && <span className="badge amber">in {c.common_with} CDRs</span>}</span> },
            { label: 'Total', key: 'total' }, { label: 'Calls', key: 'calls' }, { label: 'SMS', key: 'sms' },
            { label: 'Talk time', render: (c) => fmtDur(c.duration) },
            { label: 'In / Out', render: (c) => `${c.incoming} / ${c.outgoing}` },
            { label: 'Night', render: (c) => (c.night ? <span className={'badge ' + (c.night / c.total > 0.5 ? 'red' : '')}>{c.night}</span> : 0) },
            { label: 'First contact', render: (c) => <span className="mono small">{c.first_ts}</span> },
            { label: 'Last contact', render: (c) => <span className="mono small">{c.last_ts}</span> },
          ]} />
        )}
        <div className="small muted" style={{ marginTop: 6 }}>Click a row to open the underlying records.</div>
      </Card>
    </div>
  )
}
