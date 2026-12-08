import { useEffect } from 'react'
import { NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { useLive } from './live.jsx'
import LiveTable from './pages/LiveTable.jsx'
import Conversation from './pages/Conversation.jsx'
import Trends from './pages/Trends.jsx'
import Alerts from './pages/Alerts.jsx'
import Settings from './pages/Settings.jsx'
import Chat from './pages/Chat.jsx'

const TITLES = { '/': 'Live conversations', '/alerts': 'Alerts', '/trends': 'Trends', '/settings': 'Alert threshold', '/chat': 'Test chat' }

export default function App() {
  const { openAlerts, updatedAt } = useLive()
  const { pathname } = useLocation()

  // Each screen gets its own tab title, and focus moves to the new page's heading
  // so keyboard and screen-reader users land on the content after navigating.
  useEffect(() => {
    const base = TITLES[pathname] ?? 'Conversation'
    document.title = `${base} · ComplaintEsc`
    document.querySelector('main h1')?.focus({ preventScroll: false })
  }, [pathname])

  return (
    <>
      <a className="skip" href="#main">
        Skip to content
      </a>
      <div className="shell">
        <nav className="rail" aria-label="Main">
          <div className="brand">
            <div className="brand-name">ComplaintEsc</div>
            <div className="brand-date">
              {updatedAt?.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}
            </div>
          </div>
          <NavLink to="/" end className={({ isActive }) => (isActive || pathname.startsWith('/tickets/') ? 'active' : undefined)}>
            <span className="nav-label">Live</span>
          </NavLink>
          <NavLink to="/alerts">
            <span className="nav-label">Alerts</span>
            {openAlerts > 0 && (
              <span className="count" aria-label={`${openAlerts} open`}>
                {openAlerts}
              </span>
            )}
          </NavLink>
          <NavLink to="/trends">
            <span className="nav-label">Trends</span>
          </NavLink>
          <NavLink to="/settings">
            <span className="nav-label">Threshold</span>
          </NavLink>
          <NavLink to="/chat" className={({ isActive }) => `nav-tool${isActive ? ' active' : ''}`}>
            <span className="nav-label">Test chat</span>
          </NavLink>
          <p className="rail-foot">
            <strong>Synthetic data.</strong> Risk is the calibrated percent chance that a conversation escalates.
          </p>
        </nav>
        <main id="main">
          <Routes>
            <Route path="/" element={<LiveTable />} />
            <Route path="/tickets/:id" element={<Conversation />} />
            <Route path="/trends" element={<Trends />} />
            <Route path="/alerts" element={<Alerts />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/chat" element={<Chat />} />
            <Route
              path="*"
              element={
                <div className="empty">
                  <h1 tabIndex={-1}>Page not found</h1>
                  <p>
                    <NavLink to="/">Back to live conversations</NavLink>
                  </p>
                </div>
              }
            />
          </Routes>
        </main>
      </div>
    </>
  )
}
