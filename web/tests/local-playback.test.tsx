import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeEach, test, vi } from 'vitest'

import { LocalPlayback, playbackKindFor } from '@/features/discover/local-playback'

const fixture = vi.hoisted(() => ({
  items: [] as { id: string; name: string; source: string; path: string }[],
  trailers: [] as { id: string; name: string; source: string; path: string }[],
  error: false,
  pending: false,
  trailer: 'missing' as 'available' | 'missing' | 'unavailable' | 'unsupported'
}))

vi.mock('@/api/client', () => ({ apiGet: vi.fn(), describeApiError: () => '获取本地文件失败' }))
vi.mock('@tanstack/react-query', () => ({
  useQuery: ({ queryKey }: { queryKey: string[] }) => queryKey[1] === 'trailer'
    ? { data: { state: fixture.trailer }, isError: false, isPending: false, refetch: vi.fn() }
    : { data: { items: fixture.items, trailers: fixture.trailers }, isError: fixture.error, isPending: fixture.pending, refetch: vi.fn() },
  useMutation: () => ({ mutate: vi.fn(), reset: vi.fn(), isPending: false, isError: false })
}))

const file = (name: string, id: string) => ({ id, name, source: '本地媒体', path: `作品/${name}` })
const render = (revision?: string, localUnconfigured = false) => renderToStaticMarkup(
  <LocalPlayback workId="w1_test" revision={revision} localUnconfigured={localUnconfigured} title="示例作品" links={<a href="/reference">原帖</a>}>
    {overlay => <div>作品封面{overlay}</div>}
  </LocalPlayback>
)

beforeEach(() => { fixture.items = []; fixture.trailers = []; fixture.error = false; fixture.pending = false; fixture.trailer = 'missing' })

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
  assert.match(html, /aria-label="播放正片"/)
})

test('multiple versions require a selection', () => {
  fixture.items = [file('ABC-001.strm', 'a'), file('ABC-001-C.strm', 'b')]
  const html = render('1:time')
  assert.match(html, /请选择播放版本/)
  assert.match(html, /ABC-001-C\.strm/)
  assert.match(html, /aria-label="选择正片播放版本"/)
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

test('local playback takes precedence over an available trailer', () => {
  fixture.items = [file('ABC-001.strm', 'a')]
  fixture.trailer = 'available'
  const html = render('1:time')
  assert.match(html, /aria-label="播放正片"/)
  assert.doesNotMatch(html, /aria-label="播放预告片"/)
  assert.match(html, /▷ 预告片/)
})

test('the trailer is the poster action only after local files are checked', () => {
  fixture.trailer = 'available'
  assert.match(render('1:time'), /aria-label="播放预告片"/)
  assert.doesNotMatch(render(), /class="avd-poster-play"/)
  assert.match(render(undefined, true), /aria-label="播放预告片"/)
  fixture.error = true
  assert.doesNotMatch(render('1:time'), /class="avd-poster-play"/)
})

test('missing and failed trailer checks never display a fake poster action', () => {
  assert.doesNotMatch(render('1:time'), /class="avd-poster-play"/)
  fixture.trailer = 'unsupported'
  assert.match(render('1:time'), /预告暂不支持/)
  fixture.trailer = 'unavailable'
  const html = render('1:time')
  assert.match(html, /预告片检查暂不可用/)
  assert.doesNotMatch(html, /class="avd-poster-play"/)
})

test('a trailer inside the matched work folder takes priority over online preview', () => {
  fixture.items = [{ id: 'main', name: 'ABF-001-LTX-C.strm', source: 'NAS', path: 'ABF-001-LTX-C/ABF-001-LTX-C.strm' }]
  fixture.trailers = [{ id: 'preview', name: 'trailer.mp4', source: 'NAS', path: 'ABF-001-LTX-C/trailers/trailer.mp4' }]
  fixture.trailer = 'missing'
  const html = render('1:time')
  assert.match(html, /本地预告/)
  assert.match(html, /aria-label="播放正片"/)
  assert.match(html, /检查在线预告/)
})

test('a local trailer can be the poster action without a local main file', () => {
  fixture.trailers = [{ id: 'preview', name: 'trailer.mp4', source: 'NAS', path: 'ABF-001/trailers/trailer.mp4' }]
  const html = render('1:time')
  assert.match(html, /aria-label="播放预告片"/)
  assert.match(html, /本地预告/)
  assert.doesNotMatch(html, /aria-label="播放正片"/)
})

test('local MP4 trailers ignore a previously selected HLS mode', () => {
  assert.equal(playbackKindFor('hls', { kind: 'video', local: true, trailer: true }), 'video')
  assert.equal(playbackKindFor('hls', { kind: 'video', local: true, trailer: false }), 'hls')
})
