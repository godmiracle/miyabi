import assert from 'node:assert/strict'
import type { PropsWithChildren } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeEach, test, vi } from 'vitest'

import { isNewCompletedMonth, LocalDiscoverPage } from '@/features/discover/local-page'

const fixture = vi.hoisted(() => ({ state: 'ready', hasLocal: true, statusError: false, stale: false, scanning: false }))
vi.mock('@/stores/theme', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }))
vi.mock('@/api/client', () => ({ apiGet: vi.fn(), apiPost: vi.fn(), describeApiError: () => '请求失败' }))
vi.mock('@/components/media-image', () => ({ MediaImage: () => <div /> }))
vi.mock('@/features/discover/viewer-header', () => ({
  ViewerHeader: ({ children }: PropsWithChildren) => <header>{children}</header>
}))
vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({ invalidateQueries: vi.fn(), setQueryData: vi.fn() }),
  useMutation: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
  useQuery: ({ queryKey }: { queryKey: unknown[] }) => {
    if (queryKey[1] === 'local-status') return {
      data: { state: fixture.state, files: 1, unidentified: 0, skipped_links: 0, generation: 1, stale: fixture.stale, scanning: fixture.scanning },
      isError: fixture.statusError, refetch: vi.fn()
    }
    if (queryKey[1] === 'works') return {
      data: {
        items: [{ id: 'w1_test', code: 'ABC-001', title: '示例作品', original_title: '示例作品', cover: '', date: '',
          published_date: '', maker: '', actresses: '', actors: '', local: fixture.hasLocal, ltx: true }],
        total: 1, catalogue_total: 1, years: [], ltx_available: true, local_summary: { matched: 1, unmatched: 0, ambiguous: 0 }
      },
      isError: false, isPending: false, isFetching: false, refetch: vi.fn()
    }
    return { isPending: true, isError: false, refetch: vi.fn() }
  }
}))

beforeEach(() => { fixture.state = 'ready'; fixture.hasLocal = true; fixture.statusError = false; fixture.stale = false; fixture.scanning = false })

test('two successful month jobs with equal counts refresh independently', () => {
  const result = { running: false, added: 1, job_id: 'job-one' }
  assert.equal(isNewCompletedMonth(result, ''), true)
  assert.equal(isNewCompletedMonth(result, 'job-one'), false)
  assert.equal(isNewCompletedMonth({ ...result, job_id: 'job-two' }, 'job-one'), true)
  assert.equal(isNewCompletedMonth({ ...result, running: true }, ''), false)
})

test('ready viewer shows the local-only control and matched badge', () => {
  const html = renderToStaticMarkup(<LocalDiscoverPage search={{ onlyLocal: true }} onSwitchSource={() => {}} onSearchChange={() => {}} />)
  assert.match(html, /只看本地/)
  assert.match(html, /只看 LTX/)
  assert.match(html, /avd-ltx-badge/)
  assert.match(html, /class="avd-local-badge"/)
  assert.match(html, /待匹配文件/)
  assert.match(html, /已匹配 1 部作品/)
  assert.match(html, /aria-controls="avd-advanced-filters"/)
  assert.match(html, /aria-controls="avd-pager-tools"/)
  assert.match(html, /出演者/)
})

test('unscanned viewer does not display an old local badge', () => {
  fixture.state = 'unscanned'
  const html = renderToStaticMarkup(<LocalDiscoverPage search={{}} onSwitchSource={() => {}} onSearchChange={() => {}} />)
  assert.match(html, /只看本地/)
  assert.doesNotMatch(html, /class="avd-local-badge"/)
  assert.match(html, /扫描本地/)
})

test('a status failure hides cached local badges and offers retry', () => {
  fixture.statusError = true
  const html = renderToStaticMarkup(<LocalDiscoverPage search={{}} onSwitchSource={() => {}} onSearchChange={() => {}} />)
  assert.match(html, /无法读取本地扫描状态/)
  assert.match(html, /重试状态/)
  assert.doesNotMatch(html, /class="avd-local-badge"/)
})

test('a restored snapshot stays visible while background verification runs', () => {
  fixture.stale = true
  fixture.scanning = true
  const html = renderToStaticMarkup(<LocalDiscoverPage search={{ onlyLocal: true }} onSwitchSource={() => {}} onSearchChange={() => {}} />)
  assert.match(html, /后台校验中/)
  assert.match(html, /class="avd-local-badge"/)
  assert.doesNotMatch(html, /正在检查本地目录/)
})
