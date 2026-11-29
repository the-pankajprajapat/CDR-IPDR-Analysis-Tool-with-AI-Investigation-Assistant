import React, { useEffect, useMemo, useRef, useState } from 'react'
import L from 'leaflet'
import { api } from '../api.js'
import { useAsync, Card, Table, ErrorBox, Empty, COLORS } from '../components/ui.jsx'

const toInput = (s) => (s ? s.replace(' ', 'T').slice(0, 16) : '')
const fromInput = (s) => (s ? s.replace('T', ' ') + ':00' : undefined)
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const APPROX = { 1: 'approximate – locality of the tower address', 2: 'approximate – centre of the PIN-code area' }
const short = (s) => (s ? s.slice(5, 16) : '')

export default function LocationPage({ ctx }) {
  const targets = ctx.targets
  const colorOf = (n) => COLORS[Math.max(0, targets.findIndex((t) => t.number === n)) % COLORS.length]
  const labelOf = (n) => {
    const t = targets.find((x) => x.number === n)
    return t?.label ? `${t.label}${t.name ? ' ' + t.name : ''}` : n
  }
  const [mode, setMode] = useState(ctx.params.target ? 'one' : 'all')
  const [one, setOne] = useState(ctx.params.target || targets[0]?.number)
  const [shown, setShown] = useState(() => new Set(targets.map((t) => t.number)))
  const [start, setStart] = useState(toInput(ctx.params.start))
  const [end, setEnd] = useState(toInput(ctx.params.end))
  const [routes, setRoutes] = useState(true)
  const [showCo, setShowCo] = useState(true)
  const [active, setActive] = useState(null)
  const [mapErr, setMapErr] = useState(null)

  const all = useAsync(() => (targets.length ? api.get(`/api/cases/${ctx.caseId}/locations`, { start: fromInput(start), end: fromInput(end) }) : null), [start, end, targets.length])
  const co = useAsync(() => (targets.length >= 2 ? api.get(`/api/cases/${ctx.caseId}/colocation`, { start: fromInput(start), end: fromInput(end) }) : []), [start, end, targets.length])

  const mapEl = useRef(null)
  const map = useRef(null)
  const layer = useRef(null)
  const markers = useRef({})

  const locs = all.data?.targets || []
  const visible = mode === 'all' ? locs.filter((l) => shown.has(l.target)) : locs.filter((l) => l.target === one)
  const cur = locs.find((l) => l.target === one)
  const sum = useMemo(() => {
    const s = { records: 0, with_cell: 0, located: 0, approx: 0, unknown: new Set() }
    for (const l of visible) { s.records += l.records; s.with_cell += l.with_cell; s.located += l.located; s.approx += l.approx_located; l.unknown_cells.forEach((c) => s.unknown.add(c)) }
    return s
  }, [all.data, mode, one, shown])

  useEffect(() => {
    if (!mapEl.current || map.current) return
    try {
      map.current = L.map(mapEl.current).setView([26.9, 75.8], 11)
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18, attribution: '© OpenStreetMap contributors' }).addTo(map.current)
      layer.current = L.layerGroup().addTo(map.current)
    } catch (err) { setMapErr(String(err.message || err)) }
    return () => { try { map.current?.remove() } catch { /* ignore */ } map.current = null }
  }, [])

  useEffect(() => {
    if (!map.current || !layer.current || !all.data) return
    try { draw(); setMapErr(null) } catch (err) { setMapErr(String(err.message || err)) }
  }, [all.data, co.data, mode, one, shown, routes, showCo])

  function draw() {
    layer.current.clearLayers()
    markers.current = {}
    const bounds = []
    // 1. routes (movement between consecutive towers)
    if (routes) {
      for (const l of visible) {
        const pts = l.stays.filter((s) => s.lat != null).map((s) => [s.lat, s.lon])
        const dedup = pts.filter((p, i) => i === 0 || p[0] !== pts[i - 1][0] || p[1] !== pts[i - 1][1])
        if (dedup.length > 1) L.polyline(dedup, { color: colorOf(l.target), weight: mode === 'all' ? 2 : 3, opacity: mode === 'all' ? 0.45 : 0.6, dashArray: '6 6' }).addTo(layer.current)
      }
    }
    // 2. places: group towers of all visible numbers by position
    const places = new Map()
    for (const l of visible) {
      for (const t of l.towers) {
        if (t.lat == null) continue
        const k = `${t.lat.toFixed(4)},${t.lon.toFixed(4)}`
        const p = places.get(k) || { lat: t.lat, lon: t.lon, approx: 0, address: t.address, area: t.area, cells: new Set(), by: new Map(), night: 0, total: 0 }
        p.approx = Math.max(p.approx, t.approx || 0)
        p.cells.add(t.cell)
        p.by.set(l.target, (p.by.get(l.target) || 0) + t.count)
        p.night += t.night
        p.total += t.count
        places.set(k, p)
      }
    }
    for (const [k, p] of places) {
      bounds.push([p.lat, p.lon])
      const nums = [...p.by.entries()].sort((a, b) => b[1] - a[1])
      const tip = `<b>${esc(p.approx ? (p.area || p.address) : (p.address || [...p.cells][0]))}</b>`
        + (p.approx ? `<br><span style="color:#b45309">⚠ Position ${APPROX[p.approx]}</span>` : '')
        + `<br>${nums.map(([n, c]) => `<span style="color:${colorOf(n)}">●</span> ${esc(labelOf(n))}: <b>${c}</b> record(s)`).join('<br>')}`
        + (p.night ? `<br>${p.night} at night (22:00–06:00)` : '')
        + `<br><span style="color:#64748b">${p.cells.size} cell(s): ${esc([...p.cells].slice(0, 4).join(', '))}${p.cells.size > 4 ? '…' : ''}</span>`
        + (p.approx && p.address ? `<br><span style="color:#64748b">${esc(p.address)}</span>` : '')
      const r = 7 + Math.min(16, Math.sqrt(p.total) * 1.6)
      let m
      if (nums.length === 1) {
        const c = colorOf(nums[0][0])
        m = L.circleMarker([p.lat, p.lon], { radius: r, color: c, weight: p.approx ? 2 : 1.5, dashArray: p.approx ? '4 3' : null, fillColor: c, fillOpacity: 0.28 })
      } else {
        // several numbers at the same place: a multi-coloured ring marker
        let acc = 0
        const total = nums.reduce((a, [, c]) => a + c, 0)
        const stops = nums.map(([n, c]) => { const a0 = (acc / total) * 360; acc += c; return `${colorOf(n)} ${a0}deg ${(acc / total) * 360}deg` }).join(',')
        const size = Math.round(r * 2 + 6)
        m = L.marker([p.lat, p.lon], {
          zIndexOffset: 500,
          icon: L.divIcon({ className: '', iconSize: [size, size], html: `<div class="multi-pin${p.approx ? ' approx' : ''}" style="width:${size}px;height:${size}px;background:conic-gradient(${stops})"><span>${nums.length}</span></div>` }),
        })
      }
      m.bindTooltip(tip, { sticky: true }).addTo(layer.current)
      markers.current[k] = m
    }
    // 3. single-number timeline: numbered stay markers
    if (mode === 'one' && cur) {
      cur.stays.forEach((s, i) => {
        if (s.lat == null) return
        const m = L.circleMarker([s.lat, s.lon], { radius: 4, color: '#fff', weight: 1, fillColor: colorOf(cur.target), fillOpacity: 1 })
          .bindPopup(`<b>#${i + 1} ${esc(s.address || s.cell)}</b><br>${esc(s.start)} → ${esc(s.end)}<br>${s.count} record(s)${s.approx ? `<br><span style="color:#b45309">⚠ Position ${APPROX[s.approx]}</span>` : ''}<br><span style="color:#64748b">${esc(s.file)} row ${s.row}</span>`)
          .addTo(layer.current)
        markers.current['stay' + i] = m
      })
    }
    // 4. co-location flags
    if (showCo && co.data) {
      for (const e of co.data) {
        if (!shownPair(e)) continue
        L.marker([e.lat, e.lon], { zIndexOffset: 1000, icon: L.divIcon({ className: '', html: '<div class="flag-pin">⚑</div>', iconSize: [22, 22] }) })
          .bindPopup(`<b>Co-location${e.approx ? ' (approx.)' : ''}</b><br>${esc(e.a_label)} &amp; ${esc(e.b_label)}<br>${esc(e.start)} → ${esc(e.end)}<br>${esc(e.place)}${e.approx ? '<br><span style="color:#b45309">Based on approximate positions – same locality only.</span>' : ` (≤${e.min_km} km)`}`).addTo(layer.current)
      }
    }
    if (bounds.length) map.current.fitBounds(L.latLngBounds(bounds).pad(0.15), { maxZoom: 14 })
    setTimeout(() => { try { map.current?.invalidateSize() } catch { /* ignore */ } }, 50)
  }
  const shownPair = (e) => (mode === 'all' ? shown.has(e.a) && shown.has(e.b) : e.a === one || e.b === one)

  const zoomTo = (lat, lon, key) => {
    if (!map.current) return
    map.current.setView([lat, lon], Math.max(map.current.getZoom(), 14))
    const m = markers.current[key]
    if (m) { if (m.openPopup && m.getPopup()) m.openPopup(); else m.openTooltip?.() }
  }
  const toggle = (n) => setShown((s) => { const x = new Set(s); x.has(n) ? x.delete(n) : x.add(n); return x })

  if (!targets.length) return <Empty>No CDR imported yet. Add CDR files to see where the numbers were.</Empty>
  const coRows = (co.data || []).filter(shownPair)
  const shared = (all.data?.shared_places || []).filter((p) => mode === 'all' ? p.numbers.filter((n) => shown.has(n.number)).length > 1 : p.numbers.some((n) => n.number === one))

  return (
    <div className="col" style={{ gap: 12 }}>
      <Card>
        <div className="row wrap" style={{ gap: 10 }}>
          <div className="seg">
            <button className={mode === 'all' ? 'on' : ''} onClick={() => setMode('all')}>All numbers on one map</button>
            <button className={mode === 'one' ? 'on' : ''} onClick={() => setMode('one')}>One number – timeline</button>
          </div>
          <div className="spacer" />
          <input type="datetime-local" className="input" value={start} onChange={(e) => setStart(e.target.value)} title="From" />
          <span className="muted">→</span>
          <input type="datetime-local" className="input" value={end} onChange={(e) => setEnd(e.target.value)} title="To" />
          {ctx.case.incident_start && <button className="btn sm" onClick={() => { setStart(toInput(ctx.case.incident_start).slice(0, 11) + '18:00'); const e = new Date(ctx.case.incident_start.replace(' ', 'T')); e.setDate(e.getDate() + 1); setEnd(e.toISOString().slice(0, 11) + '08:00') }}>Incident night</button>}
          {(start || end) && <button className="btn sm" onClick={() => { setStart(''); setEnd('') }}>All time</button>}
        </div>
        <div className="row wrap" style={{ gap: 8, marginTop: 10 }}>
          {targets.map((t) => {
            const on = mode === 'all' ? shown.has(t.number) : one === t.number
            const l = locs.find((x) => x.target === t.number)
            return (
              <button key={t.number} className={'num-chip ' + (on ? 'on' : '')} style={{ '--c': colorOf(t.number) }}
                onClick={() => (mode === 'all' ? toggle(t.number) : setOne(t.number))} title={mode === 'all' ? 'Show / hide on the map' : 'Show this number'}>
                <i />{labelOf(t.number)} <span className="mono">{t.label ? t.number : ''}</span>
                {l && <small>{l.towers.length} place(s)</small>}
              </button>
            )
          })}
          <div className="spacer" />
          <label className="row small"><input type="checkbox" checked={routes} onChange={(e) => setRoutes(e.target.checked)} /> Movement lines</label>
          {targets.length >= 2 && <label className="row small"><input type="checkbox" checked={showCo} onChange={(e) => setShowCo(e.target.checked)} /> ⚑ Same place, same time</label>}
        </div>
      </Card>

      {all.error && <ErrorBox error={all.error} />}
      {all.data && sum.approx > 0 && (
        <div className="alert info row wrap" style={{ gap: 8 }}>
          <span style={{ flex: 1, minWidth: 260 }}>
            <b>Positions are approximate.</b> Your CDR gives tower <i>addresses</i> but no GPS coordinates, so {sum.approx.toLocaleString()} record(s) are placed at the
            locality / PIN-code centre written in the address (dashed circles). Good for seeing <i>which area</i> – not an exact spot.
            For exact positions add a <b>cell-site list</b> (cell ID + latitude + longitude).
          </span>
          {ctx.can('write') && <button className="btn sm" onClick={() => ctx.nav('import')}>＋ Add cell-site list</button>}
        </div>
      )}
      {all.data && sum.unknown.size > 0 && (
        <div className="alert warn small">
          {sum.with_cell - sum.located} record(s) on {sum.unknown.size} cell(s) could not be placed (no coordinates and no PIN code in the address): {[...sum.unknown].slice(0, 6).join(', ')}{sum.unknown.size > 6 ? ` … +${sum.unknown.size - 6} more` : ''}.
        </div>
      )}
      {all.data && sum.with_cell === 0 && <div className="alert warn">These CDRs have no cell IDs in the selected period – location cannot be determined.</div>}

      <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 340px' }}>
        <div className="map-wrap">
          {mapErr && <div className="alert err">The map could not be drawn in this browser ({mapErr}). The lists and tables below still work.</div>}
          <div ref={mapEl} className="map" />
          {all.loading && <div className="map-loading"><span className="spin" /> loading locations…</div>}
          {visible.length > 0 && (
            <div className="map-legend">
              {visible.map((l) => <div key={l.target}><i style={{ background: colorOf(l.target) }} />{labelOf(l.target)} <span className="muted">· {l.located.toLocaleString()} rec</span></div>)}
              {mode === 'all' && visible.length > 1 && <div><i className="multi" />several numbers at one place</div>}
              {sum.approx > 0 && <div><i className="dashed" />approximate position</div>}
            </div>
          )}
        </div>
        {mode === 'all' ? (
          <Card title={`Places shared by numbers (${shared.length})`} style={{ maxHeight: 540, overflow: 'auto' }}
            actions={<button className="btn sm primary" onClick={() => ctx.ask('When were the suspects at the same location?')}>✦ Ask</button>}>
            {!shared.length && <div className="muted small">No place was used by more than one of the selected numbers.</div>}
            <div className="timeline">
              {shared.map((p, i) => (
                <div key={i} className="tl-item" onClick={() => zoomTo(p.lat, p.lon, `${p.lat.toFixed(4)},${p.lon.toFixed(4)}`)}>
                  <div><b>{p.approx ? p.area : (p.address || '—')}</b> {p.approx ? <span className="badge amber">approx.</span> : null}</div>
                  <div className="small">{p.numbers.map((n) => <span key={n.number} style={{ marginRight: 8 }}><span style={{ color: colorOf(n.number) }}>●</span> {n.label} ({n.count})</span>)}</div>
                </div>
              ))}
            </div>
          </Card>
        ) : (
          <Card title={`Tower sequence (${cur?.stays.length || 0})`} style={{ maxHeight: 540, overflow: 'auto' }}
            actions={<button className="btn sm primary" onClick={() => ctx.ask(`Where was ${one}${start ? ` between ${fromInput(start)} and ${fromInput(end) || ''}` : ''}?`)}>✦ Ask</button>}>
            <div className="timeline">
              {(cur?.stays || []).map((s, i) => (
                <div key={i} className={'tl-item ' + (active === i ? 'active' : '')} onClick={() => { setActive(i); if (s.lat != null) zoomTo(s.lat, s.lon, 'stay' + i) }}>
                  <div><b>{s.address || s.cell}</b> {s.lat == null ? <span className="badge red">not placed</span> : s.approx ? <span className="badge amber">approx.</span> : null}</div>
                  <div className="mono small muted">{short(s.start)} → {s.end.slice(s.end.slice(0, 10) === s.start.slice(0, 10) ? 11 : 5, 16)} · {s.count} rec</div>
                </div>
              ))}
            </div>
          </Card>
        )}
      </div>

      <div className="grid g2">
        <Card title={mode === 'all' ? 'Most used places per number' : `Most used towers – ${labelOf(one)}`}>
          <Table maxHeight={340} rows={visible.flatMap((l) => l.towers.slice(0, mode === 'all' ? 8 : 100).map((t) => ({ ...t, target: l.target })))}
            onRow={(t) => ctx.nav('records', { target: t.target, cell: t.cell })} columns={[
              ...(mode === 'all' ? [{ label: 'Number', render: (t) => <span className="small"><span style={{ color: colorOf(t.target) }}>●</span> {labelOf(t.target)}</span> }] : []),
              { label: 'Address', render: (t) => <span className="small">{t.address || '—'}{t.approx ? <> <span className="badge amber">approx.</span></> : t.lat == null ? <> <span className="badge red">not placed</span></> : null}</span> },
              { label: 'Cell ID', render: (t) => <span className="mono small">{t.cell}</span> },
              { label: 'Records', key: 'count' }, { label: 'Days', key: 'days' },
              { label: 'Night', render: (t) => (t.night ? <span className="badge red">{t.night}</span> : 0) },
            ]} />
        </Card>
        <Card title={`Same place, same time (${coRows.length})`} actions={<span className="small muted">≤1 km & ≤30 min apart</span>}>
          {targets.length < 2 ? <div className="muted small">Needs CDRs of at least two numbers.</div> : (
            <Table maxHeight={340} rows={coRows} empty="No co-location episodes" onRow={(e) => ctx.nav('records', { ids: e.evidence.map((x) => x.id) })} columns={[
              { label: 'Numbers', render: (e) => <span className="small">{e.a_label}<br />{e.b_label}</span> },
              { label: 'When', render: (e) => <span className="mono small">{short(e.start)} → {e.end.slice(11, 16)}</span> },
              { label: 'Area', render: (e) => <span className="small">{e.place}{e.approx ? <> <span className="badge amber">approx.</span></> : null}</span> },
              { label: 'Matches', key: 'matches' },
            ]} />
          )}
          <div className="small muted" style={{ marginTop: 6 }}>Tower proximity places both phones in the same area; it does not by itself prove a meeting.</div>
        </Card>
      </div>
    </div>
  )
}
