import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import { api } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, TargetPicker, Empty, COLORS } from '../components/ui.jsx'

const toInput = (s) => (s ? s.replace(' ', 'T').slice(0, 16) : '')
const fromInput = (s) => (s ? s.replace('T', ' ') + ':00' : undefined)

export default function LocationPage({ ctx }) {
  const [target, setTarget] = useState(ctx.params.target || ctx.targets[0]?.number)
  const [start, setStart] = useState(toInput(ctx.params.start))
  const [end, setEnd] = useState(toInput(ctx.params.end))
  const [active, setActive] = useState(null)
  const [showCo, setShowCo] = useState(true)
  const [mapErr, setMapErr] = useState(null)
  const loc = useAsync(() => (target ? api.get(`/api/cases/${ctx.caseId}/location`, { target, start: fromInput(start), end: fromInput(end) }) : null), [target, start, end])
  const co = useAsync(() => (ctx.targets.length >= 2 ? api.get(`/api/cases/${ctx.caseId}/colocation`, { start: fromInput(start), end: fromInput(end) }) : []), [start, end, ctx.targets.length])
  const mapEl = useRef(null)
  const map = useRef(null)
  const layer = useRef(null)
  const markers = useRef({})
  const color = COLORS[Math.max(0, ctx.targets.findIndex((t) => t.number === target)) % COLORS.length]

  useEffect(() => {
    if (!mapEl.current || map.current) return
    map.current = L.map(mapEl.current).setView([26.9, 75.8], 11)
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, attribution: '© OpenStreetMap contributors' }).addTo(map.current)
    layer.current = L.layerGroup().addTo(map.current)
    return () => { try { map.current?.remove() } catch { /* ignore */ } map.current = null }
  }, [])

  useEffect(() => {
    if (!map.current || !loc.data) return
    try { draw() } catch (err) { setMapErr(String(err.message || err)) }
  }, [loc.data, co.data, showCo, color])

  function draw() {
    layer.current.clearLayers()
    markers.current = {}
    const stays = loc.data.stays.filter((s) => s.lat != null)
    const pts = stays.map((s) => [s.lat, s.lon])
    if (pts.length > 1) L.polyline(pts, { color, weight: 3, opacity: 0.55, dashArray: '6 6' }).addTo(layer.current)
    // tower usage circles
    for (const t of loc.data.towers.filter((t) => t.lat != null)) {
      L.circleMarker([t.lat, t.lon], { radius: 6 + Math.min(18, Math.sqrt(t.count) * 2), color, fillColor: color, fillOpacity: 0.15, weight: 1 })
        .bindTooltip(`<b>${t.address || t.cell}</b><br>${t.cell}<br>${t.count} records · ${t.days} day(s) · ${t.night} night`).addTo(layer.current)
    }
    stays.forEach((s, i) => {
      const m = L.circleMarker([s.lat, s.lon], { radius: 5, color: '#fff', weight: 1.5, fillColor: color, fillOpacity: 1 })
        .bindPopup(`<b>#${i + 1} ${s.address || s.cell}</b><br>${s.start} → ${s.end}<br>${s.count} record(s)<br><span style="color:#64748b">${s.file} row ${s.row}</span>`)
        .addTo(layer.current)
      markers.current[i] = m
    })
    if (showCo && co.data) {
      for (const e of co.data) {
        L.marker([e.lat, e.lon], { icon: L.divIcon({ className: '', html: '<div style="background:#dc2626;color:#fff;border-radius:50%;width:22px;height:22px;display:grid;place-items:center;font-weight:700;border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.4)">⚑</div>', iconSize: [22, 22] }) })
          .bindPopup(`<b>Co-location</b><br>${e.a_label} &amp; ${e.b_label}<br>${e.start} → ${e.end}<br>${e.place} (≤${e.min_km} km)`).addTo(layer.current)
      }
    }
    if (pts.length) map.current.fitBounds(L.latLngBounds(pts).pad(0.2), { maxZoom: 14 })
  }

  const focus = (i) => {
    setActive(i)
    const m = markers.current[i]
    if (m && map.current) { map.current.setView(m.getLatLng(), Math.max(map.current.getZoom(), 13)); m.openPopup() }
  }
  if (!ctx.targets.length) return <Empty>No CDR imported yet.</Empty>
  const d = loc.data

  return (
    <div className="col" style={{ gap: 12 }}>
      <Card>
        <div className="row wrap">
          <TargetPicker targets={ctx.targets} value={target} onChange={setTarget} />
          <div className="spacer" />
          <input type="datetime-local" className="input" value={start} onChange={(e) => setStart(e.target.value)} />
          <span className="muted">→</span>
          <input type="datetime-local" className="input" value={end} onChange={(e) => setEnd(e.target.value)} />
          {ctx.case.incident_start && <button className="btn sm" onClick={() => { setStart(toInput(ctx.case.incident_start).slice(0, 11) + '18:00'); const e = new Date(ctx.case.incident_start.replace(' ', 'T')); e.setDate(e.getDate() + 1); setEnd(e.toISOString().slice(0, 11) + '08:00') }}>Incident night</button>}
          <button className="btn sm" onClick={() => { setStart(''); setEnd('') }}>All time</button>
          <label className="row small"><input type="checkbox" checked={showCo} onChange={(e) => setShowCo(e.target.checked)} /> Co-location flags</label>
        </div>
      </Card>
      {loc.error && <ErrorBox error={loc.error} />}
      {d && d.with_cell > 0 && d.located < d.with_cell && (
        <div className="alert warn">{d.with_cell - d.located} record(s) have cell IDs without coordinates ({d.unknown_cells.join(', ')}). Upload a tower list containing these cells to place them on the map.</div>
      )}
      {d && d.with_cell === 0 && <div className="alert warn">This CDR has no cell IDs in the selected period – location cannot be determined.</div>}
      <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 340px' }}>
        <div>{mapErr && <div className="alert err">Map rendering failed in this browser ({mapErr}). The tower sequence and tables remain available.</div>}<div ref={mapEl} className="map" />{loc.loading && <div className="small muted"><span className="spin" /> loading…</div>}</div>
        <Card title={`Tower sequence (${d?.stays.length || 0})`} actions={<button className="btn sm primary" onClick={() => ctx.ask(`Where was ${target}${start ? ` between ${fromInput(start)} and ${fromInput(end) || ''}` : ''}?`)}>✦ Ask</button>} style={{ maxHeight: 520, overflow: 'auto' }}>
          <div className="timeline">
            {(d?.stays || []).map((s, i) => (
              <div key={i} className={'tl-item ' + (active === i ? 'active' : '')} onClick={() => focus(i)}>
                <div><b>{s.address || s.cell}</b> {s.lat == null && <span className="badge amber">no coords</span>}</div>
                <div className="mono small muted">{s.start.slice(5, 16)} → {s.end.slice(s.end.slice(0, 10) === s.start.slice(0, 10) ? 11 : 5, 16)} · {s.count} rec</div>
              </div>
            ))}
          </div>
        </Card>
      </div>
      <div className="grid g2">
        <Card title="Most used towers (repeated locations)">
          <Table maxHeight={340} rows={d?.towers || []} onRow={(t) => ctx.nav('records', { target, cell: t.cell })} columns={[
            { label: 'Address', render: (t) => t.address || '—' },
            { label: 'Cell ID', render: (t) => <span className="mono small">{t.cell}</span> },
            { label: 'Records', key: 'count' }, { label: 'Days', key: 'days' },
            { label: 'Night', render: (t) => (t.night ? <span className="badge red">{t.night}</span> : 0) },
          ]} />
        </Card>
        <Card title={`Co-location between targets (${co.data?.length || 0})`} actions={<span className="small muted">≤1 km & ≤30 min apart</span>}>
          <Table maxHeight={340} rows={co.data || []} empty="No co-location episodes" onRow={(e) => ctx.nav('records', { ids: e.evidence.map((x) => x.id) })} columns={[
            { label: 'Targets', render: (e) => <span className="small">{e.a_label}<br />{e.b_label}</span> },
            { label: 'When', render: (e) => <span className="mono small">{e.start.slice(5, 16)} → {e.end.slice(11, 16)}</span> },
            { label: 'Area', render: (e) => <span className="small">{e.place}</span> },
            { label: 'Matches', key: 'matches' },
          ]} />
          <div className="small muted" style={{ marginTop: 6 }}>Tower proximity places both phones in the same area; it does not by itself prove a meeting.</div>
        </Card>
      </div>
    </div>
  )
}
