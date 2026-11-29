import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import { api } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, Empty, Num, Stat } from '../components/ui.jsx'

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const WIN_COLORS = ['#2563eb', '#16a34a', '#d97706', '#9333ea', '#dc2626', '#0891b2']

function DumpMap({ dumps, focus, onClear }) {
  const el = useRef(null)
  const map = useRef(null)
  const layer = useRef(null)
  const [err, setErr] = useState(null)
  useEffect(() => {
    if (!el.current || map.current) return
    try {
      map.current = L.map(el.current).setView([26.5, 74.7], 10)
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, attribution: '© OpenStreetMap contributors' }).addTo(map.current)
      layer.current = L.layerGroup().addTo(map.current)
    } catch (e) { setErr(String(e.message || e)) }
    return () => { try { map.current?.remove() } catch { /* ignore */ } map.current = null }
  }, [])
  // colour = requested time window, so dumps of the same period are easy to compare
  const windows = [...new Set(dumps.map((d) => d.requested || `${d.first.slice(0, 13)}`))]
  const colorOf = (d) => WIN_COLORS[windows.indexOf(d.requested || `${d.first.slice(0, 13)}`) % WIN_COLORS.length]
  useEffect(() => {
    if (!map.current || !layer.current) return
    try {
      layer.current.clearLayers()
      const placed = dumps.filter((d) => d.lat != null)
      const bounds = placed.map((d) => [d.lat, d.lon])
      const steps = focus ? focus.per_dump.slice().sort((a, b) => (a.first < b.first ? -1 : 1)) : []
      const stepOf = Object.fromEntries(steps.map((p, i) => [p.file_id, { i: i + 1, p }]))
      // stack markers that share a position (e.g. two dumps from the same PIN-code area)
      const seen = {}
      for (const d of placed) {
        const k = `${d.lat.toFixed(4)},${d.lon.toFixed(4)}`
        const n = (seen[k] = (seen[k] || 0) + 1) - 1
        const pos = [d.lat + n * 0.0012, d.lon + n * 0.0012]
        d._pos = pos
        const hit = stepOf[d.file_id]
        const dim = focus && !hit
        const c = colorOf(d)
        const tip = `<b>${esc(d.file)}</b><br>${esc(d.place || d.address || '')}${d.approx ? '<br><span style="color:#b45309">⚠ approximate position (PIN code / locality of the address)</span>' : ''}`
          + `<br>${esc(d.requested || `${d.first} → ${d.last}`)}<br>${d.unique_numbers} numbers · ${d.records} records${d.operator ? '<br>' + esc(d.operator) : ''}`
          + (hit ? `<br><b>${esc(focus.number)}</b>: ${hit.p.first.slice(11, 16)} → ${hit.p.last.slice(11, 16)} (${hit.p.records} rec)` : '')
        if (hit) {
          L.marker(pos, { zIndexOffset: 1000, icon: L.divIcon({ className: '', iconSize: [26, 26], html: `<div class="step-pin">${hit.i}</div>` }) }).bindTooltip(tip, { sticky: true }).addTo(layer.current)
        } else {
          L.circleMarker(pos, { radius: 7 + Math.min(10, Math.sqrt(d.unique_numbers) / 1.6), color: c, weight: d.approx ? 2 : 1.5, dashArray: d.approx ? '4 3' : null,
            fillColor: c, fillOpacity: dim ? 0.08 : 0.35, opacity: dim ? 0.35 : 1 }).bindTooltip(tip, { sticky: true }).addTo(layer.current)
        }
      }
      if (focus) {
        const path = steps.map((p) => placed.find((d) => d.file_id === p.file_id)?._pos).filter(Boolean)
        if (path.length > 1) L.polyline(path, { color: '#dc2626', weight: 3, opacity: 0.8, dashArray: '8 6' }).addTo(layer.current)
      }
      if (bounds.length) map.current.fitBounds(L.latLngBounds(bounds).pad(0.2), { maxZoom: 14 })
      setTimeout(() => { try { map.current?.invalidateSize() } catch { /* ignore */ } }, 50)
    } catch (e) { setErr(String(e.message || e)) }
  }, [dumps, focus])
  const unplaced = dumps.filter((d) => d.lat == null)
  return (
    <div className="map-wrap">
      {err && <div className="alert err">The map could not be drawn in this browser ({err}).</div>}
      <div ref={el} className="map" style={{ height: 440 }} />
      <div className="map-legend">
        {windows.map((w, i) => <div key={w}><i style={{ background: WIN_COLORS[i % WIN_COLORS.length] }} />{w}</div>)}
        {dumps.some((d) => d.approx) && <div><i className="dashed" />approximate site (PIN code)</div>}
        {focus && <div><b className="step-dot">1</b> order in which <b>{focus.number}</b> was seen <button className="ref" onClick={onClear}>✕ clear</button></div>}
        {unplaced.length > 0 && <div className="muted">{unplaced.length} dump(s) without a known position</div>}
      </div>
    </div>
  )
}

const REASON_BADGE = { suspect: 'red', target: 'red', imei: 'red', called_key: 'amber', called_contact: 'amber', contact: '' }

export default function TowerDump({ ctx }) {
  const [win, setWin] = useState({ start: '', end: '' })
  const [minDumps, setMinDumps] = useState(2)
  const [focus, setFocus] = useState(null)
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
            Drop the dump files on <b>Add files</b> – they are recognised automatically.</span>
          <button className="btn primary sm" onClick={() => ctx.nav('import')}>＋ Add files</button>
        </div>
      </Empty>
    )
  }
  const perDump = (r) => r.per_dump.map((p) => `${p.file.replace(/\.(csv|xlsx?|txt)$/i, '')} ${p.first.slice(5, 16)}`).join('; ')
  const mapBtn = { label: '', render: (r) => <button className="btn sm" title="Show the sites where this number was seen, in time order" onClick={(e) => { e.stopPropagation(); setFocus(r); window.scrollTo?.({ top: 0, behavior: 'smooth' }) }}>⌖ Map</button> }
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
      <Card title={focus ? `Where ${focus.number} was seen (${focus.per_dump.length} dump sites, in time order)` : 'Dump sites on the map'}
        actions={<span className="small muted">Colour = requested time window · hover a site for details · “⌖ Map” on a number shows its path</span>}>
        <DumpMap dumps={d.dumps} focus={focus} onClear={() => setFocus(null)} />
        {focus && (
          <div className="row wrap small" style={{ gap: 6, marginTop: 8 }}>
            {focus.per_dump.slice().sort((a, b) => (a.first < b.first ? -1 : 1)).map((p, i) => {
              const dd = d.dumps.find((x) => x.file_id === p.file_id)
              return <span key={i} className="badge">{i + 1}. {p.first.slice(11, 16)}–{p.last.slice(11, 16)} · {dd?.place || dd?.address || p.file}</span>
            })}
          </div>
        )}
      </Card>
      <Card title="Dump files">
        <Table rows={d.dumps} columns={[
          { label: 'File', render: (r) => <span className="small">{r.file}{r.operator ? <><br /><span className="muted">{r.operator}</span></> : null}</span> },
          { label: 'Site / address', render: (r) => <span className="small">{r.address || '—'}{r.place && r.place !== r.address ? <><br /><span className="muted">{r.place}</span></> : null}{r.approx ? <> <span className="badge amber">approx.</span></> : null}</span> },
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
          mapBtn,
        ]} />
      </Card>
      <Card title={`Numbers present in ${d.min_dumps} or more dumps (${d.multi_dump_total})`}>
        <Table rows={d.multi_dump} empty={d.dumps.length < 2 ? 'Needs at least two tower dumps.' : 'No number appears in several dumps.'} onRow={(r) => evRows(r.evidence)} columns={[
          { label: 'Number', render: (r) => <Num n={r.number} label={L} /> },
          { label: 'Dumps', key: 'dump_count' },
          { label: 'Seen in', render: (r) => <span className="small">{perDump(r)}</span> },
          { label: 'Records', key: 'records' },
          { label: 'IMEI(s)', render: (r) => <span className="mono small">{r.imeis.join(', ')}</span> },
          mapBtn,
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
