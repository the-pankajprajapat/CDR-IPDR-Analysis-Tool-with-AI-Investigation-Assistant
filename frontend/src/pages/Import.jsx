import React, { useState } from 'react'
import { api } from '../api.js'
import { useAsync, Card, Table, Loading, ErrorBox, useToast, Modal } from '../components/ui.jsx'
import { QuickImport, MappingReview, ImportReport, KIND_LABEL, warnCount } from '../components/importing.jsx'

export { ImportReport }

export default function ImportPage({ ctx }) {
  const files = useAsync(() => api.get(`/api/cases/${ctx.caseId}/files`), [ctx.caseId])
  const [manual, setManual] = useState(false)
  const [prev, setPrev] = useState(null)
  const [manualRep, setManualRep] = useState(null)
  const [busy, setBusy] = useState(false)
  const [view, setView] = useState(null)
  const [labelTargets, setLabelTargets] = useState(true)
  const toast = useToast()
  const canWrite = ctx.can('write')

  const finished = (_cid, results) => {
    files.reload(); ctx.refresh()
    const ok = results.filter((r) => r.status === 'imported')
    if (ok.length) toast(`Imported ${ok.length} file(s) – ${ok.reduce((a, r) => a + r.report.rows_imported, 0).toLocaleString()} rows`)
  }
  const onManualFile = async (file) => {
    if (!file) return
    setBusy(true); setManualRep(null)
    try { setPrev(await api.upload(`/api/cases/${ctx.caseId}/upload`, file)) } catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  const del = async (f) => {
    if (!confirm(`Delete ${f.filename} and all its records from this case?`)) return
    try { await api.del(`/api/cases/${ctx.caseId}/files/${f.id}`); files.reload(); ctx.refresh() } catch (e) { toast(e.message, 'err') }
  }
  const counts = (files.data || []).reduce((a, f) => ({ ...a, [f.kind]: (a[f.kind] || 0) + 1 }), {})

  return (
    <div className="col" style={{ gap: 14 }}>
      {canWrite ? (
        <Card title="Add files to this case" actions={
          <label className="row small" title="Check every column yourself before importing">
            <input type="checkbox" checked={manual} onChange={(e) => { setManual(e.target.checked); setPrev(null) }} /> Check columns before importing (advanced)
          </label>}>
          {!manual ? (
            <QuickImport caseId={ctx.caseId} labelTargets={labelTargets} onFinished={finished} initialFiles={ctx.params.files}
              extra={<label className="row small muted"><input type="checkbox" checked={labelTargets} onChange={(e) => setLabelTargets(e.target.checked)} /> Add the number of each CDR as a suspect (S1, S2…) so the assistant can refer to them by label</label>} />
          ) : (
            <div className="col">
              {!prev && (
                <label className="drop">
                  <input type="file" hidden accept=".csv,.txt,.tsv,.xlsx,.xlsm,.xls" onChange={(e) => { onManualFile(e.target.files[0]); e.target.value = '' }} />
                  {busy ? <><span className="spin" /> Reading file…</> : <><b>Choose one file</b><div className="small muted" style={{ marginTop: 6 }}>You will see every column and can choose what it contains before importing.</div></>}
                </label>
              )}
              {prev && <MappingReview caseId={ctx.caseId} initial={prev} labelTargets={labelTargets}
                onCancel={() => setPrev(null)}
                onImported={(r) => { setManualRep(r); setPrev(null); finished(null, [{ status: 'imported', report: r }]) }} />}
              {manualRep && <div><h3 style={{ marginBottom: 8 }}>Import report – {manualRep.file}</h3><ImportReport rep={manualRep} /></div>}
            </div>
          )}
        </Card>
      ) : <div className="alert warn">Your role is read-only; adding files requires the investigator or admin role.</div>}

      <div className="grid g4">
        {Object.entries(KIND_LABEL).map(([k, v]) => (
          <div key={k} className={'card kind-tile ' + (counts[k] ? 'has' : '')}>
            <span className="l">{v}</span><span className="v">{counts[k] || 0}</span>
            <span className="small muted">{{ cdr: 'call records', ipdr: 'IP sessions', tower: 'gives map coordinates', towerdump: 'numbers on a site' }[k]}</span>
          </div>
        ))}
      </div>

      <Card title={`Files in this case (${files.data?.length ?? '…'})`}>
        {files.loading ? <Loading /> : <ErrorBox error={files.error} />}
        {files.data && (
          <Table rows={files.data} empty="No files yet – drop them above." columns={[
            { label: 'File', render: (f) => <b>{f.filename}</b> },
            { label: 'Type', render: (f) => <span className="badge blue">{KIND_LABEL[f.kind] || f.kind}</span> },
            { label: 'Format', render: (f) => <span className="small">{f.profile || 'auto'}</span> },
            { label: 'Rows', render: (f) => `${f.rows_imported.toLocaleString()} / ${f.rows_total.toLocaleString()}` },
            { label: 'Check', render: (f) => <span>{f.rows_rejected ? <span className="badge red">{f.rows_rejected} rejected</span> : null} {warnCount(f.report) ? <span className="badge amber">{warnCount(f.report)} warnings</span> : null}{!f.rows_rejected && !warnCount(f.report) ? <span className="badge green">OK</span> : null}</span> },
            { label: 'Added', render: (f) => <span className="small">{f.uploaded_at} · {f.uploaded_by_name}</span> },
            { label: '', render: (f) => <span className="row"><button className="btn sm" onClick={() => setView(f)}>Report</button><button className="btn sm" onClick={() => ctx.nav('records', { file_id: f.id, kind: f.kind === 'ipdr' ? 'ipdr' : f.kind === 'towerdump' ? 'tdump' : 'cdr' })}>Rows</button>{canWrite && <button className="btn sm danger" onClick={() => del(f)}>Delete</button>}</span> },
          ]} />
        )}
      </Card>
      {view && <Modal title={`Validation report – ${view.filename}`} onClose={() => setView(null)} width={760}><ImportReport rep={view.report} /></Modal>}
    </div>
  )
}
