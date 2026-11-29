import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import { api } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, Empty, Num, ChartBox, COLORS } from '../components/ui.jsx'
import { addBasemap } from '../components/basemap.js'

const STRENGTH = {
  strong: ['green', 'STRONG – IP + port + time'],
  ipv6_exact: ['green', 'Exact IPv6 address'],
  ipv6_prefix: ['green', 'Same IPv6 /64 network (same session)'],
  ip_time: ['amber', 'IP + time (no port)'],
  port_mismatch: ['', 'Same IP, different port'],
  ip_only: ['', 'IP only'],
}
const mb = (b) => (b == null ? '—' : b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : `${(b / 1e6).toFixed(1)} MB`)
const toLocal = (ts) => (ts ? ts.replace(' ', 'T').slice(0, 19) : '')

function CellMap({ caseId, msisdn, L: label }) {
  const el = useRef(null)
  const map = useRef(null)
  const layer = useRef(null)
  const data = useAsync(() => (msisdn ? api.get(`/api/cases/${caseId}/ipdr/cells`, { msisdn }) : Promise.resolve(null)), [msisdn])
  useEffect(() => {
    if (!el.current || map.current) return
    map.current = L.map(el.current).setView([26.9, 75.8], 7)
    addBasemap(map.current)
    layer.current = L.layerGroup().addTo(map.current)
    return () => { try { map.current?.remove() } catch { /* ignore */ } map.current = null }
  }, [])
  useEffect(() => {
    if (!map.current || !layer.current) return
    layer.current.clearLayers()
    const d = data.data
    if (!d) return
    const pos = {}
    const bounds = []
    const maxRec = Math.max(1, ...d.cells.map((c) => c.records))
    d.cells.forEach((c) => {
      if (c.lat == null || c.lon == null) return
      const p = [c.lat, c.lon]
      pos[c.cell_id] = p
      bounds.push(p)
      L.circleMarker(p, { radius: 5 + 12 * Math.sqrt(c.records / maxRec), color: '#2563eb', weight: 1.5, fillOpacity: 0.35 })
        .bindTooltip(`<b>${c.cell_id}</b><br>${c.records.toLocaleString()} records<br>${c.first} → ${c.last}${c.address ? '<br>' + c.address : ''}`, { sticky: true })
        .addTo(layer.current)
    })
    const path = d.sequence.map((s) => pos[s.cell]).filter(Boolean)
    if (path.length > 1) L.polyline(path, { color: '#dc2626', weight: 2, opacity: 0.6, dashArray: '6 5' }).addTo(layer.current)
    if (bounds.length) map.current.fitBounds(L.latLngBounds(bounds).pad(0.2), { maxZoom: 13 })
    setTimeout(() => { try { map.current?.invalidateSize() } catch { /* ignore */ } }, 50)
  }, [data.data])
  const d = data.data
  return (
    <div className="col" style={{ gap: 6 }}>
      <div ref={el} className="map" style={{ height: 320 }} />
      {d && <div className="small muted">{label(msisdn)} used data on <b>{d.cells.length}</b> cell(s) with <b>{d.changes}</b> cell change(s). Circle size = number of records; red dashes = order of movement. Cell positions come from the IPDR's own CGI latitude/longitude – approximate tower area, not the exact handset position.</div>}
      {d && d.sequence.length > 0 && (
        <Table maxHeight={200} rows={d.sequence.slice(0, 200)} columns={[
          { label: 'From', render: (s) => <span className="mono small">{s.ts}</span> },
          { label: 'Cell', render: (s) => <span className="mono small">{s.cell}</span> },
        ]} />
      )}
    </div>
  )
}

export default function Ipdr({ ctx }) {
  const sum = useAsync(() => api.get(`/api/cases/${ctx.caseId}/ipdr/summary`), [ctx.caseId])
  const [form, setForm] = useState(null)
  const [res, setRes] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [sub, setSub] = useState(null)
  const apps = useAsync(() => api.get(`/api/cases/${ctx.caseId}/ipdr/apps`, { msisdn: sub }), [sub])
  const L_ = ctx.label

  useEffect(() => {
    if (sum.data && !form) {
      const s = sum.data.sample
      const req = (sum.data.requests || []).find((r) => r.type === 'PUBLIC IP' && !r.ipv6) || (sum.data.requests || []).find((r) => r.type === 'PUBLIC IP')
      setForm({ ip: req?.value || s?.public_ip || '', port: req ? '' : (s?.public_port ?? ''), ts: req ? '' : toLocal(s?.start_ts), tolerance: 60 })
    }
  }, [sum.data])

  const lookup = async (f = form) => {
    setBusy(true); setErr(null)
    try { setRes(await api.get(`/api/cases/${ctx.caseId}/ipdr/lookup`, { ip: f.ip, port: f.port || undefined, ts: f.ts || undefined, tolerance: f.tolerance })) } catch (e) { setErr(e) } finally { setBusy(false) }
  }
  if (sum.loading) return <Loading />
  if (sum.error) return <ErrorBox error={sum.error} />
  if (!sum.data.events) return <Empty>No IPDR file imported in this case.</Empty>
  const S = sum.data
  const rows = res ? [...res.strong, ...res.other] : []
  const appRows = apps.data || []
  const bySvc = {}
  appRows.forEach((a) => { bySvc[a.service] = (bySvc[a.service] || 0) + a.sessions })
  const f = form || { ip: '', port: '', ts: '', tolerance: 60 }

  return (
    <div className="col" style={{ gap: 14 }}>
      {S.requests?.length > 0 && (
        <Card title="IPDR files in this case">
          <Table rows={S.requests} columns={[
            { label: 'Requested for', render: (r) => <><span className="badge blue">{r.ipv6 ? 'IPv6' : r.type === 'PUBLIC IP' ? 'Public IP' : r.type}</span> <span className="mono small">{r.value}</span></> },
            { label: 'Period', render: (r) => <span className="small">{r.period || '—'}</span> },
            { label: 'Result', render: (r) => (r.ipv6
              ? (r.resolved?.length
                ? r.resolved.map((h) => <div key={h.msisdn}><a href="#" onClick={(e) => { e.preventDefault(); setSub(h.msisdn) }}><Num n={h.msisdn} label={L_} /></a> <span className={'badge ' + (h.exact ? 'green' : 'blue')} title={h.exact ? 'The exact address is in the operator record' : 'Same /64 network: the operator gives one /64 to one data session; the handset picks the last part of the address itself'}>{h.match}</span></div>)
                : <span className="badge amber">no session in period</span>)
              : r.type === 'PUBLIC IP' ? <span className="small">{r.subscribers} subscriber(s) shared it</span> : <span className="small">{r.subscribers} subscriber</span>) },
            { label: 'Records', render: (r) => r.rows.toLocaleString() },
            { label: 'File', render: (r) => <span className="small muted">{r.file}</span> },
            { label: '', render: (r) => r.type === 'PUBLIC IP' && !r.ipv6
              ? <button className="btn sm primary" onClick={() => { const nf = { ...f, ip: r.value, port: '', ts: '' }; setForm(nf); lookup(nf) }}>Who used this IP?</button>
              : r.ipv6 ? <button className="btn sm" onClick={() => { const nf = { ...f, ip: r.value, port: '', ts: '' }; setForm(nf); lookup(nf) }}>Details</button>
                : <button className="btn sm" onClick={() => setSub(r.value)}>Show usage</button> },
          ]} />
          {S.requests.some((r) => r.ipv6) && <div className="small muted" style={{ marginTop: 6 }}><b>IPv6:</b> the operator gives each data session its own <i>/64 network</i> (the first four blocks, e.g. 2401:4900:7ee0:f621). The address an app logs is chosen by the handset inside that network, so it often differs from the operator's record in the last four blocks – a match on the same /64 during the requested period identifies the subscriber session.</div>}
          <div className="small muted" style={{ marginTop: 6 }}>An IPDR <b>of a public IPv4</b> lists every subscriber that shared that address (CGNAT) in the period – add the exact time and source port from the service provider's log to pin down one subscriber.</div>
        </Card>
      )}

      <Card title="Who used this IP? (public IP + port + time → subscriber)">
        <div className="small muted" style={{ marginBottom: 8 }}>Enter the IP (IPv4 or IPv6), source port and time reported by a service provider (e.g. social-media / e-mail login log). Leave time empty to list every subscriber seen on that IP.</div>
        <div className="row wrap">
          <label className="field">Public IP (v4 or v6)<input className="input mono" style={{ minWidth: 220 }} value={f.ip} onChange={(e) => setForm({ ...f, ip: e.target.value })} /></label>
          <label className="field">Source port<input className="input mono" style={{ width: 100 }} value={f.port} onChange={(e) => setForm({ ...f, port: e.target.value })} placeholder="optional" /></label>
          <label className="field">Time (IST)<input className="input" type="datetime-local" step="1" value={f.ts} onChange={(e) => setForm({ ...f, ts: e.target.value })} /></label>
          <label className="field">± seconds<input className="input" type="number" style={{ width: 90 }} value={f.tolerance} onChange={(e) => setForm({ ...f, tolerance: e.target.value })} /></label>
          <button className="btn primary" style={{ alignSelf: 'flex-end' }} onClick={() => lookup()} disabled={busy || !f.ip}>{busy ? <span className="spin" /> : 'Find subscriber'}</button>
          <button className="btn" style={{ alignSelf: 'flex-end' }} onClick={() => ctx.ask(`Who used IP ${f.ip}${f.port ? ' port ' + f.port : ''}${f.ts ? ' at ' + f.ts.replace('T', ' ') : ''}?`)}>✦ Ask assistant</button>
        </div>
        <ErrorBox error={err} />
        {res && (
          <div style={{ marginTop: 10 }} className="col">
            {res.strong_total > 0 && res.ts ? <div className="alert ok"><b>Match:</b> {[...new Set(res.strong.map((m) => m.label))].join(', ')} held {res.ip}{res.port ? ' port ' + res.port : ''} at {res.ts}{res.ipv6 ? (res.strong.some((m) => m.strength === 'ipv6_prefix') ? ' (same IPv6 /64 network – one /64 belongs to one data session)' : ' (exact IPv6 address)') : ''}.</div>
              : !res.ts && res.ipv6 && res.by_subscriber.length === 1 ? <div className="alert ok"><b>Match:</b> {res.by_subscriber[0].label} used {res.ip} or its /64 network ({res.by_subscriber[0].first} → {res.by_subscriber[0].last}). Add the time from the app's log to confirm the exact session.</div>
              : !res.ts && rows.length ? <div className="alert info">{res.by_subscriber.length} subscriber(s) used {res.ip} in the uploaded IPDR ({res.matching_rows.toLocaleString()} records). Add a time{res.ipv6 ? '' : ' and source port'} to identify one subscriber.</div>
                : res.port && rows.length ? <div className="alert warn">No record with this exact port. {res.by_subscriber.length} subscriber(s) shared the IP at that time with other ports (other CGNAT users).</div>
                  : rows.length ? <div className="alert warn">{res.by_subscriber.length} subscriber(s) used this IP at that time. {res.ipv6 ? '' : 'Without the source port they cannot be told apart (CGNAT).'}</div>
                    : <div className="alert err">No IPDR record matches. The uploaded IPDR does not support identifying a subscriber for this IP/time{res.total_rows_for_ip ? ` (the IP appears ${res.total_rows_for_ip} times at other times)` : ''}.</div>}
            {res.by_subscriber?.length > 0 && (
              <Table maxHeight={260} rows={res.by_subscriber} onRow={(b) => setSub(b.msisdn)} columns={[
                { label: 'Subscriber', render: (b) => <><Num n={b.msisdn} label={L_} />{b.is_suspect && <span className="badge red" style={{ marginLeft: 4 }}>suspect</span>}</> },
                { label: 'Records', key: 'rows' },
                { label: res.ts ? 'Exact matches' : '', render: (b) => (res.ts ? (b.strong ? <span className="badge green">{b.strong}</span> : 0) : '') },
                { label: 'First → last', render: (b) => <span className="mono small">{b.first.slice(5)} → {b.last.slice(11)}</span> },
                { label: 'Ports', render: (b) => <span className="mono small">{b.ports.join(', ')}{b.ports_count > b.ports.length ? ` +${b.ports_count - b.ports.length}` : ''}</span> },
                { label: 'IMEI', render: (b) => <span className="mono small">{b.imeis.join(', ')}</span> },
              ]} />
            )}
            {rows.length > 0 && (
              <details>
                <summary className="small">Show the matching records ({rows.length < res.matching_rows ? `first ${rows.length} of ${res.matching_rows.toLocaleString()}` : rows.length})</summary>
                <Table maxHeight={360} rows={rows} columns={[
                  { label: 'Match', render: (m) => <span className={'badge ' + (STRENGTH[m.strength] || ['', m.strength])[0]}>{(STRENGTH[m.strength] || ['', m.strength])[1]}</span> },
                  { label: 'Subscriber', render: (m) => <Num n={m.msisdn} label={L_} /> },
                  { label: 'Time', render: (m) => <span className="mono small">{m.ts}{m.delta_s != null ? ` (${m.delta_s >= 0 ? '+' : ''}${m.delta_s}s)` : ''}</span> },
                  { label: 'Public IP:port', render: (m) => <span className="mono small">{m.public_ip || m.public_ip6}{m.public_port != null ? ':' + m.public_port : ''}</span> },
                  { label: 'Destination', render: (m) => <span className="mono small">{m.dest_ip}:{m.dest_port}</span> },
                  { label: 'Service', key: 'service' },
                  { label: 'Source', render: (m) => <span className="small">{m.file} · row {m.row}</span> },
                ]} />
              </details>
            )}
          </div>
        )}
      </Card>

      <Card title={`Subscribers in IPDR (${S.subscribers.length})`}>
        <Table maxHeight={340} rows={S.subscribers} onRow={(s) => setSub(s.msisdn)} highlight={(s) => s.msisdn === sub} columns={[
          { label: 'Subscriber', render: (s) => <><Num n={s.msisdn} label={L_} />{s.is_suspect && <span className="badge red" style={{ marginLeft: 4 }}>suspect</span>}</> },
          { label: 'Sessions', key: 'sessions' },
          ...(S.has_events ? [{ label: 'Connection records', render: (s) => s.events.toLocaleString() }] : []),
          { label: 'Period', render: (s) => <span className="mono small">{s.first} → {s.last}</span> },
          { label: 'Public IPv4', key: 'ips' },
          { label: 'IPv6 /64', key: 'ip6s' },
          { label: 'Cells', key: 'cells' },
          { label: 'Data ↓ / ↑', render: (s) => `${mb(s.down)} / ${mb(s.up)}` },
          { label: 'Network', render: (s) => s.rats.join(', ') },
          { label: 'IMEI(s)', render: (s) => <span className="mono small">{s.imeis.slice(0, 2).join(', ')}{s.imeis.length > 2 ? ` +${s.imeis.length - 2}` : ''}</span> },
          { label: 'IMEI also in CDR of', render: (s) => (s.imei_in_cdr.length ? <span className="badge green">{s.imei_in_cdr.join(', ')}</span> : '—') },
        ]} />
        <div className="small muted" style={{ marginTop: 6 }}>Click a subscriber to see where they used data and which apps/services.{S.has_events && ' Data volume is counted once per session (the operator repeats the session volume on every connection record).'}</div>
      </Card>

      {sub && (
        <Card title={`Where ${L_(sub)} used mobile data`} actions={<button className="btn sm" onClick={() => setSub(null)}>Close</button>}>
          <CellMap caseId={ctx.caseId} msisdn={sub} L={L_} />
        </Card>
      )}

      <Card title={`App / service usage indicators ${sub ? '– ' + L_(sub) : '(all subscribers)'}`} actions={<span className="row">{sub && <button className="btn sm" onClick={() => setSub(null)}>Show all</button>}<button className="btn sm primary" onClick={() => ctx.ask(`What apps did ${sub || ctx.targets[0]?.number || S.subscribers[0]?.msisdn} use?`)}>✦ Ask</button></span>}>
        {sub && !apps.loading && appRows.length === 0 && <div className="alert warn small" style={{ marginBottom: 8 }}>This subscriber's IPDR has only session records (no destination IP / port columns – e.g. Airtel “GPRS” format), so app usage cannot be worked out. Ask the operator for the IPDR with destination details.</div>}
        <div className="alert info small" style={{ marginBottom: 8 }}>Derived from destination IP ranges of known providers (IPv4 and IPv6) and well-known ports. Shared cloud/CDN IPs host many services – treat as indicators, not proof.</div>
        <div className="grid" style={{ gridTemplateColumns: '280px minmax(0,1fr)' }}>
          <ChartBox type="doughnut" height={240} data={{ labels: Object.keys(bySvc), datasets: [{ data: Object.values(bySvc), backgroundColor: COLORS.concat(['#94a3b8', '#64748b', '#f472b6', '#a3e635']) }] }} options={{ plugins: { legend: { display: false } } }} />
          <Table maxHeight={360} rows={appRows} columns={[
            { label: 'Subscriber', render: (a) => <Num n={a.msisdn} label={L_} /> },
            { label: 'Service indicator', render: (a) => <b>{a.service}</b> },
            { label: 'Records', key: 'sessions' },
            { label: 'Night', render: (a) => (a.night ? <span className="badge red">{a.night}</span> : 0) },
            ...(appRows.some((a) => a.bytes != null) ? [{ label: 'Volume', render: (a) => mb(a.bytes) }] : []),
            { label: 'Period', render: (a) => <span className="mono small">{a.first.slice(5, 16)} → {a.last.slice(5, 16)}</span> },
            { label: 'Destinations', render: (a) => <span className="mono small">{a.dest_ips.slice(0, 2).join(', ')}</span> },
          ]} />
        </div>
      </Card>
    </div>
  )
}
