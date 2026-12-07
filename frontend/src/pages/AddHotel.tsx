import { useState } from 'react'
import { PropertyForm } from '../components/PropertyForm'
import { RoomsEditor } from '../components/RoomsEditor'
import type { Property, PropertyDetail } from '../types'
import { Channels } from './Channels'

const STEPS = ['Hotel details', 'Rooms and rates', 'Channels'] as const

export function AddHotel({
  organizationId,
  onCreated,
  onFinish,
  onCancel,
}: {
  organizationId: string
  onCreated: (property: Property) => void
  onFinish: () => void
  onCancel: () => void
}) {
  const [step, setStep] = useState(0)
  const [property, setProperty] = useState<Property | null>(null)
  const [detail, setDetail] = useState<PropertyDetail | null>(null)

  const sellable =
    !!detail &&
    detail.room_types.length > 0 &&
    detail.room_types.every((rt) => detail.rate_plans.some((p) => p.room_type_id === rt.id))

  return (
    <>
      <section className="card">
        <div className="toolbar">
          <h2>{property ? `Set up ${property.name}` : 'Add a hotel'}</h2>
          <button type="button" className="btn ghost" onClick={property ? onFinish : onCancel}>
            {property ? 'Exit setup' : 'Cancel'}
          </button>
        </div>
        <ol className="steps">
          {STEPS.map((label, i) => (
            <li key={label} aria-current={i === step ? 'step' : undefined} className={i < step ? 'done' : ''}>
              {i + 1}. {label}
            </li>
          ))}
        </ol>
        {property && step > 0 && (
          <p className="muted small">The hotel is saved. You can leave and finish later under Hotel setup and Channels.</p>
        )}
      </section>

      {step === 0 && (
        <section className="card">
          <PropertyForm
            key={property?.id ?? 'new'}
            property={property ?? undefined}
            organizationId={organizationId}
            submitLabel={property ? 'Save and continue' : 'Create hotel and continue'}
            onSaved={(p) => {
              if (!property) onCreated(p)
              setProperty(p)
              setStep(1)
            }}
          />
        </section>
      )}

      {step === 1 && property && (
        <section className="card">
          <h2>Rooms and rates</h2>
          <RoomsEditor property={property} onChange={setDetail} />
          <div className="actions">
            <button type="button" className="btn ghost" onClick={() => setStep(0)}>
              Back
            </button>
            <button type="button" className="btn" disabled={!sellable} onClick={() => setStep(2)}>
              Continue to channels
            </button>
            {!sellable && <span className="muted small">Add at least one room type, each with a rate plan.</span>}
          </div>
        </section>
      )}

      {step === 2 && property && (
        <>
          <Channels property={property} />
          <section className="card">
            <p className="muted small">
              Connect each OTA this hotel is listed on, then map its rooms. You can skip this and
              connect channels later from the Channels tab.
            </p>
            <div className="actions">
              <button type="button" className="btn ghost" onClick={() => setStep(1)}>
                Back
              </button>
              <button type="button" className="btn" onClick={onFinish}>
                Finish and open the calendar
              </button>
            </div>
          </section>
        </>
      )}
    </>
  )
}
