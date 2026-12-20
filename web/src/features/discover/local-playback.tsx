import { useMutation, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useState, type ReactNode } from 'react'

import { apiGet, describeApiError } from '@/api/client'

const LocalVideo = lazy(() => import('./local-video'))

type LocalFile = { id: string; name: string; source: string; path: string }
type PlaybackKind = 'video' | 'hls'
type PlaybackMode = 'auto' | PlaybackKind

export function LocalPlayback({ workId, revision, statusMessage, title, links, children }: {
  workId: string
  revision?: string
  statusMessage?: string
  title: string
  links: ReactNode
  children: ReactNode
}) {
  const [selected, setSelected] = useState('')
  const [mode, setMode] = useState<PlaybackMode>('auto')
  const [playing, setPlaying] = useState<{ id: string; kind: PlaybackKind } | null>(null)
  const files = useQuery({
    queryKey: ['avdanyu', 'work-files', workId, revision],
    queryFn: ({ signal }) => apiGet<{ items: LocalFile[] }>(`/api/avdanyu/works/${workId}/files`, undefined, signal),
    enabled: Boolean(revision),
    staleTime: 60_000
  })
  const start = useMutation({
    mutationFn: (id: string) => apiGet<{ kind: PlaybackKind }>(`/api/avdanyu/local-play/${id}/info`),
    onSuccess: (info, id) => setPlaying({ id, kind: info.kind })
  })
  const items = files.isError ? [] : (files.data?.items ?? [])
  const fileId = selected || (items.length === 1 ? items[0]?.id : '') || ''
  const kind = playing ? (mode === 'auto' ? playing.kind : mode) : 'video'

  return (
    <>
      <div className="avd-external">
        {revision && items.length > 0 ? (
          <button className="avd-play-button" type="button" disabled={!fileId || start.isPending}
            onClick={() => start.mutate(fileId)}>
            {start.isPending ? '正在准备…' : '▶ 播放正片'}
          </button>
        ) : null}
        {links}
      </div>
      {!revision ? <p className="avd-play-hint">{statusMessage || '本地文件尚未扫描。'}</p> : files.isPending ? (
        <p className="avd-play-hint">正在检查本地版本…</p>
      ) : files.isError ? (
        <p className="avd-play-hint" role="alert">{describeApiError(files.error)} <button type="button" className="avd-field-link" onClick={() => void files.refetch()}>重试</button></p>
      ) : items.length === 0 ? <p className="avd-play-hint">没有已匹配的本地正片。</p> : null}
      {items.length > 1 ? (
        <label className="avd-play-select">本地版本
          <select value={selected} disabled={start.isPending} onChange={event => { setSelected(event.target.value); setPlaying(null); start.reset() }}>
            <option value="">请选择播放版本</option>
            {items.map(file => <option key={file.id} value={file.id}>{file.source} · {file.path || file.name}</option>)}
          </select>
        </label>
      ) : items.length === 1 ? <p className="avd-play-hint">本地版本：{items[0]?.name}</p> : null}
      {start.isError ? <p className="avd-play-hint" role="alert">{describeApiError(start.error)}</p> : null}
      {playing ? (
        <>
          <div className="avd-play-options">
            <label>播放模式
              <select value={mode} onChange={event => setMode(event.target.value as PlaybackMode)}>
                <option value="auto">自动</option>
                <option value="video">普通视频</option>
                <option value="hls">HLS（m3u8）</option>
              </select>
            </label>
            <button type="button" className="avd-button" onClick={() => setPlaying(null)}>关闭播放</button>
          </div>
          <div className="avd-video">
            <Suspense fallback={<div className="avd-video-loading">正在加载播放器…</div>}>
              <LocalVideo key={`${playing.id}:${kind}`} fileId={playing.id} kind={kind} title={title} />
            </Suspense>
          </div>
          <p className="avd-play-hint">播放失败时可检查直链与网络，或尝试切换播放模式。</p>
        </>
      ) : children}
    </>
  )
}
