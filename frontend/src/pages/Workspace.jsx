import React, { useCallback, useMemo, useState } from 'react'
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

const NAV = [
  ['Investigation', [['overview', '◎', 'Overview'], ['assistant', '✦', 'AI Assistant'], ['findings', '✔', 'Findings & verification']]],
  ['Analysis', [['patterns', '▤', 'Contacts & patterns'], ['network', '⬡', 'Network graph'], ['correlation', '⇄', 'Common numbers'],
    ['location', '⌖', 'Tower locations'], ['devices', '▣', 'IMEI / SIM'], ['towerdump', '⊚', 'Tower dump'], ['ipdr', '⌁', 'IPDR / IP lookup'], ['records', '☰', 'Records explorer']]],
  ['Case', [['import', '⇪', 'Import data'], ['setup', '⚙', 'Suspects & team'], ['reports', '⎙', 'Reports'], ['audit', '⌚', 'Activity log', 'view_audit']]],
]

export default function Workspace({ user, caseId, onExit, onLogout }) {
  const [tab, setTab] = useState('overview')
  const [params, setParams] = useState({})
  const [pendingQ, setPendingQ] = useState(null)
  const caseQ = useAsync(() => api.get(`/api/cases/${caseId}`), [caseId])
  const targetsQ = useAsync(() => api.get(`/api/cases/${caseId}/targets`), [caseId])
  const label = useMemo(() => makeLabeler(caseQ.data?.suspects), [caseQ.data])

  const nav = useCallback((t, p = {}) => { setParams({ ...p, _k: Math.random() }); setTab(t); document.querySelector('.main')?.scrollTo(0, 0) }, [])
  const ask = useCallback((q) => { setPendingQ({ q, k: Math.random() }); setTab('assistant') }, [])
  const refresh = useCallback(() => { caseQ.reload(); targetsQ.reload() }, [caseQ, targetsQ])

  if (caseQ.loading && !caseQ.data) return <Loading />
  if (caseQ.error) return <div className="content"><ErrorBox error={caseQ.error} /><button className="btn" onClick={onExit}>Back</button></div>
  const c = caseQ.data
  const ctx = { caseId, case: c, user, targets: targetsQ.data || [], label, nav, ask, refresh, params,
    can: (p) => user.permissions.includes(p) }

  const pages = {
    overview: Overview, import: ImportPage, records: Records, patterns: Patterns, network: Network, correlation: Correlation,
    location: LocationPage, devices: Devices, towerdump: TowerDump, ipdr: Ipdr, findings: Findings, reports: Reports, setup: CaseSetup,
  }
  const Page = pages[tab]
  const title = NAV.flatMap(([, items]) => items).find((i) => i[0] === tab)?.[2]

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand"><img src="/favicon.svg" width="30" alt="" /><div><b>CDR / IPDR Analysis</b><span>AI Investigation Assistant</span></div></div>
        <div className="case-chip"><b>{c.name}</b>{c.fir_no} · {ctx.targets.length} CDR target(s)
          <div><button className="btn sm" style={{ marginTop: 8, background: 'transparent', color: '#cbd5e1', borderColor: 'rgba(255,255,255,.2)' }} onClick={onExit}>← All cases</button></div>
        </div>
        <nav className="nav">
          {NAV.map(([sec, items]) => (
            <div key={sec}>
              <div className="nav-sec">{sec}</div>
              {items.filter((i) => !i[3] || ctx.can(i[3])).map(([k, ico, name]) => (
                <button key={k} className={tab === k ? 'active' : ''} onClick={() => nav(k)}><span className="ico">{ico}</span>{name}</button>
              ))}
            </div>
          ))}
        </nav>
        <div className="user-box"><b>{user.full_name || user.username}</b><div className="row" style={{ marginTop: 4 }}><span className="badge">{user.role}</span><div className="spacer" /><button className="btn sm" onClick={onLogout}>Sign out</button></div></div>
      </aside>
      <main className="main">
        <div className="topbar">
          <h2 style={{ fontSize: 17 }}>{title}</h2>
          <div className="spacer" />
          {tab !== 'assistant' && <button className="btn primary sm" onClick={() => setTab('assistant')}>✦ Ask the assistant</button>}
        </div>
        <div className="content">
          {/* Assistant stays mounted so the conversation survives navigation */}
          <div style={{ display: tab === 'assistant' ? 'block' : 'none' }}><ErrorBoundary><Assistant ctx={ctx} pending={pendingQ} visible={tab === 'assistant'} /></ErrorBoundary></div>
          {tab === 'audit' && <AuditLog caseId={caseId} />}
          {Page && <ErrorBoundary key={tab + (params._k || '')}><Page ctx={ctx} /></ErrorBoundary>}
        </div>
      </main>
    </div>
  )
}
