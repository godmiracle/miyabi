export type LocalDiscoverSearch = {
  work?: string
  person?: string
  q?: string
  year?: string
  page?: number
}

export function validateLocalDiscoverSearch(search: Record<string, unknown>): LocalDiscoverSearch {
  const work = typeof search.work === 'string' && /^w1_[0-9a-f]{64}$/.test(search.work)
    ? search.work : undefined
  const person = typeof search.person === 'string' && /^p1_[0-9a-f]{64}$/.test(search.person)
    ? search.person : undefined
  const rawQuery = typeof search.q === 'number' && Number.isSafeInteger(search.q) ? String(search.q) : search.q
  const q = typeof rawQuery === 'string' && rawQuery.trim().length <= 200 ? rawQuery.trim() || undefined : undefined
  const rawYear = typeof search.year === 'number' ? String(search.year) : search.year
  const year = typeof rawYear === 'string' && /^\d{4}$/.test(rawYear) ? rawYear : undefined
  const rawPage = typeof search.page === 'string' && /^\d+$/.test(search.page) ? Number(search.page) : search.page
  const page = typeof rawPage === 'number' && Number.isSafeInteger(rawPage) && rawPage > 1 && rawPage <= 1_000_000
    ? rawPage : undefined
  return { work, person, q, year, page }
}
