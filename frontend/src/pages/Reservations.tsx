import { useCallback } from 'react'
import { api } from '../api'
import { guests, mealNote, money, shortDate, timeAgo } from '../format'
import { usePolling } from '../hooks'
import type { Property, Reservation } from '../types'

export function Reservations({ property }: { property: Property }) {
  const load = useCallback(
    () => api<Reservation[]>(`/properties/${property.id}/reservations`),
    [property.id],
  )
  const { data, error } = usePolling(load, 4000)

  return (
    <section className="card">
      <div className="toolbar">
        <h2>Reservations from all channels</h2>
      </div>
      {error && <div className="banner error">{error}</div>}
      {!data ? (
        <p className="muted">Loading…</p>
      ) : data.length === 0 ? (
        <p className="muted">
          Bookings appear here as soon as an OTA sends them. Make one on a mock OTA page to try it.
        </p>
      ) : (
        <div className="scroll">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Booking</th>
                <th scope="col">Channel</th>
                <th scope="col">Guest</th>
                <th scope="col">Room</th>
                <th scope="col">Guests</th>
                <th scope="col">Stay</th>
                <th scope="col">Total</th>
                <th scope="col">Status</th>
                <th scope="col">Updated</th>
              </tr>
            </thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.id}>
                  <td className="mono">{r.external_id}</td>
                  <td>{r.channel}</td>
                  <td>{r.guest_name}</td>
                  <td>
                    {r.rooms} × {r.room_type}
                    {r.rate_plan && <div className="muted small">{r.rate_plan}</div>}
                    {mealNote(r.rate_plan, r.meal_plan) && (
                      <div className="muted small">{mealNote(r.rate_plan, r.meal_plan)}</div>
                    )}
                  </td>
                  <td>
                    {r.adults === null ? (
                      <span className="muted">—</span>
                    ) : (
                      <>
                        {guests(r.adults, r.children ?? 0)}
                        {r.rooms > 1 && <div className="muted small">per room</div>}
                      </>
                    )}
                  </td>
                  <td>
                    {shortDate(r.check_in)} – {shortDate(r.check_out)}
                  </td>
                  <td>{money(r.total_amount, r.currency ?? property.currency)}</td>
                  <td>
                    <span className={`pill ${r.status === 'confirmed' ? 'ok' : 'off'}`}>{r.status}</span>
                  </td>
                  <td className="muted small">{timeAgo(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
