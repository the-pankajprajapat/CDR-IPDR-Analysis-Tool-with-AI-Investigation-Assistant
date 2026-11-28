import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, Empty, Num, ChartBox, COLORS } from '../components/ui.jsx'

const STRENGTH = { strong: ['green', 'STRONG – IP + port + time'], ip_time: ['amber', 'IP + time (no port)'], port_mismatch: ['', 'Same IP, different port'], ip_only: ['', 'IP only'] }

export default function Ipdr({ ctx }) {
  const sum = useAsync(() => api.get(`/api/cases/${ctx.caseId}/ipdr/summary`), [ctx.caseId])
  const [form, setForm] = useState({ ip: '49.36.128.77', port: '40123', ts: '2026-03-15T10:12:33', tolerance: 60 })
  const [res, setRes] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [sub, setSub] = useState(null)
  const apps = useAsync(() => api.get(`/api/cases/${ctx.caseId}/ipdr/apps`, { msisdn: sub }), [sub])
  const L = ctx.label

  const lookup = async () => {
    setBusy(true); setErr(null)
    try { setRes(await api.get(`/api/cases/${ctx.caseId}/ipdr/lookup`, { ip: form.ip, port: form.port || undefined, ts: form.ts || undefined, tolerance: form.tolerance })) } catch (e) { setErr(e) } finally { setBusy(false) }
  }
  if (sum.loading) return <Loading />
  if (sum.error) return <ErrorBox error={sum.error} />
  if (!sum.data.sessions) return <Empty>No IPDR file imported in this case.</Empty>
  const rows = res ? [...res.strong, ...res.other] : []
  const appRows = apps.data || []
  const bySvc = {}
  appRows.forEach((a) => { bySvc[a.service] = (bySvc[a.service] || 0) + a.sessions })

  return (
    <div className="col" style={{ gap: 14 }}>
      <Card title="Public IP + port + timestamp correlation (CGNAT lookup)">
        <div className="small muted" style={{ marginBottom: 8 }}>Enter the IP, source port and time reported by a service provider (e.g. e-mail / social media login) to find the subscriber session that held that address.</div>
        <div className="row wrap">
          <label className="field">Public IP<input className="input mono" value={form.ip} onChange={(e) => setForm({ ...form, ip: e.target.value })} /></label>
          <label className="field">Source port<input className="input mono" style={{ width: 100 }} value={form.port} onChange={(e) => setForm({ ...form, port: e.target.value })} placeholder="optional" /></label>
          <label className="field">Timestamp (IST)<input className="input" type="datetime-local" step="1" value={form.ts} onChange={(e) => setForm({ ...form, ts: e.target.value })} /></label>
          <label className="field">Tolerance (s)<input className="input" type="number" style={{ width: 90 }} value={form.tolerance} onChange={(e) => setForm({ ...form, tolerance: e.target.value })} /></label>
          <button className="btn primary" style={{ alignSelf: 'flex-end' }} onClick={lookup} disabled={busy || !form.ip}>{busy ? <span className="spin" /> : 'Find subscriber'}</button>
          <button className="btn" style={{ alignSelf: 'flex-end' }} onClick={() => ctx.ask(`Who used IP ${form.ip}${form.port ? ' port ' + form.port : ''}${form.ts ? ' at ' + form.ts.replace('T', ' ') : ''}?`)}>✦ Ask assistant</button>
        </div>
        <ErrorBox error={err} />
        {res && (
          <div style={{ marginTop: 10 }} className="col">
            {res.strong.length > 0 ? <div className="alert ok"><b>Match:</b> {res.strong.map((m) => m.label).join(', ')} held {res.ip}{res.port ? ':' + res.port : ''} at {res.ts}.</div>
              : res.port && rows.length ? <div className="alert warn">No session with this exact port. {rows.length} session(s) shared the IP at that time with other ports (other CGNAT users).</div>
                : rows.length ? <div className="alert warn">{new Set(rows.map((r) => r.msisdn)).size} subscriber(s) used this IP at that time. Without the source port they cannot be distinguished (CGNAT).</div>
                  : <div className="alert err">No IPDR session matches. The uploaded IPDR does not support identifying a subscriber for this IP/time.</div>}
            <Table rows={rows} columns={[
              { label: 'Match', render: (m) => <span className={'badge ' + STRENGTH[m.strength][0]}>{STRENGTH[m.strength][1]}</span> },
              { label: 'Subscriber', render: (m) => <Num n={m.msisdn} label={L} /> },
              { label: 'Session', render: (m) => <span className="mono small">{m.ts} → {m.end}</span> },
              { label: 'Public IP:port', render: (m) => <span className="mono">{m.public_ip}:{m.public_port}</span> },
              { label: 'Destination', render: (m) => <span className="mono small">{m.dest_ip}:{m.dest_port}</span> },
              { label: 'Service', key: 'service' },
              { label: 'IMEI', render: (m) => <span className="mono small">{m.imei}</span> },
              { label: 'Source', render: (m) => <span className="small">{m.file} · #{m.row}</span> },
            ]} />
          </div>
        )}
      </Card>

      <Card title="Subscribers in IPDR">
        <Table rows={sum.data.subscribers} onRow={(s) => setSub(s.msisdn)} highlight={(s) => s.msisdn === sub} columns={[
          { label: 'Subscriber', render: (s) => <Num n={s.msisdn} label={L} /> },
          { label: 'Sessions', key: 'sessions' },
          { label: 'Period', render: (s) => <span className="mono small">{s.first} → {s.last}</span> },
          { label: 'Public IPs', key: 'ips' },
          { label: 'Data', render: (s) => `${((s.up + s.down) / 1e6).toFixed(1)} MB` },
          { label: 'IMEI(s)', render: (s) => <span className="mono small">{s.imeis.join(', ')}</span> },
          { label: 'IMEI also in CDR of', render: (s) => (s.imei_in_cdr.length ? <span className="badge green">{s.imei_in_cdr.join(', ')}</span> : '—') },
        ]} />
        <div className="small muted" style={{ marginTop: 6 }}>Click a subscriber to filter the app-usage indicators below.</div>
      </Card>

      <Card title={`App / service usage indicators ${sub ? '– ' + L(sub) : '(all subscribers)'}`} actions={<span className="row">{sub && <button className="btn sm" onClick={() => setSub(null)}>Show all</button>}<button className="btn sm primary" onClick={() => ctx.ask(`What apps did ${sub || ctx.targets[0]?.number} use?`)}>✦ Ask</button></span>}>
        <div className="alert info small" style={{ marginBottom: 8 }}>Derived from destination IP ranges of known providers and well-known ports. Shared cloud/CDN IPs host many services – treat as indicators, not proof.</div>
        <div className="grid" style={{ gridTemplateColumns: '280px minmax(0,1fr)' }}>
          <ChartBox type="doughnut" height={240} data={{ labels: Object.keys(bySvc), datasets: [{ data: Object.values(bySvc), backgroundColor: COLORS.concat(['#94a3b8', '#64748b', '#f472b6', '#a3e635']) }] }} options={{ plugins: { legend: { display: false } } }} />
          <Table maxHeight={360} rows={appRows} columns={[
            { label: 'Subscriber', render: (a) => <Num n={a.msisdn} label={L} /> },
            { label: 'Service indicator', render: (a) => <b>{a.service}</b> },
            { label: 'Sessions', key: 'sessions' },
            { label: 'Night', render: (a) => (a.night ? <span className="badge red">{a.night}</span> : 0) },
            { label: 'Volume', render: (a) => `${(a.bytes / 1e6).toFixed(1)} MB` },
            { label: 'Period', render: (a) => <span className="mono small">{a.first.slice(5, 16)} → {a.last.slice(5, 16)}</span> },
            { label: 'Destinations', render: (a) => <span className="mono small">{a.dest_ips.slice(0, 2).join(', ')}</span> },
          ]} />
        </div>
      </Card>
    </div>
  )
}
