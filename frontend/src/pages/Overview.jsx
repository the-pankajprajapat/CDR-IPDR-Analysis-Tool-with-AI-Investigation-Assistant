import React from 'react'
import { api, fmtDur } from '../api.js'
import { useAsync, Loading, ErrorBox, Card, Stat, ChartBox, COLORS, Sev, Empty, Table } from '../components/ui.jsx'
import { QuickImport, KIND_LABEL } from '../components/importing.jsx'

export default function Overview({ ctx }) {
  const ov = useAsync(() => api.get(`/api/cases/${ctx.caseId}/overview`), [ctx.caseId])
  const acts = useAsync(async () => {
    const out = {}
    for (const t of ctx.targets) out[t.number] = await api.get(`/api/cases/${ctx.caseId}/activity`, { target: t.number })
    return out
  }, [ctx.caseId, ctx.targets.length])
  if (ov.loading) return <Loading />
  if (ov.error) return <ErrorBox error={ov.error} />
  const d = ov.data
  if (!d.files.length) {
    return (
      <div className="col" style={{ gap: 14 }}>
        <Card>
          <div className="getting-started">
            <h2>Add the files for this case</h2>
            <p className="muted">Drop one or more CDR, IPDR, tower-dump or cell-site files. They are recognised and checked automatically, then this dashboard fills in.</p>
          </div>
          {ctx.can('write') ? <QuickImport caseId={ctx.caseId} big onFinished={() => { ctx.refresh(); ov.reload() }} /> : <div className="alert warn">Your role is read-only – ask an investigator to add files.</div>}
        </Card>
        <div className="grid g3">
          <div className="card tip"><b>CDR</b><span className="small muted">Call / SMS records of a number or IMEI. Unlocks contacts, network graph, common numbers and IMEI/SIM changes.</span></div>
          <div className="card tip"><b>Cell-site list</b><span className="small muted">Optional. Cell ID with latitude/longitude gives exact tower positions. Without it, towers are placed approximately from the PIN code in the CDR address.</span></div>
          <div className="card tip"><b>Tower dump / IPDR</b><span className="small muted">Numbers seen on a site, or internet sessions for public IP + port lookups.</span></div>
        </div>
      </div>
    )
  }
  const steps = [
    { done: d.counts.cdr > 0, text: 'Add CDR files', act: () => ctx.nav('import') },
    { done: d.counts.towers > 0, text: 'Optional: add a cell-site list for exact tower positions (without it the map uses the PIN code in the tower address)', act: () => ctx.nav('import') },
    { done: (ctx.case.suspects || []).some((x) => x.name), text: 'Name your suspects (S1, S2…) so you can ask “Where was S1?”', act: () => ctx.nav('setup') },
    { done: !!ctx.case.incident_start, text: 'Set the incident date/time for “after the incident” questions', act: () => ctx.nav('setup') },
  ]
  const todo = steps.filter((x) => !x.done)
  const showEvidence = (h) => {
    const td = h.evidence.filter((e) => e.kind === 'tdump')
    if (td.length) return ctx.nav('records', { kind: 'tdump', ids: td.map((e) => e.id) })
    ctx.nav('records', { ids: h.evidence.filter((e) => e.kind === 'cdr').map((e) => e.id) })
  }

  return (
    <div className="col" style={{ gap: 14 }}>
      {ctx.case.description && <div className="alert info"><b>Case brief:</b> {ctx.case.description}</div>}
      {todo.length > 0 && (
        <div className="card next-steps">
          <b>Next steps</b>
          <div className="row wrap" style={{ gap: 8 }}>
            {steps.map((x, i) => (
              <button key={i} className={'step ' + (x.done ? 'done' : '')} onClick={x.done ? undefined : x.act} disabled={x.done}>
                <span>{x.done ? '✓' : i + 1}</span>{x.text}
              </button>
            ))}
          </div>
        </div>
      )}
      <div className="grid g4">
        <Stat label="CDR records" value={d.counts.cdr.toLocaleString()} sub={`${d.targets.length} number(s) analysed`} />
        <Stat label="IPDR sessions" value={d.counts.ipdr} />
        {d.counts.tdump ? <Stat label="Tower-dump records" value={d.counts.tdump} sub={`${d.counts.towers} cell sites with coordinates`} /> : <Stat label="Cell sites" value={d.counts.towers} />}
        <Stat label="Patterns found" value={d.highlights.length} sub="leads to verify" />
      </div>

      <Card title="Automatically detected patterns" actions={<span className="small muted">“Ask” explains a pattern · “Evidence” opens the source rows</span>}>
        {!d.highlights.length && <Empty>No significant patterns detected.</Empty>}
        <div className="col" style={{ gap: 8 }}>
          {d.highlights.map((h, i) => (
            <div key={i} className={'card sev-' + h.severity} style={{ padding: '9px 12px' }}>
              <div className="row wrap">
                <Sev s={h.severity} /><span className="badge">{h.type}</span><b>{h.title}</b>
                <div className="spacer" />
                {h.evidence.length > 0 && <button className="btn sm" onClick={() => showEvidence(h)}>Evidence ({h.evidence.length})</button>}
                <button className="btn sm primary" onClick={() => ctx.ask(h.question)}>✦ Ask</button>
              </div>
              <div className="small muted" style={{ marginTop: 4 }}>{h.detail}</div>
            </div>
          ))}
        </div>
      </Card>

      <div className="grid g3">
        {d.targets.map((s, i) => (
          <Card key={s.target} title={<span>{s.label && <span className="badge navy">{s.label}</span>} {s.display}</span>}>
            <div className="kv">
              <div>Records</div><div>{s.records} ({s.voice_calls} calls · {s.sms} SMS)</div>
              <div>Period</div><div className="small">{s.first_ts} → {s.last_ts}</div>
              <div>Contacts</div><div>{s.unique_contacts}</div>
              <div>In / Out</div><div>{s.incoming} / {s.outgoing} {s.in_out_ratio != null && <span className="muted">(ratio {s.in_out_ratio})</span>}</div>
              <div>Talk time</div><div>{fmtDur(s.total_duration)}</div>
              <div>Night (22–06)</div><div>{s.night_records} ({s.night_pct}%)</div>
              <div>IMEI(s)</div><div className="mono">{s.imeis.join(', ') || '—'}</div>
              <div>IMSI(s)</div><div className="mono">{s.imsis.join(', ') || '—'}</div>
            </div>
            {acts.data?.[s.target] && (
              <div style={{ marginTop: 10 }}>
                <div className="row"><span className="small muted" style={{ flex: 1 }}>Hourly activity</span>
                  <button className="btn sm" onClick={() => ctx.ask(`Explain the hourly activity chart for ${s.target}`)}>Explain</button></div>
                <ChartBox type="bar" height={130} data={{
                  labels: [...Array(24).keys()].map((h) => String(h).padStart(2, '0')),
                  datasets: [{ data: acts.data[s.target].hourly, backgroundColor: [...Array(24).keys()].map((h) => (h >= 22 || h < 6 ? '#1e293b' : COLORS[i % COLORS.length])) }],
                }} options={{ scales: { x: { ticks: { font: { size: 9 } } }, y: { ticks: { font: { size: 9 } } } } }} />
              </div>
            )}
            <div className="row wrap" style={{ marginTop: 8 }}>
              <button className="btn sm" onClick={() => ctx.nav('patterns', { target: s.target })}>Contacts</button>
              <button className="btn sm" onClick={() => ctx.nav('location', { target: s.target })}>Map</button>
              <button className="btn sm" onClick={() => ctx.ask(`Give me a summary of ${s.target}`)}>✦ Summary</button>
            </div>
          </Card>
        ))}
      </div>

      {acts.data && d.targets.every((t) => acts.data[t.target]) && (
        <Card title="Daily communication volume" actions={<span className="small muted">Spikes may indicate significant events</span>}>
          <ChartBox type="line" height={220} data={(() => {
            const days = [...new Set(Object.values(acts.data).flatMap((a) => a.daily.map((x) => x[0])))].sort()
            return {
              labels: days.map((x) => x.slice(5)),
              datasets: d.targets.map((t, i) => {
                const m = Object.fromEntries(acts.data[t.target].daily)
                return { label: t.display, data: days.map((x) => m[x] || 0), borderColor: COLORS[i % COLORS.length], backgroundColor: COLORS[i % COLORS.length], tension: .25, pointRadius: 2 }
              }),
            }
          })()} />
        </Card>
      )}

      <Card title="Imported files" actions={<span className="row"><button className="btn sm" onClick={() => ctx.nav('import')}>Manage</button>{ctx.can('write') && <button className="btn sm primary" onClick={() => ctx.nav('import')}>＋ Add files</button>}</span>}>
        <Table rows={d.files} columns={[
          { label: 'File', key: 'filename' },
          { label: 'Type', render: (f) => <span className="badge blue">{KIND_LABEL[f.kind] || f.kind}</span> },
          { label: 'Format profile', render: (f) => f.profile || 'auto-mapped' },
          { label: 'Imported / rows', render: (f) => `${f.rows_imported} / ${f.rows_total}` },
          { label: 'Rejected', render: (f) => (f.rows_rejected ? <span className="badge red">{f.rows_rejected}</span> : <span className="badge green">0</span>) },
          { label: 'Target', key: 'target_number' },
          { label: 'SHA-256', render: (f) => <span className="mono small" title={f.sha256}>{f.sha256.slice(0, 16)}…</span> },
        ]} />
      </Card>
    </div>
  )
}
