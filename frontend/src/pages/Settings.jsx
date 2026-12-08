import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { useLive } from '../live.jsx'
import { ErrorNote, fmtRisk } from '../ui.jsx'

const pct = (v) => `${Math.round(Number(v) * 100)}%`

export default function Settings() {
  const { threshold, setThreshold } = useLive()
  const [value, setValue] = useState(threshold)
  const [state, setState] = useState('idle') // idle | saving | saved
  const [error, setError] = useState(null)
  const [report, setReport] = useState(null)

  useEffect(() => setValue(threshold), [threshold])
  useEffect(() => {
    api.modelReport().then(setReport).catch(() => setReport(false))
  }, [])

  const dirty = Number(value) !== Number(threshold)
  const valid = value !== '' && Number(value) >= 0 && Number(value) <= 100

  const save = async (e) => {
    e.preventDefault()
    if (!valid) return
    setState('saving')
    setError(null)
    try {
      const r = await api.setThreshold(Number(value))
      setThreshold(r.alert_threshold)
      setState('saved')
    } catch (err) {
      setError(err.message)
      setState('idle')
    }
  }

  return (
    <>
      <header className="page-head">
        <h1 tabIndex={-1}>Alert threshold</h1>
        <div className="page-meta">
          <span>
            Current <strong>{fmtRisk(threshold)}</strong>
          </span>
        </div>
      </header>

      <section className="section" aria-labelledby="thr-h">
        <h2 id="thr-h">Raise an alert when risk reaches</h2>
        <form onSubmit={save}>
          <div className="threshold-row">
            <div className="range">
              <input
                type="range"
                min="0"
                max="100"
                step="1"
                value={valid ? value : threshold}
                aria-label="Alert threshold"
                onChange={(e) => (setValue(e.target.value), setState('idle'))}
              />
              {report && (
                <div className="range-ticks" aria-hidden="true">
                  {Object.keys(report.thresholds).map((t) => (
                    <span key={t} style={{ left: `${t}%` }}>
                      {t}
                    </span>
                  ))}
                </div>
              )}
            </div>
            <label>
              <span className="visually-hidden">Alert threshold, 0 to 100</span>
              <input
                type="number"
                min="0"
                max="100"
                step="1"
                value={value}
                aria-invalid={!valid}
                onChange={(e) => (setValue(e.target.value), setState('idle'))}
              />
            </label>
            <button type="submit" className="btn btn-primary" disabled={!dirty || !valid || state === 'saving'}>
              {state === 'saving' ? 'Saving…' : 'Save threshold'}
            </button>
            {state === 'saved' && (
              <span className="saved" role="status">
                Saved. The new threshold applies from the next customer message.
              </span>
            )}
          </div>
          {!valid && <p role="alert">Enter a whole number from 0 to 100.</p>}
          {error && <ErrorNote message={error} />}
        </form>
        <div className="prose">
          <p>
            Risk is calibrated. A score of 70 means about a 70% chance that the conversation escalates. A new
            threshold does not re-check conversations already scored. It applies from the next customer message.
          </p>
        </div>
      </section>

      <section className="section" aria-labelledby="trade-h">
        <h2 id="trade-h">What each threshold catches</h2>
        {report === null && <div className="skeleton" style={{ height: 120 }} />}
        {report === false && <p className="muted">The model report isn't available. Train the model to create it.</p>}
        {report && (
          <>
            <div className="table-wrap" style={{ maxWidth: 760 }}>
              <table>
                <caption className="visually-hidden">Measured on held-out test tickets</caption>
                <thead>
                  <tr>
                    <th scope="col">Threshold</th>
                    <th scope="col" className="r">
                      Escalations caught
                    </th>
                    <th scope="col" className="r">
                      Warned before escalation
                    </th>
                    <th scope="col" className="r">
                      False alarms on calm tickets
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(report.thresholds).map(([t, r]) => (
                    <tr key={t} className={Number(t) === Number(threshold) ? 'is-current' : undefined}>
                      <td>
                        {t}
                        {Number(t) === Number(threshold) && <span className="muted"> · current</span>}
                      </td>
                      <td className="r">{pct(r.escalations_caught)}</td>
                      <td className="r">{pct(r.escalations_warned_early)}</td>
                      <td className="r">{pct(r.calm_tickets_falsely_alerted)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="prose" style={{ marginTop: 12 }}>
              <p>
                Measured on {report.tickets.toLocaleString()} held-out test tickets. All training data is synthetic, so
                these figures describe the simulator, not a real support team.
              </p>
              <p>
                The sentiment model sometimes labels angry text in capitals as positive. Mark those messages Wrong in
                a conversation. ComplaintEsc saves each correction for fine-tuning.
              </p>
            </div>
          </>
        )}
      </section>
    </>
  )
}
