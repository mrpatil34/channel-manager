export interface Organization {
  id: string
  name: string
  role: string
}

export interface Me {
  user: { id: string; email: string; full_name: string }
  organizations: Organization[]
  csrf_token: string
}

export interface Property {
  id: string
  organization_id: string
  name: string
  timezone: string
  currency: string
}

export interface InventoryCell {
  stay_date: string
  allotment: number | null
  sold: number
  available: number | null
}

export interface RateCell {
  stay_date: string
  price: number | null
  min_stay: number | null
  closed: boolean
}

export interface RatePlanRow {
  id: string
  code: string
  name: string
  cells: RateCell[]
}

export interface RoomTypeRow {
  id: string
  code: string
  name: string
  total_units: number
  inventory: InventoryCell[]
  rate_plans: RatePlanRow[]
}

export interface ARIGrid {
  start: string
  days: number
  dates: string[]
  currency: string
  room_types: RoomTypeRow[]
}

export interface Reservation {
  id: string
  external_id: string
  channel: string
  status: string
  room_type: string
  rate_plan: string | null
  check_in: string
  check_out: string
  rooms: number
  guest_name: string
  total_amount: number | null
  currency: string | null
  created_at: string
  updated_at: string
}

export interface Alert {
  room_type_id: string
  room_type: string
  stay_date: string
  total_units: number
  sold: number
}

export interface Mapping {
  id: string
  room_type_id: string
  rate_plan_id: string
  ext_room_code: string
  ext_rate_code: string
}

export interface Connection {
  id: string
  connector_id: string
  connector_name: string
  display_name: string
  external_hotel_id: string
  status: 'active' | 'paused'
  sync_status: 'ok' | 'error' | 'pending'
  last_success_at: string | null
  last_error: string | null
  consecutive_failures: number
  next_attempt_at: string | null
  pending_changes: number
  markup_pct: number
  availability_buffer: number
  settings: Record<string, string>
  mappings: Mapping[]
}

export interface FieldSpec {
  key: string
  label: string
  secret: boolean
}

export interface Connector {
  id: string
  name: string
  status: string
  description: string
  auth_fields: FieldSpec[]
  settings_fields: FieldSpec[]
  restrictions: string[]
  reservations: string
}

export interface RoomType {
  id: string
  code: string
  name: string
  total_units: number
}

export interface RatePlan {
  id: string
  room_type_id: string
  code: string
  name: string
}

export interface PropertyDetail extends Property {
  room_types: RoomType[]
  rate_plans: RatePlan[]
}

export interface CatalogRoom {
  code: string
  name: string
  rates: { code: string; name: string }[]
}

export interface MappingSuggestion {
  rate_plan_id: string
  ext_room_code: string
  ext_rate_code: string
  score: number
}

export interface Catalog {
  rooms: CatalogRoom[]
  suggestions: MappingSuggestion[]
}

export interface SyncEvent {
  id: number
  connection_id: string
  channel: string
  direction: 'in' | 'out'
  kind: string
  status: 'ok' | 'error'
  item_count: number
  duration_ms: number | null
  message: string
  created_at: string
}
