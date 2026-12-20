export const LOCAL_FILTER_KEYS = ['q', 'code', 'director', 'actress', 'actor', 'maker', 'label', 'series', 'genre'] as const
export type LocalFilterKey = typeof LOCAL_FILTER_KEYS[number]
export type LocalDiscoverSearch = Partial<Record<LocalFilterKey, string>> & {
  work?: string
  person?: string
  onlyLocal?: true
  onlyLtx?: true
  year?: string
  cast?: '1v1' | '1vN' | 'Nv1' | 'NvN' | 'femaleOnly' | 'pov'
  order?: 'asc'
  seed?: number
  page?: number
  size?: 50 | 100 | 200
}

const CAST_MODES = ['1v1', '1vN', 'Nv1', 'NvN', 'femaleOnly', 'pov'] as const
const LEGACY_JAVDB_KEYS = ['view', 'releasedPage', 'upcomingPage', 'categoryPage', 'zone', 'categoryID', 'tagID', 'main']

export function resolveDiscoverSource(search: Record<string, unknown>): 'local' | 'javdb' {
  if (search.source === 'local') return 'local'
  return search.source === 'javdb' || LEGACY_JAVDB_KEYS.some(key => search[key] !== undefined) ? 'javdb' : 'local'
}

function positiveInteger(raw: unknown): number | undefined {
  const value = typeof raw === 'string' && /^\d+$/.test(raw) ? Number(raw) : raw
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : undefined
}

function searchText(raw: unknown): string | undefined {
  const value = typeof raw === 'number' && Number.isSafeInteger(raw) ? String(raw) : raw
  return typeof value === 'string' && value.trim().length <= 200 ? value.trim() || undefined : undefined
}

export function validateLocalDiscoverSearch(search: Record<string, unknown>): LocalDiscoverSearch {
  const filters: Partial<Record<LocalFilterKey, string>> = {}
  for (const key of LOCAL_FILTER_KEYS) filters[key] = searchText(search[key])
  const work = typeof search.work === 'string' && /^w1_[0-9a-f]{64}$/.test(search.work)
    ? search.work : undefined
  const person = typeof search.person === 'string' && /^p1_[0-9a-f]{64}$/.test(search.person)
    ? search.person : undefined
  const rawYear = typeof search.year === 'number' ? String(search.year) : search.year
  const year = typeof rawYear === 'string' && /^\d{4}$/.test(rawYear) ? rawYear : undefined
  const cast = CAST_MODES.find(mode => mode === search.cast)
  const pageNumber = positiveInteger(search.page)
  const sizeNumber = positiveInteger(search.size)
  const randomSeed = positiveInteger(search.seed)
  const page = pageNumber !== undefined && pageNumber > 1 && pageNumber <= 1_000_000 ? pageNumber : undefined
  const size = sizeNumber === 50 || sizeNumber === 100 || sizeNumber === 200 ? sizeNumber : undefined
  const seed = randomSeed !== undefined && randomSeed <= 1_000_000_000 ? randomSeed : undefined
  const order = search.order === 'asc' ? 'asc' : undefined
  const onlyLocal = search.onlyLocal === true || search.onlyLocal === 'true' || search.onlyLocal === '1' ? true : undefined
  const onlyLtx = search.onlyLtx === true || search.onlyLtx === 'true' || search.onlyLtx === '1' ? true : undefined
  return { ...filters, work, person, year, cast, order, seed, page, size, onlyLocal, onlyLtx }
}
