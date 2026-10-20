import { describe, expect, it } from 'vitest'
import fixtures from '../../../core-module/tests/fixtures/planning_v1.json'
import recallFixtures from '../../../core-module/tests/fixtures/fsrs_v1.json'
import { localDate, ordinal, retrievability, selectCandidates, weightedGroupAt, type Candidate } from '../../src/domain/planning'

function candidate(overrides: Partial<Candidate> = {}): Candidate {
  return {
    id: '00000000-0000-0000-0000-000000000001',
    course_id: 11,
    group_id: 2,
    is_new: false,
    retrievability: 0.5,
    due: '2026-03-29T12:00:00',
    ...overrides,
  }
}

describe('weighted-finish-v1 canonical Core fixtures', () => {
  for (const [caseIndex, testCase] of fixtures.weighted_group_cases.entries()) {
    it(`matches all group stream positions in case ${caseIndex + 1}`, () => {
      const weights = Object.fromEntries(Object.entries(testCase.weights)) as Record<number, number>
      const actual = testCase.indices.map((index) => weightedGroupAt(weights, index))
      expect(actual).toEqual(testCase.expected_group_ids)
    })
  }

  for (const [caseIndex, testCase] of fixtures.slot_cases.entries()) {
    it(`matches absolute local-day slots in case ${caseIndex + 1}`, () => {
      const slots = testCase.positions.map((position) => ordinal(testCase.local_date) + testCase.reviews_today + position)
      expect(slots).toEqual(testCase.absolute_slots)
      expect(slots.map((slot) => weightedGroupAt(testCase.weights, slot))).toEqual(testCase.expected_group_ids)
    })
  }

  for (const [caseIndex, testCase] of fixtures.selection_cases.entries()) {
    it(`matches complete candidate order and group quotas in case ${caseIndex + 1}`, () => {
      const candidates = testCase.candidates.map((record) => ({
        id: record.id,
        course_id: record.course_id,
        group_id: testCase.courses.find((course) => course.id === record.course_id)!.review_group_id,
        is_new: record.is_new,
        retrievability: record.retrievability,
        due: record.due_unix === null ? null : new Date(record.due_unix * 1000).toISOString(),
      }))
      const selected = selectCandidates(candidates, testCase.groups, testCase.budget, testCase.new_budget, testCase.absolute_slot)
      expect(selected.map((item) => item.id)).toEqual(testCase.expected_question_ids)
      const quotas: Record<number, number> = {}
      for (const item of selected) quotas[item.group_id] = (quotas[item.group_id] ?? 0) + 1
      expect(quotas).toEqual(testCase.expected_group_quotas)
    })
  }
})

describe('exact rational weighted streams', () => {
  it('keeps exponential decimal weights exact at tiny and huge scales', () => {
    const canonical = fixtures.weighted_group_cases.find((item) => '3' in item.weights && '8' in item.weights)!
    for (const weights of [{ 3: 1e-7, 8: 3e-7 }, { 3: 1e21, 8: 3e21 }, { 3: 1e-300, 8: 3e-300 }]) {
      expect(canonical.indices.map((index) => weightedGroupAt(weights, index))).toEqual(canonical.expected_group_ids)
    }
  })

  it('orders ties by numeric group ID, independently of insertion order', () => {
    const weights: Record<number, number> = {}
    weights[40] = 1
    weights[9] = 1
    weights[2] = 1
    expect([0, 1, 2].map((index) => weightedGroupAt(weights, index))).toEqual([2, 9, 40])
  })

  it('handles arbitrarily large BigInt slots without iterating previous events', () => {
    const base = 10n ** 80n
    expect(weightedGroupAt({ 19: 99, 2: 1 }, base + 98n)).toBe(2)
    expect(weightedGroupAt({ 19: 99, 2: 1 }, base + 99n)).toBe(19)
    expect(weightedGroupAt({ 2: 99, 19: 1 }, base + 99n)).toBe(19)
    expect(weightedGroupAt({ 3: 1e-7, 8: 3e-7 }, base + 2n)).toBe(3)
  })

  it('preserves the 99:1 ratio without starving a group', () => {
    const counts: Record<number, number> = { 2: 0, 19: 0 }
    for (let index = 0; index < 1000; index += 1) {
      const id = weightedGroupAt({ 19: 99, 2: 1 }, index)
      counts[id] = counts[id]! + 1
    }
    expect(counts).toEqual({ 2: 10, 19: 990 })
  })

  it('rejects empty weights, invalid weights, negative and imprecise number slots', () => {
    expect(() => weightedGroupAt({}, 0)).toThrow(RangeError)
    for (const weight of [0, -1, Infinity, NaN]) {
      expect(() => weightedGroupAt({ 2: weight }, 0)).toThrow(RangeError)
    }
    for (const index of [-1, 0.5, Number.MAX_SAFE_INTEGER + 1]) {
      expect(() => weightedGroupAt({ 2: 1 }, index)).toThrow(RangeError)
    }
  })
})

describe('local dates and Python Gregorian ordinals', () => {
  it.each([
    ['2026-03-28T22:59:59Z', '2026-03-28'],
    ['2026-03-28T23:00:00Z', '2026-03-29'],
    ['2026-03-29T00:59:59Z', '2026-03-29'],
    ['2026-03-29T01:00:00Z', '2026-03-29'],
    ['2026-03-29T21:59:59Z', '2026-03-29'],
    ['2026-03-29T22:00:00Z', '2026-03-30'],
    ['2026-10-24T21:59:59Z', '2026-10-24'],
    ['2026-10-24T22:00:00Z', '2026-10-25'],
    ['2026-10-25T00:59:59Z', '2026-10-25'],
    ['2026-10-25T01:00:00Z', '2026-10-25'],
    ['2026-10-25T22:59:59Z', '2026-10-25'],
    ['2026-10-25T23:00:00Z', '2026-10-26'],
  ])('maps %s into Madrid day %s across both DST boundaries', (instant, expected) => {
    expect(localDate(new Date(instant), 'Europe/Madrid')).toBe(expected)
  })

  it('uses Gregorian leap years and Python ordinal boundaries', () => {
    expect(ordinal('0001-01-01')).toBe(1)
    expect(ordinal('1970-01-01')).toBe(719163)
    expect(ordinal('9999-12-31')).toBe(3652059)
    expect(ordinal('2000-03-01') - ordinal('2000-02-28')).toBe(2)
    expect(ordinal('1900-03-01') - ordinal('1900-02-28')).toBe(1)
    expect(ordinal('2026-03-30') - ordinal('2026-03-29')).toBe(1)
    expect(ordinal('2026-10-26') - ordinal('2026-10-25')).toBe(1)
  })

  it('rejects invalid dates and zones', () => {
    for (const date of ['0000-01-01', '2026-02-29', '1900-02-29', '2026-13-01', '2026-03-00', '26-03-29']) {
      expect(() => ordinal(date)).toThrow(RangeError)
    }
    expect(() => localDate(new Date('invalid'), 'Europe/Madrid')).toThrow(RangeError)
    expect(() => localDate(new Date(), 'Unknown/Timezone')).toThrow(RangeError)
  })
})

describe('candidate selection semantics', () => {
  const groups = [{ id: 2, weight: 3 }, { id: 7, weight: 1 }]

  it('handles empty pools and exhausted total or new-question budgets', () => {
    expect(selectCandidates([], [], 10, 10, 0)).toEqual([])
    expect(selectCandidates([candidate()], groups, 0, 10, 0)).toEqual([])
    expect(selectCandidates([candidate({ is_new: true })], groups, 10, 0, 0)).toEqual([])
  })

  it('keeps course alternation across review and new-question phases', () => {
    const old = candidate({ course_id: 11 })
    const firstNew = candidate({ id: 'new-11', course_id: 11, is_new: true, retrievability: null, due: null })
    const secondNew = candidate({ id: 'new-12', course_id: 12, is_new: true, retrievability: null, due: null })
    expect(selectCandidates([old, firstNew, secondNew], groups, 3, 2, 0)).toEqual([old, secondNew, firstNew])
  })

  it('redistributes capacity when a heavily weighted group becomes empty', () => {
    const candidates = [candidate(), ...[1, 2, 3].map((id) => candidate({ id: `other-${id}`, group_id: 7, course_id: 21 }))]
    expect(selectCandidates(candidates, [{ id: 2, weight: 99 }, { id: 7, weight: 1 }], 4, 0, 0)).toEqual(candidates)
  })

  it('orders recall before due and retains microsecond due precision', () => {
    const older = candidate({ id: 'older', retrievability: 0.9, due: '2026-01-01T00:00:00' })
    const later = candidate({ id: 'a', retrievability: 0.2, due: '2026-03-29T00:00:00.000002' })
    const earlier = candidate({ id: 'z', retrievability: 0.2, due: '2026-03-29T00:00:00.000001Z' })
    expect(selectCandidates([older, later, earlier], groups, 3, 0, 0)).toEqual([earlier, later, older])
  })

  it('orders equivalent timezone instants by course and question IDs', () => {
    const a = candidate({ id: 'a', due: '2026-03-29T02:00:00+02:00' })
    const b = candidate({ id: 'b', due: '2026-03-29T00:00:00Z' })
    expect(selectCandidates([b, a], groups, 2, 0, 0)).toEqual([a, b])
  })

  it('preserves generic snapshots, source arrays and candidate objects', () => {
    const item = { ...candidate(), snapshot: { selected: [1, 2, 3, 4] } }
    const source = [item]
    Object.freeze(item)
    Object.freeze(source)
    const selected = selectCandidates(source as typeof item[], groups, 1, 0, 0)
    expect(selected[0]).toBe(item)
    expect(selected[0]?.snapshot.selected).toEqual([1, 2, 3, 4])
    expect(source).toHaveLength(1)
  })

  it('supports large absolute slots and selects all due reviews before new ones', () => {
    const fresh = candidate({ id: 'fresh', is_new: true, retrievability: null, due: null })
    const due = candidate({ id: 'due' })
    expect(selectCandidates([fresh, due], groups, 2, 1, 10n ** 80n)).toEqual([due, fresh])
  })
})

describe('published Core retrievability only', () => {
  for (const [index, testCase] of recallFixtures.retrievability.entries()) {
    it(`matches Core recall fixture ${index + 1}`, () => {
      expect(retrievability(testCase.stability, testCase.elapsed_days)).toBeCloseTo(testCase.expected, 14)
    })
  }
})
