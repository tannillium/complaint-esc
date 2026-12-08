import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api.js'
import { useLive } from '../live.jsx'
import { ErrorNote, Move, RiskFigure, RiskLine, clock, fmtRisk } from '../ui.jsx'
import { Reasons } from './Conversation.jsx'

// Test chat: you play the customer, a simulated agent answers, and every message goes
// through the real webhooks, exactly as a company's chatbot would send it. The quote
// beside the chat is the same score the supervisor sees on the Live page.

const PRODUCTS = ['iPhone', 'Sony PlayStation', 'Dyson Vacuum Cleaner', 'Samsung Soundbar', 'Lenovo ThinkPad', 'Nest Thermostat', 'Amazon Echo', 'Garmin Forerunner']
// Issue type -> the team that handles it, the same routing as scripts/generate_synthetic.py.
const ISSUES = {
  'Technical issue': 'Technical Support',
  'Refund request': 'Billing & Payments',
  'Billing inquiry': 'Billing & Payments',
  'Cancellation request': 'Customer Retention',
  'Product inquiry': 'Product Advice',
}
const PRIORITIES = ['low', 'medium', 'high', 'critical']

// Agent lines from simulator/text.py, so the agent sounds like the training data.
const AGENT_REPLY = [
  'Thanks for the details. Could you try restarting the {product} and let me know?',
  'I understand, sorry for the trouble. Let me check your account.',
  'Could you share the order number so I can look into this?',
  "I'm sorry about that. Please try updating to the latest software version.",
  "Thanks for your patience. I'm checking this with our technical team.",
  'I see the issue. Could you try resetting the settings to default?',
  'Apologies for the delay. Can you confirm which model of {product} you have?',
  "I understand how frustrating this is. Let's try one more thing.",
  "I've looked into it. This might need a replacement part.",
  'Thanks for waiting. Could you send a photo or screenshot of the problem?',
]
const AGENT_ESCALATE = [
  "I understand. I'm escalating this to my supervisor now.",
  "I'm sorry. I'm passing this to a senior team member right away.",
]
const AGENT_NAME = 'Ines P.'
const WANTS_MANAGER = /\b(manager|supervisor|someone in charge|escalate|higher up)\b/i

// Pick a line this agent hasn't used yet in the conversation, like the simulator does.
const pick = (list, used) => {
  const fresh = list.filter((l) => !used.has(l))
  const pool = fresh.length ? fresh : list
  const line = pool[Math.floor(Math.random() * pool.length)]
  used.add(line)
  return line
}

export default function Chat() {
  const { subscribe, threshold } = useLive()
  const [setup, setSetup] = useState({ name: 'Alex Rivera', product: PRODUCTS[0], issue: 'Technical issue', priority: 'medium' })
  const [ticket, setTicket] = useState(null) // { ext, id }
  const [ended, setEnded] = useState(false)
  const [log, setLog] = useState([])
  const [detail, setDetail] = useState(null)
  const [draft, setDraft] = useState('')
  const [agentTyping, setAgentTyping] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const msgNo = useRef(0)
  const typingSince = useRef(null)
  const pageOpens = useRef(1)
  const logEnd = useRef(null)
  const replyTimer = useRef(null)
  const usedLines = useRef(new Set())

  const fail = (e) => {
    const m = e.message ?? String(e)
    setError(
      /401|403|secret/i.test(m)
        ? "The API refused the webhook secret. Test chat only works under npm run dev, which adds the secret from .env."
        : m,
    )
  }

  const load = useCallback(() => {
    if (ticket) api.ticket(ticket.id).then(setDetail).catch(() => {})
  }, [ticket])

  // Scores arrive over the WebSocket a moment after each customer message.
  useEffect(
    () =>
      subscribe((e) => {
        if (ticket && (e.ticket_id ?? e.alert?.ticket_id) === ticket.id) load()
      }),
    [subscribe, ticket, load],
  )

  // Coming back to the tab counts as reopening the chat: page opens are a model feature.
  useEffect(() => {
    const onVis = () => document.visibilityState === 'visible' && (pageOpens.current += 1)
    document.addEventListener('visibilitychange', onVis)
    return () => document.removeEventListener('visibilitychange', onVis)
  }, [])

  // A block body: scrollIntoView returns a Promise in current browsers, and an effect
  // must return nothing or a cleanup function.
  useEffect(() => {
    logEnd.current?.scrollIntoView({ block: 'nearest' })
  }, [log, agentTyping])
  useEffect(() => () => clearTimeout(replyTimer.current), [])

  const agent = { id: 'chat-agent', name: AGENT_NAME, team: ISSUES[setup.issue] }

  const start = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    const ext = `chat-${Date.now()}`
    try {
      const r = await api.ticketCreated({
        ticket_id: ext,
        customer: { id: `${ext}-customer`, name: setup.name.trim() || 'Test customer' },
        agent,
        product: setup.product,
        issue_type: setup.issue,
        subject: setup.issue,
        priority: setup.priority,
        channel: 'chat',
        created_at: new Date().toISOString(),
      })
      msgNo.current = 0
      usedLines.current = new Set()
      pageOpens.current = 1
      setLog([])
      setDetail(null)
      setEnded(false)
      setTicket({ ext, id: r.ticket_id })
    } catch (err) {
      fail(err)
    } finally {
      setBusy(false)
    }
  }

  const sendAs = async (sender, text, extra = {}) => {
    msgNo.current += 1
    const at = new Date()
    await api.messageReceived({
      ticket_id: ticket.ext,
      message_id: `${ticket.ext}-m${msgNo.current}`,
      sender,
      text,
      sent_at: at.toISOString(),
      ...extra,
    })
    setLog((l) => [...l, { key: msgNo.current, sender, text, at }])
  }

  const send = async (e) => {
    e?.preventDefault()
    const text = draft.trim()
    if (!text || busy || ended) return
    setBusy(true)
    setError(null)
    const typed = typingSince.current ? Date.now() - typingSince.current : 2000
    try {
      await sendAs('customer', text, { typing_duration_ms: Math.max(300, typed), page_open_count: pageOpens.current })
      setDraft('')
      typingSince.current = null
      // The agent answers a few seconds later. A slow reply is itself a risk factor.
      clearTimeout(replyTimer.current)
      setAgentTyping(true)
      const reply = (WANTS_MANAGER.test(text) ? pick(AGENT_ESCALATE, usedLines.current) : pick(AGENT_REPLY, usedLines.current)).replace('{product}', setup.product)
      replyTimer.current = setTimeout(async () => {
        try {
          await sendAs('agent', reply, { agent })
        } catch (err) {
          fail(err)
        } finally {
          setAgentTyping(false)
        }
      }, 2500 + Math.random() * 2500)
    } catch (err) {
      fail(err)
    } finally {
      setBusy(false)
    }
  }

  const end = async () => {
    clearTimeout(replyTimer.current)
    setAgentTyping(false)
    try {
      await api.ticketClosed({ ticket_id: ticket.ext, status: 'resolved' })
      setEnded(true)
      load()
    } catch (err) {
      fail(err)
    }
  }

  // The k-th customer message in the log matches the k-th score in the risk history.
  const history = detail?.risk_history ?? []
  const customerKeys = log.filter((m) => m.sender === 'customer').map((m) => m.key)
  const rows = log.map((m) => {
    const k = customerKeys.indexOf(m.key)
    const h = history[k]
    if (k < 0) return m
    return { ...m, score: h ? Number(h.score) : null, move: h && k > 0 ? Number(h.score) - Number(history[k - 1].score) : null }
  })
  const scores = history.map((h) => Number(h.score))
  const latest = scores.at(-1) ?? null
  const move = scores.length > 1 ? scores.at(-1) - scores.at(-2) : null
  const alerts = detail?.alerts ?? []
  const waiting = log.filter((m) => m.sender === 'customer').length > scores.length

  return (
    <>
      <header className="page-head">
        <h1 tabIndex={-1}>Test chat</h1>
        <div className="page-meta">
          <span>
            You write as the customer. Each message goes through the chatbot webhooks and is scored like a real one.
          </span>
        </div>
      </header>

      {error && <ErrorNote message={error} />}

      {!ticket ? (
        <form className="chat-setup" onSubmit={start}>
          <label className="field">
            Customer
            <input type="text" value={setup.name} onChange={(e) => setSetup({ ...setup, name: e.target.value })} />
          </label>
          <label className="field">
            Product
            <select value={setup.product} onChange={(e) => setSetup({ ...setup, product: e.target.value })}>
              {PRODUCTS.map((p) => (
                <option key={p}>{p}</option>
              ))}
            </select>
          </label>
          <label className="field">
            Issue
            <select value={setup.issue} onChange={(e) => setSetup({ ...setup, issue: e.target.value })}>
              {Object.keys(ISSUES).map((i) => (
                <option key={i}>{i}</option>
              ))}
            </select>
          </label>
          <label className="field">
            Priority
            <select value={setup.priority} onChange={(e) => setSetup({ ...setup, priority: e.target.value })}>
              {PRIORITIES.map((p) => (
                <option key={p} value={p}>
                  {p[0].toUpperCase() + p.slice(1)}
                </option>
              ))}
            </select>
          </label>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? 'Opening…' : 'Start conversation'}
          </button>
        </form>
      ) : (
        <div className="chat-grid">
          <section className="chat" aria-labelledby="chat-h">
            <div className="chat-bar">
              <h2 id="chat-h">
                {setup.name} · {setup.product}
              </h2>
              <span className="muted">
                {setup.issue} · {AGENT_NAME}, {ISSUES[setup.issue]}
              </span>
            </div>

            <ol className="messages chat-log" aria-live="polite">
              {rows.length === 0 && (
                <li className="chat-empty muted">Write the customer's first message below to start the conversation.</li>
              )}
              {rows.map((m) => (
                <li key={m.key} className={`msg msg-${m.sender}`}>
                  <div className="msg-time">{clock(m.at.toISOString())}</div>
                  <div>
                    <div className="msg-who">{m.sender === 'customer' ? 'Customer' : `Agent · ${AGENT_NAME}`}</div>
                    <p className="msg-text">{m.text}</p>
                    {m.sender === 'customer' && (
                      <div className="msg-stats">
                        {m.score == null ? (
                          <span>Scoring…</span>
                        ) : (
                          <span>
                            Risk <RiskFigure value={m.score} threshold={threshold} /> <Move value={m.move} />
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                </li>
              ))}
              {agentTyping && <li className="chat-typing muted">{AGENT_NAME} is replying…</li>}
              <li ref={logEnd} aria-hidden="true" />
            </ol>

            {ended ? (
              <div className="chat-ended">
                <p>
                  The conversation is closed.{' '}
                  <Link to={`/tickets/${ticket.id}`}>Open its full page</Link>
                </p>
                <button type="button" className="btn" onClick={() => setTicket(null)}>
                  Start another
                </button>
              </div>
            ) : (
              <form className="composer" onSubmit={send}>
                <label className="visually-hidden" htmlFor="composer-text">
                  Message as the customer
                </label>
                <textarea
                  id="composer-text"
                  rows={2}
                  value={draft}
                  placeholder="Type as the customer. Enter sends, Shift+Enter adds a line."
                  onChange={(e) => {
                    if (!typingSince.current) typingSince.current = Date.now()
                    setDraft(e.target.value)
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) send(e)
                  }}
                />
                <div className="composer-actions">
                  <button type="submit" className="btn btn-primary" disabled={busy || !draft.trim()}>
                    Send
                  </button>
                  <button type="button" className="link-btn" onClick={end}>
                    End conversation
                  </button>
                </div>
              </form>
            )}
          </section>

          <aside>
            <section className="panel chat-quote" aria-labelledby="quote-h">
              <h2 id="quote-h" className="visually-hidden">
                Risk now
              </h2>
              <div className="quote-line">
                {latest == null ? (
                  <span className="risk-figure risk-headline muted">–</span>
                ) : (
                  <RiskFigure value={latest} size="headline" threshold={threshold} />
                )}
                <Move value={move} size="headline" />
              </div>
              <RiskLine scores={scores} threshold={threshold} width={320} height={44} />
              <p className="quote-sub">
                {waiting ? 'Scoring the latest message… · ' : ''}
                {scores.length ? `peak ${fmtRisk(Math.max(...scores))} · ` : ''}alert at {fmtRisk(threshold)}
              </p>
              {alerts.length > 0 && (
                <p className="chat-alert" role="status">
                  Alert raised at {fmtRisk(alerts[0].score)}. <Link to="/alerts">See it on the Alerts page</Link>
                </p>
              )}
            </section>

            {detail?.latest_reasons?.length ? (
              <Reasons reasons={detail.latest_reasons} score={latest} />
            ) : null}

            <section className="panel" aria-labelledby="try-h">
              <h2 id="try-h">What moves risk</h2>
              <ul className="try-list">
                <li>Asking for a manager or supervisor</li>
                <li>Insults or swearing</li>
                <li>Writing in capitals, with extra !!!</li>
                <li>Threats: a bad review, a chargeback, cancelling</li>
                <li>Getting angrier from one message to the next</li>
                <li>Typing fast, or leaving the tab and coming back</li>
              </ul>
            </section>
          </aside>
        </div>
      )}
    </>
  )
}
