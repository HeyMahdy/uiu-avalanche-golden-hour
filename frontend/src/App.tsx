import { useCallback, useEffect, useState } from 'react'
import { Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { ACCESS_CHANGED, ApiError, call } from './api'
import { Activity, Banks, Costs, Failures } from './pages/Admin'
import { Documents, Freezes, Notices } from './pages/Bank'
import { Case } from './pages/Case'
import { Cases } from './pages/Cases'
import { SignIn, SignUp, Waiting } from './pages/Entry'
import { Logs } from './pages/Logs'
import type { Me } from './types'

const ADMIN_PAGES = [['/activity', 'Activity'], ['/banks', 'Banks'], ['/cases', 'Cases'], ['/failures', 'Failures'], ['/costs', 'LLM cost'], ['/logs', 'Logs']]
const BANK_PAGES = [['/cases', 'Cases'], ['/freezes', 'Freezes'], ['/notices', 'Notices'], ['/documents', 'Documents']]

/** Which pages exist depends on who is signed in. What they may show is decided by the server alone. */
export function App() {
  const [me, setMe] = useState<Me | null>() // undefined while we do not know yet
  const [problem, setProblem] = useState('')

  const askWho = useCallback(async () => {
    try {
      setMe(await call<Me>('/me'))
      setProblem('')
    } catch (error) {
      if ((error as ApiError).status === 401) setMe(null)
      else setProblem((error as Error).message)
    }
  }, [])

  useEffect(() => {
    askWho()
    window.addEventListener(ACCESS_CHANGED, askWho)
    return () => window.removeEventListener(ACCESS_CHANGED, askWho)
  }, [askWho])

  const isWaiting = me?.role === 'OFFICER' && me.bank?.access !== 'APPROVED'
  // An officer's page opens after the approval and closes on a suspension, even if it reads nothing else meanwhile.
  const mustAskAgain = me?.role === 'OFFICER' || (me === undefined && problem !== '')
  useEffect(() => {
    if (!mustAskAgain) return
    const timer = window.setInterval(askWho, 4000)
    return () => window.clearInterval(timer)
  }, [mustAskAgain, askWho])

  async function leave() {
    await call('/sign-out', 'POST').catch(() => undefined)
    setMe(null)
  }

  if (me === undefined) return <p className="empty">{problem || 'Loading…'}</p>
  if (me === null) {
    return (
      <Routes>
        <Route path="/sign-up" element={<SignUp onEnter={setMe} />} />
        <Route path="*" element={<SignIn onEnter={setMe} />} />
      </Routes>
    )
  }
  if (isWaiting) return <Waiting me={me} onLeave={leave} />

  const isAdmin = me.role === 'ADMIN'
  const pages = isAdmin ? ADMIN_PAGES : BANK_PAGES
  const source = isAdmin ? '/admin' : '/bank'
  return (
    <div className="shell">
      <aside>
        <p className="brand">Golden Hour</p>
        <p className="who">{isAdmin ? 'Admin panel' : me.bank?.name}</p>
        <nav>
          {pages.map(([path, name]) => (
            <NavLink key={path} to={path}>
              {name}
            </NavLink>
          ))}
        </nav>
        <div className="leave">
          <span>{me.name}</span>
          <button type="button" className="plain" onClick={leave}>
            Sign out
          </button>
        </div>
      </aside>
      <Routes>
        <Route path="/cases" element={<Cases key={source} source={source} />} />
        <Route path="/cases/:id" element={<Case source={source} />} />
        {isAdmin ? (
          <>
            <Route path="/activity" element={<Activity />} />
            <Route path="/banks" element={<Banks />} />
            <Route path="/failures" element={<Failures />} />
            <Route path="/costs" element={<Costs />} />
            <Route path="/logs" element={<Logs />} />
          </>
        ) : (
          <>
            <Route path="/freezes" element={<Freezes />} />
            <Route path="/notices" element={<Notices />} />
            <Route path="/documents" element={<Documents />} />
          </>
        )}
        <Route path="*" element={<Navigate to={pages[0][0]} replace />} />
      </Routes>
    </div>
  )
}
