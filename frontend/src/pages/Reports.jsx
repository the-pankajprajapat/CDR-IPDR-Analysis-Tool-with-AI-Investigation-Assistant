import React, { useState } from 'react'
import { api } from '../api.js'
import { Card, useToast, useAsync } from '../components/ui.jsx'

export default function Reports({ ctx }) {
  const [busy, setBusy] = useState('')
  const toast = useToast()
  const f = useAsync(() => api.get(`/api/cases/${ctx.caseId}/findings`), [ctx.caseId])
  const dl = async (ext) => {
    setBusy(ext)
    try { await api.download(`/api/cases/${ctx.caseId}/report.${ext}`, `${ctx.case.name.replace(/[^A-Za-z0-9]+/g, '_')}_report.${ext}`) } catch (e) { toast(e.message, 'err') } finally { setBusy('') }
  }
  const counts = (s) => (f.data || []).filter((x) => x.status === s).length
  if (!ctx.can('report')) return <div className="alert warn">Your role cannot generate reports.</div>
  return (
    <div className="col" style={{ gap: 14 }}>
      <div className="grid g2">
        <Card title="PDF investigation report (draft)">
          <p className="small muted">Officer-review draft containing: evidence file inventory with SHA-256 hashes, suspect CDR profiles, verified findings and pending AI observations, automatically detected patterns, frequent contacts, common numbers & suspect links, most-used towers & co-location, IMEI/SIM changes, unusual patterns, IPDR app-usage indicators, and an officer certification block.</p>
          <button className="btn primary" onClick={() => dl('pdf')} disabled={!!busy}>{busy === 'pdf' ? <span className="spin" /> : '⎙'} Download PDF</button>
        </Card>
        <Card title="Excel workbook">
          <p className="small muted">Analysis tables on separate sheets (summary, files, targets, findings, auto patterns, top contacts, common numbers, links, co-location, device changes, unusual patterns, full tower timeline, IPDR usage) with filters – for further work by the analyst.</p>
          <button className="btn primary" onClick={() => dl('xlsx')} disabled={!!busy}>{busy === 'xlsx' ? <span className="spin" /> : '▦'} Download Excel</button>
        </Card>
      </div>
      <div className={'alert ' + (counts('pending') ? 'warn' : 'info')}>
        Findings status: <b>{counts('verified')}</b> verified · <b>{counts('pending')}</b> pending · <b>{counts('rejected')}</b> rejected.
        {counts('pending') > 0 && ' Pending observations appear in the report explicitly marked as unverified.'}
        {' '}Every report download is recorded in the audit log.
      </div>
    </div>
  )
}
