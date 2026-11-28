import React, { useEffect, useRef, useState, useCallback, createContext, useContext } from 'react'
import Chart from 'chart.js/auto'

// ---------------------------------------------------------------- toast
const ToastCtx = createContext(() => {})
export function ToastProvider({ children }) {
  const [t, setT] = useState(null)
  const show = useCallback((msg, kind = 'ok') => {
    setT({ msg, kind, id: Math.random() })
  }, [])
  useEffect(() => { if (t) { const h = setTimeout(() => setT(null), 4200); return () => clearTimeout(h) } }, [t])
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {t && <div className={'toast ' + (t.kind === 'err' ? 'err' : '')}>{t.msg}</div>}
    </ToastCtx.Provider>
  )
}
export const useToast = () => useContext(ToastCtx)

// ---------------------------------------------------------------- async data hook
export function useAsync(fn, deps) {
  const [state, setState] = useState({ loading: true, data: null, error: null })
  const reload = useCallback(() => {
    let alive = true
    setState((s) => ({ ...s, loading: true, error: null }))
    Promise.resolve(fn())
      .then((data) => alive && setState({ loading: false, data, error: null }))
      .catch((error) => alive && setState({ loading: false, data: null, error }))
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  useEffect(() => reload(), [reload])
  return { ...state, reload }
}

export const Loading = ({ text = 'Loading…' }) => <div className="empty"><span className="spin" /> {text}</div>
export const ErrorBox = ({ error }) => error ? <div className="alert err">{String(error.message || error)}</div> : null
export const Empty = ({ children }) => <div className="empty">{children}</div>

export function Card({ title, actions, children, className = '', style }) {
  return (
    <div className={'card ' + className} style={style}>
      {(title || actions) && <div className="card-h"><h3>{title}</h3>{actions}</div>}
      {children}
    </div>
  )
}

export function Stat({ label, value, sub }) {
  return <div className="card stat"><span className="l">{label}</span><span className="v">{value}</span>{sub && <span className="small muted">{sub}</span>}</div>
}

export function Table({ columns, rows, onRow, highlight, maxHeight = 460, empty = 'No records' }) {
  if (!rows || !rows.length) return <Empty>{empty}</Empty>
  return (
    <div className="tbl-wrap" style={{ maxHeight }}>
      <table className="tbl">
        <thead><tr>{columns.map((c, i) => <th key={i}>{c.label ?? c}</th>)}</tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={r.id ?? i} className={(onRow ? 'clickable ' : '') + (highlight && highlight(r) ? 'hl' : '')} onClick={onRow ? () => onRow(r) : undefined}>
              {columns.map((c, j) => <td key={j}>{c.render ? c.render(r) : (Array.isArray(r) ? r[j] : r[c.key])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Modal({ title, onClose, children, width }) {
  return (
    <div className="modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" style={width ? { width } : undefined}>
        <div className="row" style={{ marginBottom: 12 }}><h3 style={{ flex: 1 }}>{title}</h3><button className="btn sm" onClick={onClose}>✕</button></div>
        {children}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- chart.js wrapper
export function ChartBox({ type, data, options, height = 220 }) {
  const ref = useRef(null)
  const chart = useRef(null)
  useEffect(() => {
    if (!ref.current) return
    chart.current?.destroy()
    chart.current = new Chart(ref.current, {
      type, data,
      options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: (data.datasets || []).length > 1, labels: { boxWidth: 12 } } }, ...options },
    })
    return () => chart.current?.destroy()
  }, [type, JSON.stringify(data), JSON.stringify(options || {})])
  return <div style={{ height, position: 'relative' }}><canvas ref={ref} /></div>
}

// ---------------------------------------------------------------- numbers / suspects
export const COLORS = ['#2563eb', '#dc2626', '#16a34a', '#9333ea', '#ea580c', '#0891b2', '#be185d', '#4d7c0f']

export function makeLabeler(suspects) {
  const map = Object.fromEntries((suspects || []).map((s) => [s.number, s]))
  const fn = (n) => (map[n] ? `${map[n].label} · ${map[n].name || n}` : n)
  fn.short = (n) => (map[n] ? `${map[n].label} (${n})` : n)
  fn.isSuspect = (n) => !!map[n]
  fn.map = map
  return fn
}

export function Num({ n, label }) {
  const s = label?.map?.[n]
  return s ? <span><span className="badge navy">{s.label}</span> <span className="pill-num">{n}</span></span> : <span className="pill-num">{n}</span>
}

export function TargetPicker({ targets, value, onChange, multi = false, label }) {
  if (!targets?.length) return null
  const toggle = (n) => {
    if (!multi) return onChange(n)
    const set = new Set(value || [])
    set.has(n) ? set.delete(n) : set.add(n)
    onChange([...set])
  }
  const on = (n) => (multi ? (value || []).includes(n) : value === n)
  return (
    <div className="row wrap">
      {targets.map((t) => (
        <button key={t.number} className={'chip ' + (on(t.number) ? 'on' : '')} onClick={() => toggle(t.number)}>
          {t.label ? <b>{t.label}</b> : null} {t.name || ''} <span className="pill-num">{t.number}</span>
        </button>
      ))}
    </div>
  )
}

export const Sev = ({ s }) => <span className={'badge ' + (s === 'high' ? 'red' : s === 'medium' ? 'amber' : '')}>{s}</span>

// ---------------------------------------------------------------- error boundary (a failing page must not blank the app)
export class ErrorBoundary extends React.Component {
  constructor(p) { super(p); this.state = { error: null } }
  static getDerivedStateFromError(error) { return { error } }
  componentDidCatch(error) { console.error(error) }
  render() {
    if (this.state.error) return <div className="alert err"><b>This view failed to render:</b> {String(this.state.error.message || this.state.error)} <button className="btn sm" onClick={() => this.setState({ error: null })}>Retry</button></div>
    return this.props.children
  }
}
