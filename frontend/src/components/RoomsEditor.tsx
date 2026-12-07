import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api } from '../api'
import { toCode } from '../format'
import type { Property, PropertyDetail, RatePlan, RoomType } from '../types'

/** Lists, adds, edits and deletes a hotel's room types and their rate plans. */
export function RoomsEditor({
  property,
  onChange,
}: {
  property: Property
  onChange?: (detail: PropertyDetail) => void
}) {
  const [detail, setDetail] = useState<PropertyDetail | null>(null)
  const [error, setError] = useState<string | null>(null)

  const reload = useCallback(async () => {
    try {
      const d = await api<PropertyDetail>(`/properties/${property.id}`)
      setDetail(d)
      onChange?.(d)
    } catch (e) {
      setError((e as Error).message)
    }
  }, [property.id, onChange])

  useEffect(() => {
    void reload()
  }, [reload])

  if (!detail) return error ? <div className="banner error">{error}</div> : <p className="muted">Loading…</p>

  return (
    <div className="stack">
      {error && <div className="banner error">{error}</div>}
      {detail.room_types.length === 0 && (
        <p className="muted">
          No rooms yet. Add each kind of room you sell (for example "Deluxe King" with 10 rooms),
          together with its first rate plan.
        </p>
      )}
      {detail.room_types.map((rt) => (
        <RoomTypeBlock
          key={rt.id}
          property={property}
          roomType={rt}
          plans={detail.rate_plans.filter((p) => p.room_type_id === rt.id)}
          onChanged={reload}
        />
      ))}
      <AddRoomType property={property} existing={detail.room_types} onAdded={reload} />
    </div>
  )
}

function RoomTypeBlock({
  property,
  roomType,
  plans,
  onChanged,
}: {
  property: Property
  roomType: RoomType
  plans: RatePlan[]
  onChanged: () => Promise<void>
}) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(roomType.name)
  const [units, setUnits] = useState(String(roomType.total_units))
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const base = `/properties/${property.id}/room-types/${roomType.id}`

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await action()
      await onChanged()
      return true
    } catch (e) {
      setError((e as Error).message)
      return false
    } finally {
      setBusy(false)
    }
  }

  const save = async (e: FormEvent) => {
    e.preventDefault()
    const n = Number(units)
    if (!name.trim()) return setError('Enter a room name.')
    if (!Number.isInteger(n) || n < 1 || n > 2000) return setError('Rooms must be a whole number from 1 to 2000.')
    const ok = await run(() =>
      api(base, { method: 'PATCH', body: { name: name.trim(), total_units: n } }),
    )
    if (ok) setEditing(false)
  }

  const remove = () => {
    if (!window.confirm(`Delete ${roomType.name} and its rate plans? Its availability and prices are deleted too.`))
      return
    void run(() => api(base, { method: 'DELETE' }))
  }

  return (
    <div className="room-block">
      {editing ? (
        <form className="fields" onSubmit={save}>
          <label className="grow">
            Room name
            <input type="text" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
          </label>
          <label>
            Number of rooms
            <input type="number" min={1} max={2000} value={units} onChange={(e) => setUnits(e.target.value)} />
          </label>
          <div className="actions end">
            <button type="submit" className="btn" disabled={busy}>
              Save
            </button>
            <button
              type="button"
              className="btn ghost"
              onClick={() => {
                setEditing(false)
                setName(roomType.name)
                setUnits(String(roomType.total_units))
                setError(null)
              }}
            >
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <div className="room-head">
          <div>
            <strong>{roomType.name}</strong>{' '}
            <span className="muted small">
              · {roomType.total_units} room{roomType.total_units === 1 ? '' : 's'} · code {roomType.code}
            </span>
          </div>
          <div className="actions">
            <button type="button" className="btn ghost small" onClick={() => setEditing(true)}>
              Edit
            </button>
            <button type="button" className="btn ghost small danger-text" onClick={remove} disabled={busy}>
              Delete
            </button>
          </div>
        </div>
      )}
      {editing && (
        <p className="muted small">
          Changing the number of rooms updates "Rooms to sell" on future days that still match the
          old number, and sends the change to your channels.
        </p>
      )}
      {error && <p className="error-text small">{error}</p>}

      <ul className="plan-list">
        {plans.map((p) => (
          <RatePlanRow key={p.id} property={property} plan={p} onChanged={onChanged} />
        ))}
      </ul>
      {plans.length === 0 && (
        <p className="error-text small">No rate plans: this room can't be sold until you add one.</p>
      )}
      <AddRatePlan property={property} roomType={roomType} onAdded={onChanged} />
    </div>
  )
}

function RatePlanRow({
  property,
  plan,
  onChanged,
}: {
  property: Property
  plan: RatePlan
  onChanged: () => Promise<void>
}) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(plan.name)
  const [error, setError] = useState<string | null>(null)
  const url = `/properties/${property.id}/rate-plans/${plan.id}`

  const save = async (e: FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return setError('Enter a name.')
    try {
      await api(url, { method: 'PATCH', body: { name: name.trim() } })
      setEditing(false)
      setError(null)
      await onChanged()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const remove = async () => {
    if (!window.confirm(`Delete the rate plan ${plan.name} and its prices?`)) return
    try {
      await api(url, { method: 'DELETE' })
      await onChanged()
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <li>
      {editing ? (
        <form className="inline-form" onSubmit={save}>
          <input
            type="text"
            aria-label="Rate plan name"
            value={name}
            maxLength={200}
            onChange={(e) => setName(e.target.value)}
            autoFocus
          />
          <button type="submit" className="btn small">
            Save
          </button>
          <button
            type="button"
            className="btn ghost small"
            onClick={() => {
              setEditing(false)
              setName(plan.name)
              setError(null)
            }}
          >
            Cancel
          </button>
        </form>
      ) : (
        <>
          <span>
            {plan.name} <span className="muted small">· code {plan.code}</span>
          </span>
          <span className="actions">
            <button type="button" className="btn ghost small" onClick={() => setEditing(true)}>
              Rename
            </button>
            <button type="button" className="btn ghost small danger-text" onClick={remove}>
              Delete
            </button>
          </span>
        </>
      )}
      {error && <p className="error-text small full">{error}</p>}
    </li>
  )
}

function AddRatePlan({
  property,
  roomType,
  onAdded,
}: {
  property: Property
  roomType: RoomType
  onAdded: () => Promise<void>
}) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [price, setPrice] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const amount = Number(price)
    if (!name.trim()) return setError('Enter a name, e.g. Non-refundable.')
    if (!(amount > 0)) return setError('Enter a price above 0.')
    setBusy(true)
    setError(null)
    try {
      await api(`/properties/${property.id}/rate-plans`, {
        method: 'POST',
        body: {
          room_type_id: roomType.id,
          code: toCode(`${roomType.code}-${name}`),
          name: name.trim(),
          base_price: amount,
        },
      })
      setName('')
      setPrice('')
      setOpen(false)
      await onAdded()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (!open)
    return (
      <div>
        <button type="button" className="btn ghost small" onClick={() => setOpen(true)}>
          + Add rate plan
        </button>
      </div>
    )

  return (
    <form className="stack panel" onSubmit={submit}>
      <div className="fields">
        <label className="grow">
          Rate plan name
          <input
            type="text"
            value={name}
            maxLength={200}
            placeholder="e.g. Non-refundable, Breakfast included"
            onChange={(e) => setName(e.target.value)}
            autoFocus
          />
        </label>
        <label>
          Price per night ({property.currency})
          <input type="number" min={1} step="any" value={price} onChange={(e) => setPrice(e.target.value)} />
        </label>
      </div>
      <p className="muted small">This price is set for every night of the next year. Fine-tune days in the Calendar.</p>
      {error && <p className="error-text small">{error}</p>}
      <div className="actions">
        <button type="submit" className="btn" disabled={busy}>
          {busy ? 'Adding…' : 'Add rate plan'}
        </button>
        <button type="button" className="btn ghost" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </form>
  )
}

function AddRoomType({
  property,
  existing,
  onAdded,
}: {
  property: Property
  existing: RoomType[]
  onAdded: () => Promise<void>
}) {
  const [open, setOpen] = useState(existing.length === 0)
  const [name, setName] = useState('')
  const [units, setUnits] = useState('')
  const [planName, setPlanName] = useState('Standard rate')
  const [price, setPrice] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (existing.length === 0) setOpen(true)
  }, [existing.length])

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const n = Number(units)
    const amount = Number(price)
    const code = toCode(name, 20)
    if (!name.trim() || !code) return setError('Enter a room name using letters or numbers.')
    if (existing.some((rt) => rt.code === code))
      return setError(`A room with the code ${code} already exists. Use a different name.`)
    if (!Number.isInteger(n) || n < 1 || n > 2000) return setError('Rooms must be a whole number from 1 to 2000.')
    if (!planName.trim()) return setError('Enter a name for the first rate plan.')
    if (!(amount > 0)) return setError('Enter a price above 0.')

    setBusy(true)
    setError(null)
    try {
      const roomType = await api<RoomType>(`/properties/${property.id}/room-types`, {
        method: 'POST',
        body: { code, name: name.trim(), total_units: n },
      })
      try {
        await api(`/properties/${property.id}/rate-plans`, {
          method: 'POST',
          body: {
            room_type_id: roomType.id,
            code: toCode(`${code}-${planName}`),
            name: planName.trim(),
            base_price: amount,
          },
        })
      } catch (err) {
        await onAdded()
        throw new Error(`${roomType.name} was added, but its rate plan wasn't: ${(err as Error).message}`)
      }
      setName('')
      setUnits('')
      setPlanName('Standard rate')
      setPrice('')
      setOpen(false)
      await onAdded()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (!open)
    return (
      <div>
        <button type="button" className="btn ghost" onClick={() => setOpen(true)}>
          + Add room type
        </button>
      </div>
    )

  return (
    <form className="stack panel" onSubmit={submit}>
      <h3>Add a room type</h3>
      <div className="fields">
        <label className="grow">
          Room name
          <input
            type="text"
            value={name}
            maxLength={200}
            placeholder="e.g. Deluxe King"
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label>
          Number of rooms
          <input type="number" min={1} max={2000} value={units} onChange={(e) => setUnits(e.target.value)} />
        </label>
      </div>
      <div className="fields">
        <label className="grow">
          First rate plan
          <input type="text" value={planName} maxLength={200} onChange={(e) => setPlanName(e.target.value)} />
        </label>
        <label>
          Price per night ({property.currency})
          <input type="number" min={1} step="any" value={price} onChange={(e) => setPrice(e.target.value)} />
        </label>
      </div>
      <p className="muted small">
        Every night of the next year starts with all rooms for sale at this price. Add more rate
        plans (non-refundable, breakfast…) afterwards.
      </p>
      {error && <p className="error-text small">{error}</p>}
      <div className="actions">
        <button type="submit" className="btn" disabled={busy}>
          {busy ? 'Adding…' : 'Add room type'}
        </button>
        {existing.length > 0 && (
          <button type="button" className="btn ghost" onClick={() => setOpen(false)}>
            Cancel
          </button>
        )}
      </div>
    </form>
  )
}
