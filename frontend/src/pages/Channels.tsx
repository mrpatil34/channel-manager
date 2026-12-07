import { useCallback, useState } from 'react'
import { api } from '../api'
import { timeAgo } from '../format'
import { usePolling } from '../hooks'
import type { Connection, Property } from '../types'

const STATUS_TEXT: Record<Connection['sync_status'], string> = {
  ok: 'In sync',
  error: 'Failing',
  pending: 'Waiting for first sync',
}

export function Channels({ property }: { property: Property }) {
  const load = useCallback(
    () => api<Connection[]>(`/properties/${property.id}/connections`),
    [property.id],
  )
  const { data, error, refresh } = usePolling(load, 2000)
  const [actionError, setActionError] = useState<string | null>(null)

  const act = async (path: string, method: string, body?: unknown) => {
    setActionError(null)
    try {
      await api(path, { method, body })
      await refresh()
    } catch (e) {
      setActionError((e as Error).message)
    }
  }

  return (
    <section className="card">
      <div className="toolbar">
        <h2>Connected channels</h2>
      </div>
      {(error || actionError) && <div className="banner error">{actionError ?? error}</div>}
      {!data ? (
        <p className="muted">Loading…</p>
      ) : (
        <div className="channel-list">
          {data.map((c) => {
            const state = c.status === 'paused' ? 'paused' : c.sync_status
            return (
              <div className="channel" key={c.id} data-state={state}>
                <div className="channel-main">
                  <div className="channel-title">
                    <span className="dot" aria-hidden="true" />
                    <strong>{c.display_name}</strong>
                    <span className="muted small">
                      {c.connector_name} · hotel {c.external_hotel_id}
                    </span>
                  </div>
                  <div className="channel-status">
                    {c.status === 'paused' ? 'Paused: updates are not being sent' : STATUS_TEXT[c.sync_status]}
                    {c.pending_changes > 0 && c.status === 'active' && (
                      <span className="muted"> · {c.pending_changes} changes waiting</span>
                    )}
                  </div>
                  {c.last_error && c.sync_status === 'error' && (
                    <div className="error-text small">
                      {c.last_error}
                      {c.next_attempt_at && ` Next try ${timeAgoFuture(c.next_attempt_at)}.`}
                    </div>
                  )}
                  <div className="muted small">Last successful sync: {timeAgo(c.last_success_at)}</div>
                </div>
                <div className="channel-rules small">
                  <div>{c.markup_pct ? `Price markup +${c.markup_pct}%` : 'No price markup'}</div>
                  <div>
                    {c.availability_buffer
                      ? `Holds back ${c.availability_buffer} room${c.availability_buffer > 1 ? 's' : ''}`
                      : 'No availability buffer'}
                  </div>
                  <div className="muted">
                    {c.mappings.map((m) => `${m.ext_room_code}/${m.ext_rate_code}`).join(', ') ||
                      'No room mappings'}
                  </div>
                </div>
                <div className="channel-actions">
                  <button
                    type="button"
                    className="btn ghost"
                    onClick={() =>
                      act(`/connections/${c.id}`, 'PATCH', {
                        status: c.status === 'active' ? 'paused' : 'active',
                      })
                    }
                  >
                    {c.status === 'active' ? 'Pause' : 'Resume'}
                  </button>
                  <button
                    type="button"
                    className="btn ghost"
                    disabled={c.status !== 'active'}
                    onClick={() => act(`/connections/${c.id}/resync`, 'POST')}
                  >
                    Resync all dates
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

function timeAgoFuture(iso: string): string {
  const seconds = Math.max(0, Math.round((new Date(iso).getTime() - Date.now()) / 1000))
  return seconds < 60 ? `in ${seconds}s` : `in ${Math.round(seconds / 60)} min`
}
