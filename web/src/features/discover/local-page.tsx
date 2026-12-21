import { Dialog as DialogPrimitive } from '@base-ui/react/dialog'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckIcon, CopyIcon, SearchIcon } from 'lucide-react'
import { useEffect, useRef, useState, type CSSProperties, type FormEvent } from 'react'

import { apiGet, apiPost, describeApiError } from '@/api/client'
import { MediaImage } from '@/components/media-image'
import { LocalPlayback } from '@/features/discover/local-playback'
import { LOCAL_FILTER_KEYS, type LocalDiscoverSearch, type LocalFilterKey } from '@/features/discover/local-search'
import { ViewerHeader } from '@/features/discover/viewer-header'
import { useTheme } from '@/stores/theme'

type LocalPerson = {
  id: string
  name: string
  role: 'actress' | 'actor'
}

type LocalEntity = {
  type: 'director' | 'maker' | 'label' | 'series' | 'genre'
  name: string
}

type LocalWork = {
  id: string
  code: string
  title: string
  original_title: string
  cover: string
  date: string
  published_date: string
  release_date: string
  delivery_date: string
  delivery_code: string
  maker_code: string
  raw_code: string
  duration: string
  actresses: string
  actors: string
  director: string
  series: string
  maker: string
  label: string
  genres: string[]
  source_url: string
  people: LocalPerson[]
  entities: LocalEntity[]
  local?: boolean
  ltx?: boolean
}

type LocalWorkPage = {
  items: LocalWork[]
  total: number
  catalogue_total: number
  page: number
  page_size: number
  years: string[]
  person: LocalPerson | null
  local_summary?: { matched: number; unmatched: number; ambiguous: number }
  local_error?: string
  ltx_available?: boolean
}

type LocalStatus = {
  state: 'unconfigured' | 'unscanned' | 'scanning' | 'ready' | 'error'
  files: number
  unidentified: number
  skipped_links: number
  scanned_at?: string
  generation: number
  message?: string
  stale?: boolean
  scanning?: boolean
  scan_error?: boolean
  cache_error?: boolean
}

type LocalIssuePage = {
  items: { source: string; path: string; code?: string; reason: string }[]
  total: number
  page: number
  page_size: number
}

type CommunityStatus = {
  running: boolean
  available: boolean
  works: number
  updated_at: string
  message: string
}

type MonthStatus = {
  running: boolean
  job_id: string
  month: string
  message: string
  page: number
  pages: number
  works: number
  added: number
}

export function isNewCompletedMonth(result: Pick<MonthStatus, 'running' | 'added' | 'job_id'>, previousJobId: string) {
  return !result.running && result.added > 0 && Boolean(result.job_id) && previousJobId !== result.job_id
}

type SearchChange = (next: Partial<LocalDiscoverSearch>, options?: { replace?: boolean }) => void

type LocalPageProps = {
  search: LocalDiscoverSearch
  onSwitchSource: () => void
  onSearchChange: SearchChange
}

type FilterDraft = Record<LocalFilterKey, string>
type ViewerTheme = 'light' | 'dark'

const FILTER_FIELDS: { key: LocalFilterKey; label: string; style?: string; title?: string }[] = [
  { key: 'q', label: '全局搜索', style: 'wide', title: '搜索标题、译名、番号、演员及其他资料' },
  { key: 'code', label: '品番' },
  { key: 'director', label: '監督', style: 'narrow' },
  { key: 'actress', label: '出演者 (=精准)', style: 'person', title: '以 = 开头进行姓名精确匹配' },
  { key: 'actor', label: '男優 (=精准)', style: 'person', title: '以 = 开头进行姓名精确匹配' },
  { key: 'maker', label: '片商', style: 'narrow' },
  { key: 'label', label: '标签', style: 'narrow' },
  { key: 'series', label: '系列', style: 'narrow' },
  { key: 'genre', label: '类型', style: 'narrow' }
]

function filterValues(search: LocalDiscoverSearch): FilterDraft {
  return Object.fromEntries(LOCAL_FILTER_KEYS.map(key => [key, search[key] ?? ''])) as FilterDraft
}

function emptyFilters(): Partial<LocalDiscoverSearch> {
  return Object.fromEntries(LOCAL_FILTER_KEYS.map(key => [key, undefined])) as Partial<LocalDiscoverSearch>
}

export function LocalDiscoverPage({ search, onSwitchSource, onSearchChange }: LocalPageProps) {
  const { resolvedTheme: theme } = useTheme()
  const [draft, setDraft] = useState<FilterDraft>(() => filterValues(search))
  const [composing, setComposing] = useState(false)
  const [issuesOpen, setIssuesOpen] = useState(false)
  const [communityOpen, setCommunityOpen] = useState(false)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [localStatusOpen, setLocalStatusOpen] = useState(false)
  const gridRef = useRef<HTMLDivElement>(null)
  const localStatus = useQuery({
    queryKey: ['avdanyu', 'local-status'],
    queryFn: ({ signal }) => apiGet<LocalStatus>('/api/avdanyu/local-status', undefined, signal),
    refetchInterval: query => query.state.data?.state === 'scanning' || query.state.data?.scanning ? 1500 : 30_000
  })
  const scanLocal = useMutation({
    mutationFn: () => apiPost('/api/avdanyu/local-scan'),
    onSuccess: () => void localStatus.refetch()
  })
  const autoScanStarted = useRef(false)
  useEffect(() => {
    const status = localStatus.data
    if (status?.state === 'ready' && !status.stale && !status.scanning) autoScanStarted.current = false
    const needsScan = status?.state === 'unscanned' ||
      (status?.state === 'ready' && status.stale && !status.scanning && !status.scan_error)
    if (localStatus.isError || !needsScan || autoScanStarted.current) return
    autoScanStarted.current = true
    scanLocal.mutate()
  }, [localStatus.data?.state, localStatus.data?.stale, localStatus.data?.scanning, localStatus.data?.scan_error, localStatus.isError, scanLocal.mutate])
  const localReady = !localStatus.isError && localStatus.data?.state === 'ready'
  const localRevision = localReady ? `${localStatus.data?.generation ?? 0}:${localStatus.data?.scanned_at ?? ''}` : undefined
  const page = search.page ?? 1
  const pageSize = search.size ?? 25
  const committedFilters = JSON.stringify(LOCAL_FILTER_KEYS.map(key => search[key] ?? ''))
  const draftFilters = JSON.stringify(LOCAL_FILTER_KEYS.map(key => draft[key].trim()))
  const advancedFilterCount = LOCAL_FILTER_KEYS.filter(key => key !== 'q' && draft[key].trim()).length + (search.cast ? 1 : 0)
  const filterKey = JSON.stringify({
    filters: committedFilters, year: search.year, person: search.person, cast: search.cast,
    order: search.order, seed: search.seed, size: pageSize, onlyLocal: search.onlyLocal, onlyLtx: search.onlyLtx
  })
  const workParams = {
    q: search.q, code: search.code, director: search.director, actress: search.actress,
    actor: search.actor, maker: search.maker, label: search.label, series: search.series,
    genre: search.genre, year: search.year, person: search.person, cast: search.cast,
    order: search.order, seed: search.seed, page, page_size: pageSize,
    only_local: search.onlyLocal ? '1' : undefined, only_ltx: search.onlyLtx ? '1' : undefined
  }
  const works = useQuery({
    queryKey: ['avdanyu', 'works', filterKey, page, search.onlyLocal ? localRevision : undefined],
    queryFn: ({ signal }) => apiGet<LocalWorkPage>('/api/avdanyu/works', {
      ...workParams, include_local: search.onlyLocal ? undefined : '0'
    }, signal),
    enabled: !search.onlyLocal || localReady,
    placeholderData: (previous, previousQuery) => previousQuery?.queryKey[2] === filterKey ? previous : undefined,
    staleTime: 60_000
  })
  const localWorks = useQuery({
    queryKey: ['avdanyu', 'local-works', filterKey, page, localRevision],
    queryFn: ({ signal }) => apiGet<LocalWorkPage>('/api/avdanyu/works', workParams, signal),
    enabled: !search.onlyLocal && localReady && Boolean(works.data) && !works.isError,
    staleTime: 60_000
  })

  useEffect(() => { setDraft(filterValues(search)) }, [committedFilters])
  useEffect(() => {
    if (composing || draftFilters === committedFilters) return
    const values = JSON.parse(draftFilters) as string[]
    const next = Object.fromEntries(LOCAL_FILTER_KEYS.map((key, index) => [key, values[index] || undefined])) as Partial<LocalDiscoverSearch>
    const timeout = window.setTimeout(() => onSearchChange({ ...next, page: undefined }, { replace: true }), 350)
    return () => window.clearTimeout(timeout)
  }, [draftFilters, committedFilters, composing, onSearchChange])
  useEffect(() => { if (gridRef.current) gridRef.current.scrollTop = 0 }, [filterKey, page])

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const next = Object.fromEntries(LOCAL_FILTER_KEYS.map(key => [key, draft[key].trim() || undefined])) as Partial<LocalDiscoverSearch>
    onSearchChange({ ...next, page: undefined })
  }

  function clearFilters() {
    setDraft(filterValues({}))
    onSearchChange({ ...emptyFilters(), person: undefined, year: undefined, cast: undefined, onlyLocal: undefined, onlyLtx: undefined, order: undefined, seed: undefined, page: undefined })
  }

  function showPerson(person: LocalPerson) {
    onSearchChange({
      ...emptyFilters(), person: person.id, work: undefined, year: undefined, cast: undefined,
      seed: undefined, order: undefined, page: undefined
    })
  }

  function showEntity(key: LocalFilterKey, value: string) {
    onSearchChange({ [key]: value, work: undefined, person: undefined, page: undefined })
  }

  const years = works.data?.years ?? []
  const localData = search.onlyLocal ? works.data : localWorks.data
  const localMatchError = localData?.local_error || (!search.onlyLocal && localWorks.isError ? describeApiError(localWorks.error) : '')
  const localIDs = new Set((localData?.items ?? []).filter(item => item.local).map(item => item.id))
  const catalogueTotal = works.data?.catalogue_total ?? works.data?.total
  const stat = works.data
    ? works.data.total === catalogueTotal
      ? `全库 ${works.data.total.toLocaleString()} 部`
      : `显示 ${works.data.total.toLocaleString()} / ${catalogueTotal?.toLocaleString()} 部`
    : '正在加载作品…'

  return (
    <div className="avd-viewer" data-avd-theme={theme}>
      <ViewerHeader stat={stat} onHome={clearFilters} onSwitchSource={onSwitchSource} onOpenUpdates={() => setCommunityOpen(true)}>
        <select
          aria-label="收录年份"
          value={search.year ?? ''}
          onChange={event => onSearchChange({ year: event.target.value || undefined, page: undefined })}
        >
          <option value="">全部年份</option>
          {search.year && !years.includes(search.year) ? <option value={search.year}>{search.year} 年</option> : null}
          {years.map(year => <option key={year} value={year}>{year} 年</option>)}
        </select>
      </ViewerHeader>

      <main className="avd-main">
        <h1 className="avd-sr-only">AV Atlas 作品墙</h1>
        <form className="avd-toolbar" onSubmit={applyFilters}>
          {FILTER_FIELDS.filter(field => field.key === 'q').map(field => (
            <label className={`avd-search-field ${field.style ?? ''}`} key={field.key} title={field.title}>
              <SearchIcon size={14} aria-hidden="true" />
              <span className="avd-sr-only">{field.label}</span>
              <input
                type="search"
                value={draft[field.key]}
                onChange={event => setDraft(current => ({ ...current, [field.key]: event.target.value }))}
                onCompositionStart={() => setComposing(true)}
                onCompositionEnd={() => setComposing(false)}
                placeholder={field.label}
                maxLength={200}
                autoComplete="off"
              />
            </label>
          ))}
          <button type="button" className="avd-button avd-mobile-control" aria-expanded={filtersOpen}
            aria-controls="avd-advanced-filters" onClick={() => setFiltersOpen(value => !value)}>
            筛选{advancedFilterCount ? ` (${advancedFilterCount})` : ''} {filtersOpen ? '▴' : '▾'}
          </button>
          <div id="avd-advanced-filters" className={`avd-advanced-filters ${filtersOpen ? 'is-open' : ''}`}>
          {FILTER_FIELDS.filter(field => field.key !== 'q').map(field => (
            <label className={`avd-search-field ${field.style ?? ''}`} key={field.key} title={field.title}>
              <SearchIcon size={14} aria-hidden="true" />
              <span className="avd-sr-only">{field.label}</span>
              <input
                type="search"
                value={draft[field.key]}
                onChange={event => setDraft(current => ({ ...current, [field.key]: event.target.value }))}
                onCompositionStart={() => setComposing(true)}
                onCompositionEnd={() => setComposing(false)}
                placeholder={field.label}
                maxLength={200}
                autoComplete="off"
              />
            </label>
          ))}
          <select
            aria-label="人数与视角筛选"
            value={search.cast ?? ''}
            onChange={event => {
              const value = event.target.value as LocalDiscoverSearch['cast'] | ''
              onSearchChange({ cast: value || undefined, page: undefined })
            }}
          >
            <option value="">人数不限</option>
            <option value="1v1">1v1</option>
            <option value="1vN">1女N男</option>
            <option value="Nv1">N女1男</option>
            <option value="NvN">N女N男</option>
            <option value="femaleOnly">仅女优</option>
            <option value="pov">POV</option>
          </select>
          <button type="button" className="avd-button" onClick={clearFilters}>× 清空</button>
          </div>
          <label className="avd-local-toggle" title="仅包括已扫描并匹配的 NAS 目录中的 STRM 和视频文件">
            <input
              type="checkbox"
              checked={Boolean(search.onlyLocal)}
              disabled={(!localReady || Boolean(localMatchError)) && !search.onlyLocal}
              onChange={event => onSearchChange({ onlyLocal: event.target.checked ? true : undefined, page: undefined })}
            />
            只看本地
          </label>
          <label className="avd-local-toggle" title={works.data?.ltx_available === false ? '当前 LTX 映射缺失或已过期' : '筛选原版官方及社区 LTX 索引中的作品'}>
            <input
              type="checkbox"
              checked={Boolean(search.onlyLtx)}
              disabled={works.data?.ltx_available === false && !search.onlyLtx}
              onChange={event => onSearchChange({ onlyLtx: event.target.checked ? true : undefined, page: undefined })}
            />
            只看 LTX
          </label>
          {works.data?.ltx_available === false ? <span className="avd-stat">LTX 索引不可用</span> : null}
          <button type="button" className="avd-button avd-mobile-control" aria-expanded={localStatusOpen}
            aria-controls="avd-local-status" onClick={() => setLocalStatusOpen(value => !value)}>
            {localStatus.isError || localMatchError ? '本地状态异常' : localStatus.data?.cache_error ? '快照保存失败' :
              localStatus.data?.state === 'error' || localStatus.data?.scan_error || scanLocal.isError ? '本地扫描失败' :
                localStatus.data?.state === 'unconfigured' ? '未配置本地目录' :
                  localStatus.data?.scanning ? '上次结果·校验中' :
                    localStatus.data?.state === 'scanning' || scanLocal.isPending ? '扫描中…' :
                      search.onlyLocal && works.isPlaceholderData ? '本地结果更新中' : localStatus.data?.stale ? '上次扫描结果' : '本地状态'}
          </button>
          <span className="avd-stat" aria-live="polite">{stat}</span>
        </form>

        <div id="avd-local-status" className={`avd-local-status ${localStatusOpen ? 'is-open' : ''}`} aria-live="polite">
          <span>
            {localStatus.isError ? '无法读取本地扫描状态。' : !localStatus.data ? '正在检查本地目录…' :
              localReady ? `上次扫描 ${(localStatus.data?.files ?? 0).toLocaleString()} 个文件 · 已匹配 ${localData?.local_summary?.matched?.toLocaleString() ?? '…'} 部作品${localStatus.data?.scanned_at ? ` · ${new Date(localStatus.data.scanned_at).toLocaleString()}` : ''}${localStatus.data?.scanning ? ' · 后台校验中' : localStatus.data?.scan_error ? ' · 校验失败，显示上次结果' : localStatus.data?.stale ? ' · 上次结果待校验' : search.onlyLocal && works.isPlaceholderData ? ' · 结果更新中' : ''}` :
                localStatus.data.message}
            {localReady && localStatus.data?.skipped_links ? ` · 跳过 ${localStatus.data.skipped_links} 个符号链接` : ''}
          </span>
          {localStatus.data && !localStatus.isError && localStatus.data.state !== 'unconfigured' ? (
            <button type="button" className="avd-button" disabled={scanLocal.isPending || localStatus.data?.state === 'scanning' || localStatus.data?.scanning} onClick={() => scanLocal.mutate()}>
              {localStatus.data?.state === 'scanning' || localStatus.data?.scanning || scanLocal.isPending ? '正在扫描…' : '扫描本地'}
            </button>
          ) : null}
          {localReady ? <button type="button" className="avd-button" onClick={() => setIssuesOpen(true)}>待匹配文件</button> : null}
          {localStatus.isError ? <button type="button" className="avd-button" onClick={() => void localStatus.refetch()}>重试状态</button> : null}
          {localReady && localMatchError ? <span role="alert">{localMatchError}</span> : null}
          {localReady && localMatchError ? <button type="button" className="avd-button" onClick={() => void (search.onlyLocal ? works.refetch() : localWorks.refetch())}>重试匹配</button> : null}
          {localReady && localStatus.data?.cache_error ? <span role="alert">快照保存失败，重启后需要重新扫描；请检查数据卷权限。</span> : null}
          {scanLocal.isError ? <span role="alert">{describeApiError(scanLocal.error)}</span> : null}
        </div>

        {search.person ? (
          <div className="avd-person-filter">
            <span>{works.data?.person ? `${works.data.person.role === 'actress' ? '女优' : '男优'}：${works.data.person.name}` : '演员作品'}</span>
            <button type="button" className="avd-button" onClick={() => onSearchChange({ person: undefined, page: undefined })}>查看全部作品</button>
          </div>
        ) : null}

        {works.data ? <ViewerPager search={search} total={works.data.total} onSearchChange={onSearchChange} /> : null}

        <div className="avd-grid" ref={gridRef} aria-busy={works.isFetching}>
          {search.onlyLocal && !localReady ? (
            <div className="avd-empty">{localStatus.isError ? '无法读取本地扫描状态，请重试。' : localStatus.data?.message || '正在检查本地目录…'}</div>
          ) : works.isError ? (
            <div className="avd-error">
              <p>{describeApiError(works.error)}</p>
              <button type="button" className="avd-button" onClick={() => void works.refetch()}>重试</button>
              {search.person ? <button type="button" className="avd-button" onClick={() => onSearchChange({ person: undefined, page: undefined })}>查看全部作品</button> : null}
            </div>
          ) : works.isPending ? (
            <div className="avd-empty" role="status">正在加载作品数据…</div>
          ) : works.data.items.length === 0 ? (
            <div className="avd-empty">
              <p>没有匹配的作品，请尝试调整筛选条件。</p>
              {page > 1 ? <button type="button" className="avd-button" onClick={() => onSearchChange({ page: undefined })}>返回第一页</button> : null}
            </div>
          ) : works.data.items.map((work, index) => (
            <button
              type="button"
              className="avd-card"
              key={`${work.id}-${index}`}
              onClick={() => onSearchChange({ work: work.id })}
              aria-label={`查看 ${work.title || work.code} 的详情`}
            >
              <div className="avd-card-poster">
                <MediaImage source={work.cover} alt="" width={600} className="object-cover" />
                {work.published_date || work.date ? <span className="avd-date">{work.published_date || work.date}</span> : null}
                {localReady && localIDs.has(work.id) ? <span className="avd-local-badge">本地</span> : null}
                {work.ltx ? <span className={`avd-ltx-badge ${localReady && localIDs.has(work.id) ? 'below-local' : ''}`}>⚡ LTX</span> : null}
              </div>
              <div className="avd-card-info">
                <div className="avd-card-title">{work.original_title || work.title || work.code}</div>
                {work.title && work.title !== work.original_title ? <div className="avd-translation">{work.title}</div> : null}
                <div className="avd-card-meta">{[work.published_date || work.date, work.code, work.maker].filter(Boolean).join(' · ')}</div>
                {[work.actresses, work.actors].filter(Boolean).length ? (
                  <div className="avd-card-meta">{[work.actresses, work.actors].filter(Boolean).join(' × ')}</div>
                ) : null}
              </div>
            </button>
          ))}
        </div>
      </main>

      <ViewerDrawer
        workId={search.work}
        theme={theme}
        localRevision={localRevision}
        localUnconfigured={!localStatus.isError && localStatus.data?.state === 'unconfigured'}
        localMessage={localStatus.isError ? '无法读取本地扫描状态。' : localStatus.data?.message}
        onClose={() => onSearchChange({ work: undefined }, { replace: true })}
        onPerson={showPerson}
        onEntity={showEntity}
      />
      <LocalIssuesDrawer open={issuesOpen} onOpenChange={setIssuesOpen} theme={theme} generation={localRevision} />
      <CommunityDrawer open={communityOpen} onOpenChange={setCommunityOpen} theme={theme} />
    </div>
  )
}

function CommunityDrawer({ open, onOpenChange, theme }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  theme: ViewerTheme
}) {
  const client = useQueryClient()
  const [watchCommunity, setWatchCommunity] = useState(false)
  const [watchMonth, setWatchMonth] = useState(false)
  const [month, setMonth] = useState(() => {
    const now = new Date()
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
  })
  const status = useQuery({
    queryKey: ['avdanyu', 'community-status'],
    queryFn: ({ signal }) => apiGet<CommunityStatus>('/api/avdanyu/update/community', undefined, signal),
    enabled: open || watchCommunity,
    refetchInterval: query => query.state.data?.running ? 1500 : false
  })
  const sync = useMutation({
    mutationFn: () => apiPost<CommunityStatus>('/api/avdanyu/update/community', {}),
    onSuccess: result => {
      setWatchCommunity(result.running)
      client.setQueryData(['avdanyu', 'community-status'], result)
      void status.refetch()
    }
  })
  const monthStatus = useQuery({
    queryKey: ['avdanyu', 'month-status'],
    queryFn: ({ signal }) => apiGet<MonthStatus>('/api/avdanyu/update/month', undefined, signal),
    enabled: open || watchMonth,
    refetchInterval: query => query.state.data?.running ? 1500 : false
  })
  const updateMonth = useMutation({
    mutationFn: (requestedMonth: string) => apiPost<MonthStatus>('/api/avdanyu/update/month', { month: requestedMonth }),
    onSuccess: result => {
      setWatchMonth(result.running)
      client.setQueryData(['avdanyu', 'month-status'], result)
      void monthStatus.refetch()
    }
  })
  useEffect(() => {
    if (status.data?.running && !watchCommunity) setWatchCommunity(true)
    if (watchCommunity && status.data && !status.data.running && !sync.isPending) setWatchCommunity(false)
  }, [status.data, sync.isPending, watchCommunity])
  useEffect(() => {
    if (monthStatus.data?.running && !watchMonth) setWatchMonth(true)
    if (watchMonth && monthStatus.data && !monthStatus.data.running && !updateMonth.isPending) setWatchMonth(false)
  }, [monthStatus.data, updateMonth.isPending, watchMonth])
  const previousUpdatedAt = useRef('')
  useEffect(() => {
    const updatedAt = status.data?.updated_at
    if (updatedAt && previousUpdatedAt.current !== updatedAt) {
      void client.invalidateQueries({ queryKey: ['avdanyu', 'works'] })
      void client.invalidateQueries({ queryKey: ['avdanyu', 'local-works'] })
      void client.invalidateQueries({ queryKey: ['avdanyu', 'community-links'] })
    }
    if (updatedAt !== undefined) previousUpdatedAt.current = updatedAt
  }, [client, status.data?.updated_at])
  const lastCompletedMonth = useRef('')
  useEffect(() => {
    const result = monthStatus.data
    if (result && isNewCompletedMonth(result, lastCompletedMonth.current)) {
      lastCompletedMonth.current = result.job_id
      void client.invalidateQueries({ queryKey: ['avdanyu', 'works'] })
      void client.invalidateQueries({ queryKey: ['avdanyu', 'local-works'] })
      void client.invalidateQueries({ queryKey: ['avdanyu', 'work'] })
      void client.invalidateQueries({ queryKey: ['avdanyu', 'community-links'] })
    }
  }, [client, monthStatus.data])

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      {open ? <DialogPrimitive.Portal>
        <DialogPrimitive.Backdrop className="avd-backdrop" />
        <DialogPrimitive.Popup className="avd-drawer" data-avd-theme={theme}>
          <DialogPrimitive.Close className="avd-button avd-drawer-close">× 关闭</DialogPrimitive.Close>
          <DialogPrimitive.Title className="avd-detail-title">数据更新</DialogPrimitive.Title>
          <DialogPrimitive.Description className="avd-detail-meta">手动更新月份作品及公共 LTX 池。更新过程中原数据库继续可用。</DialogPrimitive.Description>
          <h3 className="avd-detail-title">📦 月份数据抓取与入库</h3>
          <p className="avd-detail-meta">选择月份后抓取全部分页，将新作品加入数据库副本；已收录作品保持不变。通过校验后切换版本，并保留旧版本。</p>
          <button type="button" className="avd-button" disabled={updateMonth.isPending || monthStatus.data?.running} onClick={() => updateMonth.mutate('latest')}>
            更新最新月份
          </button>{' '}
          <input className="avd-button" type="month" aria-label="更新月份" value={month} onChange={event => setMonth(event.target.value)} />{' '}
          <button type="button" className="avd-button" disabled={!month || updateMonth.isPending || monthStatus.data?.running} onClick={() => updateMonth.mutate(month)}>
            {updateMonth.isPending || monthStatus.data?.running ? '正在更新…' : '抓取并入库'}
          </button>
          <p className="avd-detail-meta" role="status">{monthStatus.isError ? describeApiError(monthStatus.error) : monthStatus.data?.message || '正在读取状态…'}</p>
          {monthStatus.data?.running && monthStatus.data.pages > 0 ? <p className="avd-detail-meta">分页 {monthStatus.data.page} / {monthStatus.data.pages} · 已读取 {monthStatus.data.works} 条</p> : null}
          {updateMonth.isError ? <p className="avd-detail-meta" role="alert">{describeApiError(updateMonth.error)}</p> : null}
          <p className="avd-detail-meta">源站若返回人机验证或 403，任务会停止且不修改当前版本；浏览器验证不一定能共享给 NAS，请先检查 NAS 网络。</p>
          <h3 className="avd-detail-title">🌐 公共 LTX 匿名社区链接池</h3>
          <p className="avd-detail-meta">手动获取公共社区池，更新“只看 LTX”筛选。只下载公开数据，不上传本地文件或账户信息。</p>
          <p className="avd-detail-meta" role="status">{status.isError ? describeApiError(status.error) : status.data?.message || '正在读取状态…'}</p>
          {status.data?.available ? <p className="avd-detail-meta">公共池番号：{status.data.works.toLocaleString()} · 更新时间：{status.data.updated_at}</p> : null}
          {sync.isError ? <p className="avd-detail-meta" role="alert">{describeApiError(sync.error)}</p> : null}
          <button type="button" className="avd-button" disabled={sync.isPending || status.data?.running} onClick={() => sync.mutate()}>
            {sync.isPending || status.data?.running ? '正在更新…' : '获取最新公共池数据'}
          </button>
          <p className="avd-detail-meta">更新失败时保留上次结果；需将作品数据目录设为可写，并允许 NAS 连接公共池。</p>
        </DialogPrimitive.Popup>
      </DialogPrimitive.Portal> : null}
    </DialogPrimitive.Root>
  )
}

function LocalIssuesDrawer({ open, onOpenChange, theme, generation }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  theme: ViewerTheme
  generation?: string
}) {
  const [page, setPage] = useState(1)
  const issues = useQuery({
    queryKey: ['avdanyu', 'local-report', generation, page],
    queryFn: ({ signal }) => apiGet<LocalIssuePage>('/api/avdanyu/local-report', { page }, signal),
    enabled: open && generation !== undefined
  })
  useEffect(() => { if (open) setPage(1) }, [open, generation])
  const pages = Math.max(1, Math.ceil((issues.data?.total ?? 0) / (issues.data?.page_size ?? 50)))

  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      {open ? (
        <DialogPrimitive.Portal>
          <DialogPrimitive.Backdrop className="avd-backdrop" />
          <DialogPrimitive.Popup className="avd-drawer" data-avd-theme={theme}>
            <DialogPrimitive.Close className="avd-button avd-drawer-close">× 关闭</DialogPrimitive.Close>
            <DialogPrimitive.Title className="avd-detail-title">待匹配文件</DialogPrimitive.Title>
            <DialogPrimitive.Description className="avd-detail-meta">只显示上次扫描中未识别、未匹配或存在歧义的文件，不会修改源文件。</DialogPrimitive.Description>
            {generation === undefined ? <div className="avd-empty">本地扫描状态不可用，请稍后重试。</div> : issues.isPending ? <div className="avd-empty">正在检查匹配结果…</div> : issues.isError ? (
              <div className="avd-empty"><p>{describeApiError(issues.error)}</p><button type="button" className="avd-button" onClick={() => void issues.refetch()}>重试</button></div>
            ) : issues.data.items.length === 0 ? <div className="avd-empty">没有待匹配文件。</div> : (
              <>
                <p className="avd-detail-meta">共 {issues.data.total.toLocaleString()} 个文件</p>
                <div className="avd-issues">
                  {issues.data.items.map((item, index) => (
                    <div className="avd-issue" key={`${item.source}-${item.path}-${index}`}>
                      <strong>{item.path}</strong>
                      <span>{[item.source, item.code, item.reason].filter(Boolean).join(' · ')}</span>
                    </div>
                  ))}
                </div>
                <div className="avd-pager">
                  <button type="button" className="avd-button" disabled={page <= 1} onClick={() => setPage(value => value - 1)}>上一页</button>
                  <span>第 {page} / {pages} 页</span>
                  <button type="button" className="avd-button" disabled={page >= pages} onClick={() => setPage(value => value + 1)}>下一页</button>
                </div>
              </>
            )}
          </DialogPrimitive.Popup>
        </DialogPrimitive.Portal>
      ) : null}
    </DialogPrimitive.Root>
  )
}

function ViewerPager({ search, total, onSearchChange }: {
  search: LocalDiscoverSearch
  total: number
  onSearchChange: SearchChange
}) {
  const [jump, setJump] = useState('')
  const [toolsOpen, setToolsOpen] = useState(false)
  const page = search.page ?? 1
  const pageSize = search.size ?? 25
  const pages = Math.max(1, Math.ceil(total / pageSize))
  const start = Math.min(Math.max(1, page - 10), Math.max(1, pages - 19))
  const end = Math.min(pages, start + 19)
  const numbers = Array.from({ length: end - start + 1 }, (_, index) => start + index)
  const go = (target: number) => onSearchChange({ page: target > 1 ? target : undefined })

  function jumpTo(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const target = Number(jump)
    if (Number.isInteger(target) && target >= 1 && target <= pages) {
      go(target)
      setJump('')
    }
  }

  function shuffle() {
    let seed = Math.floor(Math.random() * 1_000_000_000) + 1
    if (seed === search.seed) seed = seed === 1_000_000_000 ? 1 : seed + 1
    onSearchChange({ seed, order: undefined, page: undefined })
  }

  return (
    <div className="avd-pager" aria-label="作品分页">
      <button type="button" className="avd-button" disabled={page <= 1} onClick={() => go(page - 1)}>‹ 上一页</button>
      {start > 1 ? <button type="button" className="avd-button avd-page-edge" onClick={() => go(1)}>1</button> : null}
      {start > 2 ? <span className="avd-page-edge">…</span> : null}
      {numbers.map(number => (
        <button type="button" className={`avd-button avd-page-number ${number === page ? 'current' : ''}`} key={number}
          disabled={number === page} aria-current={number === page ? 'page' : undefined} onClick={() => go(number)}>{number}</button>
      ))}
      {end < pages - 1 ? <span className="avd-page-edge">…</span> : null}
      {end < pages ? <button type="button" className="avd-button avd-page-edge" onClick={() => go(pages)}>{pages}</button> : null}
      <button type="button" className="avd-button" disabled={page >= pages} onClick={() => go(page + 1)}>下一页 ›</button>
      <button type="button" className="avd-button avd-mobile-control" aria-expanded={toolsOpen} aria-controls="avd-pager-tools"
        onClick={() => setToolsOpen(value => !value)}>页码与排序 {toolsOpen ? '▴' : '▾'}</button>
      <div id="avd-pager-tools" className={`avd-pager-tools ${toolsOpen ? 'is-open' : ''}`}>
      <button type="button" className="avd-button" onClick={() => onSearchChange({ order: search.order === 'asc' && !search.seed ? undefined : 'asc', seed: undefined, page: undefined })}>
        时间{search.order === 'asc' && !search.seed ? ' ▲' : ''}
      </button>
      <button type="button" className="avd-button" onClick={shuffle}>随机</button>
      <form className="avd-pager-info" onSubmit={jumpTo}>
        <span>第 {page}/{pages} 页 · 每页</span>
        <select aria-label="每页作品数" value={pageSize} onChange={event => {
          const value = Number(event.target.value)
          const size = value === 50 || value === 100 || value === 200 ? value : undefined
          onSearchChange({ size, page: undefined })
        }}>
          {[25, 50, 100, 200].map(size => <option key={size} value={size}>{size}</option>)}
        </select>
        <span>部 · 跳至</span>
        <input aria-label="跳转页码" type="number" min={1} max={pages} value={jump} onChange={event => setJump(event.target.value)} />
        <span>页</span>
        <button type="submit" className="avd-button">跳转</button>
      </form>
      </div>
    </div>
  )
}

async function copyText(value: string) {
  if (navigator.clipboard) {
    try { await navigator.clipboard.writeText(value); return } catch { /* HTTP NAS addresses need the fallback. */ }
  }
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const textarea = document.createElement('textarea')
  textarea.value = value
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  const container = active?.closest('.avd-drawer') ?? document.body
  container.appendChild(textarea)
  try {
    textarea.select()
    if (!document.execCommand('copy')) throw new Error('copy failed')
  } finally {
    textarea.remove()
    active?.focus()
  }
}

function ViewerDrawer({ workId, theme, localRevision, localUnconfigured, localMessage, onClose, onPerson, onEntity }: {
  workId?: string
  theme: ViewerTheme
  localRevision?: string
  localUnconfigured: boolean
  localMessage?: string
  onClose: () => void
  onPerson: (person: LocalPerson) => void
  onEntity: (key: LocalFilterKey, value: string) => void
}) {
  const [copyStatus, setCopyStatus] = useState('')
  const [dimensions, setDimensions] = useState<{ width: number; height: number } | null>(null)
  const detail = useQuery({
    queryKey: ['avdanyu', 'work', workId],
    queryFn: ({ signal }) => apiGet<{ item: LocalWork }>(`/api/avdanyu/works/${workId}`, undefined, signal),
    enabled: Boolean(workId),
    staleTime: 60_000
  })
  const work = detail.data?.item
  useEffect(() => { setCopyStatus(''); setDimensions(null) }, [workId])
  const posterStyle: CSSProperties = dimensions
    ? {
        aspectRatio: `${dimensions.width} / ${dimensions.height}`,
        maxWidth: `min(${Math.min(dimensions.width, 800)}px, calc(70vh * ${dimensions.width / dimensions.height}), ${660 * dimensions.width / dimensions.height}px)`
      }
    : { aspectRatio: '3 / 2' }

  async function copyCode() {
    if (!work?.code) return
    try { await copyText(work.code); setCopyStatus('已复制') } catch { setCopyStatus('复制失败，请手动选择番号') }
  }

  return (
    <DialogPrimitive.Root open={Boolean(workId)} onOpenChange={open => { if (!open) onClose() }}>
      {workId ? (
        <DialogPrimitive.Portal>
          <DialogPrimitive.Backdrop className="avd-backdrop" />
          <DialogPrimitive.Popup className="avd-drawer" data-avd-theme={theme}>
            <DialogPrimitive.Close className="avd-button avd-drawer-close">× 关闭</DialogPrimitive.Close>
            <DialogPrimitive.Title className="avd-detail-title">{work?.original_title || work?.title || '作品详情'}</DialogPrimitive.Title>
            <DialogPrimitive.Description className="avd-sr-only">作品详情，按 Escape 或点击关闭返回作品列表。</DialogPrimitive.Description>
            {detail.isError ? (
              <div className="avd-empty">
                <p>{describeApiError(detail.error)}</p>
                <button type="button" className="avd-button" onClick={() => void detail.refetch()}>重试</button>
              </div>
            ) : !work ? (
              <div className="avd-empty" role="status">正在加载作品详情…</div>
            ) : (
              <>
                <div className="avd-detail-translation">{work.title !== work.original_title ? work.title : '（无中文标题）'}</div>
                <div className="avd-detail-meta">
                  {[work.published_date || work.date, work.code].filter(Boolean).join(' · ')}
                  {work.code ? <button type="button" className="avd-copy" onClick={() => void copyCode()} aria-label="复制番号" title="复制番号">
                    {copyStatus === '已复制' ? <CheckIcon size={14} /> : <CopyIcon size={14} />}
                  </button> : null}
                  <span aria-live="polite">{copyStatus ? ` ${copyStatus}` : ''}</span>
                </div>
                <LocalPlayback key={work.id} workId={work.id} revision={localRevision}
                  localUnconfigured={localUnconfigured} statusMessage={localMessage} title={work.original_title || work.title} links={<>
                    {work.code ? <a className="javdb" href={`https://javdb.com/search?q=${encodeURIComponent(work.code)}&f=all`} target="_blank" rel="noopener noreferrer">JavDB ↗</a> : null}
                    {work.source_url ? <a href={work.source_url} target="_blank" rel="noopener noreferrer">原帖 ↗</a> : null}
                  </>}>
                  {overlay => <div className="avd-detail-poster" style={posterStyle}>
                    <MediaImage source={work.cover} alt={work.original_title || work.title} width={1200} loading="eager" className="object-contain"
                      onImageLoad={image => { if (image.naturalWidth && image.naturalHeight) setDimensions({ width: image.naturalWidth, height: image.naturalHeight }) }} />
                    {overlay}
                  </div>}
                </LocalPlayback>
                <CommunityLinks workId={work.id} />
                <div className="avd-detail-fields">
                  <PersonField label="出演者" people={work.people.filter(person => person.role === 'actress')} fallback={work.actresses} onPerson={onPerson} />
                  <PersonField label="出演AV男優" people={work.people.filter(person => person.role === 'actor')} fallback={work.actors} onPerson={onPerson} />
                  <EntityField label="監督" kind="director" entities={work.entities} fallback={work.director} onEntity={onEntity} />
                  <DetailField label="配信開始日" value={work.delivery_date} />
                  <DetailField label="商品発売日" value={work.release_date} />
                  <DetailField label="収録時間" value={work.duration} />
                  <DetailField label="配信品番" value={work.delivery_code} onSelect={value => onEntity('code', value)} />
                  <DetailField label="メーカー品番" value={work.maker_code} onSelect={value => onEntity('code', value)} />
                  <DetailField label="品番" value={work.raw_code || work.code} onSelect={value => onEntity('code', value)} />
                  <EntityField label="片商" kind="maker" entities={work.entities} fallback={work.maker} onEntity={onEntity} />
                  <EntityField label="标签" kind="label" entities={work.entities} fallback={work.label} onEntity={onEntity} />
                  <EntityField label="系列" kind="series" entities={work.entities} fallback={work.series} onEntity={onEntity} />
                  <EntityField label="类型" kind="genre" entities={work.entities} fallback={work.genres.join('、')} onEntity={onEntity} />
                </div>
              </>
            )}
          </DialogPrimitive.Popup>
        </DialogPrimitive.Portal>
      ) : null}
    </DialogPrimitive.Root>
  )
}

function CommunityLinks({ workId }: { workId: string }) {
  const [open, setOpen] = useState(false)
  const result = useQuery({
    queryKey: ['avdanyu', 'community-links', workId],
    queryFn: ({ signal }) => apiGet<{ available: boolean; items: { code: string; links: string[]; reported: Record<string, number> }[] }>(`/api/avdanyu/works/${workId}/community`, undefined, signal),
    enabled: open
  })
  return (
    <details className="avd-detail-field" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="avd-button">🌐 公共 LTX 社区链接</summary>
      {open ? result.isPending ? <p className="avd-detail-meta">正在读取…</p> : result.isError ? (
        <p className="avd-detail-meta">{describeApiError(result.error)}</p>
      ) : !result.data.available ? (
        <p className="avd-detail-meta">尚未同步公共池，请在工具箱的数据更新中获取。</p>
      ) : result.data.items.length === 0 ? (
        <p className="avd-detail-meta">公共池暂无唯一匹配的链接；LTX 筛选沿用原版宽松番号匹配，可能包含近似结果。</p>
      ) : (
        <div className="avd-detail-meta">
          <p>以下链接来自公共社区，点击后由设备上的外部程序处理。</p>
          {result.data.items.map(item => <div key={item.code}>
            <strong>{item.code}</strong>{' '}
            {item.links.map((link, index) => <span key={`${item.code}-${index}`}>
              {index ? ' · ' : ''}<a href={link} rel="noreferrer">链接 {index + 1}</a>{item.reported?.[link] ? ` ⚠ 已被举报 ${item.reported[link]} 次` : ''}
            </span>)}
          </div>)}
        </div>
      ) : null}
    </details>
  )
}

function DetailField({ label, value, onSelect }: { label: string; value: string; onSelect?: (value: string) => void }) {
  if (!value) return null
  return (
    <div className="avd-detail-field">
      <h4>{label}</h4>
      <p>{onSelect ? <button type="button" className="avd-field-link" onClick={() => onSelect(value)}>{value}</button> : value}</p>
    </div>
  )
}

function hasAdditionalText(fallback: string, names: string[]) {
  const compact = (value: string) => value.normalize('NFKC').toLowerCase().replace(/[\s、,，/／]+/g, '')
  return Boolean(fallback) && compact(fallback) !== compact(names.join(''))
}

function EntityField({ label, kind, entities, fallback, onEntity }: {
  label: string
  kind: LocalEntity['type']
  entities: LocalEntity[]
  fallback: string
  onEntity: (key: LocalFilterKey, value: string) => void
}) {
  const names = (entities ?? []).filter(entity => entity.type === kind)
  if (!names.length && !fallback) return null
  return (
    <div className="avd-detail-field">
      <h4>{label}</h4>
      {names.length ? (
        <>
          <p>{names.map((entity, index) => (
            <span key={`${entity.type}-${entity.name}`}>
              {index && kind !== 'genre' ? '、' : ''}
              <button type="button" className={kind === 'genre' ? 'avd-genre' : 'avd-field-link'}
                onClick={() => onEntity(kind, `=${entity.name}`)}>{entity.name}</button>
            </span>
          ))}</p>
          {hasAdditionalText(fallback, names.map(entity => entity.name)) ? <p className="avd-raw">原始信息：{fallback}</p> : null}
        </>
      ) : <p>{fallback}</p>}
    </div>
  )
}

function PersonField({ label, people, fallback, onPerson }: {
  label: string
  people: LocalPerson[]
  fallback: string
  onPerson: (person: LocalPerson) => void
}) {
  if (!people.length && !fallback) return null
  return (
    <div className="avd-detail-field">
      <h4>{label}</h4>
      {people.length ? (
        <>
          <p>{people.map((person, index) => (
            <span key={person.id}>{index ? '、' : ''}<button type="button" className="avd-field-link" onClick={() => onPerson(person)}>{person.name}</button></span>
          ))}</p>
          {hasAdditionalText(fallback, people.map(person => person.name)) ? <p className="avd-raw">原始信息：{fallback}</p> : null}
        </>
      ) : <p>{fallback}</p>}
    </div>
  )
}
