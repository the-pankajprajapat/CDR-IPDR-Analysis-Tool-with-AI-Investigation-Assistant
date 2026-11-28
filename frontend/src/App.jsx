import React, { useEffect, useState } from 'react'
import { api, getToken, setToken, setUnauthorizedHandler } from './api.js'
import { ToastProvider, Loading } from './components/ui.jsx'
import Login from './pages/Login.jsx'
import Cases from './pages/Cases.jsx'
import Workspace from './pages/Workspace.jsx'

export default function App() {
  const [user, setUser] = useState(null)
  const [checking, setChecking] = useState(true)
  const [caseId, setCaseId] = useState(() => Number(new URLSearchParams(location.hash.slice(1)).get('case')) || null)

  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null))
    if (!getToken()) { setChecking(false); return }
    api.get('/api/auth/me').then(setUser).catch(() => setToken(null)).finally(() => setChecking(false))
  }, [])

  useEffect(() => { location.hash = caseId ? `case=${caseId}` : '' }, [caseId])

  const logout = async () => {
    try { await api.post('/api/auth/logout') } catch { /* ignore */ }
    setToken(null); setUser(null); setCaseId(null)
  }

  if (checking) return <Loading />
  return (
    <ToastProvider>
      {!user ? <Login onLogin={(u) => setUser(u)} />
        : caseId ? <Workspace user={user} caseId={caseId} onExit={() => setCaseId(null)} onLogout={logout} />
          : <Cases user={user} onOpen={setCaseId} onLogout={logout} />}
    </ToastProvider>
  )
}
