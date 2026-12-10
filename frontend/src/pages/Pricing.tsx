import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api } from '../api'
import type { Property, PropertyDetail, RatePlan, RateRule, RoomType, RuleKind } from '../types'

const WEEKDAYS = [
  { id: 1, label: 'Mon' },
  { id: 2, label: 'Tue' },
  { id: 3, label: 'Wed' },
  { id: 4, label: 'Thu' },
  { id: 5, label: 'Fri' },
  { id: 6, label: 'Sat' },
  { id: 7, label: 'Sun' },
]

function signedPct(n: number): string {
  const rounded = Math.round(n * 100) / 100
  return `${rounded > 0 ? '+' : ''}${rounded}%`
}

function describe(rule: RateRule, rooms: RoomType[]): string {
  const room = rule.room_type_id ? rooms.find((r) => r.id === rule.room_type_id)?.name : 'every room type'
  if (rule.kind === 'occupancy') {
    const cmp = rule.occupancy_direction === 'at_or_above' ? 'at or above' : 'at or below'
    return `${signedPct(rule.adjustment_pct)} when ${room} is ${cmp} ${rule.occupancy_threshold}% sold`
  }
  if (rule.kind === 'season') {
    return `${signedPct(rule.adjustment_pct)} from ${rule.start_date} to ${rule.end_date} · ${room}`
  }
  const days = (rule.weekdays ?? []).map((d) => WEEKDAYS.find((w) => w.id === d)?.label ?? d).join(', ')
  return `${signedPct(rule.adjustment_pct)} on ${days} · ${room}`
}

export function Pricing({ property }: { property: Property }) {
  const [detail, setDetail] = useState<PropertyDetail | null>(null)
  const [rules, setRules] = useState<RateRule[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const [d, r] = await Promise.all([
        api<PropertyDetail>(`/properties/${property.id}`),
        api<RateRule[]>(`/properties/${property.id}/rate-rules`),
      ])
      setDetail(d)
      setRules(r)
      setError(null)
    } catch (e) {
      setError((e as Error).message)
    }
  }, [property.id])

  useEffect(() => {
    void load()
  }, [load])

  return (
    <>
      <section className="card">
        <h2>Dynamic rate rules</h2>
        <p className="muted small">
          The Calendar price is your base. These rules stack on top of it (occupancy of each room
          type, seasons and weekends), then the floor and ceiling below keep the result in range.
          Channel markup and discount are applied after that, on Channels.
        </p>
        {error && <div className="banner error">{error}</div>}
        {!rules || !detail ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            {rules.length === 0 ? (
              <p className="muted">No rules yet. Add occupancy, season or weekend adjustments.</p>
            ) : (
              <ul className="rule-list">
                {rules.map((rule) => (
                  <RuleRow
                    key={rule.id}
                    propertyId={property.id}
                    rule={rule}
                    rooms={detail.room_types}
                    onChanged={load}
                  />
                ))}
              </ul>
            )}
            <AddRule propertyId={property.id} rooms={detail.room_types} onAdded={load} />
          </>
        )}
      </section>
      {detail && (
        <section className="card">
          <h2>Floor and ceiling per rate plan</h2>
          <p className="muted small">
            After the rules, the price cannot go below the floor or above the ceiling. Leave blank
            for no limit.
          </p>
          <LimitsTable
            propertyId={property.id}
            currency={property.currency}
            roomTypes={detail.room_types}
            ratePlans={detail.rate_plans}
            onSaved={load}
          />
        </section>
      )}
    </>
  )
}

function RuleRow({
  propertyId,
  rule,
  rooms,
  onChanged,
}: {
  propertyId: string
  rule: RateRule
  rooms: RoomType[]
  onChanged: () => void
}) {
  const [error, setError] = useState<string | null>(null)
  const act = async (method: string, body?: unknown) => {
    setError(null)
    try {
      await api(`/properties/${propertyId}/rate-rules/${rule.id}`, { method, body })
      onChanged()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <li className={rule.active ? '' : 'muted'}>
      <div>
        <strong>{rule.name}</strong>
        <div className="muted small">{describe(rule, rooms)}</div>
        {error && <p className="error-text small">{error}</p>}
      </div>
      <div className="actions">
        <button type="button" className="btn ghost" onClick={() => act('PATCH', { active: !rule.active })}>
          {rule.active ? 'Pause' : 'Resume'}
        </button>
        <button type="button" className="btn ghost danger" onClick={() => act('DELETE')}>
          Delete
        </button>
      </div>
    </li>
  )
}

function AddRule({
  propertyId,
  rooms,
  onAdded,
}: {
  propertyId: string
  rooms: RoomType[]
  onAdded: () => void
}) {
  const [kind, setKind] = useState<RuleKind>('weekend')
  const [name, setName] = useState('Weekend')
  const [pct, setPct] = useState('15')
  const [roomTypeId, setRoomTypeId] = useState('')
  const [threshold, setThreshold] = useState('70')
  const [direction, setDirection] = useState<'at_or_above' | 'at_or_below'>('at_or_above')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [days, setDays] = useState<number[]>([5, 6])
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const pickKind = (next: RuleKind) => {
    setKind(next)
    if (next === 'weekend') setName('Weekend')
    if (next === 'occupancy') setName('Busy nights')
    if (next === 'season') setName('Peak season')
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const adjustment = Number(pct)
    if (!name.trim()) return setError('Give this rule a name.')
    if (!Number.isFinite(adjustment) || adjustment < -90 || adjustment > 200)
      return setError('The adjustment must be between −90% and +200%.')
    setBusy(true)
    setError(null)
    const body: Record<string, unknown> = {
      name: name.trim(),
      kind,
      adjustment_pct: adjustment,
      room_type_id: roomTypeId || null,
    }
    if (kind === 'occupancy') {
      body.occupancy_threshold = Number(threshold)
      body.occupancy_direction = direction
    }
    if (kind === 'season') {
      body.start_date = start
      body.end_date = end
    }
    if (kind === 'weekend') body.weekdays = days
    try {
      await api(`/properties/${propertyId}/rate-rules`, { method: 'POST', body })
      onAdded()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="stack panel" onSubmit={submit}>
      <h3>Add a rule</h3>
      <div className="fields">
        <label>
          Type
          <select value={kind} onChange={(e) => pickKind(e.target.value as RuleKind)}>
            <option value="weekend">Weekends / weekdays</option>
            <option value="occupancy">Occupancy threshold</option>
            <option value="season">Season (date range)</option>
          </select>
        </label>
        <label className="grow">
          Name
          <input value={name} maxLength={100} onChange={(e) => setName(e.target.value)} />
        </label>
        <label>
          Adjustment (%)
          <input type="number" step="any" min={-90} max={200} value={pct} onChange={(e) => setPct(e.target.value)} />
        </label>
        <label>
          Applies to
          <select value={roomTypeId} onChange={(e) => setRoomTypeId(e.target.value)}>
            <option value="">Every room type</option>
            {rooms.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      {kind === 'occupancy' && (
        <div className="fields">
          <label>
            When occupancy is
            <select
              value={direction}
              onChange={(e) => setDirection(e.target.value as 'at_or_above' | 'at_or_below')}
            >
              <option value="at_or_above">at or above</option>
              <option value="at_or_below">at or below</option>
            </select>
          </label>
          <label>
            % of rooms sold
            <input
              type="number"
              min={0}
              max={100}
              value={threshold}
              onChange={(e) => setThreshold(e.target.value)}
            />
          </label>
        </div>
      )}
      {kind === 'season' && (
        <div className="fields">
          <label>
            From
            <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label>
            To
            <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <p className="muted small">Repeats every year (including ranges that wrap New Year).</p>
        </div>
      )}
      {kind === 'weekend' && (
        <fieldset className="weekday-picks">
          <legend className="small muted">Days</legend>
          {WEEKDAYS.map((w) => (
            <label key={w.id} className="inline">
              <input
                type="checkbox"
                checked={days.includes(w.id)}
                onChange={() =>
                  setDays((current) =>
                    current.includes(w.id) ? current.filter((d) => d !== w.id) : [...current, w.id],
                  )
                }
              />
              {w.label}
            </label>
          ))}
        </fieldset>
      )}
      {error && <p className="error-text">{error}</p>}
      <button type="submit" className="btn" disabled={busy}>
        {busy ? 'Adding…' : 'Add rule'}
      </button>
    </form>
  )
}

function LimitsTable({
  propertyId,
  currency,
  roomTypes,
  ratePlans,
  onSaved,
}: {
  propertyId: string
  currency: string
  roomTypes: RoomType[]
  ratePlans: RatePlan[]
  onSaved: () => void
}) {
  const [draft, setDraft] = useState<Record<string, { min: string; max: string }>>({})
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    setDraft(
      Object.fromEntries(
        ratePlans.map((p) => [
          p.id,
          { min: p.min_price == null ? '' : String(p.min_price), max: p.max_price == null ? '' : String(p.max_price) },
        ]),
      ),
    )
  }, [ratePlans])

  const save = async () => {
    setBusy(true)
    setError(null)
    setSaved(null)
    try {
      for (const p of ratePlans) {
        const row = draft[p.id] ?? { min: '', max: '' }
        const min = row.min === '' ? undefined : Number(row.min)
        const max = row.max === '' ? undefined : Number(row.max)
        if (min !== undefined && !(min > 0)) return setError(`Floor for ${p.name} must be above 0.`)
        if (max !== undefined && !(max > 0)) return setError(`Ceiling for ${p.name} must be above 0.`)
        if (min !== undefined && max !== undefined && min > max)
          return setError(`Floor for ${p.name} cannot be above its ceiling.`)
        const same =
          (p.min_price == null ? '' : String(p.min_price)) === row.min &&
          (p.max_price == null ? '' : String(p.max_price)) === row.max
        if (same) continue
        await api(`/properties/${propertyId}/rate-plans/${p.id}`, {
          method: 'PATCH',
          body: { min_price: min, max_price: max },
        })
      }
      setSaved('Saved. Updated nights are being sent to your channels.')
      onSaved()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <table className="plan-table">
        <thead>
          <tr>
            <th scope="col">Rate plan</th>
            <th scope="col">Floor ({currency})</th>
            <th scope="col">Ceiling ({currency})</th>
          </tr>
        </thead>
        <tbody>
          {ratePlans.map((p) => {
            const room = roomTypes.find((r) => r.id === p.room_type_id)?.name
            const row = draft[p.id] ?? { min: '', max: '' }
            return (
              <tr key={p.id}>
                <th scope="row">
                  {p.name}
                  <div className="muted small">{room}</div>
                </th>
                <td>
                  <input
                    type="number"
                    min={1}
                    aria-label={`${p.name} floor`}
                    value={row.min}
                    placeholder="none"
                    onChange={(e) => setDraft((d) => ({ ...d, [p.id]: { ...row, min: e.target.value } }))}
                  />
                </td>
                <td>
                  <input
                    type="number"
                    min={1}
                    aria-label={`${p.name} ceiling`}
                    value={row.max}
                    placeholder="none"
                    onChange={(e) => setDraft((d) => ({ ...d, [p.id]: { ...row, max: e.target.value } }))}
                  />
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {error && <p className="error-text">{error}</p>}
      {saved && <p className="ok-text">{saved}</p>}
      <button type="button" className="btn" onClick={() => void save()} disabled={busy}>
        {busy ? 'Saving…' : 'Save limits'}
      </button>
    </>
  )
}
