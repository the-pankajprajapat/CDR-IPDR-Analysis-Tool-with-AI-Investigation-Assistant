// Shared import UI: one-step drag & drop importer, mapping review and the validation report.
import React, { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import { Table, useToast, Modal } from './ui.jsx'

export const KIND_LABEL = { cdr: 'CDR', ipdr: 'IPDR', tower: 'Cell-site list', towerdump: 'Tower dump' }
export const KIND_HELP = {
  cdr: 'Call records of a number or IMEI',
  ipdr: 'Internet sessions (IP, port, time)',
  tower: 'Cell ID → latitude/longitude reference',
  towerdump: 'All numbers seen on a site',
}
const INFO_SKIP = /^(report generated|total records|disclaimer)/i
// informational validation messages: expected in normal files, no action needed
export const NOTE_TYPES = new Set(['non_standard_number', 'footer_lines', 'cross_file_duplicate', 'requested_by_device', 'ipv6_only'])
export const realWarnings = (rep) => (rep?.warnings || []).filter((w) => !NOTE_TYPES.has(w.type))
export const warnCount = (rep) => realWarnings(rep).reduce((a, w) => a + w.count, 0)

const CONF = { high: ['green', 'sure'], medium: ['blue', 'fairly sure'], low: ['amber', 'unsure – please check'] }
const SHORT_FORMAT = { xlsx: 'Excel', xls: 'Excel 97-2003', ods: 'LibreOffice sheet', xmlss: 'Excel XML', html: 'Web-page table', json: 'JSON', csv: 'Text / CSV' }

/** One-line summary of what was auto-detected: format · sheet · record type · operator · confidence. */
export function DetectedLine({ d, withReasons = false }) {
  if (!d) return null
  const [cls, txt] = CONF[d.confidence] || ['', d.confidence]
  return (
    <div className="small detected">
      <span className="muted">Detected:</span> <b>{SHORT_FORMAT[d.format] || d.format}</b>
      {d.sheet && <> · sheet “{d.sheet}”</>} · <b>{KIND_LABEL[d.kind] || d.kind}</b>
      {d.operator && <> · {d.operator} <span className="muted">(guess)</span></>}
      {' '}<span className={'badge ' + cls} title={(d.reasons || []).join('\n')}>{txt}</span>
      {withReasons && d.reasons?.length > 0 && <ul className="muted" style={{ margin: '3px 0 0', paddingLeft: 18 }}>{d.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
    </div>
  )
}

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
      <FileInfo info={rep.file_info} />
      {rep.overlap_with?.length > 0 && <div className="alert info small">Overlaps with already-imported file(s): {rep.overlap_with.map((o) => `${o.file} (${o.records} identical records skipped)`).join('; ')}. Only the new records from this file were added.</div>}
      {rep.ipdr && <div className="small">IPDR: <b>{rep.ipdr.subscribers}</b> subscriber(s), <b>{rep.ipdr.sessions.toLocaleString()}</b> session(s){rep.ipdr.events ? <> in <b>{rep.ipdr.events.toLocaleString()}</b> connection records</> : null}{rep.ipdr.ipv6_only ? <>, {rep.ipdr.ipv6_only.toLocaleString()} IPv6-only</> : null}, {rep.ipdr.cells} cell(s) with location</div>}
      {rep.dump && <div className="small">Tower dump: <b>{rep.dump.unique_numbers}</b> unique numbers, <b>{rep.dump.unique_imeis}</b> handsets, cells {rep.dump.cells.map((c) => c.cell_id).join(', ')}</div>}
      {rep.targets?.length > 0 && <div className="small">Target number(s): <span className="mono">{rep.targets.join(', ')}</span> {rep.date_range && <span className="muted">· {rep.date_range[0]} → {rep.date_range[1]}</span>}</div>}
      <div className="small muted mono">SHA-256: {rep.sha256}</div>
      {rep.rejected?.length > 0 && (
        <div className="alert err"><b>Rejected rows (not imported)</b>
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>{rep.rejected.map((r) => <li key={r.reason}>{r.reason}: <b>{r.count}</b> — file row(s) {r.rows.join(', ')}{r.count > r.rows.length ? '…' : ''}</li>)}</ul>
        </div>
      )}
      {realWarnings(rep).length > 0 && (
        <div className="alert warn"><b>Warnings / inconsistent fields (rows were imported – please check)</b>
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>{realWarnings(rep).map((w) => <li key={w.type}>{w.message} <b>{w.count}</b> row(s){w.rows?.length && w.rows[0] ? ` — e.g. row ${w.rows.slice(0, 8).join(', ')}` : ''}</li>)}</ul>
        </div>
      )}
      {(rep.warnings || []).some((w) => NOTE_TYPES.has(w.type)) && (
        <div className="alert info small"><b>Notes (normal, no action needed)</b>
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>{rep.warnings.filter((w) => NOTE_TYPES.has(w.type)).map((w) => <li key={w.type}>{w.message} <b>{w.count}</b> row(s)</li>)}</ul>
        </div>
      )}
      {rep.missing_fields?.length > 0 && (
        <div className="alert info"><b>Fields not present in this file</b>
          <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>{rep.missing_fields.map((m) => <li key={m.field}><b>{m.label}</b>: {m.impact}</li>)}</ul>
        </div>
      )}
      {rep.unknown_cells?.length > 0 && (
        <div className="alert warn"><b>Cell IDs without coordinates</b> (add a cell-site list to see them on the map): {rep.unknown_cells.slice(0, 12).map((u) => `${u.cell_id} (${u.records})`).join('; ')}{rep.unknown_cells.length > 12 ? ` … +${rep.unknown_cells.length - 12} more` : ''}</div>
      )}
      {!rep.rejected?.length && !realWarnings(rep).length && <div className="alert ok">All rows passed validation.</div>}
    </div>
  )
}

// ------------------------------------------------------------------ column mapping review (advanced)
export function MappingReview({ caseId, initial, labelTargets = false, onImported, onCancel }) {
  const [prev, setPrev] = useState(initial)
  const [busy, setBusy] = useState(false)
  const [target, setTarget] = useState('')
  const [saveAs, setSaveAs] = useState('')
  const toast = useToast()
  const repreview = async (changes) => {
    setBusy(true)
    try {
      const p = await api.post(`/api/cases/${caseId}/preview`, { token: prev.token, filename: prev.filename, kind: changes.kind ?? prev.kind, header_row: changes.header_row ?? prev.header_row })
      setPrev({ ...prev, ...p })
    } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const setMap = (h, f) => {
    const m = { ...prev.mapping }
    if (f) { for (const k of Object.keys(m)) if (m[k] === f) delete m[k]; m[h] = f } else delete m[h]
    const required = prev.missing_required || []
    setPrev({ ...prev, mapping: m, profile: null, missing_required: required })
  }
  const doImport = async () => {
    setBusy(true)
    try {
      const r = await api.post(`/api/cases/${caseId}/import`, { token: prev.token, filename: prev.filename, kind: prev.kind, mapping: prev.mapping,
        header_row: prev.header_row, profile: prev.profile, target_number: target || null, save_profile_as: saveAs || null, label_targets: labelTargets })
      onImported(r)
    } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const fieldOpts = prev.field_options[prev.kind] || []
  const used = new Set(Object.values(prev.mapping))
  const mappedRequired = useRequiredCheck(prev)
  return (
    <div className="col">
      <div className="row wrap">
        <b>{prev.filename}</b>
        {prev.profile ? <span className="badge green">Matched format: {prev.profile}</span> : <span className="badge amber">Unknown format – columns matched by name</span>}
        <div className="spacer" />
        <label className="field inline">File type
          <select className="input" value={prev.kind} onChange={(e) => repreview({ kind: e.target.value })}>
            {Object.entries(KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v} – {KIND_HELP[k]}</option>)}
          </select></label>
        <label className="field inline">Header row
          <input className="input" type="number" min="1" style={{ width: 70 }} value={prev.header_row + 1} onChange={(e) => repreview({ header_row: Math.max(0, Number(e.target.value) - 1) })} /></label>
      </div>
      <DetectedLine d={prev.detected} withReasons />
      <FileInfo info={prev.file_info} />
      <div className="small muted">For each column in your file, choose what it contains. Columns set to “ignore” are not imported.</div>
      <Table maxHeight={360} rows={prev.headers.map((h) => ({ h }))} columns={[
        { label: 'Column in your file', render: (r) => <b>{r.h}</b> },
        { label: 'Contains', render: (r) => (
          <select className="input" value={prev.mapping[r.h] || ''} onChange={(e) => setMap(r.h, e.target.value)} style={{ minWidth: 200, borderColor: prev.mapping[r.h] ? '#86efac' : undefined }}>
            <option value="">— ignore —</option>
            {fieldOpts.map((f) => <option key={f.field} value={f.field}>{f.label}{used.has(f.field) && prev.mapping[r.h] !== f.field ? ' (in use)' : ''}</option>)}
          </select>) },
        { label: 'Example values', render: (r) => <span className="small mono muted">{prev.sample.slice(0, 3).map((s) => s[r.h]).filter(Boolean).join(' | ')}</span> },
      ]} />
      {mappedRequired.length > 0 && <div className="alert err">Still needed: {mappedRequired.join('; ')}</div>}
      <div className="row wrap">
        {prev.kind === 'cdr' && <label className="field">Target number (only if the file has no A-party column)<input className="input" placeholder="auto-detected" value={target} onChange={(e) => setTarget(e.target.value)} /></label>}
        <label className="field">Remember this format as (optional)<input className="input" placeholder="e.g. Operator X – CDR" value={saveAs} onChange={(e) => setSaveAs(e.target.value)} /></label>
        <div className="spacer" />
        {onCancel && <button className="btn" onClick={onCancel}>Cancel</button>}
        <button className="btn primary" disabled={busy || mappedRequired.length > 0} onClick={doImport}>{busy ? <span className="spin" /> : 'Validate & import'}</button>
      </div>
    </div>
  )
}

// required-field check on the client so the button enables as soon as the user maps the missing columns
const REQUIRED = {
  cdr: [['datetime', 'date'], ['other_number', 'called_number', 'calling_number']],
  ipdr: [['msisdn'], ['public_ip', 'private_ip'], ['start_datetime', 'start_date']],
  tower: [['cell_id'], ['lat'], ['lon']],
  towerdump: [['datetime', 'date'], ['target_number', 'calling_number']],
}
function useRequiredCheck(prev) {
  const groups = REQUIRED[prev.kind]
  if (!groups) return prev.missing_required || []
  const present = new Set(Object.values(prev.mapping))
  const labels = Object.fromEntries((prev.field_options[prev.kind] || []).map((f) => [f.field, f.label]))
  return groups.filter((g) => !g.some((f) => present.has(f))).map((g) => g.map((f) => labels[f] || f).join(' or '))
}

// ------------------------------------------------------------------ one-step importer
const STATUS = {
  queued: ['', 'Waiting'],
  working: ['blue', 'Reading & importing…'],
  imported: ['green', 'Imported'],
  needs_review: ['amber', 'Needs your check'],
  error: ['red', 'Not imported'],
}

/**
 * Drag & drop one or many files. Each file is uploaded, its type and columns are detected and it is imported
 * in one step. Files whose columns cannot be recognised are listed with a "Check columns" button.
 * - caseId: import into this case, or
 * - ensureCase: async () => caseId (called once when the user starts; used on the home page to create a case)
 */
export function QuickImport({ caseId, ensureCase, autoStart = true, initialFiles, onFinished, onChange, big = false,
  labelTargets = true, startLabel = 'Import', extra }) {
  const [items, setItems] = useState([])
  const [over, setOver] = useState(false)
  const [running, setRunning] = useState(false)
  const [review, setReview] = useState(null)
  const [open, setOpen] = useState(null)
  const cidRef = useRef(caseId || null)
  const itemsRef = useRef([])
  const runningRef = useRef(false)
  const inputRef = useRef(null)
  const toast = useToast()
  useEffect(() => { cidRef.current = caseId || cidRef.current }, [caseId])
  useEffect(() => { onChange?.(items) }, [items])

  const update = (i, patch) => {
    itemsRef.current = itemsRef.current.map((x, j) => (j === i ? { ...x, ...patch } : x))
    setItems((xs) => xs.map((x, j) => (j === i ? { ...x, ...patch } : x)))
  }

  const addFiles = (fileList) => {
    const fs = [...(fileList || [])].filter((f) => f && f.name)
    if (!fs.length) return
    // any file is accepted - the server detects the real format from the content and explains if it cannot be used
    const good = fs.sort((a, b) => a.name.localeCompare(b.name))
    if (!good.length) return
    const add = good.map((file) => ({ file, status: 'queued' }))
    itemsRef.current = [...itemsRef.current, ...add]
    setItems((xs) => [...xs, ...add])
    if (autoStart) setTimeout(() => run(), 0)
  }
  useEffect(() => { if (initialFiles?.length) addFiles(initialFiles) }, [initialFiles])

  const run = async () => {
    if (runningRef.current) return
    const firstTodo = itemsRef.current.some((x) => x.status === 'queued')
    if (!firstTodo) return
    runningRef.current = true
    setRunning(true)
    try {
      if (!cidRef.current) cidRef.current = await ensureCase()
      const cid = cidRef.current
      const done = []
      // process the queue until empty (files dropped while running are picked up too)
      for (;;) {
        const i = itemsRef.current.findIndex((x) => x.status === 'queued')
        if (i < 0) break
        const x = itemsRef.current[i]
        itemsRef.current = itemsRef.current.map((y, j) => (j === i ? { ...y, status: 'working' } : y))
        update(i, { status: 'working' })
        try {
          const f = new FormData(); f.append('file', x.file)
          const r = await api.uploadForm(`/api/cases/${cid}/quick-import?label_targets=${labelTargets}`, f)
          if (r.status === 'archive') {
            // a ZIP: replace its row by one row per file inside
            const rows = r.results.map((y) => ({ file: { name: y.filename }, from: r.filename, status: y.status, result: y, message: y.message }))
            if (!rows.length) rows.push({ file: x.file, status: 'error', message: 'The ZIP contained no files' })
            itemsRef.current = [...itemsRef.current.slice(0, i), ...rows, ...itemsRef.current.slice(i + 1)]
            setItems(itemsRef.current)
            done.push(...r.results)
          } else {
            update(i, { status: r.status, result: r, message: r.message })
            done.push(r)
          }
        } catch (e) {
          update(i, { status: 'error', message: e.message })
          done.push({ status: 'error', message: e.message })
        }
      }
      onFinished?.(cid, done)
    } catch (e) {
      toast(e.message, 'err')
    } finally { runningRef.current = false; setRunning(false) }
  }

  const reviewed = (i, rep) => {
    update(i, { status: 'imported', result: { status: 'imported', report: rep, new_suspects: rep.new_suspects || [] } })
    setReview(null)
    onFinished?.(cidRef.current, [{ status: 'imported', report: rep }])
  }

  const queued = items.filter((x) => x.status === 'queued').length
  return (
    <div className="col" style={{ gap: 12 }}>
      <label className={'drop ' + (big ? 'big ' : '') + (over ? 'over' : '')}
        onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); e.stopPropagation(); setOver(false); addFiles(e.dataTransfer.files) }}>
        <input ref={inputRef} type="file" hidden multiple onChange={(e) => { addFiles(e.target.files); e.target.value = '' }} />
        <div className="drop-ico">⇪</div>
        <b className="drop-title">Drop your files here, or click to choose</b>
        <div className="small muted" style={{ marginTop: 4 }}>CDR · IPDR · tower dump · cell-site list — any operator layout, several files at once.</div>
        <div className="small muted">Excel, CSV/TXT, LibreOffice, portal “.xls” web pages, JSON, ZIP or .gz — the file type, record type and columns are detected automatically.</div>
      </label>
      {extra}
      {items.length > 0 && (
        <div className="file-list">
          {items.map((x, i) => {
            const rep = x.result?.report
            const [cls, txt] = STATUS[x.status] || ['', x.status]
            return (
              <div key={i} className="file-row">
                <div className="row wrap">
                  <span className={'file-dot ' + x.status}>{x.status === 'working' ? <span className="spin" /> : x.status === 'imported' ? '✓' : x.status === 'error' ? '!' : x.status === 'needs_review' ? '?' : '•'}</span>
                  <b className="file-name" title={x.file.name}>{x.file.name}</b>
                  {x.from && <span className="small muted">from {x.from}</span>}
                  {rep && <span className="badge blue">{KIND_LABEL[rep.kind]}</span>}
                  {x.result?.kind && !rep && <span className="badge blue">{KIND_LABEL[x.result.kind]}</span>}
                  <span className={'badge ' + cls}>{txt}</span>
                  <div className="spacer" />
                  {x.status === 'queued' && !running && <button className="btn sm" onClick={() => { itemsRef.current = itemsRef.current.filter((_, j) => j !== i); setItems(itemsRef.current) }}>Remove</button>}
                  {x.status === 'needs_review' && <button className="btn sm primary" onClick={() => setReview({ i, prev: x.result })}>Check columns</button>}
                  {rep && <button className="btn sm" onClick={() => setOpen(open === i ? null : i)}>{open === i ? 'Hide details' : 'Details'}</button>}
                </div>
                {rep && (
                  <div className="small file-sum">
                    <b>{rep.rows_imported.toLocaleString()}</b> of {rep.rows_total.toLocaleString()} rows imported
                    {rep.rows_rejected ? <> · <span style={{ color: 'var(--red)' }}>{rep.rows_rejected} rejected</span></> : null}
                    {warnCount(rep) ? <> · <span style={{ color: '#b45309' }}>{warnCount(rep).toLocaleString()} warnings</span></> : (!rep.rows_rejected ? <> · <span style={{ color: 'var(--green)' }}>no problems found</span></> : null)}
                    {rep.targets?.length ? <> · number(s) <span className="mono">{rep.targets.join(', ')}</span></> : null}
                    {rep.dump ? <> · {rep.dump.unique_numbers} numbers on site</> : null}
                    {rep.ipdr ? <> · {rep.ipdr.subscribers} subscriber(s), {rep.ipdr.sessions.toLocaleString()} session(s)</> : null}
                    {rep.overlap_with?.length ? <> · {rep.overlap_with.reduce((a, o) => a + o.records, 0)} rows already in another file</> : null}
                    {x.result.new_suspects?.length ? <> · added as {x.result.new_suspects.map((s) => `${s.label}${s.name ? ' ' + s.name : ''}`).join(', ')}</> : null}
                  </div>
                )}
                {(x.result?.detected || x.result?.report?.detected) && <div className="file-sum"><DetectedLine d={x.result.detected || x.result.report.detected} withReasons={open === i} /></div>}
                {x.status === 'needs_review' && <div className="small muted file-sum">Some required columns could not be recognised automatically ({(x.result.missing_required || []).join('; ')}). Click “Check columns” to match them.</div>}
                {x.status === 'error' && <div className="small file-sum" style={{ color: 'var(--red)' }}>{x.message}</div>}
                {open === i && rep && <div style={{ marginTop: 8 }}><ImportReport rep={rep} /></div>}
              </div>
            )
          })}
        </div>
      )}
      {!autoStart && queued > 0 && (
        <div className="row"><div className="spacer" /><button className="btn primary lg" disabled={running} onClick={() => run()}>{running ? <><span className="spin" /> Working…</> : `${startLabel} (${queued} file${queued > 1 ? 's' : ''})`}</button></div>
      )}
      {review && (
        <Modal title="Check the columns of this file" onClose={() => setReview(null)} width={980}>
          <MappingReview caseId={cidRef.current} initial={review.prev} labelTargets={labelTargets} onImported={(rep) => reviewed(review.i, rep)} onCancel={() => setReview(null)} />
        </Modal>
      )}
    </div>
  )
}
