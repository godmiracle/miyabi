import assert from 'node:assert/strict'
import { test } from 'vitest'

import { validateLocalDiscoverSearch } from '@/features/discover/local-search'

test('preserves shareable work and performer links and local filters', () => {
  const work = `w1_${'a'.repeat(64)}`
  const person = `p1_${'b'.repeat(64)}`
  assert.deepEqual(validateLocalDiscoverSearch({ work, person, q: ' test ', year: 2025, page: '3' }), {
    work, person, q: 'test', year: '2025', page: 3
  })
})

test('rejects malformed identifiers and out-of-range filters', () => {
  assert.deepEqual(validateLocalDiscoverSearch({
    work: `w1_${'z'.repeat(64)}`, person: 'p1_short', q: 'x'.repeat(201), year: '20a5', page: 1_000_001
  }), { work: undefined, person: undefined, q: undefined, year: undefined, page: undefined })
  assert.equal(validateLocalDiscoverSearch({ q: 123, page: 1 }).q, '123')
  assert.equal(validateLocalDiscoverSearch({ page: 1 }).page, undefined)
})
