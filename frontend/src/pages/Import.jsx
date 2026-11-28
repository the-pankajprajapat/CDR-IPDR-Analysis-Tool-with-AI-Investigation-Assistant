import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, useToast, Modal } from '../components/ui.jsx'

const KIND_LABEL = { cdr: 'CDR', ipdr: 'IPDR', tower: 'CELL-SITE LIST', towerdump: 'TOWER DUMP' }
const INFO_SKIP = /^(report generated|total records|disclaimer)/i

export function FileInfo({ info }) {
  const f = info?.fields || {}
  const keys = Object.keys(f).filter((k) => f[k] && !INFO_SKIP.test(k))
  if (!keys.length) return null
  return (
    <div className="alert info small">
      <b>File header details</b>{info.input_type && <> · requested by <span className="badge blue">{info.input_type}</span> <span className="mono">{info.input_value}</span></>}
      {info.total_records != null && <> · states {info.total_records} records</>}
      <div className="row wrap" style={{ gap: '2px 14px', marginTop: 4 }}>{keys.slice(0, 16).map((k) => <span key={k}><span className="muted">{k}:</span> {f[k]}</span>)}</div>
    </div>
  )
}

export function ImportReport({ rep }) {
  if (!rep || !rep.file) return null
  return (
    <div className="col">
      <div className="row wrap">
        <span className="badge blue">{KIND_LABEL[rep.kind] || rep.kind?.toUpperCase()}</span>
        <span className="badge">{rep.profile}</span>
        <span className="badge green">{rep.rows_imported} imported</span>
        <span className={'badge ' + (rep.rows_rejected ? 'red' : 'green')}>{rep.rows_rejected} rejected</span>
        <span className="small muted">of {rep.rows_total} data rows · header on row {rep.header_row}</span>
      </div>
      <FileInfo info={rep.file_info} kind={rep.kind} />
      {rep.overlap_with?.length > 0 && <div className="alert info small">Overlaps with already-imported file(s): {rep.overlap_with.map((o) => `${o.file} (${o.records} identical records skipped)`).join('; ')}. Only the new records from this file were added.</div>}
      {rep.dump && <div className="small">Tower dump: <b>{rep.dump.unique_numbers}</b> unique numbers, <b>{rep.dump.unique_imeis}</b> handsets, cells {rep.dump.cells.map((c) => c.cell_id).join(', ')}</div>}
      {rep.targets?.length > 0 && <div className="small">Target number(s): <span className="mono">{rep.targets.join(', ')}</span> {rep.date_range && <span className="muted">· {rep.date_range[0]} → {rep.date_range[1]}</span>}</div>}
      <div className="small muted mono">SHA-256: {rep.sha256}</div>
      {rep.rejected?.length > 0 && (
        <div className="alert err"><b>Rejected rows (not imported)</b>
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>{rep.rejected.map((r) => <li key={r.reason}>{r.reason}: <b>{r.count}</b> — file row(s) {r.rows.join(', ')}{r.count > r.rows.length ? '…' : ''}</li>)}</ul>
        </div>
      )}
      {rep.warnings?.length > 0 && (
        <div className="alert warn"><b>Warnings / inconsistent fields (imported)</b>
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>{rep.warnings.map((w) => <li key={w.type}>{w.message} <b>{w.count}</b> row(s){w.rows?.length && w.rows[0] ? ` — e.g. row ${w.rows.slice(0, 8).join(', ')}` : ''}</li>)}</ul>
        </div>
      )}
      {rep.missing_fields?.length > 0 && (
        <div className="alert info"><b>Fields not present in this file</b>
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>{rep.missing_fields.map((m) => <li key={m.field}><b>{m.label}</b>: {m.impact}</li>)}</ul>
        </div>
      )}
      {rep.unknown_cells?.length > 0 && (
        <div className="alert warn"><b>Cell IDs without coordinates</b> (not in the uploaded tower list): {rep.unknown_cells.map((u) => `${u.cell_id} (${u.records} records, first row ${u.first_row})`).join('; ')}</div>
      )}
      {!rep.rejected?.length && !rep.warnings?.length && <div className="alert ok">All rows passed validation.</div>}
    </div>
  )
}

export default function ImportPage({ ctx }) {
  const files = useAsync(() => api.get(`/api/cases/${ctx.caseId}/files`), [ctx.caseId])
  const [prev, setPrev] = useState(null)
  const [busy, setBusy] = useState(false)
  const [over, setOver] = useState(false)
  const [report, setReport] = useState(null)
  const [target, setTarget] = useState('')
  const [saveAs, setSaveAs] = useState('')
  const [view, setView] = useState(null)
  const toast = useToast()
  const canWrite = ctx.can('write')

  const onFile = async (file) => {
    if (!file) return
    setBusy(true); setReport(null)
    try { const p = await api.upload(`/api/cases/${ctx.caseId}/upload`, file); setPrev(p); setTarget(''); setSaveAs('') } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const repreview = async (changes) => {
    setBusy(true)
    try {
      const p = await api.post(`/api/cases/${ctx.caseId}/preview`, { token: prev.token, kind: changes.kind ?? prev.kind, header_row: changes.header_row ?? prev.header_row })
      setPrev({ ...prev, ...p })
    } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const setMap = (h, f) => {
    const m = { ...prev.mapping }
    if (f) { for (const k of Object.keys(m)) if (m[k] === f) delete m[k]; m[h] = f } else delete m[h]
    setPrev({ ...prev, mapping: m, profile: null })
  }
  const doImport = async () => {
    setBusy(true)
    try {
      const r = await api.post(`/api/cases/${ctx.caseId}/import`, { token: prev.token, filename: prev.filename, kind: prev.kind, mapping: prev.mapping,
        header_row: prev.header_row, profile: prev.profile, target_number: target || null, save_profile_as: saveAs || null })
      setReport(r); setPrev(null); files.reload(); ctx.refresh()
      toast(`Imported ${r.rows_imported} rows from ${r.file}`)
    } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const del = async (f) => {
    if (!confirm(`Delete ${f.filename} and all its records from this case?`)) return
    try { await api.del(`/api/cases/${ctx.caseId}/files/${f.id}`); files.reload(); ctx.refresh() } catch (e) { toast(e.message, 'err') }
  }

  const fieldOpts = prev ? prev.field_options[prev.kind] : []
  const used = prev ? new Set(Object.values(prev.mapping)) : new Set()

  return (
    <div className="col" style={{ gap: 14 }}>
      {canWrite ? (
        <Card title="Import CDR / IPDR / tower dump / cell-site file" actions={<span className="small muted">CSV, TXT, TSV, XLSX, XLS · any operator layout</span>}>
          {!prev && (
            <label className={'drop ' + (over ? 'over' : '')} onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
              onDrop={(e) => { e.preventDefault(); setOver(false); onFile(e.dataTransfer.files[0]) }}>
              <input type="file" hidden accept=".csv,.txt,.tsv,.xlsx,.xlsm,.xls" onChange={(e) => onFile(e.target.files[0])} />
              {busy ? <><span className="spin" /> Reading file…</> : <><b>Drop a file here or click to choose</b><div className="small muted" style={{ marginTop: 6 }}>The header row, record type and operator column mapping are detected automatically; you can review and correct them before import.</div></>}
            </label>
          )}
          {prev && (
            <div className="col">
              <div className="row wrap">
                <b>{prev.filename}</b>
                {prev.profile ? <span className="badge green">Matched profile: {prev.profile}</span> : <span className="badge amber">No saved profile – auto-mapped by column names</span>}
                <div className="spacer" />
                <label className="field" style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>Record type
                  <select className="input" value={prev.kind} onChange={(e) => repreview({ kind: e.target.value })}>
                    <option value="cdr">CDR (call records)</option><option value="ipdr">IPDR (IP sessions)</option><option value="tower">Cell-tower reference list (cell ID → lat/long)</option><option value="towerdump">Tower dump (all numbers on a site)</option>
                  </select></label>
                <label className="field" style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>Header row
                  <input className="input" type="number" min="1" style={{ width: 70 }} value={prev.header_row + 1} onChange={(e) => repreview({ header_row: Math.max(0, Number(e.target.value) - 1) })} /></label>
              </div>
              <FileInfo info={prev.file_info} kind={prev.kind} />
              {prev.preamble?.length > 0 && <div className="alert info small">Skipped {prev.preamble.length} title line(s) above the header: <i>{prev.preamble.map((r) => r.filter(Boolean).join(' ')).join(' | ')}</i></div>}
              <Table maxHeight={380} rows={prev.headers.map((h) => ({ h }))} columns={[
                { label: 'Column in file', render: (r) => <b>{r.h}</b> },
                { label: 'Maps to', render: (r) => (
                  <select className="input" value={prev.mapping[r.h] || ''} onChange={(e) => setMap(r.h, e.target.value)} style={{ minWidth: 200, borderColor: prev.mapping[r.h] ? '#86efac' : undefined }}>
                    <option value="">— ignore —</option>
                    {fieldOpts.map((f) => <option key={f.field} value={f.field}>{f.label}{used.has(f.field) && prev.mapping[r.h] !== f.field ? ' (in use)' : ''}</option>)}
                  </select>) },
                { label: 'Sample values', render: (r) => <span className="small mono muted">{prev.sample.slice(0, 3).map((s) => s[r.h]).filter(Boolean).join(' | ')}</span> },
              ]} />
              {prev.missing_required?.length > 0 && <div className="alert err">Required field(s) not mapped: {prev.missing_required.join('; ')}</div>}
              <div className="row wrap">
                {prev.kind === 'towerdump' && <div className="alert info small" style={{ flexBasis: '100%' }}>Tower dump: the <b>Target / A party</b> column is the subscriber seen on the site. Every number becomes a row in the <b>Tower dump</b> page, where it is matched with suspects, CDR targets, their contacts and known handsets.</div>}
                {prev.kind === 'cdr' && <label className="field">Target number override (optional)<input className="input" placeholder="auto-detected" value={target} onChange={(e) => setTarget(e.target.value)} /></label>}
                <label className="field">Save this mapping as operator profile (optional)<input className="input" placeholder="e.g. Operator X – CDR v2" value={saveAs} onChange={(e) => setSaveAs(e.target.value)} /></label>
                <div className="spacer" />
                <button className="btn" onClick={() => setPrev(null)}>Cancel</button>
                <button className="btn primary" disabled={busy || prev.missing_required?.length > 0} onClick={doImport}>{busy ? <span className="spin" /> : 'Validate & import'}</button>
              </div>
            </div>
          )}
          {report && <div style={{ marginTop: 12 }}><h3 style={{ marginBottom: 8 }}>Import report – {report.file}</h3><ImportReport rep={report} /></div>}
        </Card>
      ) : <div className="alert warn">Your role is read-only; importing data requires the investigator or admin role.</div>}

      <Card title="Files in this case">
        {files.loading ? <Loading /> : <ErrorBox error={files.error} />}
        {files.data && (
          <Table rows={files.data} empty="No files imported yet" columns={[
            { label: 'File', key: 'filename' },
            { label: 'Type', render: (f) => <span className="badge blue">{KIND_LABEL[f.kind] || f.kind.toUpperCase()}</span> },
            { label: 'Profile', render: (f) => f.profile || 'auto' },
            { label: 'Imported', render: (f) => `${f.rows_imported}/${f.rows_total}` },
            { label: 'Issues', render: (f) => <span>{f.rows_rejected ? <span className="badge red">{f.rows_rejected} rejected</span> : null} {(f.report?.warnings || []).reduce((a, w) => a + w.count, 0) ? <span className="badge amber">{(f.report.warnings || []).reduce((a, w) => a + w.count, 0)} warnings</span> : null}</span> },
            { label: 'Uploaded', render: (f) => <span className="small">{f.uploaded_at} · {f.uploaded_by_name}</span> },
            { label: '', render: (f) => <span className="row"><button className="btn sm" onClick={() => setView(f)}>Report</button><button className="btn sm" onClick={() => ctx.nav('records', { file_id: f.id, kind: f.kind === 'ipdr' ? 'ipdr' : f.kind === 'towerdump' ? 'tdump' : 'cdr' })}>Rows</button>{canWrite && <button className="btn sm danger" onClick={() => del(f)}>Delete</button>}</span> },
          ]} />
        )}
      </Card>
      {view && <Modal title={`Validation report – ${view.filename}`} onClose={() => setView(null)} width={760}><ImportReport rep={view.report} /></Modal>}
    </div>
  )
}
