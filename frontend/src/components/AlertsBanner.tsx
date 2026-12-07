import { useCallback } from 'react'
import { api } from '../api'
import { shortDate } from '../format'
import { usePolling } from '../hooks'
import type { Alert } from '../types'

export function AlertsBanner({ propertyId }: { propertyId: string }) {
  const load = useCallback(() => api<Alert[]>(`/properties/${propertyId}/alerts`), [propertyId])
  const { data } = usePolling(load, 4000)
  if (!data || data.length === 0) return null

  return (
    <div className="banner error" role="alert">
      <strong>Overbooked: </strong>
      {data
        .map((a) => `${a.room_type} on ${shortDate(a.stay_date)} (${a.sold} sold of ${a.total_units})`)
        .join(', ')}
      . An OTA confirmed a booking before it received the latest availability. Upgrade or relocate
      the guest, or ask the OTA to cancel.
    </div>
  )
}
