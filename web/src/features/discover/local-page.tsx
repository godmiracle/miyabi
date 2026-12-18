import { useQuery } from '@tanstack/react-query'
import { SearchIcon } from 'lucide-react'
import { useState, type FormEvent } from 'react'

import { apiGet, describeApiError } from '@/api/client'
import { AppPage } from '@/components/app-page'
import { EmptyState } from '@/components/empty-state'
import { ErrorState } from '@/components/error-state'
import { ListPagination } from '@/components/list-pagination'
import { MovieCard, MovieCoverCaption, MovieGridLayout, MovieGridSkeleton } from '@/components/movie'
import { MovieCover } from '@/components/movie/movie-cover'
import { PageHeader } from '@/components/page-header'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'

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
}

type LocalWorkPage = {
  items: LocalWork[]
  total: number
  page: number
  page_size: number
  years: string[]
}

const PAGE_SIZE = 36

export function LocalDiscoverPage({ onSwitchSource }: { onSwitchSource: () => void }) {
  const [input, setInput] = useState('')
  const [query, setQuery] = useState('')
  const [year, setYear] = useState('')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<LocalWork | null>(null)
  const works = useQuery({
    queryKey: ['avdanyu', 'works', query, year, page],
    queryFn: ({ signal }) =>
      apiGet<LocalWorkPage>('/api/avdanyu/works', { q: query, year, page, page_size: PAGE_SIZE }, signal),
    placeholderData: (previous, previousQuery) => {
      const key = previousQuery?.queryKey
      return key?.[2] === query && key?.[3] === year ? previous : undefined
    },
    staleTime: 60_000
  })

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setQuery(input.trim())
    setPage(1)
  }
  const years = works.data?.years ?? []

  return (
    <AppPage>
      <PageHeader
        title="探索"
        description={works.data ? `本地作品 · ${works.data.total.toLocaleString()} 条` : '浏览 NAS 本地作品数据'}
      >
        <Button variant="outline" onClick={onSwitchSource}>切换到 JavDB</Button>
      </PageHeader>

      <form onSubmit={search} className="flex flex-wrap items-end gap-3">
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
            onChange={event => { setYear(event.target.value); setPage(1) }}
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
        <EmptyState title="没有找到作品，请尝试其他关键词或年份。" />
      ) : (
        <div className="flex flex-1 flex-col gap-6">
          <MovieGridLayout>
            {works.data.items.map(work => (
              <button
                key={work.id}
                type="button"
                aria-label={`查看 ${work.title || work.code} 的详情`}
                className="block h-full min-w-0 rounded-2xl text-left outline-ring focus-visible:outline-2"
                onClick={() => setSelected(work)}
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
            onPageChange={setPage}
          />
        </div>
      )}

      <Dialog open={selected !== null} onOpenChange={open => { if (!open) setSelected(null) }}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-3xl">
          {selected ? (
            <>
              <DialogHeader className="pr-8">
                <DialogTitle className="text-lg leading-relaxed">{selected.title || selected.code}</DialogTitle>
                <DialogDescription>{selected.code || '作品详情'}</DialogDescription>
              </DialogHeader>
              <div className="grid gap-5 md:grid-cols-2">
                <div className="aspect-3/2 overflow-hidden rounded-lg bg-muted">
                  <MovieCover source={selected.cover} width={800} />
                </div>
                <dl className="grid content-start gap-2 text-sm">
                  {selected.original_title !== selected.title ? <DetailRow label="原名" value={selected.original_title} /> : null}
                  <DetailRow label="发行日期" value={selected.date} />
                  <DetailRow label="配信日期" value={selected.delivery_date} />
                  <DetailRow label="时长" value={selected.duration} />
                  <DetailRow label="演员" value={[selected.actresses, selected.actors].filter(Boolean).join('、')} />
                  <DetailRow label="导演" value={selected.director} />
                  <DetailRow label="片商" value={selected.maker} />
                  <DetailRow label="系列" value={selected.series} />
                  <DetailRow label="厂牌" value={selected.label} />
                  <DetailRow label="类型" value={selected.genres.join('、')} />
                </dl>
              </div>
            </>
          ) : null}
        </DialogContent>
      </Dialog>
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
