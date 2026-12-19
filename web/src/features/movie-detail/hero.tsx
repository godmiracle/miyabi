import { PlayIcon } from 'lucide-react'

import type { DiscoverMovieDetail } from '@/api/discover'
import type { LibraryMovieDetail } from '@/api/library'
import { useMovieState } from '@/api/movie-states'
import { MovieAdmissionBadge, MovieQualityBadges } from '@/components/movie/movie-badges'
import { MovieCover } from '@/components/movie/movie-cover'
import { MovieStats } from '@/components/movie/movie-stats'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { preloadLibraryPlayer, usePlayMovie } from '@/features/library/player-dialog-lazy'
import { SCRAPE_STATUS_LABELS } from '@/lib/library'
import { MovieMetadata } from './metadata'

function PlayMovieButton({ libraryId }: { libraryId: number }) {
  const playMovie = usePlayMovie()
  return (
    <Button
      size="sm"
      onFocus={preloadLibraryPlayer}
      onMouseEnter={preloadLibraryPlayer}
      onClick={() => playMovie(libraryId)}
    >
      <PlayIcon />
      播放
    </Button>
  )
}

function DiscoverMovieActions({ movie }: { movie: DiscoverMovieDetail }) {
  const { state, library_id } = useMovieState(movie)
  return (
    <>
      <MovieAdmissionBadge state={state} />
      {state === 'in_library' && library_id ? <PlayMovieButton libraryId={library_id} /> : null}
    </>
  )
}

export function MovieHero({ movie }: { movie: DiscoverMovieDetail | LibraryMovieDetail }) {
  return (
    <section className="space-y-4" data-slot="movie-hero">
      <div className="space-y-2 pr-10">
        <h1 className="text-xl leading-snug font-bold tracking-normal">
          {movie.origin_title || movie.title || movie.code}
        </h1>
        {movie.origin_title && movie.title && movie.title !== movie.origin_title ? (
          <p className="text-base font-bold text-primary">{movie.title}</p>
        ) : null}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline" className="tabular-nums">{movie.code}</Badge>
        {'library_id' in movie ? (
          <>
            <MovieQualityBadges movie={movie} variant="outline" />
            <Badge variant={movie.scrape_status === 'done' ? 'library' : 'secondary'}>
              {SCRAPE_STATUS_LABELS[movie.scrape_status]}
            </Badge>
            <PlayMovieButton libraryId={movie.library_id} />
          </>
        ) : (
          <DiscoverMovieActions movie={movie} />
        )}
      </div>
      <div data-slot="movie-hero-poster" className="mx-auto aspect-3/2 w-full max-w-[800px] overflow-hidden rounded-xl bg-muted ring-1 ring-foreground/10">
        <MovieCover source={movie.cover} loading="eager" width={960} blurredBackground />
      </div>
      <div className="min-w-0 space-y-5">
        <MovieStats movie={movie} />
        <MovieMetadata movie={movie} />
      </div>
    </section>
  )
}
