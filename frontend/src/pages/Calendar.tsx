import { useCallback, useState, type ReactNode } from 'react'
import { api } from '../api'
import { addDays, chargesSummary, dayLabel, mealNote, money, plural, shortDate } from '../format'
import { usePolling } from '../hooks'
import type { ARIGrid, Property, RoomTypeRow } from '../types'

const DAYS = 14

interface Selection {
  roomTypeId: string
  date: string
}

export function Calendar({ property }: { property: Property }) {
  const [start, setStart] = useState<string | null>(null)
  const [selected, setSelected] = useState<Selection | null>(null)

  const load = useCallback(() => {
    const query = start ? `start=${start}&days=${DAYS}` : `days=${DAYS}`
    return api<ARIGrid>(`/properties/${property.id}/ari?${query}`)
  }, [property.id, start])
  const { data: grid, error, refresh } = usePolling(load, 5000)

  const roomType = grid?.room_types.find((rt) => rt.id === selected?.roomTypeId) ?? null
  const isSelected = (rtId: string, date: string) =>
    selected?.roomTypeId === rtId && selected.date === date

  return (
    <section className="card">
      <div className="toolbar">
        <h2>Availability and rates</h2>
        <div className="toolbar-actions">
          <button
            type="button"
            className="btn ghost"
            disabled={!grid}
            onClick={() => grid && setStart(addDays(grid.start, -DAYS))}
          >
            Previous
          </button>
          <button type="button" className="btn ghost" onClick={() => setStart(null)}>
            Today
          </button>
          <button
            type="button"
            className="btn ghost"
            disabled={!grid}
            onClick={() => grid && setStart(addDays(grid.start, DAYS))}
          >
            Next
          </button>
        </div>
      </div>
      {error && <div className="banner error">{error}</div>}
      {!grid ? (
        <p className="muted">Loading…</p>
      ) : grid.room_types.length === 0 ? (
        <p className="muted">This hotel has no rooms yet. Add them under Hotel setup.</p>
      ) : (
        <>
          <p className="muted small">Select any cell to change that day, or a range of days.</p>
          <div className="scroll">
            <table className="grid" aria-label="Availability and rates by day">
              <thead>
                <tr>
                  <th scope="col">
                    <span className="sr-only">Row</span>
                  </th>
                  {grid.dates.map((d) => {
                    const { weekday, day } = dayLabel(d)
                    return (
                      <th scope="col" key={d}>
                        <span className="muted">{weekday}</span>
                        <br />
                        {day}
                      </th>
                    )
                  })}
                </tr>
              </thead>
              {grid.room_types.map((rt) => (
                <tbody key={rt.id}>
                  <tr className="group">
                    <th colSpan={grid.dates.length + 1} scope="colgroup">
                      {rt.name} <span className="muted">· {rt.total_units} rooms</span>
                    </th>
                  </tr>
                  <GridRow label="Rooms to sell" rt={rt} isSelected={isSelected} onSelect={setSelected}>
                    {(i) => rt.inventory[i].allotment ?? '—'}
                  </GridRow>
                  <GridRow label="Sold" rt={rt} isSelected={isSelected} onSelect={setSelected}>
                    {(i) => rt.inventory[i].sold}
                  </GridRow>
                  <GridRow
                    label="Available"
                    rt={rt}
                    isSelected={isSelected}
                    onSelect={setSelected}
                    cellClass={(i) => {
                      const cell = rt.inventory[i]
                      if (cell.sold > rt.total_units) return 'over'
                      if (cell.available !== null && cell.available <= 0) return 'zero'
                      if (cell.available === 1) return 'low'
                      return ''
                    }}
                  >
                    {(i) => rt.inventory[i].available ?? '—'}
                  </GridRow>
                  {rt.rate_plans.map((rp) => (
                    <GridRow
                      key={rp.id}
                      label={rp.name}
                      note={mealNote(rp.name, rp.meal_plan)}
                      rt={rt}
                      isSelected={isSelected}
                      onSelect={setSelected}
                      cellClass={(i) => (rp.cells[i].closed ? 'closed' : '')}
                    >
                      {(i) => {
                        const c = rp.cells[i]
                        if (c.closed) return 'Closed'
                        const adjusted = c.final_price != null && c.price != null && c.final_price !== c.price
                        return (
                          <>
                            {money(adjusted ? c.final_price : c.price, grid.currency)}
                            {adjusted && <span className="was">{money(c.price, grid.currency)}</span>}
                            {c.min_stay && c.min_stay > 1 ? (
                              <span className="min-stay">min {c.min_stay}</span>
                            ) : null}
                          </>
                        )
                      }}
                    </GridRow>
                  ))}
                </tbody>
              ))}
            </table>
          </div>
          {roomType && selected && (
            <Editor
              key={`${selected.roomTypeId}-${selected.date}`}
              propertyId={property.id}
              grid={grid}
              roomType={roomType}
              date={selected.date}
              onClose={() => setSelected(null)}
              onSaved={refresh}
            />
          )}
        </>
      )}
    </section>
  )
}

function GridRow({
  label,
  note,
  rt,
  isSelected,
  onSelect,
  cellClass,
  children,
}: {
  label: string
  note?: string
  rt: RoomTypeRow
  isSelected: (rtId: string, date: string) => boolean
  onSelect: (s: Selection) => void
  cellClass?: (i: number) => string
  children: (i: number) => ReactNode
}) {
  return (
    <tr>
      <th scope="row" className="row-label">
        {label}
        {note && <div className="muted small">{note}</div>}
      </th>
      {rt.inventory.map((cell, i) => (
        <td key={cell.stay_date}>
          <button
            type="button"
            className={`cell ${cellClass?.(i) ?? ''} ${isSelected(rt.id, cell.stay_date) ? 'selected' : ''}`}
            onClick={() => onSelect({ roomTypeId: rt.id, date: cell.stay_date })}
            aria-label={`${rt.name}, ${label}, ${shortDate(cell.stay_date)}`}
          >
            {children(i)}
          </button>
        </td>
      ))}
    </tr>
  )
}

interface PlanDraft {
  id: string
  name: string
  charges: string
  price: string
  minStay: string
  closed: boolean
}

function Editor({
  propertyId,
  grid,
  roomType,
  date,
  onClose,
  onSaved,
}: {
  propertyId: string
  grid: ARIGrid
  roomType: RoomTypeRow
  date: string
  onClose: () => void
  onSaved: () => void
}) {
  const index = grid.dates.indexOf(date)
  const inventory = roomType.inventory[index]
  const [dateFrom, setDateFrom] = useState(date)
  const [dateTo, setDateTo] = useState(date)
  const [allotment, setAllotment] = useState(String(inventory.allotment ?? roomType.total_units))
  const [plans, setPlans] = useState<PlanDraft[]>(
    roomType.rate_plans.map((rp) => ({
      id: rp.id,
      name: rp.name,
      charges: [mealNote(rp.name, rp.meal_plan), chargesSummary(rp, roomType, grid.currency)].filter(Boolean).join(' · '),
      price: rp.cells[index].price !== null ? String(rp.cells[index].price) : '',
      minStay: String(rp.cells[index].min_stay ?? 1),
      closed: rp.cells[index].closed,
    })),
  )
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const updatePlan = (id: string, change: Partial<PlanDraft>) => {
    setPlans((ps) => ps.map((p) => (p.id === id ? { ...p, ...change } : p)))
    setError(null)
    setSaved(null)
  }

  const save = async () => {
    const rooms = Number(allotment)
    if (dateTo < dateFrom) return setError('The end date must be on or after the start date.')
    if (!Number.isInteger(rooms) || rooms < 0 || rooms > roomType.total_units)
      return setError(`Rooms to sell must be a whole number from 0 to ${roomType.total_units}.`)
    for (const p of plans) {
      const price = Number(p.price)
      const minStay = Number(p.minStay)
      if (!(price > 0)) return setError(`Enter a price above 0 for ${p.name}.`)
      if (!Number.isInteger(minStay) || minStay < 1 || minStay > 30)
        return setError(`Minimum stay for ${p.name} must be from 1 to 30 nights.`)
    }

    setBusy(true)
    setError(null)
    try {
      const updates = [
        { room_type_id: roomType.id, date_from: dateFrom, date_to: dateTo, allotment: rooms },
        ...plans.map((p) => ({
          room_type_id: roomType.id,
          rate_plan_id: p.id,
          date_from: dateFrom,
          date_to: dateTo,
          price: Number(p.price),
          min_stay: Number(p.minStay),
          closed: p.closed,
        })),
      ]
      const result = await api<{ updated_days: number }>(`/properties/${propertyId}/ari`, {
        method: 'PUT',
        body: { updates },
      })
      const days = result.updated_days / updates.length
      setSaved(`Saved ${days} day${days === 1 ? '' : 's'}. Sending to your channels now.`)
      onSaved()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="editor">
      <div className="toolbar">
        <h3>
          {roomType.name}, {shortDate(date)}
        </h3>
        <button type="button" className="btn ghost" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="fields">
        <label>
          From
          <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </label>
        <label>
          To
          <input type="date" value={dateTo} min={dateFrom} onChange={(e) => setDateTo(e.target.value)} />
        </label>
        <label>
          Rooms to sell
          <input
            type="number"
            min={0}
            max={roomType.total_units}
            value={allotment}
            onChange={(e) => {
              setAllotment(e.target.value)
              setError(null)
              setSaved(null)
            }}
          />
        </label>
      </div>
      <p className="muted small">
        These are base prices. Occupancy, season and weekend rules on the Pricing tab change what
        is sent to OTAs.
      </p>
      <table className="plan-table">
        <thead>
          <tr>
            <th scope="col">Rate plan</th>
            <th scope="col">
              Base price for {plural(roomType.base_occupancy, 'guest')} ({grid.currency})
            </th>
            <th scope="col">Min stay</th>
            <th scope="col">Stop sell</th>
          </tr>
        </thead>
        <tbody>
          {plans.map((p) => (
            <tr key={p.id}>
              <th scope="row">
                {p.name}
                {p.charges && <div className="muted small">{p.charges}</div>}
              </th>
              <td>
                <input
                  type="number"
                  min={1}
                  aria-label={`${p.name} price`}
                  value={p.price}
                  onChange={(e) => updatePlan(p.id, { price: e.target.value })}
                />
              </td>
              <td>
                <input
                  type="number"
                  min={1}
                  max={30}
                  aria-label={`${p.name} minimum stay`}
                  value={p.minStay}
                  onChange={(e) => updatePlan(p.id, { minStay: e.target.value })}
                />
              </td>
              <td>
                <input
                  type="checkbox"
                  aria-label={`Stop selling ${p.name}`}
                  checked={p.closed}
                  onChange={(e) => updatePlan(p.id, { closed: e.target.checked })}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {error && <p className="error-text">{error}</p>}
      {saved && <p className="ok-text">{saved}</p>}
      <button type="button" className="btn" onClick={save} disabled={busy}>
        {busy ? 'Saving…' : 'Save and sync'}
      </button>
    </div>
  )
}
