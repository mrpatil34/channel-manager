import { useCallback, useEffect, useState } from 'react'
import { api, setCsrfToken } from './api'
import { AlertsBanner } from './components/AlertsBanner'
import { SyncPanel } from './components/SyncPanel'
import { Calendar } from './pages/Calendar'
import { Channels } from './pages/Channels'
import { Login } from './pages/Login'
import { Reservations } from './pages/Reservations'
import type { Me, Property } from './types'

type Tab = 'calendar' | 'reservations' | 'channels'

const TABS: { id: Tab; label: string }[] = [
  { id: 'calendar', label: 'Calendar' },
  { id: 'reservations', label: 'Reservations' },
  { id: 'channels', label: 'Channels' },
]

export default function App() {
  const [me, setMe] = useState<Me | null>(null)
  const [checking, setChecking] = useState(true)

  useEffect(() => {
    api<Me>('/auth/me')
      .then((m) => {
        setCsrfToken(m.csrf_token)
        setMe(m)
      })
      .catch(() => setMe(null))
      .finally(() => setChecking(false))
  }, [])

  const onLogin = (m: Me) => {
    setCsrfToken(m.csrf_token)
    setMe(m)
  }

  const onLogout = async () => {
    await api('/auth/logout', { method: 'POST' }).catch(() => undefined)
    setCsrfToken(null)
    setMe(null)
  }

  if (checking) return <div className="center muted">Loading…</div>
  if (!me) return <Login onLogin={onLogin} />
  return <Shell me={me} onLogout={onLogout} />
}

function Shell({ me, onLogout }: { me: Me; onLogout: () => void }) {
  const [properties, setProperties] = useState<Property[] | null>(null)
  const [propertyId, setPropertyId] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('calendar')
  const [loadError, setLoadError] = useState<string | null>(null)

  const loadProperties = useCallback(async () => {
    try {
      const list = await api<Property[]>('/properties')
      setProperties(list)
      setPropertyId((current) => current ?? list[0]?.id ?? null)
    } catch (e) {
      setLoadError((e as Error).message)
    }
  }, [])

  useEffect(() => {
    void loadProperties()
  }, [loadProperties])

  const property = properties?.find((p) => p.id === propertyId) ?? null

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden="true">S</span>
          <div>
            <div className="brand-name">StayLink</div>
            {properties && properties.length > 1 ? (
              <select
                aria-label="Property"
                value={propertyId ?? ''}
                onChange={(e) => setPropertyId(e.target.value)}
              >
                {properties.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            ) : (
              <div className="muted small">{property?.name ?? ' '}</div>
            )}
          </div>
        </div>
        <nav className="tabs" role="tablist" aria-label="Sections">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              onClick={() => setTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </nav>
        <div className="user">
          <span className="muted small">{me.user.email}</span>
          <button type="button" className="btn ghost" onClick={onLogout}>
            Sign out
          </button>
        </div>
      </header>

      <main className="content">
        {loadError && <div className="banner error">{loadError}</div>}
        {properties && properties.length === 0 && (
          <div className="card">No properties yet. Create one through the API to get started.</div>
        )}
        {property && (
          <>
            <AlertsBanner propertyId={property.id} />
            {tab === 'calendar' && <Calendar property={property} />}
            {tab === 'reservations' && <Reservations property={property} />}
            {tab === 'channels' && <Channels property={property} />}
            <SyncPanel propertyId={property.id} />
          </>
        )}
      </main>
    </div>
  )
}
