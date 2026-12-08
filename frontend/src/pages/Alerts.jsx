import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api.js'
import { useLive } from '../live.jsx'
import { ErrorNote, RiskFigure, fmtRisk, priorityLabel, shortTicket, timeAgo } from '../ui.jsx'

const TABS = [
  ['open', 'Open'],
  ['acknowledged', 'Acknowledged'],
  ['resolved', 'Resolved'],
  ['all', 'All'],
]

export default function Alerts() {
  const { subscribe, threshold, tickets, refetch: refetchLive } = useLive()
  const [status, setStatus] = useState('open')
  const [alerts, setAlerts] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(null)

  const load = useCallback(() => {
    api
      .alerts(status)
      .then((a) => (setAlerts(a), setError(null)))
      .catch((e) => setError(e.message))
  }, [status])

  useEffect(() => {
    setAlerts(null)
    load()
  }, [load])
  useEffect(() => subscribe((e) => e.type.startsWith('alert_') && load()), [subscribe, load])

  const act = async (id, fn) => {
    setBusy(id)
    try {
      await fn(id)
      load()
      refetchLive()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(null)
    }
  }

  const highest = tickets?.length ? Math.max(...tickets.map((t) => t.risk ?? 0)) : null

  return (
    <>
      <header className="page-head">
        <h1 tabIndex={-1}>Alerts</h1>
        <div className="page-meta">
          <span>
            An alert opens when a conversation's risk reaches <strong>{fmtRisk(threshold)}</strong>.
          </span>
          <Link to="/settings">Change threshold</Link>
        </div>
      </header>

      <div className="toolbar">
        <span className="segmented" role="group" aria-label="Alert status">
          {TABS.map(([v, label]) => (
            <button key={v} type="button" aria-pressed={status === v} onClick={() => setStatus(v)}>
              {label}
            </button>
          ))}
        </span>
      </div>

      {error && <ErrorNote message={error} onRetry={load} />}

      {alerts && alerts.length === 0 && (
        <div className="empty">
          <h2>{status === 'open' ? 'No open alerts' : `No ${status === 'all' ? '' : status + ' '}alerts`}</h2>
          {status === 'open' && (
            <p>
              Nothing has crossed {fmtRisk(threshold)} yet.
              {highest != null && <> The highest live risk is {fmtRisk(highest)}.</>} New alerts appear here
              without a reload, and the Alerts count in the menu updates with them.
            </p>
          )}
          {status === 'acknowledged' && <p>An alert moves here when someone acknowledges it.</p>}
          {status === 'resolved' && (
            <p>An alert moves here when someone resolves it, or when the chatbot closes its conversation.</p>
          )}
          {status === 'all' && <p>No conversation has reached {fmtRisk(threshold)} yet.</p>}
        </div>
      )}

      {(alerts === null || alerts.length > 0) && (
        <div className="table-wrap">
          <table>
            <caption className="visually-hidden">Alerts, newest first</caption>
            <thead>
              <tr>
                <th scope="col">Raised</th>
                <th scope="col">Customer</th>
                <th scope="col" className="r">
                  At alert
                </th>
                <th scope="col" className="r">
                  Risk now
                </th>
                <th scope="col">Agent</th>
                <th scope="col">Status</th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {alerts === null &&
                Array.from({ length: 4 }, (_, i) => (
                  <tr key={i} className="skeleton-row" aria-hidden="true">
                    {Array.from({ length: 7 }, (_, j) => (
                      <td key={j}>
                        <div className="skeleton" />
                      </td>
                    ))}
                  </tr>
                ))}
              {alerts?.map((a) => (
                <tr key={a.id}>
                  <td>
                    {timeAgo(a.created_at)}
                    <div className="cell-sub">
                      {new Date(a.created_at).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' })}
                    </div>
                  </td>
                  <td>
                    <div className="cell-main">
                      <Link to={`/tickets/${a.ticket_id}`}>{a.customer_name}</Link>
                    </div>
                    <div className="cell-sub">
                      {shortTicket({ external_id: a.ticket_external_id, id: a.ticket_id })} · {a.issue_type}
                    </div>
                  </td>
                  <td className="r">
                    <RiskFigure value={a.score} />
                  </td>
                  <td className="r">
                    <RiskFigure value={a.current_risk} threshold={threshold} />
                  </td>
                  <td>{a.agent_name ?? <span className="muted">Unassigned</span>}</td>
                  <td>{priorityLabel(a.status)}</td>
                  <td>
                    <span className="alert-actions">
                      {a.status === 'open' && (
                        <button
                          type="button"
                          className="btn btn-small btn-primary"
                          disabled={busy === a.id}
                          onClick={() => act(a.id, api.acknowledge)}
                        >
                          Acknowledge
                        </button>
                      )}
                      {a.status !== 'resolved' && (
                        <button
                          type="button"
                          className="btn btn-small"
                          disabled={busy === a.id}
                          onClick={() => act(a.id, api.resolve)}
                        >
                          Resolve
                        </button>
                      )}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
