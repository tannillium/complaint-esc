/* eslint-disable react-refresh/only-export-components */
// Live data for the whole dashboard.
//
// One WebSocket per tab. Every screen reads from this provider instead of
// opening its own socket, so the live table, the alert count in the rail and an
// open conversation all agree. Small events (a new risk score) patch the ticket
// list in place; structural ones (a ticket opened or closed, an alert changed)
// trigger one debounced refetch, so a burst of messages costs one request.

import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { api } from './api.js'

const LiveContext = createContext(null)
export const useLive = () => useContext(LiveContext)

function wsUrl() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${location.host}/ws`
}

export function LiveProvider({ children }) {
  const [tickets, setTickets] = useState(null) // null = first load not finished
  const [loadError, setLoadError] = useState(null)
  const [threshold, setThreshold] = useState(70)
  const [openAlerts, setOpenAlerts] = useState(0)
  const [connection, setConnection] = useState('connecting') // connecting | live | reconnecting
  const [updatedAt, setUpdatedAt] = useState(null)
  const [announcement, setAnnouncement] = useState('')
  const listeners = useRef(new Set())
  const refetchTimer = useRef(null)

  const refetch = useCallback(async () => {
    try {
      const [t, a] = await Promise.all([api.tickets(), api.alerts('open')])
      setTickets(t.tickets)
      setThreshold(t.threshold)
      setOpenAlerts(a.length)
      setLoadError(null)
      setUpdatedAt(new Date())
    } catch (e) {
      setLoadError(e.message)
    }
  }, [])

  const scheduleRefetch = useCallback(() => {
    clearTimeout(refetchTimer.current)
    refetchTimer.current = setTimeout(refetch, 400)
  }, [refetch])

  // Screens subscribe to raw events (e.g. the open conversation refetches itself).
  const subscribe = useCallback((fn) => {
    listeners.current.add(fn)
    return () => listeners.current.delete(fn)
  }, [])

  useEffect(() => {
    refetch()
  }, [refetch])

  useEffect(() => {
    let ws
    let retry = 0
    let closedByUs = false
    let timer

    const handle = (event) => {
      setUpdatedAt(new Date())
      if (event.type === 'risk_updated') {
        setTickets((rows) =>
          rows?.map((t) =>
            t.id === event.ticket_id
              ? {
                  ...t,
                  risk: event.score,
                  risk_at: event.at,
                  top_reasons: event.top_reasons,
                  sentiment_label: event.sentiment_label,
                  sentiment_score: event.sentiment_score,
                  last_message_at: event.at,
                  recent_scores: [...(t.recent_scores ?? []), event.score].slice(-12),
                }
              : t,
          ),
        )
      } else if (event.type === 'settings') {
        setThreshold(event.alert_threshold)
      } else {
        scheduleRefetch()
      }
      if (event.type === 'alert_created') {
        const a = event.alert
        setAnnouncement(`New alert: ticket ${a.ticket_id}, risk ${Number(a.score).toFixed(1)}.`)
      }
      listeners.current.forEach((fn) => fn(event))
    }

    const open = () => {
      ws = new WebSocket(wsUrl())
      ws.onopen = () => {
        // After a drop we may have missed events: resync once.
        if (retry > 0) refetch()
        retry = 0
        setConnection('live')
      }
      ws.onmessage = (m) => {
        try {
          handle(JSON.parse(m.data))
        } catch {
          /* ignore malformed frames */
        }
      }
      ws.onclose = () => {
        if (closedByUs) return
        setConnection('reconnecting')
        retry += 1
        timer = setTimeout(open, Math.min(1000 * 2 ** retry, 15000))
      }
    }
    open()
    return () => {
      closedByUs = true
      clearTimeout(timer)
      ws?.close()
    }
  }, [refetch, scheduleRefetch])

  const value = {
    tickets,
    loadError,
    threshold,
    setThreshold,
    openAlerts,
    connection,
    updatedAt,
    refetch,
    subscribe,
    announce: setAnnouncement,
  }
  return (
    <LiveContext.Provider value={value}>
      {children}
      {/* Screen readers hear new alerts without the page stealing focus. */}
      <div className="visually-hidden" role="status" aria-live="polite">
        {announcement}
      </div>
    </LiveContext.Provider>
  )
}

// Risk change on the latest customer message: last score minus the one before.
export function riskMove(t) {
  const s = t.recent_scores
  if (!s || s.length < 2) return null
  return s[s.length - 1] - s[s.length - 2]
}
