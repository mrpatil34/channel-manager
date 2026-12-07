import { useCallback } from 'react'
import { api } from '../api'
import { clock } from '../format'
import { usePolling } from '../hooks'
import type { SyncEvent } from '../types'

export function SyncPanel({ propertyId }: { propertyId: string }) {
  const load = useCallback(
    () => api<SyncEvent[]>(`/properties/${propertyId}/sync-events?limit=25`),
    [propertyId],
  )
  const { data } = usePolling(load, 2000)

  return (
    <section className="card">
      <div className="toolbar">
        <h2>Sync activity</h2>
      </div>
      {!data || data.length === 0 ? (
        <p className="muted">Every update sent to an OTA, and every booking received, is listed here.</p>
      ) : (
        <ol className="log">
          {data.map((e) => (
            <li key={e.id} className={e.status === 'error' ? 'is-error' : ''}>
              <time>{clock(e.created_at)}</time>
              <span className="direction">{e.direction === 'out' ? '→' : '←'}</span>
              <span>
                <strong>{e.channel}</strong> {e.message}
                {e.duration_ms !== null && <span className="muted"> ({e.duration_ms} ms)</span>}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
