import { useCallback, useEffect, useState } from 'react'
import { api, setCsrfToken } from './api'
import { AlertsBanner } from './components/AlertsBanner'
import { SyncPanel } from './components/SyncPanel'
import { Calendar } from './pages/Calendar'
import { Channels } from './pages/Channels'
import { AddHotel } from './pages/AddHotel'
import { Login } from './pages/Login'
import { Reservations } from './pages/Reservations'
import { Pricing } from './pages/Pricing'
import { Setup } from './pages/Setup'
import type { Me, Property } from './types'

type Tab = 'calendar' | 'reservations' | 'channels' | 'pricing' | 'setup'

const TABS: { id: Tab; label: string }[] = [
  { id: 'calendar', label: 'Calendar' },
  { id: 'reservations', label: 'Reservations' },
  { id: 'channels', label: 'Channels' },
  { id: 'pricing', label: 'Pricing' },
  { id: 'setup', label: 'Hotel setup' },
]

const WRITE_ROLES = ['owner', 'manager']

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
  const [adding, setAdding] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const writableOrg = me.organizations.find((o) => WRITE_ROLES.includes(o.role)) ?? null

  const loadProperties = useCallback(async (select?: string) => {
    try {
      const list = await api<Property[]>('/properties')
      setProperties(list)
      setPropertyId((current) => {
        const wanted = select ?? current
        return list.some((p) => p.id === wanted) ? (wanted as string) : (list[0]?.id ?? null)
      })
      setLoadError(null)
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
          {writableOrg && !adding && (
            <button type="button" className="btn ghost small" onClick={() => setAdding(true)}>
              + Add hotel
            </button>
          )}
        </div>
        {!adding && property && (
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
        )}
        <div className="user">
          <span className="muted small">{me.user.email}</span>
          <button type="button" className="btn ghost" onClick={onLogout}>
            Sign out
          </button>
        </div>
      </header>

      <main className="content">
        {loadError && <div className="banner error">{loadError}</div>}
        {adding && writableOrg ? (
          <AddHotel
            organizationId={writableOrg.id}
            onCreated={(p) => void loadProperties(p.id)}
            onCancel={() => setAdding(false)}
            onFinish={() => {
              setAdding(false)
              setTab('calendar')
              void loadProperties()
            }}
          />
        ) : (
          <>
            {properties && properties.length === 0 && (
              <section className="card">
                <h2>Welcome</h2>
                <p className="muted">Add your first hotel: its rooms, rates, and the OTAs it's listed on.</p>
                {writableOrg ? (
                  <div>
                    <button type="button" className="btn" onClick={() => setAdding(true)}>
                      Add a hotel
                    </button>
                  </div>
                ) : (
                  <p className="muted small">Ask an owner or manager of your organization to add one.</p>
                )}
              </section>
            )}
            {property && (
              <>
                <AlertsBanner propertyId={property.id} />
                {tab === 'calendar' && <Calendar property={property} />}
                {tab === 'reservations' && <Reservations property={property} />}
                {tab === 'channels' && <Channels property={property} />}
                {tab === 'pricing' && <Pricing property={property} />}
                {tab === 'setup' && (
                  <Setup
                    property={property}
                    onPropertyChanged={() => void loadProperties()}
                    onDeleted={() => {
                      setTab('calendar')
                      void loadProperties()
                    }}
                  />
                )}
                {tab !== 'setup' && <SyncPanel propertyId={property.id} />}
              </>
            )}
          </>
        )}
      </main>
    </div>
  )
}
