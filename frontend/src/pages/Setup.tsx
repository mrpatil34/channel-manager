import { useState } from 'react'
import { api } from '../api'
import { PropertyForm } from '../components/PropertyForm'
import { RoomsEditor } from '../components/RoomsEditor'
import type { Property } from '../types'

export function Setup({
  property,
  onPropertyChanged,
  onDeleted,
}: {
  property: Property
  onPropertyChanged: () => void
  onDeleted: () => void
}) {
  return (
    <>
      <section className="card">
        <h2>Hotel details</h2>
        <PropertyForm key={property.id} property={property} submitLabel="Save details" onSaved={onPropertyChanged} />
      </section>
      <section className="card">
        <h2>Rooms and rates</h2>
        <p className="muted small">
          Room types are the kinds of room you sell; rate plans are the prices offered for each
          (flexible, non-refundable…). Day-by-day prices and availability are set in the Calendar.
        </p>
        <RoomsEditor key={property.id} property={property} />
      </section>
      <DeleteHotel key={`delete-${property.id}`} property={property} onDeleted={onDeleted} />
    </>
  )
}

function DeleteHotel({ property, onDeleted }: { property: Property; onDeleted: () => void }) {
  const [open, setOpen] = useState(false)
  const [typed, setTyped] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const remove = async () => {
    setBusy(true)
    setError(null)
    try {
      await api(`/properties/${property.id}`, { method: 'DELETE' })
      onDeleted()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card danger-zone">
      <h2>Delete this hotel</h2>
      <p className="muted small">
        Removes the hotel with all its rooms, rates, availability and reservations. Disconnect its
        channels first, so no OTA keeps selling it.
      </p>
      {!open ? (
        <div>
          <button type="button" className="btn ghost danger-text" onClick={() => setOpen(true)}>
            Delete hotel…
          </button>
        </div>
      ) : (
        <div className="stack">
          <label className="field">
            Type <strong>{property.name}</strong> to confirm
            <input type="text" value={typed} onChange={(e) => setTyped(e.target.value)} autoFocus />
          </label>
          {error && <p className="error-text">{error}</p>}
          <div className="actions">
            <button type="button" className="btn danger" disabled={typed !== property.name || busy} onClick={remove}>
              {busy ? 'Deleting…' : 'Delete permanently'}
            </button>
            <button
              type="button"
              className="btn ghost"
              onClick={() => {
                setOpen(false)
                setTyped('')
                setError(null)
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
