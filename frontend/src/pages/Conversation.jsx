import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../api.js'
import { useLive } from '../live.jsx'
import { ErrorNote, Move, RiskFigure, Sentiment, clock, fmtRisk, priorityLabel, shortTicket, signed } from '../ui.jsx'

export default function Conversation() {
  const { id } = useParams()
  const ticketId = Number(id)
  const navigate = useNavigate()
  const { subscribe, tickets, refetch: refetchLive } = useLive()
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)

  const load = useCallback(() => {
    api
      .ticket(ticketId)
      .then((d) => (setData(d), setError(null)))
      .catch((e) => setError(e.message))
  }, [ticketId])

  useEffect(() => {
    setData(null)
    load()
  }, [load])

  // Refetch when anything about this conversation changes on the server.
  useEffect(
    () =>
      subscribe((e) => {
        const tid = e.ticket_id ?? e.alert?.ticket_id
        if (tid === ticketId) load()
      }),
    [subscribe, ticketId, load],
  )

  // J / K: next / previous conversation in risk order, without going back to the table.
  const order = useMemo(() => [...(tickets ?? [])].sort((a, b) => (b.risk ?? -1) - (a.risk ?? -1)).map((t) => t.id), [tickets])
  const pos = order.indexOf(ticketId)
  const next = pos >= 0 ? order[pos + 1] : order[0]
  const prev = pos > 0 ? order[pos - 1] : undefined
  useEffect(() => {
    const onKey = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.target.closest('input,select,textarea,[contenteditable]')) return
      if (e.key === 'j' && next) navigate(`/tickets/${next}`)
      if (e.key === 'k' && prev) navigate(`/tickets/${prev}`)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [next, prev, navigate])

  if (error)
    return (
      <>
        <h1 tabIndex={-1}>Conversation {id}</h1>
        <ErrorNote message={error} onRetry={load} />
      </>
    )
  if (!data)
    return (
      <div aria-busy="true">
        <h1 tabIndex={-1} className="visually-hidden">
          Loading conversation
        </h1>
        <div className="skeleton" style={{ width: 280, height: 28 }} />
        <div className="skeleton" style={{ width: '60%', marginTop: 12 }} />
        <div className="skeleton" style={{ height: 220, marginTop: 32 }} />
      </div>
    )

  const { ticket: t, messages, risk_history: history, latest_reasons: reasons, alerts, threshold } = data
  const scores = history.map((h) => Number(h.score))
  const latest = scores.at(-1)
  const move = scores.length > 1 ? scores.at(-1) - scores.at(-2) : null
  const peak = scores.length ? Math.max(...scores) : null
  const byMessage = new Map(history.map((h, i) => [h.message_id, { score: Number(h.score), move: i ? h.score - history[i - 1].score : null }]))
  // The message that moved risk most answers "why now", so the list marks it.
  let trigger = null
  for (const [mid, r] of byMessage) if (r.move > 0.5 && (trigger == null || r.move > byMessage.get(trigger).move)) trigger = mid

  return (
    <>
      <header className="convo-head">
        <div>
          <div className="crumbs">
            <Link to="/">Back to live conversations</Link>
            <span className="keys">
              <kbd>J</kbd> next riskiest · <kbd>K</kbd> previous
            </span>
          </div>
          <h1 tabIndex={-1}>{t.customer_name}</h1>
          <dl className="convo-facts">
            <div>
              <dt>Ticket</dt>
              <dd>{shortTicket(t)}</dd>
            </div>
            <div>
              <dt>Issue</dt>
              <dd>
                {t.issue_type} · {t.product}
              </dd>
            </div>
            <div>
              <dt>Priority</dt>
              <dd>{priorityLabel(t.priority)}</dd>
            </div>
            <div>
              <dt>Agent</dt>
              <dd>
                {t.agent_name ?? 'Unassigned'}
                {t.team_name ? `, ${t.team_name}` : ''}
              </dd>
            </div>
            <div>
              <dt>Status</dt>
              <dd>{t.closed_at ? `Closed, ${t.status}` : priorityLabel(t.status)}</dd>
            </div>
          </dl>
        </div>
        <div className="quote">
          <div className="quote-line">
            <RiskFigure value={latest} size="headline" threshold={threshold} />
            <Move value={move} size="headline" />
          </div>
          <div className="quote-sub">
            Risk now · peak {fmtRisk(peak)} · alert at {fmtRisk(threshold)}
          </div>
        </div>
      </header>

      <div className="convo-grid">
        <div>
          <section className="panel" aria-labelledby="chart-h">
            <h2 id="chart-h">Risk over the conversation</h2>
            <p className="panel-lede">One point per customer message, on a fixed scale of 0 to 100.</p>
            <RiskChart history={history} threshold={threshold} />
          </section>

          <section className="section" aria-labelledby="msgs-h">
            <h2 id="msgs-h">Messages</h2>
            <ol className="messages">
              {messages.map((m) => (
                <Message key={m.id} m={m} risk={byMessage.get(m.id)} threshold={threshold} trigger={m.id === trigger} />
              ))}
            </ol>
          </section>
        </div>

        <aside>
          <Reasons reasons={reasons} score={latest} />
          <AlertsPanel alerts={alerts} onChange={() => (load(), refetchLive())} />
          <section className="panel" aria-labelledby="cust-h">
            <h2 id="cust-h">Customer</h2>
            <dl className="kv">
              <dt>Purchases</dt>
              <dd>{t.total_purchases ?? '–'}</dd>
              <dt>Returns</dt>
              <dd>{t.total_returns ?? '–'}</dd>
              <dt>Messages</dt>
              <dd>{messages.length}</dd>
              <dt>Opened</dt>
              <dd>{new Date(t.created_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</dd>
            </dl>
          </section>
        </aside>
      </div>
    </>
  )
}

function RiskChart({ history, threshold }) {
  const W = 640
  const H = 220
  const m = { l: 32, r: 12, t: 12, b: 26 }
  if (history.length === 0) return <p className="muted">No customer messages scored yet.</p>
  const n = history.length
  const x = (i) => m.l + (n === 1 ? (W - m.l - m.r) / 2 : (i * (W - m.l - m.r)) / (n - 1))
  const y = (v) => m.t + ((100 - v) * (H - m.t - m.b)) / 100
  const pts = history.map((h, i) => `${x(i)},${y(h.score)}`).join(' ')
  const onset = history.findIndex((h) => h.score >= threshold)
  return (
    <>
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Risk after each of ${n} customer messages; see the table below for values.`}>
        <g className="grid axis">
          {[0, 25, 50, 75, 100].map((v) => (
            <g key={v}>
              <line x1={m.l} x2={W - m.r} y1={y(v)} y2={y(v)} />
              <text x={m.l - 6} y={y(v) + 4} textAnchor="end">
                {v}
              </text>
            </g>
          ))}
        </g>
        <line className="thr" x1={m.l} x2={W - m.r} y1={y(threshold)} y2={y(threshold)} />
        <text className="thr-label" x={W - m.r} y={y(threshold) - 5} textAnchor="end">
          Alert {fmtRisk(threshold)}
        </text>
        {onset >= 0 && <line className="onset" x1={x(onset)} x2={x(onset)} y1={m.t} y2={H - m.b} />}
        <polyline className="series" points={pts} />
        {history.map((h, i) => (
          <circle key={h.id} className={`dot${h.score >= threshold ? ' is-over' : ''}`} cx={x(i)} cy={y(h.score)} r="3.5">
            <title>{`Message ${i + 1}: risk ${fmtRisk(h.score)}`}</title>
          </circle>
        ))}
        <g className="axis">
          {history.map((h, i) =>
            n <= 12 || i % Math.ceil(n / 12) === 0 || i === n - 1 ? (
              <text key={h.id} x={x(i)} y={H - 6} textAnchor="middle">
                {i + 1}
              </text>
            ) : null,
          )}
        </g>
      </svg>
      <div className="visually-hidden">
        <table>
          <caption>Risk after each customer message</caption>
          <thead>
            <tr>
              <th>Message</th>
              <th>Risk</th>
            </tr>
          </thead>
          <tbody>
            {history.map((h, i) => (
              <tr key={h.id}>
                <td>{i + 1}</td>
                <td>{fmtRisk(h.score)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

function Message({ m, risk, threshold, trigger }) {
  const customer = m.sender === 'customer'
  return (
    <li className={`msg msg-${m.sender}${trigger ? ' msg-trigger' : ''}`}>
      <div className="msg-time">{clock(m.sent_at)}</div>
      <div>
        {trigger && <div className="msg-trigger-note">Largest rise in this conversation</div>}
        <div className="msg-who">{customer ? 'Customer' : m.agent_name ? `Agent · ${m.agent_name}` : m.sender}</div>
        <p className="msg-text">{m.text}</p>
        {customer && (
          <div className="msg-stats">
            {risk && (
              <span>
                Risk <RiskFigure value={risk.score} threshold={threshold} /> <Move value={risk.move} />
              </span>
            )}
            <Sentiment label={m.sentiment_label} score={m.sentiment_score} />
            {m.toxicity_score != null && (
              <span>
                Toxicity <strong>{Number(m.toxicity_score).toFixed(2)}</strong>
              </span>
            )}
            {m.caps_ratio > 0.2 && (
              <span>
                Capitals <strong>{Math.round(m.caps_ratio * 100)}%</strong>
              </span>
            )}
            {m.sentiment_label && <SentimentFeedback message={m} />}
          </div>
        )}
      </div>
    </li>
  )
}

const LABELS = ['negative', 'neutral', 'positive']

function SentimentFeedback({ message }) {
  const [state, setState] = useState('idle') // idle | choosing | saving | saved | error
  const [label, setLabel] = useState(LABELS.find((l) => l !== message.sentiment_label))
  const [verdict, setVerdict] = useState(null)

  const send = async (v, corrected) => {
    setState('saving')
    try {
      await api.feedback({ target_type: 'message_sentiment', message_id: message.id, verdict: v, corrected_label: corrected })
      setVerdict(v)
      setState('saved')
    } catch {
      setState('error')
    }
  }

  if (state === 'saved')
    return (
      <span className="feedback-done" role="status">
        {verdict === 'correct' ? 'Marked right' : `Corrected to ${label}`}
      </span>
    )
  if (state === 'choosing')
    return (
      <span className="feedback">
        <label>
          <span className="visually-hidden">Correct sentiment</span>
          <select value={label} onChange={(e) => setLabel(e.target.value)}>
            {LABELS.filter((l) => l !== message.sentiment_label).map((l) => (
              <option key={l} value={l}>
                Should be {l}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="btn btn-small btn-primary" onClick={() => send('wrong', label)}>
          Save
        </button>
        <button type="button" className="btn btn-small" onClick={() => setState('idle')}>
          Cancel
        </button>
      </span>
    )
  return (
    <span className="feedback" role="group" aria-label="Is this sentiment right?">
      <span>Sentiment right?</span>
      <button type="button" className="link-btn" disabled={state === 'saving'} onClick={() => send('correct')}>
        Right
      </button>
      <span className="sep" aria-hidden="true">·</span>
      <button type="button" className="link-btn" disabled={state === 'saving'} onClick={() => setState('choosing')}>
        Wrong
      </button>
      {state === 'error' && <span role="alert">Couldn't save. Try again.</span>}
    </span>
  )
}

export function Reasons({ reasons, score }) {
  const [all, setAll] = useState(false)
  if (!reasons?.length)
    return (
      <section className="panel">
        <h2>Why this score</h2>
        <p className="muted">No reasons yet. The conversation has no scored customer message.</p>
      </section>
    )
  const sorted = [...reasons].sort((a, b) => Math.abs(b.points) - Math.abs(a.points))
  const shown = all ? sorted : sorted.slice(0, 6)
  const sum = reasons.reduce((s, r) => s + r.points, 0)
  const rest = score - sum
  const scale = Math.max(...sorted.map((r) => Math.abs(r.points)), 1)
  return (
    <section className="panel" aria-labelledby="why-h">
      <h2 id="why-h">Why this score</h2>
      <p className="panel-lede">
        The factors that moved risk most, in points. These factors, the smaller ones and the model's average risk
        add up to the score.
      </p>
      <ul className="reasons">
        {shown.map((r) => (
          <li key={r.feature} className="reason-row">
            <div>
              <div className="reason-label">{r.label}</div>
              <div className="reason-value">
                {typeof r.value === 'number' ? 'measured ' : ''}
                {formatValue(r.value)}
              </div>
            </div>
            <div className="reason-pts">
              <Move value={r.points} />
            </div>
            <div className="reason-bar" aria-hidden="true">
              <span
                className={r.points >= 0 ? 'bar-up' : 'bar-down'}
                style={{ width: `${(Math.abs(r.points) / scale) * 50}%` }}
              />
            </div>
          </li>
        ))}
      </ul>
      <div className="reason-sum">
        <span>
          These {reasons.length}: <strong>{signed(sum)}</strong>
        </span>
        <span>
          Baseline and smaller factors {fmtRisk(rest)} · score <strong>{fmtRisk(score)}</strong>
        </span>
      </div>
      {sorted.length > 6 && (
        <button type="button" className="btn btn-small" style={{ marginTop: 8 }} onClick={() => setAll(!all)}>
          {all ? 'Show top 6' : `Show all ${sorted.length}`}
        </button>
      )}
    </section>
  )
}

const formatValue = (v) => (typeof v === 'number' ? (Number.isInteger(v) ? v : v.toFixed(2)) : String(v ?? '–'))

function AlertsPanel({ alerts, onChange }) {
  return (
    <section className="panel" aria-labelledby="alerts-h">
      <h2 id="alerts-h">Alerts</h2>
      {alerts.length === 0 ? (
        <p className="muted">No alerts on this conversation. An alert opens when risk reaches the threshold.</p>
      ) : (
        alerts.map((a) => <AlertItem key={a.id} a={a} onChange={onChange} />)
      )}
    </section>
  )
}

export function AlertItem({ a, onChange }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [verdict, setVerdict] = useState(null)
  const act = async (fn) => {
    setBusy(true)
    setError(null)
    try {
      await fn()
      onChange?.()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="alert-item">
      <div>
        <strong>{priorityLabel(a.status)}</strong> · raised at risk <RiskFigure value={a.score} /> ·{' '}
        {new Date(a.created_at).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' })}
      </div>
      <div className="alert-actions">
        {a.status === 'open' && (
          <button type="button" className="btn btn-small btn-primary" disabled={busy} onClick={() => act(() => api.acknowledge(a.id))}>
            Acknowledge
          </button>
        )}
        {a.status !== 'resolved' && (
          <button type="button" className="btn btn-small" disabled={busy} onClick={() => act(() => api.resolve(a.id))}>
            Resolve
          </button>
        )}
        {verdict ? (
          <span className="feedback-done" role="status">
            Marked {verdict === 'correct' ? 'right' : 'a false alarm'}
          </span>
        ) : (
          <span className="feedback" role="group" aria-label="Was this alert right?">
            <span>Alert right?</span>
            {['correct', 'wrong'].map((v) => (
              <button
                key={v}
                type="button"
                className="link-btn"
                disabled={busy}
                onClick={() =>
                  act(async () => {
                    await api.feedback({ target_type: 'alert', alert_id: a.id, verdict: v })
                    setVerdict(v)
                  })
                }
              >
                {v === 'correct' ? 'Right' : 'False alarm'}
              </button>
            ))}
          </span>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  )
}
