import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeEach, test, vi } from 'vitest'

import { LocalPlayback } from '@/features/discover/local-playback'

const fixture = vi.hoisted(() => ({
  items: [] as { id: string; name: string; source: string; path: string }[],
  error: false,
  pending: false
}))

vi.mock('@/api/client', () => ({ apiGet: vi.fn(), describeApiError: () => '获取本地文件失败' }))
vi.mock('@tanstack/react-query', () => ({
  useQuery: () => ({ data: { items: fixture.items }, isError: fixture.error, isPending: fixture.pending, refetch: vi.fn() }),
  useMutation: () => ({ mutate: vi.fn(), reset: vi.fn(), isPending: false, isError: false })
}))

const file = (name: string, id: string) => ({ id, name, source: '本地媒体', path: `作品/${name}` })
const render = (revision?: string) => renderToStaticMarkup(
  <LocalPlayback workId="w1_test" revision={revision} title="示例作品" links={<a href="/reference">原帖</a>}>
    <div>作品封面</div>
  </LocalPlayback>
)

beforeEach(() => { fixture.items = []; fixture.error = false; fixture.pending = false })

test('no scan shows the poster and keeps playback unavailable', () => {
  fixture.items = [file('ABC-001.strm', 'a')]
  const html = render()
  assert.match(html, /本地文件尚未扫描/)
  assert.match(html, /作品封面/)
  assert.doesNotMatch(html, /播放正片/)
})

test('one matched file can be played without choosing a version', () => {
  fixture.items = [file('ABC-001-LTX-C.strm', 'a')]
  const html = render('1:time')
  assert.match(html, /播放正片/)
  assert.match(html, /ABC-001-LTX-C\.strm/)
  assert.doesNotMatch(html, /请选择播放版本/)
  assert.doesNotMatch(html, /disabled=""/)
})

test('multiple versions require a selection', () => {
  fixture.items = [file('ABC-001.strm', 'a'), file('ABC-001-C.strm', 'b')]
  const html = render('1:time')
  assert.match(html, /请选择播放版本/)
  assert.match(html, /ABC-001-C\.strm/)
  assert.match(html, /disabled=""/)
})

test('failed or empty file lookup does not offer stale playback', () => {
  fixture.items = [file('ABC-001.strm', 'a')]
  fixture.error = true
  const failed = render('1:time')
  assert.match(failed, /获取本地文件失败/)
  assert.match(failed, /重试/)
  assert.doesNotMatch(failed, /播放正片/)
  fixture.items = []
  fixture.error = false
  assert.match(render('1:time'), /没有已匹配的本地正片/)
})
