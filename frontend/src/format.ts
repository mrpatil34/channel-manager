import type { GuestCharges, MealPlan, Occupancy } from './types'

export function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 10)
}

export function dayLabel(iso: string): { weekday: string; day: string } {
  const d = new Date(`${iso}T00:00:00Z`)
  return {
    weekday: d.toLocaleDateString('en-GB', { weekday: 'short', timeZone: 'UTC' }),
    day: d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' }),
  }
}

export function shortDate(iso: string): string {
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString('en-GB', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  })
}

export function money(amount: number | null, currency: string): string {
  if (amount === null) return '—'
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency,
    maximumFractionDigits: 0,
  }).format(amount)
}

export function timeAgo(iso: string | null): string {
  if (!iso) return 'never'
  const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000)
  if (seconds < 5) return 'just now'
  if (seconds < 60) return `${seconds}s ago`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`
  return new Date(iso).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })
}

/** "Deluxe King" -> "DELUXE-KING": the short codes the API requires (A-Z, 0-9, - and _). */
export function toCode(name: string, maxLength = 32): string {
  return name
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, maxLength)
    .replace(/-+$/, '')
}

export const MEAL_PLANS: Record<MealPlan, string> = {
  room_only: 'Room only',
  breakfast: 'Breakfast included',
  half_board: 'Breakfast + lunch or dinner',
  full_board: 'All meals',
}

/** The meal label to show beside a plan name, or '' when the name already says it. */
export function mealNote(planName: string | null | undefined, meal: MealPlan | null | undefined): string {
  if (!meal) return ''
  const label = MEAL_PLANS[meal]
  return planName?.trim().toLowerCase() === label.toLowerCase() ? '' : label
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

export function guests(adults: number, children = 0): string {
  const text = plural(adults, 'adult')
  return children ? `${text} + ${plural(children, 'child', 'children')}` : text
}

export function occupancySummary(o: Occupancy): string {
  const most = o.max_children ? guests(o.max_adults, o.max_children) : plural(o.max_adults, 'adult')
  return `price is for ${plural(o.base_occupancy, 'guest')} · up to ${most}`
}

/** "1 guest −₹500 · extra adult +₹1,500 · each child +₹750", leaving out what doesn't apply. */
export function chargesSummary(c: GuestCharges, o: Occupancy, currency: string): string {
  const parts = []
  if (o.base_occupancy > 1 && c.single_discount > 0) parts.push(`1 guest −${money(c.single_discount, currency)}`)
  if (o.max_adults > o.base_occupancy) parts.push(`extra adult +${money(c.extra_adult, currency)}`)
  if (o.max_children > 0) parts.push(`each child +${money(c.extra_child, currency)}`)
  return parts.join(' · ')
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString('en-GB', { hour12: false })
}
