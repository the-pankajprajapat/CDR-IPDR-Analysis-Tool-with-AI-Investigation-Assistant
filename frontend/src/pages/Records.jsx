import React, { useState } from 'react'
import { api, fmtDur } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, Num } from '../components/ui.jsx'

const init = (p) => ({
  kind: p.kind || 'cdr', target: p.target || '', other: p.other || '', q: '', start: (p.start || '').replace(' ', 'T').slice(0, 16),
  end: (p.end || '').replace(' ', 'T').slice(0, 16), direction: '', service: '', night: !!p.night, tod: p.tod ? p.tod.join(',') : '',
  ids: p.ids || [], file_id: p.file_id || '', public_ip: p.public_ip || '', msisdn: p.msisdn || '', imei: p.imei || '', cell: p.cell || '',
})

export default function Records({ ctx }) {
  const [f, setF] = useState(() => init(ctx.params))
  const [page, setPage] = useState(1)
  const highlight = new Set(ctx.params.highlight || [])
  const q = useAsync(() => api.get(`/api/cases/${ctx.caseId}/records`, { ...f, ids: f.ids.join(','), page, page_size: 100 }), [JSON.stringify(f), page])
  const set = (k, v) => { setF({ ...f, [k]: v }); setPage(1) }
  const L = ctx.label

  const cdrCols = [
    { label: 'Timestamp', render: (r) => <span className="mono">{r.ts}</span> },
    { label: 'Target', render: (r) => <Num n={r.target} label={L} /> },
    { label: 'Dir', render: (r) => <span className={'badge ' + (r.direction === 'OUT' ? 'blue' : '')}>{r.direction || '?'}</span> },
    { label: 'Other party', render: (r) => <Num n={r.other} label={L} /> },
    { label: 'Type', key: 'service' },
    { label: 'Duration', render: (r) => (r.service === 'VOICE' ? fmtDur(r.duration) : '—') },
    { label: 'Cell / location', render: (r) => <span className="small">{r.address || ''} <span className="mono muted">{r.cell_first}</span></span> },
    { label: 'IMEI', render: (r) => <span className="mono small">{r.imei}</span> },
    { label: 'IMSI', render: (r) => <span className="mono small">{r.imsi}</span> },
    { label: 'Source (file · row)', render: (r) => <span className="small">{r.file} · <b>#{r.row_no}</b></span> },
  ]
  const tdCols = [
    { label: 'Timestamp', render: (r) => <span className="mono">{r.ts}</span> },
    { label: 'Number on site', render: (r) => <Num n={r.a_party} label={L} /> },
    { label: 'Dir', render: (r) => <span className={'badge ' + (r.direction === 'OUT' ? 'blue' : '')}>{r.direction || '?'}</span> },
    { label: 'Other party', render: (r) => <Num n={r.b_party} label={L} /> },
    { label: 'Type', key: 'service' },
    { label: 'Duration', render: (r) => (r.service === 'VOICE' ? fmtDur(r.duration) : '—') },
    { label: 'Cell / site', render: (r) => <span className="small">{r.address || ''} <span className="mono muted">{r.cell_id}</span></span> },
    { label: 'IMEI', render: (r) => <span className="mono small">{r.imei}</span> },
    { label: 'Source (file · row)', render: (r) => <span className="small">{r.file} · <b>#{r.row_no}</b></span> },
  ]
  const ipCols = [
    { label: 'Start', render: (r) => <span className="mono">{r.start_ts}</span> },
    { label: 'End', render: (r) => <span className="mono">{r.end_ts}</span> },
    { label: 'Subscriber', render: (r) => <Num n={r.msisdn} label={L} /> },
    { label: 'Public IP:port', render: (r) => <span className="mono">{r.public_ip}:{r.public_port}</span> },
    { label: 'Private IP', render: (r) => <span className="mono small">{r.private_ip}</span> },
    { label: 'Destination', render: (r) => <span className="mono small">{r.dest_ip}:{r.dest_port}</span> },
    { label: 'Service indicator', key: 'service' },
    { label: 'IMEI', render: (r) => <span className="mono small">{r.imei}</span> },
    { label: 'Cell', render: (r) => <span className="mono small">{r.cell_id}</span> },
    { label: 'Source (file · row)', render: (r) => <span className="small">{r.file} · <b>#{r.row_no}</b></span> },
  ]

  return (
    <div className="col" style={{ gap: 12 }}>
      <Card>
        <div className="row wrap">
          <div className="tabs" style={{ margin: 0, border: 0 }}>
            <button className={f.kind === 'cdr' ? 'active' : ''} onClick={() => set('kind', 'cdr')}>CDR</button>
            <button className={f.kind === 'ipdr' ? 'active' : ''} onClick={() => set('kind', 'ipdr')}>IPDR</button>
            <button className={f.kind === 'tdump' ? 'active' : ''} onClick={() => set('kind', 'tdump')}>Tower dump</button>
          </div>
          {f.kind === 'tdump' ? <>
            <input className="input" placeholder="Number on site" value={f.target} onChange={(e) => set('target', e.target.value)} style={{ width: 140 }} />
            <input className="input" placeholder="Other party contains…" value={f.other} onChange={(e) => set('other', e.target.value)} style={{ width: 160 }} />
          </> : f.kind === 'cdr' ? <>
            <select className="input" value={f.target} onChange={(e) => set('target', e.target.value)}>
              <option value="">All targets</option>{ctx.targets.map((t) => <option key={t.number} value={t.number}>{t.label ? t.label + ' · ' : ''}{t.number}</option>)}
            </select>
            <input className="input" placeholder="Other party contains…" value={f.other} onChange={(e) => set('other', e.target.value)} style={{ width: 160 }} />
            <select className="input" value={f.direction} onChange={(e) => set('direction', e.target.value)}><option value="">In+Out</option><option>IN</option><option>OUT</option></select>
            <select className="input" value={f.service} onChange={(e) => set('service', e.target.value)}><option value="">Voice+SMS</option><option>VOICE</option><option>SMS</option></select>
            <label className="row small"><input type="checkbox" checked={f.night} onChange={(e) => set('night', e.target.checked)} /> Night only (22–06)</label>
          </> : <>
            <input className="input" placeholder="MSISDN" value={f.msisdn} onChange={(e) => set('msisdn', e.target.value)} style={{ width: 130 }} />
            <input className="input" placeholder="IP address" value={f.public_ip} onChange={(e) => set('public_ip', e.target.value)} style={{ width: 140 }} />
          </>}
          <input className="input" type="datetime-local" value={f.start} onChange={(e) => set('start', e.target.value)} title="From" />
          <input className="input" type="datetime-local" value={f.end} onChange={(e) => set('end', e.target.value)} title="To" />
          <input className="input" placeholder="Search number / cell / IMEI…" value={f.q} onChange={(e) => set('q', e.target.value)} style={{ width: 200 }} />
          <button className="btn sm" onClick={() => { setF(init({ kind: f.kind })); setPage(1) }}>Clear</button>
        </div>
        {(f.ids.length > 0 || f.file_id || f.tod || f.imei || f.cell) && (
          <div className="row wrap small" style={{ marginTop: 8 }}>
            Active: {f.ids.length > 0 && <span className="badge amber">{f.ids.length} evidence record(s) <button className="ref" onClick={() => set('ids', [])}>✕</button></span>}
            {f.file_id && <span className="badge">file #{f.file_id} <button className="ref" onClick={() => set('file_id', '')}>✕</button></span>}
            {f.tod && <span className="badge">daily {f.tod.replace(',', '–')} <button className="ref" onClick={() => set('tod', '')}>✕</button></span>}
            {f.imei && <span className="badge">IMEI {f.imei} <button className="ref" onClick={() => set('imei', '')}>✕</button></span>}
            {f.cell && <span className="badge">cell {f.cell} <button className="ref" onClick={() => set('cell', '')}>✕</button></span>}
          </div>
        )}
      </Card>
      {q.error && <ErrorBox error={q.error} />}
      {q.loading && !q.data ? <Loading /> : q.data && (
        <Card title={`${q.data.total} record(s)`} actions={
          <div className="row small">
            <button className="btn sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>‹ Prev</button>
            page {page} / {Math.max(1, Math.ceil(q.data.total / 100))}
            <button className="btn sm" disabled={page * 100 >= q.data.total} onClick={() => setPage(page + 1)}>Next ›</button>
          </div>}>
          <Table maxHeight={640} rows={q.data.rows} columns={f.kind === 'cdr' ? cdrCols : f.kind === 'tdump' ? tdCols : ipCols} highlight={(r) => highlight.has(r.id)} empty="No records match these filters" />
          <div className="small muted" style={{ marginTop: 6 }}>Row numbers refer to the line in the original uploaded file (as seen in a spreadsheet viewer), so every record can be verified at source.</div>
        </Card>
      )}
    </div>
  )
}
