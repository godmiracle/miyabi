import { useMutation, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from 'react'

import { apiGet, describeApiError } from '@/api/client'

const LocalVideo = lazy(() => import('./local-video'))

type LocalFile = { id: string; name: string; source: string; path: string }
type PlaybackKind = 'video' | 'hls'
type PlaybackMode = 'auto' | PlaybackKind
type TrailerInfo = { state: 'available' | 'missing' | 'unavailable' | 'unsupported'; source?: 'local' | 'online'; kind?: PlaybackKind }

export function playbackKindFor(mode: PlaybackMode, playing: { kind: PlaybackKind; local: boolean; trailer: boolean } | null): PlaybackKind {
  return playing ? (playing.local && !playing.trailer && mode !== 'auto' ? mode : playing.kind) : 'video'
}

export function trailerKindFor(local: boolean, kind?: PlaybackKind): PlaybackKind {
  return !local && kind === 'hls' ? 'hls' : 'video'
}

export async function refreshTrailerKind(refetch: () => Promise<{ data?: TrailerInfo; isError: boolean }>): Promise<PlaybackKind | null> {
  try {
    const latest = await refetch()
    return !latest.isError && latest.data?.state === 'available' ? trailerKindFor(false, latest.data.kind) : null
  } catch {
    return null
  }
}

export function LocalPlayback({ workId, revision, localUnconfigured, statusMessage, title, links, children }: {
  workId: string
  revision?: string
  localUnconfigured?: boolean
  statusMessage?: string
  title: string
  links: ReactNode
  children: (overlay: ReactNode) => ReactNode
}) {
  const [selected, setSelected] = useState('')
  const [selectedTrailer, setSelectedTrailer] = useState('')
  const [onlineRequested, setOnlineRequested] = useState(false)
  const [mode, setMode] = useState<PlaybackMode>('auto')
  const [playing, setPlaying] = useState<{ src: string; kind: PlaybackKind; local: boolean; trailer: boolean } | null>(null)
  const [playbackNotice, setPlaybackNotice] = useState('')
  const selectRef = useRef<HTMLSelectElement>(null)
  const trailerSelectRef = useRef<HTMLSelectElement>(null)
  const playingRef = useRef(playing)
  const playbackRequest = useRef(0)
  const previousRevision = useRef(revision)
  const files = useQuery({
    queryKey: ['avdanyu', 'work-files', workId, revision],
    queryFn: ({ signal }) => apiGet<{ items: LocalFile[]; trailers?: LocalFile[] }>(`/api/avdanyu/works/${workId}/files`, undefined, signal),
    enabled: Boolean(revision),
    staleTime: 60_000
  })
  const start = useMutation({
    mutationFn: ({ id }: { id: string; request: number }) => apiGet<{ kind: PlaybackKind }>(`/api/avdanyu/local-play/${id}/info`),
    onSuccess: (info, { id, request }) => {
      if (request === playbackRequest.current) setPlaying({ src: `/api/avdanyu/local-play/${encodeURIComponent(id)}`, kind: info.kind, local: true, trailer: false })
    }
  })
  const items = !revision || files.isError ? [] : (files.data?.items ?? [])
  const localTrailers = !revision || files.isError ? [] : (files.data?.trailers ?? [])
  const localKnown = Boolean(localUnconfigured) || (Boolean(revision) && !files.isPending && !files.isError)
  const probeOnline = onlineRequested || !revision || files.isError || (localKnown && localTrailers.length === 0)
  const trailer = useQuery({
    queryKey: ['avdanyu', 'trailer', workId],
    queryFn: ({ signal }) => apiGet<TrailerInfo>(
      `/api/avdanyu/works/${workId}/trailer`, undefined, signal
    ),
    enabled: probeOnline,
    staleTime: 5 * 60_000,
    retry: false
  })
  useEffect(() => { playingRef.current = playing }, [playing])
  useEffect(() => () => { playbackRequest.current++ }, [workId])
  useEffect(() => {
    if (previousRevision.current === revision) return
    previousRevision.current = revision
    playbackRequest.current++
    start.reset()
    setSelected('')
    setSelectedTrailer('')
    if (playingRef.current?.local) {
      setPlaying(null)
      setPlaybackNotice('本地扫描结果已更新，请重新播放。')
    }
  }, [revision, start.reset])
  const fileId = (items.some(item => item.id === selected) ? selected : '') || (items.length === 1 ? items[0]?.id : '') || ''
  const mainFile = items.find(item => item.id === fileId)
  const mainDirectory = mainFile?.path.replace(/\/[^/]*$/, '')
  const siblingTrailers = mainFile ? localTrailers.filter(item => item.source === mainFile.source && item.path.replace(/\/trailers\/trailer\.mp4$/i, '') === mainDirectory) : []
  const preferredTrailer = siblingTrailers.length === 1 ? siblingTrailers[0] : localTrailers.length === 1 ? localTrailers[0] : undefined
  const localTrailerId = (localTrailers.some(item => item.id === selectedTrailer) ? selectedTrailer : '') || preferredTrailer?.id || ''
  const onlineAvailable = probeOnline && !trailer.isError && trailer.data?.state === 'available'
  const trailerAvailable = localTrailers.length > 0 || onlineAvailable
  const trailerFailed = probeOnline && (trailer.isError || trailer.data?.state === 'unavailable')
  const trailerUnsupported = trailer.data?.state === 'unsupported'
  const trailerPending = localTrailers.length === 0 && (probeOnline ? trailer.isPending : !localKnown)
  const kind = playbackKindFor(mode, playing)

  function playLocal() {
    setPlaybackNotice('')
    if (fileId) start.mutate({ id: fileId, request: ++playbackRequest.current })
    else selectRef.current?.focus()
  }

  async function playTrailer(online = false) {
    setPlaybackNotice('')
    if (!online && localTrailers.length > 0 && !localTrailerId) { trailerSelectRef.current?.focus(); return }
    if ((!online && localTrailerId) || onlineAvailable) {
      const request = ++playbackRequest.current
      start.reset()
      const local = !online && Boolean(localTrailerId)
      const currentKind = local ? 'video' : await refreshTrailerKind(() => trailer.refetch())
      if (request !== playbackRequest.current) return
      if (!currentKind) { setPlaybackNotice('预告来源已变化或暂不可用，请重试。'); return }
      const src = local ? `/api/avdanyu/local-play/${encodeURIComponent(localTrailerId)}` : `/api/avdanyu/works/${workId}/trailer/media?kind=${currentKind}`
      setPlaying({ src, kind: currentKind, local, trailer: true })
    }
  }

  function stopPlayback() {
    playbackRequest.current++
    start.reset()
    setPlaying(null)
  }

  const overlay = items.length > 0 && revision ? (
    <button type="button" className="avd-poster-play" onClick={playLocal} disabled={start.isPending}
      aria-label={items.length > 1 && !fileId ? '选择正片播放版本' : '播放正片'}>
      <span aria-hidden="true">▶</span><span>{items.length > 1 && !fileId ? '选择版本' : '播放正片'}</span>
    </button>
  ) : trailerAvailable ? (
    <button type="button" className="avd-poster-play" onClick={() => void playTrailer()} aria-label="播放预告片">
      <span aria-hidden="true">▶</span><span>预告片</span>
    </button>
  ) : trailerPending ? (
    <button type="button" className="avd-poster-play" disabled aria-label="正在检查预告片">
      <span aria-hidden="true">▶</span><span>检查预告…</span>
    </button>
  ) : trailerFailed ? (
    <button type="button" className="avd-poster-play" onClick={() => void trailer.refetch()} aria-label="重试预告片">
      <span aria-hidden="true">▶</span><span>重试预告</span>
    </button>
  ) : null

  return (
    <>
      <div className="avd-external">
        {revision && items.length > 0 ? (
          <button className="avd-play-button" type="button" disabled={start.isPending} onClick={playLocal}>
            {start.isPending ? '正在准备…' : '▶ 播放正片'}
          </button>
        ) : null}
        <button className="avd-trailer-button" type="button" disabled={!trailerAvailable} onClick={() => void playTrailer()}
          title={trailerFailed ? '预告片检查失败，请重试' : trailerPending ? '正在检查预告片' : trailerAvailable ? '播放预告片' : trailerUnsupported ? '该预告来源暂不支持或番号存在歧义' : '当前来源未找到预告片'}>
          {localTrailers.length ? '▷ 本地预告' : trailerPending ? '检查预告…' : trailerFailed ? '预告检查失败' : onlineAvailable ? '▷ 预告片' : trailerUnsupported ? '预告暂不支持' : '未找到预告'}
        </button>
        {(localTrailers.length > 0 || !localKnown) && !onlineRequested ? <button type="button" className="avd-button" onClick={() => setOnlineRequested(true)}>检查在线预告</button> : null}
        {(localTrailers.length > 0 || !localKnown) && onlineRequested ? <button type="button" className="avd-button" disabled={!onlineAvailable} onClick={() => void playTrailer(true)}>
          {trailer.isPending ? '检查在线预告…' : onlineAvailable ? '▷ 在线预告' : '在线预告不可用'}
        </button> : null}
        {links}
      </div>
      {trailerFailed ? <p className="avd-play-hint" role="alert">预告片检查暂不可用。 <button type="button" className="avd-field-link" onClick={() => void trailer.refetch()}>重试</button></p> : null}
      {!revision ? <p className="avd-play-hint">{statusMessage || '本地文件尚未扫描。'}</p> : files.isPending ? (
        <p className="avd-play-hint">正在检查本地版本…</p>
      ) : files.isError ? (
        <p className="avd-play-hint" role="alert">{describeApiError(files.error)} <button type="button" className="avd-field-link" onClick={() => void files.refetch()}>重试</button></p>
      ) : items.length === 0 ? <p className="avd-play-hint">没有已匹配的本地正片。</p> : null}
      {items.length > 1 ? (
        <label className="avd-play-select">本地版本
          <select ref={selectRef} value={selected} disabled={start.isPending} onChange={event => { setSelected(event.target.value); stopPlayback() }}>
            <option value="">请选择播放版本</option>
            {items.map(file => <option key={file.id} value={file.id}>{file.source} · {file.path || file.name}</option>)}
          </select>
        </label>
      ) : items.length === 1 ? <p className="avd-play-hint">本地版本：{items[0]?.name}</p> : null}
      {localTrailers.length > 1 ? (
        <label className="avd-play-select">本地预告版本
          <select ref={trailerSelectRef} value={selectedTrailer || preferredTrailer?.id || ''} onChange={event => { setSelectedTrailer(event.target.value); stopPlayback() }}>
            <option value="">请选择预告版本</option>
            {localTrailers.map(file => <option key={file.id} value={file.id}>{file.source} · {file.path}</option>)}
          </select>
        </label>
      ) : null}
      {start.isError ? <p className="avd-play-hint" role="alert">{describeApiError(start.error)}</p> : null}
      {playbackNotice ? <p className="avd-play-hint" role="status">{playbackNotice}</p> : null}
      {playing ? (
        <>
          <div className="avd-play-options">
            {playing.local && !playing.trailer ? <label>播放模式
              <select value={mode} onChange={event => setMode(event.target.value as PlaybackMode)}>
                <option value="auto">自动</option>
                <option value="video">普通视频</option>
                <option value="hls">HLS（m3u8）</option>
              </select>
            </label> : null}
            <button type="button" className="avd-button" onClick={stopPlayback}>关闭播放</button>
          </div>
          <div className="avd-video">
            <Suspense fallback={<div className="avd-video-loading">正在加载播放器…</div>}>
              <LocalVideo key={`${playing.src}:${kind}`} src={playing.src} kind={kind} title={title} />
            </Suspense>
          </div>
          <p className="avd-play-hint">{playing.trailer ? '预告片播放失败时，请检查文件或预告来源。' : '播放失败时可检查直链与网络，或尝试切换播放模式。'}</p>
        </>
      ) : children(overlay)}
    </>
  )
}
