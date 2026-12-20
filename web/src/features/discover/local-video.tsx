import { HlsJsVideo } from '@videojs/react/media/hlsjs-video'
import { I18nProvider } from '@videojs/react/i18n'
import { Video, VideoPlayer } from '@videojs/react/video'

import { VideoSkin } from '@/components/videojs/video/skin'

export default function LocalVideo({ fileId, kind, title }: { fileId: string; kind: 'video' | 'hls'; title: string }) {
  const src = `/api/avdanyu/local-play/${encodeURIComponent(fileId)}`
  return (
    <I18nProvider locale="zh-CN">
      <VideoPlayer title={title}>
        <VideoSkin className="aspect-video w-full" qualityOptions={[{ value: 'original', label: '原画' }]} qualityValue="original" onQualityChange={() => {}}>
          {kind === 'hls' ? (
            <HlsJsVideo source={{ src, type: 'application/vnd.apple.mpegurl', preferPlayback: 'mse' }} playsInline autoPlay />
          ) : <Video src={src} playsInline autoPlay />}
        </VideoSkin>
      </VideoPlayer>
    </I18nProvider>
  )
}
