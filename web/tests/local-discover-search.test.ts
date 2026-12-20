import assert from 'node:assert/strict'
import { test } from 'vitest'

import { resolveDiscoverSource, validateLocalDiscoverSearch } from '@/features/discover/local-search'

test('preserves shareable work and performer links and local filters', () => {
  const work = `w1_${'a'.repeat(64)}`
  const person = `p1_${'b'.repeat(64)}`
  const result = validateLocalDiscoverSearch({
    work, person, q: ' test ', year: 2025, page: '3', size: '100', code: ' ABC-001 ',
    director: ' director ', actress: '=actor', maker: 'maker', genre: 'genre', cast: '1vN', order: 'asc', seed: '123', onlyLocal: '1', onlyLtx: '1'
  })
  assert.equal(result.work, work)
  assert.equal(result.person, person)
  assert.equal(result.q, 'test')
  assert.equal(result.year, '2025')
  assert.equal(result.page, 3)
  assert.equal(result.size, 100)
  assert.equal(result.code, 'ABC-001')
  assert.equal(result.director, 'director')
  assert.equal(result.actress, '=actor')
  assert.equal(result.maker, 'maker')
  assert.equal(result.genre, 'genre')
  assert.equal(result.cast, '1vN')
  assert.equal(result.order, 'asc')
  assert.equal(result.seed, 123)
  assert.equal(result.onlyLocal, true)
  assert.equal(result.onlyLtx, true)
})

test('rejects malformed identifiers and out-of-range filters', () => {
  const result = validateLocalDiscoverSearch({
    work: `w1_${'z'.repeat(64)}`, person: 'p1_short', q: 'x'.repeat(201), year: '20a5',
    page: 1_000_001, size: 500, cast: 'unknown', order: 'random', seed: -1
  })
  assert.equal(result.work, undefined)
  assert.equal(result.person, undefined)
  assert.equal(result.q, undefined)
  assert.equal(result.year, undefined)
  assert.equal(result.page, undefined)
  assert.equal(result.size, undefined)
  assert.equal(result.cast, undefined)
  assert.equal(result.order, undefined)
  assert.equal(result.seed, undefined)
  assert.equal(validateLocalDiscoverSearch({ q: 123, page: 1 }).q, '123')
  assert.equal(validateLocalDiscoverSearch({ page: 1 }).page, undefined)
  assert.equal(validateLocalDiscoverSearch({ onlyLocal: 'false' }).onlyLocal, undefined)
  assert.equal(validateLocalDiscoverSearch({ onlyLtx: 'false' }).onlyLtx, undefined)
})

test('keeps old JavDB deep links separate from the local viewer', () => {
  assert.equal(resolveDiscoverSource({}), 'local')
  assert.equal(resolveDiscoverSource({ source: 'javdb' }), 'javdb')
  assert.equal(resolveDiscoverSource({ view: 'category' }), 'javdb')
  assert.equal(resolveDiscoverSource({ source: 'local', view: 'category' }), 'local')
})
