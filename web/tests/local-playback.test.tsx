import assert from 'node:assert/strict'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeEach, test, vi } from 'vitest'

import { LocalPlayback, playbackKindFor, refreshTrailerKind, trailerKindFor } from '@/features/discover/local-playback'

const fixture = vi.hoisted(() => ({
  items: [] as { id: string; name: string; source: string; path: string }[],
  trailers: [] as { id: string; name: string; source: string; path: string }[],
  error: false,
  pending: false,
  trailerPending: false,
  trailerEnabled: false,
  trailer: 'missing' as 'available' | 'missing' | 'unavailable' | 'unsupported'
}))

vi.mock('@/api/client', () => ({ apiGet: vi.fn(), describeApiError: () => '获取本地文件失败' }))
vi.mock('@tanstack/react-query', () => ({
  useQuery: ({ queryKey, enabled }: { queryKey: string[]; enabled?: boolean }) => {
    if (queryKey[1] === 'trailer') {
      fixture.trailerEnabled = Boolean(enabled)
      return { data: enabled ? { state: fixture.trailer } : undefined, isError: false, isPending: !enabled || fixture.trailerPending, refetch: vi.fn() }
    }
    return { data: { items: fixture.items, trailers: fixture.trailers }, isError: fixture.error, isPending: fixture.pending, refetch: vi.fn() }
  },
  useMutation: () => ({ mutate: vi.fn(), reset: vi.fn(), isPending: false, isError: false })
}))

const file = (name: string, id: string) => ({ id, name, source: '本地媒体', path: `作品/${name}` })
const render = (revision?: string, localUnconfigured = false) => renderToStaticMarkup(
  <LocalPlayback workId="w1_test" revision={revision} localUnconfigured={localUnconfigured} title="示例作品" links={<a href="/reference">原帖</a>}>
    {overlay => <div>作品封面{overlay}</div>}
  </LocalPlayback>
)

beforeEach(() => { fixture.items = []; fixture.trailers = []; fixture.error = false; fixture.pending = false; fixture.trailerPending = false; fixture.trailerEnabled = false; fixture.trailer = 'missing' })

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

test('online trailer remains available while local files are not ready or fail', () => {
  fixture.trailer = 'available'
  assert.match(render('1:time'), /aria-label="播放预告片"/)
  assert.match(render(), /aria-label="播放预告片"/)
  assert.equal(fixture.trailerEnabled, true)
  assert.match(render(undefined, true), /aria-label="播放预告片"/)
  fixture.error = true
  assert.match(render('1:time'), /aria-label="播放预告片"/)
  assert.equal(fixture.trailerEnabled, true)
})

test('missing trailers stay hidden while network failures allow a retry', () => {
  assert.doesNotMatch(render('1:time'), /class="avd-poster-play"/)
  fixture.trailer = 'unsupported'
  assert.match(render('1:time'), /预告暂不支持/)
  fixture.trailer = 'unavailable'
  const html = render('1:time')
  assert.match(html, /预告片检查暂不可用/)
  assert.match(html, /aria-label="重试预告片"/)
})

test('the poster shows a checking state while an online preview is being resolved', () => {
  fixture.trailerPending = true
  const html = render('1:time')
  assert.match(html, /aria-label="正在检查预告片"/)
  assert.match(html, /检查预告…/)
})

test('a trailer inside the matched work folder takes priority over online preview', () => {
  fixture.items = [{ id: 'main', name: 'ABF-001-LTX-C.strm', source: 'NAS', path: 'ABF-001-LTX-C/ABF-001-LTX-C.strm' }]
  fixture.trailers = [{ id: 'preview', name: 'trailer.mp4', source: 'NAS', path: 'ABF-001-LTX-C/trailers/trailer.mp4' }]
  fixture.trailer = 'missing'
  const html = render('1:time')
  assert.match(html, /本地预告/)
  assert.match(html, /aria-label="播放正片"/)
  assert.match(html, /检查在线预告/)
  assert.equal(fixture.trailerEnabled, false)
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

test('online HLS trailers use the HLS player but local trailers remain MP4', () => {
  assert.equal(trailerKindFor(false, 'hls'), 'hls')
  assert.equal(trailerKindFor(false, 'video'), 'video')
  assert.equal(trailerKindFor(false), 'video')
  assert.equal(trailerKindFor(true, 'hls'), 'video')
})

test('playback refreshes the server format instead of using a stale query result', async () => {
  const refetch = vi.fn().mockResolvedValue({ data: { state: 'available', kind: 'hls' }, isError: false })
  assert.equal(await refreshTrailerKind(refetch), 'hls')
  assert.equal(refetch.mock.calls.length, 1)
  refetch.mockResolvedValueOnce({ data: { state: 'available', kind: 'video' }, isError: false })
  assert.equal(await refreshTrailerKind(refetch), 'video')
  refetch.mockResolvedValueOnce({ data: { state: 'unavailable' }, isError: false })
  assert.equal(await refreshTrailerKind(refetch), null)
  refetch.mockRejectedValueOnce(new Error('offline'))
  assert.equal(await refreshTrailerKind(refetch), null)
})
