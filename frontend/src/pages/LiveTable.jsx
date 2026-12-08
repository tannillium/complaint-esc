import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { riskMove, useLive } from '../live.jsx'
import {
  ErrorNote,
  LiveStatus,
  Move,
  RiskFigure,
  RiskLine,
  Sentiment,
  fmtRisk,
  priorityLabel,
  shortTicket,
  signed,
  timeAgo,
} from '../ui.jsx'

const SORTS = {
  risk: (t) => t.risk ?? -1,
  move: (t) => riskMove(t) ?? -Infinity,
  last: (t) => (t.last_message_at ? new Date(t.last_message_at).getTime() : 0),
}

export default function LiveTable() {
  const { tickets, loadError, threshold, refetch } = useLive()
  const navigate = useNavigate()
  const [team, setTeam] = useState('')
  const [agent, setAgent] = useState('')
  const [query, setQuery] = useState('')
  const [alertsOnly, setAlertsOnly] = useState(false)
  const [sort, setSort] = useState({ key: 'risk', dir: 'desc' })

  const teams = useMemo(() => [...new Set((tickets ?? []).map((t) => t.team_name).filter(Boolean))].sort(), [tickets])
  const agents = useMemo(
    () =>
      [...new Set((tickets ?? []).filter((t) => !team || t.team_name === team).map((t) => t.agent_name).filter(Boolean))].sort(),
    [tickets, team],
  )

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase()
    const list = (tickets ?? []).filter(
      (t) =>
        (!team || t.team_name === team) &&
        (!agent || t.agent_name === agent) &&
        (!alertsOnly || t.open_alert_id) &&
        (!q ||
          [t.customer_name, t.external_id, t.product, t.issue_type].some((v) => v && String(v).toLowerCase().includes(q))),
    )
    const f = SORTS[sort.key]
    return list.sort((a, b) => (sort.dir === 'desc' ? f(b) - f(a) : f(a) - f(b)))
  }, [tickets, team, agent, query, alertsOnly, sort])

  // Movers: the biggest risk rises on each conversation's latest customer message.
  // Falls are good news and stay in the table; the strip is for what needs eyes.
  const movers = useMemo(
    () =>
      (tickets ?? [])
        .filter((t) => riskMove(t) > 0.5)
        .sort((a, b) => riskMove(b) - riskMove(a))
        .slice(0, 4),
    [tickets],
  )

  const total = tickets?.length ?? 0
  const over = (tickets ?? []).filter((t) => t.risk >= threshold).length
  const filtered = team || agent || query || alertsOnly

  const header = (key, label, cls) => {
    const active = sort.key === key
    return (
      <th className={cls} aria-sort={active ? (sort.dir === 'desc' ? 'descending' : 'ascending') : 'none'} scope="col">
        <button
          type="button"
          className="sort-btn"
          onClick={() => setSort({ key, dir: active && sort.dir === 'desc' ? 'asc' : 'desc' })}
        >
          {label}
          <span aria-hidden="true">{active ? (sort.dir === 'desc' ? '↓' : '↑') : ''}</span>
        </button>
      </th>
    )
  }

  return (
    <>
      <header className="page-head">
        <h1 tabIndex={-1}>Live conversations</h1>
        <div className="page-meta">
          <LiveStatus />
          <span>
            Alert at <strong>{fmtRisk(threshold)}</strong>
          </span>
        </div>
      </header>

      {loadError && !tickets && <ErrorNote message={loadError} onRetry={refetch} />}

      {movers.length > 0 && (
        <section className="movers-box" aria-labelledby="movers-h">
          <h2 id="movers-h" className="movers-h">
            Biggest rises on the latest message
          </h2>
          <ol className="movers">
            {movers.map((t) => (
              <li key={t.id} className="mover">
                <Link to={`/tickets/${t.id}`}>
                  <span className="mover-name">
                    {t.customer_name} · {t.product}
                  </span>
                  <span className="mover-why">{t.top_reasons?.[0]?.label ?? 'No reasons yet'}</span>
                  <RiskFigure value={t.risk} size="panel" threshold={threshold} />
                  <Move value={riskMove(t)} />
                </Link>
              </li>
            ))}
          </ol>
        </section>
      )}

      <div className="toolbar" role="search">
        <label className="field">
          Team
          <select value={team} onChange={(e) => (setTeam(e.target.value), setAgent(''))}>
            <option value="">All teams</option>
            {teams.map((t) => (
              <option key={t}>{t}</option>
            ))}
          </select>
        </label>
        <label className="field">
          Agent
          <select value={agent} onChange={(e) => setAgent(e.target.value)}>
            <option value="">All agents</option>
            {agents.map((a) => (
              <option key={a}>{a}</option>
            ))}
          </select>
        </label>
        <label className="field">
          Search
          <input
            type="search"
            placeholder="Customer, ticket, product"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
        <label className="field">
          Show
          <span className="segmented">
            <button type="button" aria-pressed={!alertsOnly} onClick={() => setAlertsOnly(false)}>
              All
            </button>
            <button type="button" aria-pressed={alertsOnly} onClick={() => setAlertsOnly(true)}>
              Open alerts
            </button>
          </span>
        </label>
        <span className="spacer" />
        <span className="muted" aria-live="polite">
          {filtered ? `${rows.length} of ${total} open` : `${total} open`} · {over} at or above {fmtRisk(threshold)}
        </span>
      </div>

      <div className="table-wrap">
        <table className="live-table">
          <caption className="visually-hidden">
            Open conversations ranked by escalation risk. Select a row to open the conversation.
          </caption>
          <thead>
            <tr>
              {header('risk', 'Risk', 'r')}
              {header('move', 'Move', 'r')}
              <th scope="col" className="col-optional">
                Today
              </th>
              <th scope="col">Customer</th>
              <th scope="col" className="col-wide">
                Issue
              </th>
              <th scope="col">Priority</th>
              <th scope="col">Agent</th>
              <th scope="col">Sentiment</th>
              <th scope="col">Top reason</th>
              {header('last', 'Last message')}
              <th scope="col">
                <span className="visually-hidden">Alert</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {tickets === null &&
              !loadError &&
              Array.from({ length: 8 }, (_, i) => (
                <tr key={i} className="skeleton-row" aria-hidden="true">
                  {Array.from({ length: 11 }, (_, j) => (
                    <td key={j}>
                      <div className="skeleton" />
                    </td>
                  ))}
                </tr>
              ))}
            {rows.map((t) => {
              const reason = t.top_reasons?.[0]
              return (
                <tr
                  key={t.id}
                  className={`clickable${t.risk >= threshold ? ' is-over' : ''}`}
                  onClick={(e) => {
                    if (e.target.closest('a,button')) return
                    navigate(`/tickets/${t.id}`)
                  }}
                >
                  <td className="r">
                    <RiskFigure value={t.risk} threshold={threshold} />
                  </td>
                  <td className="r">
                    <Move value={riskMove(t)} />
                  </td>
                  <td className="col-optional">
                    <RiskLine scores={t.recent_scores} threshold={threshold} />
                  </td>
                  <td>
                    <div className="cell-main">
                      <Link to={`/tickets/${t.id}`}>{t.customer_name}</Link>
                    </div>
                    <div className="cell-sub">
                      {shortTicket(t)} · {t.product}
                    </div>
                  </td>
                  <td className="col-wide">{t.issue_type}</td>
                  <td>{priorityLabel(t.priority)}</td>
                  <td title={t.team_name}>{t.agent_name ?? <span className="muted">Unassigned</span>}</td>
                  <td>
                    <Sentiment label={t.sentiment_label} score={t.sentiment_score} />
                  </td>
                  <td>
                    {reason ? (
                      <span className="reason" title={reason.label}>
                        <span className="reason-text">{reason.label}</span> <b>{signed(reason.points)}</b>
                      </span>
                    ) : (
                      <span className="muted">–</span>
                    )}
                  </td>
                  <td>{timeAgo(t.last_message_at)}</td>
                  <td>{t.open_alert_id && <Link to="/alerts" className="flag">Alert</Link>}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      {tickets && rows.length === 0 && (
        <div className="empty">
          {total === 0 ? (
            <>
              <h2>No open conversations</h2>
              <p>
                A conversation appears here when the chatbot sends a <code>ticket-created</code> webhook. It leaves
                when the chatbot sends <code>ticket-closed</code>.
              </p>
            </>
          ) : alertsOnly ? (
            <>
              <h2>No open alerts</h2>
              <p>
                An alert opens when a conversation's risk reaches {fmtRisk(threshold)}. The highest live risk is{' '}
                {fmtRisk(Math.max(...tickets.map((t) => t.risk ?? 0)))}.
              </p>
            </>
          ) : (
            <>
              <h2>Nothing matches these filters</h2>
              <p>
                <button
                  type="button"
                  className="btn"
                  onClick={() => (setTeam(''), setAgent(''), setQuery(''), setAlertsOnly(false))}
                >
                  Clear filters
                </button>
              </p>
            </>
          )}
        </div>
      )}
    </>
  )
}
