import React, { useCallback, useMemo, useRef, useState } from 'react'
import { api } from '../api.js'
import { useAsync, Loading, ErrorBox, makeLabeler, ErrorBoundary } from '../components/ui.jsx'
import Overview from './Overview.jsx'
import ImportPage from './Import.jsx'
import Records from './Records.jsx'
import Patterns from './Patterns.jsx'
import Network from './Network.jsx'
import Correlation from './Correlation.jsx'
import LocationPage from './Location.jsx'
import Devices from './Devices.jsx'
import Ipdr from './Ipdr.jsx'
import TowerDump from './TowerDump.jsx'
import Assistant from './Assistant.jsx'
import Findings from './Findings.jsx'
import Reports from './Reports.jsx'
import CaseSetup from './CaseSetup.jsx'
import { AuditLog } from './Admin.jsx'

// [key, icon, label, needs (data that makes the view useful), permission, help]
const NAV = [
  ['Start here', [
    ['overview', '◎', 'Dashboard', null, null, 'Summary and automatically detected patterns'],
    ['import', '⇪', 'Add / manage files', null, null, 'Drop CDR, IPDR, tower-dump or cell-site files'],
    ['assistant', '✦', 'Ask the AI assistant', null, null, 'Ask questions in English or Hindi'],
  ]],
  ['Analyse', [
    ['patterns', '▤', 'Contacts & patterns', 'cdr', null, 'Top contacts, night activity, unusual patterns'],
    ['network', '⬡', 'Network graph', 'cdr', null, 'Who is connected to whom'],
    ['correlation', '⇄', 'Common numbers', 'cdr', null, 'Numbers shared between CDRs'],
    ['location', '⌖', 'Tower locations (map)', 'cdr', null, 'Movement timeline on a map'],
    ['devices', '▣', 'IMEI / SIM changes', 'cdr', null, 'Handset and SIM swaps'],
    ['towerdump', '⊚', 'Tower dump', 'tdump', null, 'All numbers seen on a site'],
    ['ipdr', '⌁', 'IPDR / IP lookup', 'ipdr', null, 'Who used an IP address and port'],
    ['records', '☰', 'All records', null, null, 'Every row with its source file and row number'],
  ]],
  ['Case', [
    ['findings', '✔', 'Findings to verify', null, null, 'Officer verification of AI observations'],
    ['setup', '⚙', 'Case details & suspects', null, null, 'Name, FIR, incident time, suspects, team'],
    ['reports', '⎙', 'Reports (PDF / Excel)', null, null, 'Download the investigation report'],
    ['audit', '⌚', 'Activity log', null, 'view_audit', 'Who did what and when'],
  ]],
]
const DATA_HINT = { cdr: 'Add a CDR file to use this view', tdump: 'Add a tower-dump file to use this view', ipdr: 'Add an IPDR file to use this view' }

export default function Workspace({ user, caseId, initialTab, onExit, onLogout }) {
  const [tab, setTab] = useState(initialTab || 'overview')
  const [params, setParams] = useState({})
  const [pendingQ, setPendingQ] = useState(null)
  const [dragging, setDragging] = useState(false)
  const dragDepth = useRef(0)
  const caseQ = useAsync(() => api.get(`/api/cases/${caseId}`), [caseId])
  const targetsQ = useAsync(() => api.get(`/api/cases/${caseId}/targets`), [caseId])
  const label = useMemo(() => makeLabeler(caseQ.data?.suspects), [caseQ.data])

  const nav = useCallback((t, p = {}) => { setParams({ ...p, _k: Math.random() }); setTab(t); document.querySelector('.main')?.scrollTo(0, 0) }, [])
  const ask = useCallback((q) => { setPendingQ({ q, k: Math.random() }); setTab('assistant') }, [])
  const refresh = useCallback(() => { caseQ.reload(); targetsQ.reload() }, [caseQ, targetsQ])

  if (caseQ.loading && !caseQ.data) return <Loading />
  if (caseQ.error) return <div className="content"><ErrorBox error={caseQ.error} /><button className="btn" onClick={onExit}>Back</button></div>
  const c = caseQ.data
  const counts = c.counts || {}
  const ctx = { caseId, case: c, user, targets: targetsQ.data || [], label, nav, ask, refresh, params,
    can: (p) => user.permissions.includes(p) }
  const canWrite = ctx.can('write')

  const pages = {
    overview: Overview, import: ImportPage, records: Records, patterns: Patterns, network: Network, correlation: Correlation,
    location: LocationPage, devices: Devices, ipdr: Ipdr, towerdump: TowerDump, findings: Findings, reports: Reports, setup: CaseSetup,
  }
  const Page = pages[tab]
  const item = NAV.flatMap(([, items]) => items).find((i) => i[0] === tab)

  // drop files anywhere in the case to add them
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files')
  const dnd = canWrite ? {
    onDragEnter: (e) => { if (hasFiles(e)) { dragDepth.current += 1; setDragging(true) } },
    onDragLeave: () => { dragDepth.current = Math.max(0, dragDepth.current - 1); if (!dragDepth.current) setDragging(false) },
    onDragOver: (e) => { if (hasFiles(e)) e.preventDefault() },
    onDrop: (e) => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth.current = 0; setDragging(false); nav('import', { files: [...e.dataTransfer.files] }) },
  } : {}

  return (
    <div className="app" {...dnd}>
      <aside className="sidebar">
        <div className="brand clickable" onClick={onExit} title="Back to home"><img src="/favicon.svg" width="30" alt="" /><div><b>CDR / IPDR Analysis</b><span>AI Investigation Assistant</span></div></div>
        <div className="case-chip">
          <button className="back-link" onClick={onExit}>← All cases</button>
          <b title={c.name}>{c.name}</b>
          <span>{c.fir_no || 'No FIR ref'}</span>
          <div className="chip-stats">
            <span title="CDR numbers"><b>{ctx.targets.length}</b> numbers</span>
            <span title="Files"><b>{counts.files || 0}</b> files</span>
            {counts.pending > 0 && <span className="warn" title="Findings waiting for verification"><b>{counts.pending}</b> to verify</span>}
          </div>
        </div>
        {canWrite && <div style={{ padding: '4px 12px 0' }}><button className="btn primary block" onClick={() => nav('import')}>＋ Add files</button></div>}
        <nav className="nav">
          {NAV.map(([sec, items]) => (
            <div key={sec}>
              <div className="nav-sec">{sec}</div>
              {items.filter((i) => !i[4] || ctx.can(i[4])).map(([k, ico, name, needs, , help]) => {
                const empty = needs && !counts[needs]
                return (
                  <button key={k} className={(tab === k ? 'active ' : '') + (empty ? 'dim' : '')} onClick={() => nav(k)} title={empty ? DATA_HINT[needs] : help}>
                    <span className="ico">{ico}</span><span className="nav-l">{name}</span>
                    {k === 'findings' && counts.pending > 0 && <span className="nav-count">{counts.pending}</span>}
                    {k === 'towerdump' && counts.tdump > 0 && <span className="nav-dot" />}
                    {k === 'ipdr' && counts.ipdr > 0 && <span className="nav-dot" />}
                  </button>
                )
              })}
            </div>
          ))}
        </nav>
        <div className="user-box"><b>{user.full_name || user.username}</b><div className="row" style={{ marginTop: 4 }}><span className="badge">{user.role}</span><div className="spacer" /><button className="btn sm" onClick={onLogout}>Sign out</button></div></div>
      </aside>
      <main className="main">
        <div className="topbar">
          <div style={{ minWidth: 0 }}>
            <div className="crumbs"><a href="#" onClick={(e) => { e.preventDefault(); onExit() }}>Home</a> › <span title={c.name}>{c.name.length > 60 ? c.name.slice(0, 60) + '…' : c.name}</span></div>
            <h2 style={{ fontSize: 18 }}>{item?.[2]}</h2>
          </div>
          <div className="spacer" />
          {item?.[5] && <span className="small muted hide-sm">{item[5]}</span>}
          {canWrite && tab !== 'import' && <button className="btn sm" onClick={() => nav('import')}>＋ Add files</button>}
          {tab !== 'assistant' && <button className="btn primary sm" onClick={() => setTab('assistant')}>✦ Ask the assistant</button>}
        </div>
        <div className="content">
          {item?.[3] && !counts[item[3]] && tab !== 'records' && (
            <div className="alert info row" style={{ marginBottom: 12 }}>
              <span>{DATA_HINT[item[3]]}. Drop the file anywhere on this page, or</span>
              {canWrite && <button className="btn sm primary" onClick={() => nav('import')}>＋ Add files</button>}
            </div>
          )}
          {/* Assistant stays mounted so the conversation survives navigation */}
          <div style={{ display: tab === 'assistant' ? 'block' : 'none' }}><ErrorBoundary><Assistant ctx={ctx} pending={pendingQ} visible={tab === 'assistant'} /></ErrorBoundary></div>
          {tab === 'audit' && <AuditLog caseId={caseId} />}
          {Page && <ErrorBoundary key={tab + (params._k || '')}><Page ctx={ctx} /></ErrorBoundary>}
        </div>
      </main>
      {dragging && <div className="drop-overlay"><div><div className="drop-ico">⇪</div><b>Drop to add these files to “{c.name}”</b><div className="small">They will be recognised and imported automatically</div></div></div>}
    </div>
  )
}
