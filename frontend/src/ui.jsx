/* eslint-disable react-refresh/only-export-components */
import { useLive } from './live.jsx'

// The shared "share-price" vocabulary. Every screen uses these, so a risk
// figure, its move and its line look identical wherever they appear, always on
// the same fixed 0–100 scale (never rescaled to make small moves look big).

export const fmtRisk = (r) => (r == null ? '–' : Number(r).toFixed(1))

const titleCase = (s) => (s ? s[0].toUpperCase() + s.slice(1) : '')
export const priorityLabel = titleCase

// One form at three sizes: "row" (tables), "panel" (side panels), "headline" (detail page).
export function RiskFigure({ value, size = 'row', threshold }) {
  const over = threshold != null && value != null && value >= threshold
  return (
    <span className={`risk-figure risk-${size}${over ? ' is-over' : ''}`}>
      {fmtRisk(value)}
      {over && <span className="visually-hidden">, at or above the alert threshold</span>}
    </span>
  )
}

// ▲ / ▼ glyph and the number: never colour alone.
export function Move({ value, size }) {
  if (value == null) return <span className="move move-none">–</span>
  const rounded = Math.round(value * 10) / 10
  if (rounded === 0) return <span className="move move-flat">0.0</span>
  const up = rounded > 0
  return (
    <span className={`move ${up ? 'move-up' : 'move-down'}${size ? ` move-${size}` : ''}`}>
      <span aria-hidden="true">{up ? '▲' : '▼'}</span>
      <span className="visually-hidden">{up ? 'up' : 'down'}</span> {Math.abs(rounded).toFixed(1)}
    </span>
  )
}

// A conversation's risk line, like a share's intraday line, on the fixed scale.
export function RiskLine({ scores, threshold = 70, width = 84, height = 24 }) {
  if (!scores || scores.length === 0) return <span className="muted">–</span>
  const pad = 2
  const x = (i) => (scores.length === 1 ? width / 2 : pad + (i * (width - 2 * pad)) / (scores.length - 1))
  const y = (v) => pad + ((100 - v) * (height - 2 * pad)) / 100
  const pts = scores.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  const last = scores[scores.length - 1]
  return (
    <svg className="risk-line" width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <line className="risk-line-thr" x1="0" x2={width} y1={y(threshold)} y2={y(threshold)} />
      <polyline points={pts} />
      <circle cx={x(scores.length - 1)} cy={y(last)} r="2.2" />
    </svg>
  )
}

export function Sentiment({ label, score }) {
  if (!label) return <span className="muted">–</span>
  return (
    <span className={`sentiment sentiment-${label}`}>
      {titleCase(label)} <span className="num">{score == null ? '' : signed(score, 2)}</span>
    </span>
  )
}

export const signed = (n, digits = 1) => {
  const v = Number(n)
  const s = Math.abs(v).toFixed(digits)
  return v > 0 ? `+${s}` : v < 0 ? `−${s}` : s
}

export function timeAgo(iso, now = Date.now()) {
  if (!iso) return '–'
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000))
  if (s < 60) return `${s} ${s === 1 ? 'second' : 'seconds'} ago`
  const m = Math.round(s / 60)
  if (m < 60) return `${m} ${m === 1 ? 'minute' : 'minutes'} ago`
  const h = Math.round(m / 60)
  if (h < 48) return `${h} ${h === 1 ? 'hour' : 'hours'} ago`
  return `${Math.round(h / 24)} days ago`
}

export const clock = (iso) =>
  iso ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '–'

export const shortTicket = (t) => `#${String(t.external_id ?? t.id).replace(/^kaggle-/, '')}`

export function ErrorNote({ message, onRetry }) {
  return (
    <div className="note note-error" role="alert">
      <p>{message}</p>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  )
}

export function LiveStatus() {
  const { connection, updatedAt } = useLive()
  const label = connection === 'live' ? 'Live' : connection === 'connecting' ? 'Connecting…' : 'Reconnecting…'
  return (
    <>
      <span className={`status status-${connection}`}>{label}</span>
      {updatedAt && (
        <span>Updated {updatedAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>
      )}
    </>
  )
}
