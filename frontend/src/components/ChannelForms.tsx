import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { api } from '../api'
import { MEAL_PLANS, mealNote, money } from '../format'
import type { Catalog, Connection, Connector, FieldSpec, Property, PropertyDetail } from '../types'

let connectorsCache: Promise<Connector[]> | null = null

function loadConnectors(): Promise<Connector[]> {
  connectorsCache ??= api<Connector[]>('/connectors').catch((e) => {
    connectorsCache = null
    throw e
  })
  return connectorsCache
}

function useConnectors() {
  const [connectors, setConnectors] = useState<Connector[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    loadConnectors()
      .then(setConnectors)
      .catch((e) => setError((e as Error).message))
  }, [])
  return { connectors, error }
}

function FieldInputs({
  fields,
  values,
  onChange,
  keepBlank,
}: {
  fields: FieldSpec[]
  values: Record<string, string>
  onChange: (key: string, value: string) => void
  keepBlank?: boolean
}) {
  return (
    <>
      {fields.map((f) => (
        <label key={f.key} className="grow">
          {f.label}
          <input
            type={f.secret ? 'password' : 'text'}
            value={values[f.key] ?? ''}
            autoComplete="off"
            placeholder={keepBlank && f.secret ? 'Leave blank to keep the current value' : undefined}
            onChange={(e) => onChange(f.key, e.target.value)}
          />
        </label>
      ))}
    </>
  )
}

function RulesInputs({
  markup,
  discount,
  buffer,
  sample,
  currency,
  setMarkup,
  setDiscount,
  setBuffer,
  setSample,
}: {
  markup: string
  discount: string
  buffer: string
  sample: string
  currency: string
  setMarkup: (v: string) => void
  setDiscount: (v: string) => void
  setBuffer: (v: string) => void
  setSample: (v: string) => void
}) {
  const hotel = Number(sample)
  const extra = Number(markup) / 100
  const off = Number(discount) / 100
  const inHand = Number.isFinite(hotel) && Number.isFinite(extra) ? hotel * (1 + extra) : NaN
  const advertised = Number.isFinite(inHand) && off < 1 ? inHand / (1 - off) : NaN

  const setInHand = (raw: string) => {
    if (!Number.isFinite(hotel) || hotel <= 0) return
    const value = Number(raw)
    if (!Number.isFinite(value)) return
    setMarkup(String(Math.round((value / hotel - 1) * 10000) / 100))
  }
  const setAdvertised = (raw: string) => {
    const value = Number(raw)
    if (!Number.isFinite(value) || value <= 0 || !Number.isFinite(inHand) || inHand <= 0) return
    setDiscount(String(Math.round((1 - inHand / value) * 10000) / 100))
  }

  return (
    <>
      <label>
        Price markup (%)
        <input type="number" min={-50} max={200} step="any" value={markup} onChange={(e) => setMarkup(e.target.value)} />
      </label>
      <label>
        Shown discount (%)
        <input
          type="number"
          min={0}
          max={99}
          step="any"
          value={discount}
          onChange={(e) => setDiscount(e.target.value)}
        />
      </label>
      <label>
        Rooms to hold back
        <input type="number" min={0} max={100} value={buffer} onChange={(e) => setBuffer(e.target.value)} />
      </label>
      <div className="full stack">
        <p className="muted small">
          Change the discount or the in-hand amount; the listed OTA rate is calculated so guests
          still pay what you keep after the discount. Markup is extra on top of the hotel price
          (after dynamic rules).
        </p>
        <div className="fields">
          <label>
            Example hotel price ({currency})
            <input type="number" min={1} value={sample} onChange={(e) => setSample(e.target.value)} />
          </label>
          <label>
            In hand ({currency})
            <input
              type="number"
              min={1}
              value={Number.isFinite(inHand) ? String(Math.round(inHand * 100) / 100) : ''}
              onChange={(e) => setInHand(e.target.value)}
            />
          </label>
          <label>
            Listed on the OTA ({currency})
            <input
              type="number"
              min={1}
              value={Number.isFinite(advertised) ? String(Math.round(advertised * 100) / 100) : ''}
              onChange={(e) => setAdvertised(e.target.value)}
            />
          </label>
        </div>
        {Number.isFinite(advertised) && Number.isFinite(inHand) && off > 0 && (
          <p className="muted small">
            Guests see {money(advertised, currency)} with {Number(discount)}% off, pay{' '}
            {money(inHand, currency)}. You keep {money(inHand, currency)}.
          </p>
        )}
      </div>
    </>
  )
}

function rulesError(markup: string, discount: string, buffer: string): string | null {
  const m = Number(markup)
  const d = Number(discount)
  const b = Number(buffer)
  if (!Number.isFinite(m) || m < -50 || m > 200) return 'Markup must be between -50% and 200%.'
  if (!Number.isFinite(d) || d < 0 || d >= 100) return 'Discount must be from 0% up to (not including) 100%.'
  if (!Number.isInteger(b) || b < 0 || b > 100) return 'Rooms to hold back must be a whole number from 0 to 100.'
  return null
}

export function ConnectChannelForm({
  property,
  onConnected,
  onCancel,
}: {
  property: Property
  onConnected: (connection: Connection) => void
  onCancel: () => void
}) {
  const { connectors, error: loadError } = useConnectors()
  const [connectorId, setConnectorId] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [hotelId, setHotelId] = useState('')
  const [credentials, setCredentials] = useState<Record<string, string>>({})
  const [settings, setSettings] = useState<Record<string, string>>({})
  const [markup, setMarkup] = useState('0')
  const [discount, setDiscount] = useState('0')
  const [buffer, setBuffer] = useState('0')
  const [sample, setSample] = useState('5000')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const connector = connectors?.find((c) => c.id === connectorId) ?? null

  useEffect(() => {
    if (connectors?.length === 1 && !connectorId) {
      setConnectorId(connectors[0].id)
      setDisplayName(connectors[0].name)
    }
  }, [connectors, connectorId])

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!connector) return setError('Choose an OTA.')
    if (!displayName.trim()) return setError('Enter a name for this channel.')
    if (!hotelId.trim()) return setError(`Enter the hotel ID ${connector.name} gave you.`)
    const missing = [...connector.auth_fields.filter((f) => !credentials[f.key]), ...connector.settings_fields.filter((f) => !settings[f.key])]
    if (missing.length) return setError(`Fill in: ${missing.map((f) => f.label).join(', ')}.`)
    const rules = rulesError(markup, discount, buffer)
    if (rules) return setError(rules)

    setBusy(true)
    setError(null)
    try {
      onConnected(
        await api<Connection>(`/properties/${property.id}/connections`, {
          method: 'POST',
          body: {
            connector_id: connector.id,
            display_name: displayName.trim(),
            external_hotel_id: hotelId.trim(),
            credentials,
            settings,
            markup_pct: Number(markup),
            discount_pct: Number(discount),
            availability_buffer: Number(buffer),
          },
        }),
      )
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="stack panel" onSubmit={submit}>
      <h3>Connect a channel</h3>
      {loadError && <p className="error-text">{loadError}</p>}
      <div className="fields">
        <label>
          OTA
          <select
            value={connectorId}
            onChange={(e) => {
              const next = connectors?.find((c) => c.id === e.target.value)
              setConnectorId(e.target.value)
              setCredentials({})
              setSettings({})
              if (next) setDisplayName(next.name)
            }}
          >
            <option value="">Choose…</option>
            {connectors?.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {c.status !== 'ga' ? ` (${c.status})` : ''}
              </option>
            ))}
          </select>
        </label>
        <label className="grow">
          Name shown in this app
          <input type="text" value={displayName} maxLength={200} onChange={(e) => setDisplayName(e.target.value)} />
        </label>
        <label className="grow">
          Hotel ID on the OTA
          <input type="text" value={hotelId} maxLength={128} onChange={(e) => setHotelId(e.target.value)} />
        </label>
      </div>
      {connector && (
        <>
          {connector.description && <p className="muted small">{connector.description}</p>}
          <div className="fields">
            <FieldInputs
              fields={connector.auth_fields}
              values={credentials}
              onChange={(k, v) => setCredentials((c) => ({ ...c, [k]: v }))}
            />
            <FieldInputs
              fields={connector.settings_fields}
              values={settings}
              onChange={(k, v) => setSettings((s) => ({ ...s, [k]: v }))}
            />
          </div>
          <div className="fields">
            <RulesInputs
              markup={markup}
              discount={discount}
              buffer={buffer}
              sample={sample}
              currency={property.currency}
              setMarkup={setMarkup}
              setDiscount={setDiscount}
              setBuffer={setBuffer}
              setSample={setSample}
            />
          </div>
          <p className="muted small">
            The credentials are checked with the OTA before saving and stored encrypted. Held-back
            rooms are never offered on this OTA.
          </p>
        </>
      )}
      {error && <p className="error-text">{error}</p>}
      <div className="actions">
        <button type="submit" className="btn" disabled={busy || !connector}>
          {busy ? 'Checking credentials…' : 'Connect'}
        </button>
        <button type="button" className="btn ghost" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}

export function ConnectionSettingsForm({
  connection,
  currency,
  onSaved,
  onCancel,
}: {
  connection: Connection
  currency: string
  onSaved: () => void
  onCancel: () => void
}) {
  const { connectors, error: loadError } = useConnectors()
  const connector = connectors?.find((c) => c.id === connection.connector_id) ?? null
  const [displayName, setDisplayName] = useState(connection.display_name)
  const [markup, setMarkup] = useState(String(connection.markup_pct))
  const [discount, setDiscount] = useState(String(connection.discount_pct))
  const [buffer, setBuffer] = useState(String(connection.availability_buffer))
  const [sample, setSample] = useState('5000')
  const [credentials, setCredentials] = useState<Record<string, string>>({})
  const [settings, setSettings] = useState<Record<string, string>>(connection.settings)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!displayName.trim()) return setError('Enter a name for this channel.')
    const rules = rulesError(markup, discount, buffer)
    if (rules) return setError(rules)
    const changedCredentials = Object.fromEntries(Object.entries(credentials).filter(([, v]) => v))
    const settingsChanged = Object.entries(settings).some(([k, v]) => connection.settings[k] !== v)

    setBusy(true)
    setError(null)
    try {
      await api(`/connections/${connection.id}`, {
        method: 'PATCH',
        body: {
          display_name: displayName.trim(),
          markup_pct: Number(markup),
          discount_pct: Number(discount),
          availability_buffer: Number(buffer),
          ...(Object.keys(changedCredentials).length ? { credentials: changedCredentials } : {}),
          ...(settingsChanged ? { settings } : {}),
        },
      })
      onSaved()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="stack panel" onSubmit={submit}>
      <h3>Channel settings</h3>
      {loadError && <p className="error-text">{loadError}</p>}
      <div className="fields">
        <label className="grow">
          Name shown in this app
          <input type="text" value={displayName} maxLength={200} onChange={(e) => setDisplayName(e.target.value)} />
        </label>
        <RulesInputs
          markup={markup}
          discount={discount}
          buffer={buffer}
          sample={sample}
          currency={currency}
          setMarkup={setMarkup}
          setDiscount={setDiscount}
          setBuffer={setBuffer}
          setSample={setSample}
        />
      </div>
      {connector && (
        <div className="fields">
          <FieldInputs
            fields={connector.auth_fields}
            values={credentials}
            onChange={(k, v) => setCredentials((c) => ({ ...c, [k]: v }))}
            keepBlank
          />
          <FieldInputs
            fields={connector.settings_fields}
            values={settings}
            onChange={(k, v) => setSettings((s) => ({ ...s, [k]: v }))}
          />
        </div>
      )}
      <p className="muted small">
        New credentials are checked with the OTA before they're saved. Changing markup or held-back
        rooms re-sends every date.
      </p>
      {error && <p className="error-text">{error}</p>}
      <div className="actions">
        <button type="submit" className="btn" disabled={busy}>
          {busy ? 'Saving…' : 'Save'}
        </button>
        <button type="button" className="btn ghost" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  )
}

const NOT_SENT = ''

export function MappingEditor({
  property,
  connection,
  onSaved,
  onCancel,
}: {
  property: Property
  connection: Connection
  onSaved: () => void
  onCancel: () => void
}) {
  const [detail, setDetail] = useState<PropertyDetail | null>(null)
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [choice, setChoice] = useState<Record<string, string>>({})
  const [suggested, setSuggested] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    Promise.all([
      api<PropertyDetail>(`/properties/${property.id}`),
      api<Catalog>(`/connections/${connection.id}/catalog`),
    ])
      .then(([d, c]) => {
        if (cancelled) return
        setDetail(d)
        setCatalog(c)
        const initial: Record<string, string> = {}
        for (const m of connection.mappings) initial[m.rate_plan_id] = `${m.ext_room_code}|${m.ext_rate_code}`
        const taken = new Set(Object.values(initial))
        let filled = 0
        for (const s of c.suggestions) {
          const target = `${s.ext_room_code}|${s.ext_rate_code}`
          if (initial[s.rate_plan_id] || taken.has(target)) continue
          initial[s.rate_plan_id] = target
          taken.add(target)
          filled += 1
        }
        setSuggested(filled)
        setChoice(initial)
      })
      .catch((e) => !cancelled && setError((e as Error).message))
    return () => {
      cancelled = true
    }
    // Load once per opening; later polling updates to `connection` must not reset the form.
  }, [property.id, connection.id])

  const options = useMemo(
    () =>
      (catalog?.rooms ?? []).flatMap((room) =>
        room.rates.map((rate) => ({
          value: `${room.code}|${rate.code}`,
          label: `${room.name} · ${rate.name} (${room.code}/${rate.code})`,
          meal: rate.meal_plan,
        })),
      ),
    [catalog],
  )

  const problem = useMemo(() => {
    if (!detail) return null
    const byTarget = new Map<string, string>()
    const roomOwner = new Map<string, string>()
    for (const plan of detail.rate_plans) {
      const target = choice[plan.id]
      if (!target) continue
      const other = byTarget.get(target)
      if (other) return `${other} and ${plan.name} point at the same OTA room and rate. Pick a different one for one of them.`
      byTarget.set(target, plan.name)
      const room = target.split('|')[0]
      const owner = roomOwner.get(room)
      if (owner && owner !== plan.room_type_id)
        return `OTA room ${room} is used by two of your room types. Each OTA room can only get availability from one room type.`
      roomOwner.set(room, plan.room_type_id)
    }
    return null
  }, [choice, detail])

  const save = async () => {
    if (problem) return setError(problem)
    setBusy(true)
    setError(null)
    try {
      const mappings = Object.entries(choice)
        .filter(([, v]) => v)
        .map(([rate_plan_id, v]) => {
          const [ext_room_code, ext_rate_code] = v.split('|')
          return { rate_plan_id, ext_room_code, ext_rate_code }
        })
      await api(`/connections/${connection.id}/mappings`, { method: 'PUT', body: { mappings } })
      onSaved()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="stack panel">
      <h3>Room mapping for {connection.display_name}</h3>
      <p className="muted small">
        Match each of your rate plans to the room and rate it is listed as on {connection.connector_name}.
        Saving sends all dates for the mapped rooms.
      </p>
      {error && <p className="error-text">{error}</p>}
      {!detail || !catalog ? (
        !error && <p className="muted">Loading rooms from {connection.connector_name}…</p>
      ) : detail.rate_plans.length === 0 ? (
        <p className="muted">This hotel has no rate plans yet. Add them under Hotel setup first.</p>
      ) : (
        <>
          {suggested > 0 && (
            <p className="ok-text small">
              We've pre-filled the closest match for {suggested === 1 ? '1 rate plan' : `${suggested} rate plans`} that
              {suggested === 1 ? " isn't" : " aren't"} mapped yet, by name and meals. Check before saving.
            </p>
          )}
          <table className="plan-table mapping-table">
            <thead>
              <tr>
                <th scope="col">Your rate plan</th>
                <th scope="col">On {connection.connector_name}</th>
              </tr>
            </thead>
            {detail.room_types.map((rt) => (
              <tbody key={rt.id}>
                {detail.rate_plans
                  .filter((p) => p.room_type_id === rt.id)
                  .map((plan) => {
                    const otaMeal = options.find((o) => o.value === choice[plan.id])?.meal
                    return (
                    <tr key={plan.id}>
                      <th scope="row">
                        {rt.name} · {plan.name}
                        {mealNote(plan.name, plan.meal_plan) && (
                          <div className="muted small">{mealNote(plan.name, plan.meal_plan)}</div>
                        )}
                      </th>
                      <td>
                        <select
                          aria-label={`${rt.name} ${plan.name} on ${connection.connector_name}`}
                          value={choice[plan.id] ?? NOT_SENT}
                          onChange={(e) => {
                            setChoice((c) => ({ ...c, [plan.id]: e.target.value }))
                            setError(null)
                          }}
                        >
                          <option value={NOT_SENT}>Not sold on this OTA</option>
                          {options.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                        {otaMeal && otaMeal !== plan.meal_plan && (
                          <p className="error-text small">
                            Meals don't match: this OTA rate is "{MEAL_PLANS[otaMeal]}", yours is "
                            {MEAL_PLANS[plan.meal_plan]}". Guests would get different meals than they
                            paid for.
                          </p>
                        )}
                      </td>
                    </tr>
                    )
                  })}
              </tbody>
            ))}
          </table>
          {problem && <p className="error-text small">{problem}</p>}
        </>
      )}
      <div className="actions">
        <button type="button" className="btn" onClick={save} disabled={busy || !detail || !catalog || Boolean(problem)}>
          {busy ? 'Saving…' : 'Save mapping'}
        </button>
        <button type="button" className="btn ghost" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  )
}
