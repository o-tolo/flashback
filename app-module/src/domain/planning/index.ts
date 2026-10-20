/** Pure selection policy compatible with Core's weighted-finish-v1. */
export interface Candidate {
  id: string
  course_id: number
  group_id: number
  is_new: boolean
  retrievability: number | null
  due: string | null
}

function exactIndex(index: number | bigint): bigint {
  if (typeof index === 'number' && !Number.isSafeInteger(index)) {
    throw new RangeError('The slot must be a safe integer or bigint')
  }
  const exact = BigInt(index)
  if (exact < 0n) throw new RangeError('The slot must not be negative')
  return exact
}

function decimalParts(value: number): { coefficient: bigint; scale: number } {
  if (!Number.isFinite(value) || value <= 0) {
    throw new RangeError('Group weights must be finite and positive')
  }
  const [significand = '', exponent = '0'] = String(value).toLowerCase().split('e')
  const decimalPlaces = significand.includes('.') ? significand.length - significand.indexOf('.') - 1 : 0
  return {
    coefficient: BigInt(significand.replace('.', '')),
    scale: decimalPlaces - Number(exponent),
  }
}

/**
 * Return the zero-based event in the union of streams k/weight, k = 1, 2, ….
 * Decimal strings are exact, as in Python's Fraction(str(weight)); no floating
 * point division participates in counts, event ordering, or tie breaking.
 */
export function weightedGroupAt(weights: Record<number, number>, index: number | bigint): number {
  const slot = exactIndex(index)
  const decimal = Object.entries(weights).map(([key, value]) => {
    const id = Number(key)
    if (!Number.isSafeInteger(id)) throw new RangeError('Group IDs must be safe integers')
    return { id, ...decimalParts(value) }
  })
  if (!decimal.length) throw new RangeError('At least one group is required')

  const commonScale = Math.max(...decimal.map(({ scale }) => scale))
  const streams = decimal.map(({ id, coefficient, scale }) => ({
    id,
    weight: coefficient * 10n ** BigInt(commonScale - scale),
    count: 0n,
  }))
  const total = streams.reduce((sum, stream) => sum + stream.weight, 0n)
  let previous = 0n
  for (const stream of streams) {
    stream.count = slot * stream.weight / total
    previous += stream.count
  }

  // At most the number of streams remain, regardless of the size of slot.
  let remaining = slot - previous + 1n
  let chosen = streams[0]!
  while (remaining > 0n) {
    chosen = streams[0]!
    for (const stream of streams.slice(1)) {
      const comparison = (stream.count + 1n) * chosen.weight - (chosen.count + 1n) * stream.weight
      if (comparison < 0n || (comparison === 0n && stream.id < chosen.id)) chosen = stream
    }
    chosen.count += 1n
    remaining -= 1n
  }
  return chosen.id
}

/** Gregorian date in the supplied IANA zone, including historical/DST rules. */
export function localDate(now: Date, timezone: string): string {
  if (!Number.isFinite(now.getTime())) throw new RangeError('Invalid date')
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone,
    calendar: 'gregory',
    numberingSystem: 'latn',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now)
  const part = (type: Intl.DateTimeFormatPartTypes): string => parts.find((value) => value.type === type)!.value
  return `${part('year').padStart(4, '0')}-${part('month')}-${part('day')}`
}

/** Python date.toordinal(): 0001-01-01 is day 1 in the Gregorian calendar. */
export function ordinal(date: string): number {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date)
  if (!match) throw new RangeError('Expected a Gregorian date in YYYY-MM-DD format')
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
  const lengths = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  if (year < 1 || month < 1 || month > 12 || day < 1 || day > lengths[month - 1]!) {
    throw new RangeError('Invalid Gregorian date')
  }
  const previousYear = year - 1
  return previousYear * 365 + Math.floor(previousYear / 4) - Math.floor(previousYear / 100)
    + Math.floor(previousYear / 400) + lengths.slice(0, month - 1).reduce((sum, days) => sum + days, 0) + day
}

function dueOrder(due: string | null): bigint {
  // Preserve Core datetime microseconds instead of losing them through Date.
  if (due === null) return 315537983999999999n
  const match = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?$/.exec(due)
  if (!match) throw new RangeError('Invalid candidate due timestamp')
  const hour = Number(match[2])
  const minute = Number(match[3])
  const second = Number(match[4])
  if (hour > 23 || minute > 59 || second > 59) throw new RangeError('Invalid candidate due timestamp')
  let offset = 0
  const zone = match[6]
  if (zone && zone !== 'Z') {
    const offsetHour = Number(zone.slice(1, 3))
    const offsetMinute = Number(zone.slice(4, 6))
    if (offsetHour > 23 || offsetMinute > 59) throw new RangeError('Invalid candidate due timestamp')
    offset = (offsetHour * 60 + offsetMinute) * (zone[0] === '+' ? 1 : -1)
  }
  return BigInt(ordinal(match[1]!) * 86400 + hour * 3600 + minute * 60 + second - offset * 60) * 1000000n
    + BigInt((match[5] ?? '').padEnd(6, '0').slice(0, 6))
}

function compareCandidates(a: Candidate, b: Candidate): number {
  const recallDifference = (a.retrievability ?? 1) - (b.retrievability ?? 1)
  if (recallDifference !== 0) return recallDifference
  const aDue = dueOrder(a.due)
  const bDue = dueOrder(b.due)
  if (aDue !== bDue) return aDue < bDue ? -1 : 1
  if (a.course_id !== b.course_id) return a.course_id - b.course_id
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0
}

/**
 * Select already eligible candidates; eligibility and daily usage belong to the
 * calling repository service. This function never mutates supplied records.
 */
export function selectCandidates<T extends Candidate>(
  candidates: T[],
  groups: { id: number; weight: number }[],
  budget: number,
  newBudget: number,
  absoluteSlot: number | bigint,
): T[] {
  const selected: T[] = []
  const lastCourse = new Map<number, number>()
  const weights = new Map(groups.map((group) => [group.id, group.weight]))
  const slot = exactIndex(absoluteSlot)
  for (const isNew of [false, true]) {
    const pools = new Map<number, T[]>()
    for (const candidate of candidates) {
      if (candidate.is_new !== isNew) continue
      const pool = pools.get(candidate.group_id) ?? []
      pool.push(candidate)
      pools.set(candidate.group_id, pool)
    }
    while (pools.size && selected.length < budget && (!isNew || newBudget > 0)) {
      const activeWeights: Record<number, number> = {}
      for (const id of pools.keys()) {
        const weight = weights.get(id)
        if (weight === undefined) throw new RangeError(`Unknown review group ${id}`)
        activeWeights[id] = weight
      }
      const groupId = weightedGroupAt(activeWeights, slot + BigInt(selected.length))
      const pool = pools.get(groupId)!
      const alternatives = pool.filter((candidate) => candidate.course_id !== lastCourse.get(groupId))
      const choices = alternatives.length ? alternatives : pool
      let chosen = choices[0]!
      for (const candidate of choices.slice(1)) {
        if (compareCandidates(candidate, chosen) < 0) chosen = candidate
      }
      selected.push(chosen)
      pool.splice(pool.indexOf(chosen), 1)
      lastCourse.set(groupId, chosen.course_id)
      if (!pool.length) pools.delete(groupId)
      if (isNew) newBudget -= 1
    }
  }
  return selected
}

/** Published Core recall curve only; no scheduling or state updates. */
export function retrievability(stability: number, elapsedDays: number): number {
  if (stability <= 0) return 0
  return (1 + (0.9 ** -2 - 1) * elapsedDays / stability) ** -0.5
}
