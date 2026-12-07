import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api } from '../api'
import { chargesSummary, MEAL_PLANS, mealNote, occupancySummary, plural, toCode } from '../format'
import type {
  GuestCharges,
  MealPlan,
  Occupancy,
  Property,
  PropertyDetail,
  RatePlan,
  RoomType,
} from '../types'

const MEAL_CODES: Record<MealPlan, string> = {
  room_only: 'RO',
  breakfast: 'BB',
  half_board: 'HB',
  full_board: 'FB',
}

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

// --- Shared fields --------------------------------------------------------------------

interface OccupancyDraft {
  base_occupancy: string
  max_adults: string
  max_children: string
}

interface ChargesDraft {
  meal_plan: MealPlan
  single_discount: string
  extra_adult: string
  extra_child: string
}

const NEW_OCCUPANCY: OccupancyDraft = { base_occupancy: '2', max_adults: '2', max_children: '0' }
const NEW_CHARGES: ChargesDraft = { meal_plan: 'room_only', single_discount: '0', extra_adult: '0', extra_child: '0' }

function occupancyDraft(o: Occupancy): OccupancyDraft {
  return {
    base_occupancy: String(o.base_occupancy),
    max_adults: String(o.max_adults),
    max_children: String(o.max_children),
  }
}

function chargesDraft(c: GuestCharges): ChargesDraft {
  return {
    meal_plan: c.meal_plan,
    single_discount: String(c.single_discount),
    extra_adult: String(c.extra_adult),
    extra_child: String(c.extra_child),
  }
}

function wholeNumber(value: string, min: number, max: number): number | null {
  const n = Number(value)
  return Number.isInteger(n) && n >= min && n <= max ? n : null
}

function parseOccupancy(d: OccupancyDraft): Occupancy | string {
  const base = wholeNumber(d.base_occupancy, 1, 20)
  const adults = wholeNumber(d.max_adults, 1, 20)
  const children = wholeNumber(d.max_children, 0, 10)
  if (base === null) return 'Guests included in the price must be from 1 to 20.'
  if (adults === null) return 'Max adults must be from 1 to 20.'
  if (children === null) return 'Max children must be from 0 to 10.'
  if (base > adults) return `The price can't include ${base} guests when the room takes at most ${adults} adults.`
  return { base_occupancy: base, max_adults: adults, max_children: children }
}

/** Occupancy for showing the right charge fields while a draft is being typed. */
function looseOccupancy(d: OccupancyDraft): Occupancy {
  const parsed = parseOccupancy(d)
  return typeof parsed === 'string' ? { base_occupancy: 2, max_adults: 20, max_children: 10 } : parsed
}

function parseCharges(d: ChargesDraft): GuestCharges | string {
  const amounts = [d.single_discount, d.extra_adult, d.extra_child].map((v) => (v.trim() === '' ? 0 : Number(v)))
  if (amounts.some((n) => !Number.isFinite(n) || n < 0)) return 'Guest charges must be 0 or more.'
  const [single_discount, extra_adult, extra_child] = amounts
  return { meal_plan: d.meal_plan, single_discount, extra_adult, extra_child }
}

function OccupancyFields({ value, onChange }: { value: OccupancyDraft; onChange: (v: OccupancyDraft) => void }) {
  const field = (key: keyof OccupancyDraft, label: string, min: number, max: number) => (
    <label>
      {label}
      <input
        type="number"
        className="short"
        min={min}
        max={max}
        value={value[key]}
        onChange={(e) => onChange({ ...value, [key]: e.target.value })}
      />
    </label>
  )
  return (
    <div className="fields">
      {field('base_occupancy', 'Guests included in the price', 1, 20)}
      {field('max_adults', 'Max adults', 1, 20)}
      {field('max_children', 'Max children', 0, 10)}
    </div>
  )
}

export function MealPlanSelect({ value, onChange }: { value: MealPlan; onChange: (m: MealPlan) => void }) {
  return (
    <label>
      Meals included
      <select value={value} onChange={(e) => onChange(e.target.value as MealPlan)}>
        {(Object.keys(MEAL_PLANS) as MealPlan[]).map((m) => (
          <option key={m} value={m}>
            {MEAL_PLANS[m]}
          </option>
        ))}
      </select>
    </label>
  )
}

/** The extra charges that apply to this room's guest limits; the others are hidden. */
function ChargeInputs({
  value,
  onChange,
  occupancy,
  currency,
}: {
  value: ChargesDraft
  onChange: (v: ChargesDraft) => void
  occupancy: Occupancy
  currency: string
}) {
  const field = (key: 'single_discount' | 'extra_adult' | 'extra_child', label: string) => (
    <label>
      {label} ({currency})
      <input
        type="number"
        className="short"
        min={0}
        step="any"
        value={value[key]}
        onChange={(e) => onChange({ ...value, [key]: e.target.value })}
      />
    </label>
  )
  return (
    <>
      {occupancy.base_occupancy > 1 && field('single_discount', '1 guest pays less by')}
      {occupancy.max_adults > occupancy.base_occupancy && field('extra_adult', 'Each extra adult')}
      {occupancy.max_children > 0 && field('extra_child', 'Each child')}
    </>
  )
}

function useAction(onDone: () => Promise<void>) {
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await action()
      await onDone()
      return true
    } catch (e) {
      setError((e as Error).message)
      return false
    } finally {
      setBusy(false)
    }
  }
  return { error, setError, busy, run }
}

// --- Room types -----------------------------------------------------------------------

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
  const [occupancy, setOccupancy] = useState(occupancyDraft(roomType))
  const { error, setError, busy, run } = useAction(onChanged)
  const base = `/properties/${property.id}/room-types/${roomType.id}`

  const reset = () => {
    setEditing(false)
    setName(roomType.name)
    setUnits(String(roomType.total_units))
    setOccupancy(occupancyDraft(roomType))
    setError(null)
  }

  const save = async (e: FormEvent) => {
    e.preventDefault()
    const n = wholeNumber(units, 1, 2000)
    const occ = parseOccupancy(occupancy)
    if (!name.trim()) return setError('Enter a room name.')
    if (n === null) return setError('Rooms must be a whole number from 1 to 2000.')
    if (typeof occ === 'string') return setError(occ)
    const ok = await run(() =>
      api(base, { method: 'PATCH', body: { name: name.trim(), total_units: n, ...occ } }),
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
        <form className="stack" onSubmit={save}>
          <div className="fields">
            <label className="grow">
              Room name
              <input type="text" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
            </label>
            <label>
              Number of rooms
              <input type="number" min={1} max={2000} value={units} onChange={(e) => setUnits(e.target.value)} />
            </label>
          </div>
          <OccupancyFields value={occupancy} onChange={setOccupancy} />
          <p className="muted small">
            Changing the number of rooms updates "Rooms to sell" on future days that still match the
            old number. Room and guest changes are sent to your channels.
          </p>
          <div className="actions">
            <button type="submit" className="btn" disabled={busy}>
              Save
            </button>
            <button type="button" className="btn ghost" onClick={reset}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <div className="room-head">
          <div>
            <strong>{roomType.name}</strong>{' '}
            <span className="muted small">
              · {plural(roomType.total_units, 'room')} · code {roomType.code}
            </span>
            <div className="muted small">{occupancySummary(roomType)}</div>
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
      {error && <p className="error-text small">{error}</p>}

      <ul className="plan-list">
        {plans.map((p) => (
          <RatePlanRow key={p.id} property={property} roomType={roomType} plan={p} onChanged={onChanged} />
        ))}
      </ul>
      {plans.length === 0 && (
        <p className="error-text small">No rate plans: this room can't be sold until you add one.</p>
      )}
      <div className="actions">
        <AddRatePlan property={property} roomType={roomType} onAdded={onChanged} />
        <AddMealPlans property={property} roomType={roomType} plans={plans} onAdded={onChanged} />
      </div>
    </div>
  )
}

// --- Rate plans -----------------------------------------------------------------------

function RatePlanRow({
  property,
  roomType,
  plan,
  onChanged,
}: {
  property: Property
  roomType: RoomType
  plan: RatePlan
  onChanged: () => Promise<void>
}) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(plan.name)
  const [charges, setCharges] = useState(chargesDraft(plan))
  const { error, setError, busy, run } = useAction(onChanged)
  const url = `/properties/${property.id}/rate-plans/${plan.id}`
  const summary = chargesSummary(plan, roomType, property.currency)

  const reset = () => {
    setEditing(false)
    setName(plan.name)
    setCharges(chargesDraft(plan))
    setError(null)
  }

  const save = async (e: FormEvent) => {
    e.preventDefault()
    const parsed = parseCharges(charges)
    if (!name.trim()) return setError('Enter a name.')
    if (typeof parsed === 'string') return setError(parsed)
    const ok = await run(() => api(url, { method: 'PATCH', body: { name: name.trim(), ...parsed } }))
    if (ok) setEditing(false)
  }

  const remove = () => {
    if (!window.confirm(`Delete the rate plan ${plan.name} and its prices?`)) return
    void run(() => api(url, { method: 'DELETE' }))
  }

  return (
    <li>
      {editing ? (
        <form className="stack full" onSubmit={save}>
          <div className="fields">
            <label className="grow">
              Rate plan name
              <input type="text" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} autoFocus />
            </label>
            <MealPlanSelect value={charges.meal_plan} onChange={(meal_plan) => setCharges({ ...charges, meal_plan })} />
            <ChargeInputs value={charges} onChange={setCharges} occupancy={roomType} currency={property.currency} />
          </div>
          <div className="actions">
            <button type="submit" className="btn small" disabled={busy}>
              Save
            </button>
            <button type="button" className="btn ghost small" onClick={reset}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <>
          <span>
            {plan.name}{' '}
            {mealNote(plan.name, plan.meal_plan) && (
              <span className="pill meal">{mealNote(plan.name, plan.meal_plan)}</span>
            )}{' '}
            <span className="muted small">· code {plan.code}</span>
            {summary && <div className="muted small">{summary}</div>}
          </span>
          <span className="actions">
            <button type="button" className="btn ghost small" onClick={() => setEditing(true)}>
              Edit
            </button>
            <button type="button" className="btn ghost small danger-text" onClick={remove} disabled={busy}>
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
  const [charges, setCharges] = useState(NEW_CHARGES)
  const { error, setError, busy, run } = useAction(onAdded)

  const pickMeal = (meal_plan: MealPlan) => {
    if (!name.trim() || name === MEAL_PLANS[charges.meal_plan]) setName(MEAL_PLANS[meal_plan])
    setCharges({ ...charges, meal_plan })
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const amount = Number(price)
    const parsed = parseCharges(charges)
    if (!name.trim()) return setError('Enter a name, e.g. Non-refundable.')
    if (!(amount > 0)) return setError('Enter a price above 0.')
    if (typeof parsed === 'string') return setError(parsed)
    const ok = await run(() =>
      api(`/properties/${property.id}/rate-plans`, {
        method: 'POST',
        body: {
          room_type_id: roomType.id,
          code: toCode(`${roomType.code}-${name}`),
          name: name.trim(),
          base_price: amount,
          ...parsed,
        },
      }),
    )
    if (ok) {
      setName('')
      setPrice('')
      setCharges(NEW_CHARGES)
      setOpen(false)
    }
  }

  if (!open)
    return (
      <button type="button" className="btn ghost small" onClick={() => setOpen(true)}>
        + Add rate plan
      </button>
    )

  return (
    <form className="stack panel full" onSubmit={submit}>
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
        <MealPlanSelect value={charges.meal_plan} onChange={pickMeal} />
        <label>
          Price per night ({property.currency})
          <input type="number" min={1} step="any" value={price} onChange={(e) => setPrice(e.target.value)} />
        </label>
      </div>
      <div className="fields">
        <ChargeInputs value={charges} onChange={setCharges} occupancy={roomType} currency={property.currency} />
      </div>
      <p className="muted small">
        The price is for {plural(roomType.base_occupancy, 'guest')} and is set for every night of the
        next year. Fine-tune days in the Calendar.
      </p>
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

interface MealRow extends ChargesDraft {
  price: string
}

/** Adds a rate plan for each meal option this room doesn't offer yet, in one go. */
function AddMealPlans({
  property,
  roomType,
  plans,
  onAdded,
}: {
  property: Property
  roomType: RoomType
  plans: RatePlan[]
  onAdded: () => Promise<void>
}) {
  const missing = (Object.keys(MEAL_PLANS) as MealPlan[]).filter((m) => !plans.some((p) => p.meal_plan === m))
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<MealRow[]>([])
  const { error, setError, busy, run } = useAction(onAdded)

  if (missing.length === 0) return null

  const start = () => {
    setRows(missing.map((meal_plan) => ({ ...NEW_CHARGES, meal_plan, price: '' })))
    setError(null)
    setOpen(true)
  }

  const update = (meal: MealPlan, change: Partial<MealRow>) =>
    setRows((rs) => rs.map((r) => (r.meal_plan === meal ? { ...r, ...change } : r)))

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const chosen = rows.filter((r) => r.price.trim() !== '')
    if (chosen.length === 0) return setError('Enter a price for at least one meal option.')
    for (const r of chosen) {
      if (!(Number(r.price) > 0)) return setError(`Enter a price above 0 for ${MEAL_PLANS[r.meal_plan]}.`)
      const parsed = parseCharges(r)
      if (typeof parsed === 'string') return setError(`${MEAL_PLANS[r.meal_plan]}: ${parsed}`)
    }
    const added: string[] = []
    const ok = await run(async () => {
      for (const r of chosen) {
        let code = `${roomType.code}-${MEAL_CODES[r.meal_plan]}`
        if (plans.some((p) => p.code === code)) code = `${code}-2`
        try {
          await api(`/properties/${property.id}/rate-plans`, {
            method: 'POST',
            body: {
              room_type_id: roomType.id,
              code,
              name: MEAL_PLANS[r.meal_plan],
              base_price: Number(r.price),
              ...(parseCharges(r) as GuestCharges),
            },
          })
        } catch (err) {
          if (added.length) await onAdded()
          const done = added.length ? ` (${added.join(', ')} added)` : ''
          throw new Error(`${MEAL_PLANS[r.meal_plan]} wasn't added${done}: ${(err as Error).message}`)
        }
        added.push(MEAL_PLANS[r.meal_plan])
      }
    })
    if (ok) setOpen(false)
  }

  if (!open)
    return (
      <button type="button" className="btn ghost small" onClick={start}>
        + Add meal plans
      </button>
    )

  const occ: Occupancy = roomType
  return (
    <form className="stack panel full" onSubmit={submit}>
      <h3>Meal plans for {roomType.name}</h3>
      <p className="muted small">
        Each meal option becomes its own rate plan with its own price, so guests can choose. Leave a
        price blank to skip it. Prices are per room per night for {plural(occ.base_occupancy, 'guest')};
        meals for extra guests go in their charges.
      </p>
      <div className="scroll">
        <table className="plan-table">
          <thead>
            <tr>
              <th scope="col">Meals included</th>
              <th scope="col">Price per night ({property.currency})</th>
              {occ.base_occupancy > 1 && <th scope="col">1 guest pays less by</th>}
              {occ.max_adults > occ.base_occupancy && <th scope="col">Each extra adult</th>}
              {occ.max_children > 0 && <th scope="col">Each child</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const label = MEAL_PLANS[r.meal_plan]
              const money = (key: 'price' | 'single_discount' | 'extra_adult' | 'extra_child', aria: string) => (
                <td>
                  <input
                    type="number"
                    min={0}
                    step="any"
                    aria-label={`${label}: ${aria}`}
                    value={r[key]}
                    onChange={(e) => update(r.meal_plan, { [key]: e.target.value })}
                  />
                </td>
              )
              return (
                <tr key={r.meal_plan}>
                  <th scope="row">{label}</th>
                  {money('price', 'price per night')}
                  {occ.base_occupancy > 1 && money('single_discount', '1 guest pays less by')}
                  {occ.max_adults > occ.base_occupancy && money('extra_adult', 'each extra adult')}
                  {occ.max_children > 0 && money('extra_child', 'each child')}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {error && <p className="error-text small">{error}</p>}
      <div className="actions">
        <button type="submit" className="btn" disabled={busy}>
          {busy ? 'Adding…' : 'Add meal plans'}
        </button>
        <button type="button" className="btn ghost" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </form>
  )
}

// --- New room type --------------------------------------------------------------------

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
  const [occupancy, setOccupancy] = useState(NEW_OCCUPANCY)
  const [planName, setPlanName] = useState('Standard rate')
  const [price, setPrice] = useState('')
  const [charges, setCharges] = useState(NEW_CHARGES)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (existing.length === 0) setOpen(true)
  }, [existing.length])

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const n = wholeNumber(units, 1, 2000)
    const amount = Number(price)
    const code = toCode(name, 20)
    const occ = parseOccupancy(occupancy)
    const parsed = parseCharges(charges)
    if (!name.trim() || !code) return setError('Enter a room name using letters or numbers.')
    if (existing.some((rt) => rt.code === code))
      return setError(`A room with the code ${code} already exists. Use a different name.`)
    if (n === null) return setError('Rooms must be a whole number from 1 to 2000.')
    if (typeof occ === 'string') return setError(occ)
    if (!planName.trim()) return setError('Enter a name for the first rate plan.')
    if (!(amount > 0)) return setError('Enter a price above 0.')
    if (typeof parsed === 'string') return setError(parsed)

    setBusy(true)
    setError(null)
    try {
      const roomType = await api<RoomType>(`/properties/${property.id}/room-types`, {
        method: 'POST',
        body: { code, name: name.trim(), total_units: n, ...occ },
      })
      try {
        await api(`/properties/${property.id}/rate-plans`, {
          method: 'POST',
          body: {
            room_type_id: roomType.id,
            code: toCode(`${code}-${planName}`),
            name: planName.trim(),
            base_price: amount,
            ...parsed,
          },
        })
      } catch (err) {
        await onAdded()
        throw new Error(`${roomType.name} was added, but its rate plan wasn't: ${(err as Error).message}`)
      }
      setName('')
      setUnits('')
      setOccupancy(NEW_OCCUPANCY)
      setPlanName('Standard rate')
      setPrice('')
      setCharges(NEW_CHARGES)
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
      <OccupancyFields value={occupancy} onChange={setOccupancy} />
      <div className="fields">
        <label className="grow">
          First rate plan
          <input type="text" value={planName} maxLength={200} onChange={(e) => setPlanName(e.target.value)} />
        </label>
        <MealPlanSelect value={charges.meal_plan} onChange={(meal_plan) => setCharges({ ...charges, meal_plan })} />
        <label>
          Price per night ({property.currency})
          <input type="number" min={1} step="any" value={price} onChange={(e) => setPrice(e.target.value)} />
        </label>
      </div>
      <div className="fields">
        <ChargeInputs
          value={charges}
          onChange={setCharges}
          occupancy={looseOccupancy(occupancy)}
          currency={property.currency}
        />
      </div>
      <p className="muted small">
        Every night of the next year starts with all rooms for sale at this price, for the guests
        included in the price. Add other meal options (breakfast, half board, all meals) afterwards
        with "+ Add meal plans".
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
