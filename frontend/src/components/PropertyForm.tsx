import { useMemo, useState, type FormEvent } from 'react'
import { api } from '../api'
import type { Property } from '../types'

const COMMON_CURRENCIES = ['INR', 'USD', 'EUR', 'GBP', 'AED', 'THB', 'SGD', 'AUD', 'LKR', 'NPR']

function timezones(): string[] {
  try {
    return Intl.supportedValuesOf('timeZone')
  } catch {
    return []
  }
}

/** Creates a hotel when `property` is missing, otherwise edits it. */
export function PropertyForm({
  property,
  organizationId,
  submitLabel,
  onSaved,
  onCancel,
}: {
  property?: Property
  organizationId?: string
  submitLabel: string
  onSaved: (property: Property) => void
  onCancel?: () => void
}) {
  const zones = useMemo(timezones, [])
  const [name, setName] = useState(property?.name ?? '')
  const [timezone, setTimezone] = useState(
    property?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone ?? 'UTC',
  )
  const [currency, setCurrency] = useState(property?.currency ?? 'INR')
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!name.trim()) return setError('Enter the hotel name.')
    if (!property && !/^[A-Z]{3}$/.test(currency))
      return setError('Currency must be a 3-letter code such as INR or USD.')
    setBusy(true)
    setError(null)
    setSaved(false)
    try {
      const result = property
        ? await api<Property>(`/properties/${property.id}`, {
            method: 'PATCH',
            body: { name: name.trim(), timezone },
          })
        : await api<Property>('/properties', {
            method: 'POST',
            body: { organization_id: organizationId, name: name.trim(), timezone, currency },
          })
      setSaved(Boolean(property))
      onSaved(result)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="stack" onSubmit={submit}>
      <div className="fields">
        <label className="grow">
          Hotel name
          <input
            type="text"
            value={name}
            maxLength={200}
            placeholder="e.g. Seaview Hotel, Goa"
            onChange={(e) => {
              setName(e.target.value)
              setSaved(false)
            }}
            autoFocus={!property}
          />
        </label>
        <label>
          Timezone
          {zones.length ? (
            <select value={timezone} onChange={(e) => setTimezone(e.target.value)}>
              {!zones.includes(timezone) && <option value={timezone}>{timezone}</option>}
              {zones.map((z) => (
                <option key={z} value={z}>
                  {z}
                </option>
              ))}
            </select>
          ) : (
            <input type="text" value={timezone} onChange={(e) => setTimezone(e.target.value)} />
          )}
        </label>
        <label>
          Currency
          {property ? (
            <input type="text" value={property.currency} disabled title="Currency can't be changed" />
          ) : (
            <>
              <input
                type="text"
                list="currencies"
                value={currency}
                maxLength={3}
                className="short"
                onChange={(e) => setCurrency(e.target.value.toUpperCase())}
              />
              <datalist id="currencies">
                {COMMON_CURRENCIES.map((c) => (
                  <option key={c} value={c} />
                ))}
              </datalist>
            </>
          )}
        </label>
      </div>
      {!property && (
        <p className="muted small">All prices for this hotel use this currency. It can't be changed later.</p>
      )}
      {error && <p className="error-text">{error}</p>}
      {saved && <p className="ok-text">Saved.</p>}
      <div className="actions">
        <button type="submit" className="btn" disabled={busy}>
          {busy ? 'Saving…' : submitLabel}
        </button>
        {onCancel && (
          <button type="button" className="btn ghost" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </form>
  )
}
