import { useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { ErrorNote, signed } from '../ui.jsx'

const pct = (v) => (v == null ? '–' : `${(Number(v) * 100).toFixed(1)}%`)
const RATE_SCALE = 0.4 // escalation-rate bars share one fixed 0–40% scale

export default function Trends() {
  const [group, setGroup] = useState('team')
  const [bucket, setBucket] = useState('week')
  const [days, setDays] = useState(90)
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [focus, setFocus] = useState(null)
  const [hover, setHover] = useState(null)

  useEffect(() => {
    let live = true
    setData(null)
    setFocus(null)
    api
      .trends({ group, bucket, days })
      .then((d) => live && (setData(d), setError(null)))
      .catch((e) => live && setError(e.message))
    return () => {
      live = false
    }
  }, [group, bucket, days])

  const shownFocus = hover ?? focus
  const rows = useMemo(() => {
    if (!data) return []
    const bySeries = new Map(data.series.map((s) => [s.group_id, s]))
    return data.summary
      .map((s) => {
        const pts = bySeries.get(s.group_id)?.points ?? []
        const last = pts.at(-1)
        return {
          ...s,
          latest: last ? Number(last.avg_sentiment) : null,
          negative: last ? Number(last.negative_share) : null,
        }
      })
      .sort((a, b) => Number(b.escalation_rate) - Number(a.escalation_rate))
  }, [data])

  const noun = group === 'team' ? 'team' : 'agent'

  return (
    <>
      <header className="page-head">
        <h1 tabIndex={-1}>Trends</h1>
        <div className="page-meta">Customer sentiment over time. Escalation rate and CSAT cover finished tickets only.</div>
      </header>

      <div className="toolbar">
        <span className="field">
          By
          <span className="segmented">
            {['team', 'agent'].map((g) => (
              <button key={g} type="button" aria-pressed={group === g} onClick={() => setGroup(g)}>
                {g === 'team' ? 'Team' : 'Agent'}
              </button>
            ))}
          </span>
        </span>
        <span className="field">
          Each point
          <span className="segmented">
            {['day', 'week'].map((b) => (
              <button key={b} type="button" aria-pressed={bucket === b} onClick={() => setBucket(b)}>
                {b === 'day' ? 'Day' : 'Week'}
              </button>
            ))}
          </span>
        </span>
        <span className="field">
          Period
          <span className="segmented">
            {[30, 90].map((d) => (
              <button key={d} type="button" aria-pressed={days === d} onClick={() => setDays(d)}>
                {d} days
              </button>
            ))}
          </span>
        </span>
      </div>

      {error && <ErrorNote message={error} />}
      {!data && !error && <div className="skeleton" style={{ height: 300, marginTop: 16 }} aria-busy="true" />}

      {data && data.series.length === 0 && (
        <div className="empty">
          <h2>No scored customer messages in the last {days} days</h2>
          <p>Trends appear once the chatbot sends customer messages and the model scores them.</p>
        </div>
      )}

      {data && data.series.length > 0 && (
        <>
          <section className="panel trend-panel" aria-labelledby="sent-h">
            <h2 id="sent-h">Average customer sentiment, by {noun}</h2>
            <p className="panel-lede">
              −1 is very negative and +1 is very positive. Select a {noun} in the table to highlight its line.
            </p>
            <TrendChart series={data.series} focus={shownFocus} labelAll={group === 'team'} />
          </section>

          <section className="section" aria-labelledby="sum-h">
            <h2 id="sum-h">
              Escalations and CSAT, last {days} days, by {noun}
            </h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th scope="col">{group === 'team' ? 'Team' : 'Agent'}</th>
                    <th scope="col" className="r">
                      Finished tickets
                    </th>
                    <th scope="col">Escalation rate</th>
                    <th scope="col" className="r">
                      Average CSAT, 1 to 5
                    </th>
                    <th scope="col" className="r">
                      Sentiment, latest {bucket}
                    </th>
                    <th scope="col" className="r">
                      Negative messages
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.group_id} className={focus === r.group_id ? 'is-current' : undefined}>
                      <th scope="row">
                        <button
                          type="button"
                          className="row-toggle"
                          aria-pressed={focus === r.group_id}
                          onClick={() => setFocus(focus === r.group_id ? null : r.group_id)}
                          onMouseEnter={() => setHover(r.group_id)}
                          onMouseLeave={() => setHover(null)}
                          onFocus={() => setHover(r.group_id)}
                          onBlur={() => setHover(null)}
                        >
                          {r.group_name}
                        </button>
                      </th>
                      <td className="r">{r.tickets.toLocaleString()}</td>
                      <td>
                        <span className="rate-bar" aria-hidden="true">
                          <span style={{ width: `${Math.min(1, Number(r.escalation_rate) / RATE_SCALE) * 100}%` }} />
                        </span>
                        {pct(r.escalation_rate)}
                      </td>
                      <td className="r">{r.avg_csat == null ? '–' : Number(r.avg_csat).toFixed(2)}</td>
                      <td className="r">{r.latest == null ? '–' : signed(r.latest, 2)}</td>
                      <td className="r">{pct(r.negative)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="panel-lede" style={{ marginTop: 8 }}>
              All bars use the same scale, 0 to 40%. Each message counts toward the ticket's current agent. The data is synthetic.
            </p>
          </section>
        </>
      )}
    </>
  )
}

function TrendChart({ series, focus, labelAll }) {
  const W = 720
  const H = 300
  const m = { l: 40, r: 120, t: 12, b: 28 }
  const periods = [...new Set(series.flatMap((s) => s.points.map((p) => p.period)))].sort()
  const idx = new Map(periods.map((p, i) => [p, i]))
  const n = periods.length
  const x = (i) => m.l + (n === 1 ? 0 : (i * (W - m.l - m.r)) / (n - 1))
  const y = (v) => m.t + ((1 - v) * (H - m.t - m.b)) / 2
  const fmtDate = (p) => new Date(p).toLocaleDateString([], { day: 'numeric', month: 'short' })
  const tickEvery = Math.max(1, Math.ceil(n / 8))

  // Draw muted lines first so the focused one sits on top.
  const ordered = [...series].sort((a, b) => (a.group_id === focus) - (b.group_id === focus))

  // Direct end labels, nudged apart so they never overlap.
  const ends = series
    .map((s) => ({ id: s.group_id, name: s.group_name, y: y(Number(s.points.at(-1)?.avg_sentiment ?? 0)) }))
    .sort((a, b) => a.y - b.y)
  for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 14)

  return (
    <svg
      className="chart"
      viewBox={`0 0 ${W} ${H}`}
      role="img"
      aria-label="Average customer sentiment per period. The table below gives the latest values."
    >
      <g className="grid axis">
        {[-1, -0.5, 0, 0.5, 1].map((v) => (
          <g key={v}>
            <line x1={m.l} x2={W - m.r} y1={y(v)} y2={y(v)} className={v === 0 ? 'zero' : undefined} />
            <text x={m.l - 6} y={y(v) + 4} textAnchor="end">
              {v > 0 ? `+${v}` : v}
            </text>
          </g>
        ))}
        {periods.map((p, i) =>
          i % tickEvery === 0 ? (
            <text key={p} x={x(i)} y={H - 8} textAnchor="middle">
              {fmtDate(p)}
            </text>
          ) : null,
        )}
      </g>
      {ordered.map((s) => {
        const state = focus == null ? '' : s.group_id === focus ? ' is-focus' : ' is-muted'
        const pts = s.points.map((p) => `${x(idx.get(p.period))},${y(Number(p.avg_sentiment))}`).join(' ')
        return <polyline key={s.group_id} className={`trend${state}`} points={pts} />
      })}
      {ends.map((e) =>
        labelAll || e.id === focus ? (
          <text key={e.id} className={`trend-label${e.id === focus ? ' is-focus' : ''}`} x={W - m.r + 8} y={e.y + 4}>
            {e.name}
          </text>
        ) : null,
      )}
    </svg>
  )
}
