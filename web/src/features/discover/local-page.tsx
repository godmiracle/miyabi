import { useQuery } from '@tanstack/react-query'
import { ArrowLeftIcon, ExternalLinkIcon, SearchIcon } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'

import { apiGet, describeApiError } from '@/api/client'
import { AppPage } from '@/components/app-page'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { ListPagination } from '@/components/list-pagination'
import { MovieCard, MovieCoverCaption, MovieGridLayout, MovieGridSkeleton } from '@/components/movie'
import { MovieCover } from '@/components/movie/movie-cover'
import { PageHeader } from '@/components/page-header'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { LocalDiscoverSearch } from '@/features/discover/local-search'

type LocalPerson = {
  id: string
  name: string
  role: 'actress' | 'actor'
}

type LocalWork = {
  id: string
  code: string
  title: string
  original_title: string
  cover: string
  date: string
  delivery_date: string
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
}

type LocalWorkPage = {
  items: LocalWork[]
  total: number
  page: number
  page_size: number
  years: string[]
  person: LocalPerson | null
}

type LocalPageProps = {
  search: LocalDiscoverSearch
  onSwitchSource: () => void
  onSearchChange: (next: Partial<LocalDiscoverSearch>, resetScroll?: boolean) => void
}

const PAGE_SIZE = 36

export function LocalDiscoverPage(props: LocalPageProps) {
  if (props.search.work) {
    return (
      <LocalWorkDetail
        workId={props.search.work}
        onBack={() => props.onSearchChange({ work: undefined }, true)}
        onPerson={person => props.onSearchChange({
          work: undefined, person: person.id, q: undefined, year: undefined, page: undefined
        }, true)}
      />
    )
  }
  return <LocalWorkList {...props} />
}

function LocalWorkList({ search, onSwitchSource, onSearchChange }: LocalPageProps) {
  const query = search.q ?? ''
  const year = search.year ?? ''
  const page = search.page ?? 1
  const person = search.person ?? ''
  const [input, setInput] = useState(query)
  useEffect(() => { setInput(query) }, [query])
  const works = useQuery({
    queryKey: ['avdanyu', 'works', person, query, year, page],
    queryFn: ({ signal }) =>
      apiGet<LocalWorkPage>('/api/avdanyu/works', { person, q: query, year, page, page_size: PAGE_SIZE }, signal),
    placeholderData: (previous, previousQuery) => {
      const key = previousQuery?.queryKey
      return key?.[2] === person && key?.[3] === query && key?.[4] === year ? previous : undefined
    },
    staleTime: 60_000
  })

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    onSearchChange({ q: input.trim() || undefined, page: undefined })
  }
  const years = works.data?.years ?? []
  const heading = works.data?.person
    ? `${works.data.person.role === 'actress' ? '女演员' : '男演员'}：${works.data.person.name}`
    : '探索'
  const description = works.data ? `本地作品 · ${works.data.total.toLocaleString()} 条` : '浏览 NAS 本地作品数据'

  return (
    <AppPage>
      <PageHeader title={heading} description={description}>
        {person ? (
          <Button variant="outline" onClick={() => onSearchChange({ person: undefined, q: undefined, year: undefined, page: undefined }, true)}>
            查看全部作品
          </Button>
        ) : null}
        <Button variant="outline" onClick={onSwitchSource}>切换到 JavDB</Button>
      </PageHeader>

      <form onSubmit={submitSearch} className="flex flex-wrap items-end gap-3">
        <div className="min-w-48 flex-1 space-y-1.5">
          <label htmlFor="local-work-search" className="text-sm font-medium">搜索作品</label>
          <Input
            id="local-work-search"
            value={input}
            onChange={event => setInput(event.target.value)}
            placeholder="标题、编号或演员"
            maxLength={200}
          />
        </div>
        <div className="space-y-1.5">
          <label htmlFor="local-work-year" className="block text-sm font-medium">收录年份</label>
          <select
            id="local-work-year"
            value={year}
            onChange={event => onSearchChange({ year: event.target.value || undefined, page: undefined })}
            className="h-8 rounded-lg border border-input bg-background px-2.5 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            <option value="">全部年份</option>
            {year && !years.includes(year) ? <option value={year}>{year}</option> : null}
            {years.map(item => <option key={item} value={item}>{item}</option>)}
          </select>
        </div>
        <Button type="submit"><SearchIcon data-icon="inline-start" />搜索</Button>
      </form>

      {works.isError ? (
        <ErrorState message={describeApiError(works.error)} onRetry={() => works.refetch()} retrying={works.isFetching} />
      ) : works.isPending ? (
        <MovieGridSkeleton count={PAGE_SIZE} />
      ) : works.data.items.length === 0 ? (
        <EmptyState
          title={page > 1 ? '当前页没有作品，可以返回第一页。' : '没有找到作品，请尝试其他关键词或年份。'}
          actions={page > 1 ? (
            <Button variant="outline" onClick={() => onSearchChange({ page: undefined }, true)}>返回第一页</Button>
          ) : undefined}
        />
      ) : (
        <div className="flex flex-1 flex-col gap-6">
          <MovieGridLayout>
            {works.data.items.map((work, index) => (
              <button
                key={`${work.id}-${index}`}
                type="button"
                aria-label={`查看 ${work.title || work.code} 的详情`}
                className="block h-full min-w-0 rounded-2xl text-left outline-ring focus-visible:outline-2"
                onClick={() => onSearchChange({ work: work.id }, true)}
              >
                <MovieCard
                  movie={{ code: work.code || '未知编号', cover: work.cover }}
                  coverOverlay={<MovieCoverCaption title={work.title || work.code} subtitle={work.date} />}
                />
              </button>
            ))}
          </MovieGridLayout>
          <ListPagination
            page={page}
            totalPages={Math.max(1, Math.ceil(works.data.total / works.data.page_size))}
            disabled={works.isFetching}
            onPageChange={next => onSearchChange({ page: next > 1 ? next : undefined }, true)}
          />
        </div>
      )}
    </AppPage>
  )
}

function LocalWorkDetail({ workId, onBack, onPerson }: {
  workId: string
  onBack: () => void
  onPerson: (person: LocalPerson) => void
}) {
  const detail = useQuery({
    queryKey: ['avdanyu', 'work', workId],
    queryFn: ({ signal }) => apiGet<{ item: LocalWork }>(`/api/avdanyu/works/${workId}`, undefined, signal),
    staleTime: 60_000
  })
  const work = detail.data?.item
  return (
    <AppPage>
      <div>
        <Button variant="outline" onClick={onBack}><ArrowLeftIcon data-icon="inline-start" />返回作品列表</Button>
      </div>
      {detail.isError ? (
        <ErrorState message={describeApiError(detail.error)} onRetry={() => detail.refetch()} retrying={detail.isFetching} />
      ) : !work ? (
        <p className="text-sm text-muted-foreground" role="status">正在加载作品详情…</p>
      ) : (
        <>
          <PageHeader title={work.title || work.code || '作品详情'} description={work.code || '作品详情'}>
            {work.source_url ? (
              <a
                href={work.source_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg border border-input px-3 py-2 text-sm hover:bg-accent"
              >
                来源网页 <ExternalLinkIcon className="size-4" />
              </a>
            ) : null}
          </PageHeader>
          <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
            <div className="aspect-3/2 overflow-hidden rounded-xl bg-muted">
              <MovieCover source={work.cover} width={1200} loading="eager" />
            </div>
            <dl className="grid content-start gap-4 text-sm">
              {work.original_title !== work.title ? <DetailRow label="原名" value={work.original_title} /> : null}
              <DetailRow label="发行日期" value={work.date} />
              <DetailRow label="配信日期" value={work.delivery_date} />
              <DetailRow label="时长" value={work.duration} />
              <PersonRow label="女演员" people={work.people.filter(person => person.role === 'actress')} fallback={work.actresses} onPerson={onPerson} />
              <PersonRow label="男演员" people={work.people.filter(person => person.role === 'actor')} fallback={work.actors} onPerson={onPerson} />
              <DetailRow label="导演" value={work.director} />
              <DetailRow label="片商" value={work.maker} />
              <DetailRow label="系列" value={work.series} />
              <DetailRow label="厂牌" value={work.label} />
              <DetailRow label="类型" value={work.genres.join('、')} />
            </dl>
          </div>
        </>
      )}
    </AppPage>
  )
}

function DetailRow({ label, value }: { label: string; value: string }) {
  if (!value) return null
  return (
    <div className="grid grid-cols-[4.5rem_1fr] gap-2">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{value}</dd>
    </div>
  )
}

function PersonRow({ label, people, fallback, onPerson }: {
  label: string
  people: LocalPerson[]
  fallback: string
  onPerson: (person: LocalPerson) => void
}) {
  if (!people.length) return <DetailRow label={label} value={fallback} />
  return (
    <div className="grid grid-cols-[4.5rem_1fr] gap-2">
      <dt className="pt-1.5 text-muted-foreground">{label}</dt>
      <dd className="min-w-0">
        <div className="flex flex-wrap gap-2">
          {people.map(person => (
            <Button key={person.id} variant="outline" size="sm" onClick={() => onPerson(person)}>
              {person.name}
            </Button>
          ))}
        </div>
        {fallback ? <p className="mt-2 break-words text-xs text-muted-foreground">原始信息：{fallback}</p> : null}
      </dd>
    </div>
  )
}
