import { StarIcon } from 'lucide-react'
import type { ReactNode } from 'react'

/** Rating pill shown at the top-right of a cover; renders nothing for unrated. */
export function MovieRatingPill({ rating }: { rating: number }) {
  if (!(rating > 0)) return null
  return (
    <div className="pointer-events-none absolute top-2 right-2 flex items-center gap-1 rounded-full bg-background px-2 py-0.5 text-xs font-semibold">
      <StarIcon className="size-3.5 fill-rating text-rating" />
      <span className="tabular-nums">{rating.toFixed(1)}</span>
    </div>
  )
}

/** Viewer-style caption beneath the cover. */
export function MovieCoverCaption({
  title,
  subtitle,
  children
}: {
  title: string
  subtitle?: string | undefined
  children?: ReactNode
}) {
  return (
    <div className="pointer-events-none px-2.5 py-2">
      <div>
        <h3 className="line-clamp-2 text-[12.5px] leading-[1.4] font-semibold text-foreground">{title}</h3>
        {subtitle ? (
          <p className="mt-1 truncate text-xs text-muted-foreground">{subtitle}</p>
        ) : null}
        {children}
      </div>
    </div>
  )
}
