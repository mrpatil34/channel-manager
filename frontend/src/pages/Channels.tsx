import { useCallback, useState } from 'react'
import { api } from '../api'
import { ConnectChannelForm, ConnectionSettingsForm, MappingEditor } from '../components/ChannelForms'
import { timeAgo } from '../format'
import { usePolling } from '../hooks'
import type { Connection, Property } from '../types'

const STATUS_TEXT: Record<Connection['sync_status'], string> = {
  ok: 'In sync',
  error: 'Failing',
  pending: 'Waiting for first sync',
}

type Panel = { connectionId: string; kind: 'mapping' | 'settings' } | null

export function Channels({ property }: { property: Property }) {
  const load = useCallback(
    () => api<Connection[]>(`/properties/${property.id}/connections`),
    [property.id],
  )
  const { data, error, refresh } = usePolling(load, 2000)
  const [actionError, setActionError] = useState<string | null>(null)
  const [connecting, setConnecting] = useState(false)
  const [panel, setPanel] = useState<Panel>(null)

  const act = async (path: string, method: string, body?: unknown) => {
    setActionError(null)
    try {
      await api(path, { method, body })
      await refresh()
    } catch (e) {
      setActionError((e as Error).message)
    }
  }

  const disconnect = (c: Connection) => {
    const ok = window.confirm(
      `Disconnect ${c.display_name}?\n\nUpdates stop immediately. Close or remove the hotel on ` +
        `${c.connector_name} too, or it keeps selling the last availability it received. ` +
        `Past bookings from this channel are removed from this app.`,
    )
    if (ok) void act(`/connections/${c.id}`, 'DELETE')
  }

  const toggle = (connectionId: string, kind: 'mapping' | 'settings') =>
    setPanel((p) => (p?.connectionId === connectionId && p.kind === kind ? null : { connectionId, kind }))

  const closePanel = () => {
    setPanel(null)
    void refresh()
  }

  return (
    <section className="card">
      <div className="toolbar">
        <h2>Connected channels</h2>
        {!connecting && (
          <button type="button" className="btn" onClick={() => setConnecting(true)}>
            + Connect a channel
          </button>
        )}
      </div>
      {(error || actionError) && <div className="banner error">{actionError ?? error}</div>}
      {connecting && (
        <ConnectChannelForm
          property={property}
          onCancel={() => setConnecting(false)}
          onConnected={(c) => {
            setConnecting(false)
            setPanel({ connectionId: c.id, kind: 'mapping' })
            void refresh()
          }}
        />
      )}
      {!data ? (
        <p className="muted">Loading…</p>
      ) : data.length === 0 ? (
        !connecting && <p className="muted">No channels yet. Connect an OTA to start sending availability and rates.</p>
      ) : (
        <div className="channel-list">
          {data.map((c) => {
            const state = c.status === 'paused' ? 'paused' : c.sync_status
            const open = panel?.connectionId === c.id ? panel.kind : null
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
                  {c.mappings.length === 0 && (
                    <div className="error-text small">
                      No rooms mapped, so nothing is sent to this OTA. Open Room mapping to fix it.
                    </div>
                  )}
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
                  <div>{c.discount_pct ? `${c.discount_pct}% shown as a discount` : 'No shown discount'}</div>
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
                  <button
                    type="button"
                    className="btn ghost"
                    aria-expanded={open === 'mapping'}
                    onClick={() => toggle(c.id, 'mapping')}
                  >
                    Room mapping
                  </button>
                  <button
                    type="button"
                    className="btn ghost"
                    aria-expanded={open === 'settings'}
                    onClick={() => toggle(c.id, 'settings')}
                  >
                    Settings
                  </button>
                  <button type="button" className="btn ghost danger-text" onClick={() => disconnect(c)}>
                    Disconnect
                  </button>
                </div>
                {open === 'mapping' && (
                  <div className="channel-panel">
                    <MappingEditor property={property} connection={c} onSaved={closePanel} onCancel={() => setPanel(null)} />
                  </div>
                )}
                {open === 'settings' && (
                  <div className="channel-panel">
                    <ConnectionSettingsForm
                      connection={c}
                      currency={property.currency}
                      onSaved={closePanel}
                      onCancel={() => setPanel(null)}
                    />
                  </div>
                )}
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
