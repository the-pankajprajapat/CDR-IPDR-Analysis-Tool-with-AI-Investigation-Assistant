import React, { useEffect, useRef, useState } from 'react'
import cytoscape from 'cytoscape'
import { api, fmtDur } from '../api.js'
import { useAsync, Card, Loading, ErrorBox, TargetPicker, Empty, Num } from '../components/ui.jsx'

const NODE_COLORS = { target: '#0f2a4a', suspect: '#dc2626', common: '#f59e0b', contact: '#94a3b8' }

export default function Network({ ctx }) {
  const [sel, setSel] = useState(ctx.targets.map((t) => t.number))
  const [minW, setMinW] = useState(4)
  const [picked, setPicked] = useState(null)
  const net = useAsync(() => (sel.length ? api.get(`/api/cases/${ctx.caseId}/network`, { targets: sel, min_weight: minW }) : null), [sel.join(','), minW])
  const el = useRef(null)
  const cy = useRef(null)
  const [graphErr, setGraphErr] = useState(null)

  useEffect(() => {
    if (!el.current || !net.data) return
    const maxW = Math.max(1, ...net.data.edges.map((e) => e.weight))
    cy.current?.destroy()
    setGraphErr(null)
    try { cy.current = cytoscape({
      container: el.current,
      elements: [
        ...net.data.nodes.map((n) => ({ data: { ...n, label: n.type === 'target' || n.type === 'suspect' ? n.label : n.number } })),
        ...net.data.edges.map((e) => ({ data: { ...e, w: 1 + 7 * (e.weight / maxW) } })),
      ],
      style: [
        { selector: 'node', style: { 'background-color': (n) => NODE_COLORS[n.data('type')], label: 'data(label)', 'font-size': 9, color: '#334155',
          width: (n) => (n.data('type') === 'target' ? 46 : n.data('type') === 'contact' ? 14 : 24), height: (n) => (n.data('type') === 'target' ? 46 : n.data('type') === 'contact' ? 14 : 24),
          'text-valign': 'bottom', 'text-margin-y': 4, 'border-width': 2, 'border-color': '#fff' } },
        { selector: 'node[type="target"]', style: { 'font-size': 11, 'font-weight': 700, color: '#0f2a4a' } },
        { selector: 'edge', style: { width: 'data(w)', 'line-color': (e) => (e.data('suspect_link') ? '#dc2626' : '#cbd5e1'), 'curve-style': 'bezier', opacity: 0.85 } },
        { selector: ':selected', style: { 'border-color': '#2563eb', 'border-width': 4, 'line-color': '#2563eb' } },
      ],
      layout: { name: 'cose', animate: false, nodeRepulsion: () => 9000, idealEdgeLength: () => 90, padding: 20 },
      wheelSensitivity: 0.25,
    }) } catch (err) { cy.current = null; setGraphErr(String(err.message || err)); return }
    cy.current.on('tap', 'node', (e) => setPicked({ ...e.target.data(), kind: 'node' }))
    cy.current.on('tap', 'edge', (e) => setPicked({ ...e.target.data(), kind: 'edge' }))
    return () => cy.current?.destroy()
  }, [net.data])

  if (!ctx.targets.length) return <Empty>No CDR imported yet.</Empty>
  const edgesOf = (id) => (net.data?.edges || []).filter((e) => e.source === id || e.target === id)
  const L = ctx.label

  return (
    <div className="col" style={{ gap: 12 }}>
      <Card>
        <div className="row wrap">
          <span className="small muted">Targets:</span>
          <TargetPicker targets={ctx.targets} value={sel} onChange={setSel} multi />
          <div className="spacer" />
          <label className="row small">Min. records per contact <input type="range" min="1" max="15" value={minW} onChange={(e) => setMinW(Number(e.target.value))} /> <b>{minW}</b></label>
          <button className="btn sm primary" onClick={() => ctx.ask('Explain the network graph')}>✦ Explain graph</button>
        </div>
        <div className="legend" style={{ marginTop: 8 }}>
          <span><i style={{ background: NODE_COLORS.target }} />Target (CDR uploaded)</span>
          <span><i style={{ background: NODE_COLORS.suspect }} />Suspect without CDR</span>
          <span><i style={{ background: NODE_COLORS.common }} />Common contact (2+ targets)</span>
          <span><i style={{ background: NODE_COLORS.contact }} />Frequent contact</span>
          <span><i style={{ background: '#dc2626', borderRadius: 2, height: 4, width: 18 }} />Suspect-to-suspect link</span>
          <span>Edge width = number of communications · common contacts are always shown</span>
        </div>
      </Card>
      <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 300px' }}>
        <div>
          {net.loading && <Loading />}<ErrorBox error={net.error} />
          {graphErr && <div className="alert err">Graph rendering is unavailable in this browser ({graphErr}). Use “Common numbers” for the same data in table form.</div>}
          <div ref={el} className="graph" />
        </div>
        <Card title="Details">
          {!picked && <div className="small muted">Click a node or link in the graph.</div>}
          {picked?.kind === 'node' && (
            <div className="col">
              <div><Num n={picked.number} label={L} /></div>
              <div className="small"><span className="legend"><span><i style={{ background: NODE_COLORS[picked.type] }} />{picked.type}</span></span> · {picked.degree} link(s){picked.targets_linked > 1 ? ` · linked to ${picked.targets_linked} targets` : ''}</div>
              {edgesOf(picked.id).map((e) => {
                const other = e.source === picked.id ? e.target : e.source
                return <div key={e.id} className="small" style={{ borderTop: '1px solid var(--line)', paddingTop: 4 }}>↔ <Num n={other} label={L} /><br />{e.weight} records · {fmtDur(e.duration)} · {e.night} night<br /><span className="muted">{e.first} → {e.last}</span></div>
              })}
              <button className="btn sm" onClick={() => ctx.nav('records', { other: picked.number })}>Show records with this number</button>
              <button className="btn sm primary" onClick={() => ctx.ask(`Who contacted ${picked.number}?`)}>✦ Ask about this number</button>
            </div>
          )}
          {picked?.kind === 'edge' && (
            <div className="col">
              <div><Num n={picked.source} label={L} /> ↔ <Num n={picked.target} label={L} /></div>
              <div className="small">{picked.weight} records · talk time {fmtDur(picked.duration)} · {picked.night} at night</div>
              <div className="small muted">{picked.first} → {picked.last}</div>
              <button className="btn sm" onClick={() => ctx.nav('records', { target: picked.source, other: picked.target })}>Show records</button>
              <button className="btn sm primary" onClick={() => ctx.ask(`Show calls between ${picked.source} and ${picked.target}`)}>✦ Analyse this link</button>
            </div>
          )}
        </Card>
      </div>
    </div>
  )
}
